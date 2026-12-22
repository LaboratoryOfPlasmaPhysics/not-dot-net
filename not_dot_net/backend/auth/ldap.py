import asyncio
import logging
import re
import ssl
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum

from ldap3 import (
    ALL, AUTO_BIND_NONE, BASE, MODIFY_ADD, MODIFY_DELETE, MODIFY_REPLACE, ROUND_ROBIN,
    Connection, Server, ServerPool, Tls,
)
from ldap3.core.exceptions import LDAPBindError, LDAPException
from ldap3.utils.conv import escape_filter_chars
from pydantic import BaseModel, Field

from not_dot_net.backend.auth import login_throttle
from not_dot_net.backend.app_config import section
from not_dot_net.backend.permissions import check_settings_access

logger = logging.getLogger("not_dot_net.ldap")

AD_ATTR_MAP: dict[str, str] = {
    # local field  -> AD attribute
    "email":      "mail",
    "full_name":  "displayName",
    "phone":      "telephoneNumber",
    "other_phones": "otherTelephone",
    "office":     "physicalDeliveryOfficeName",
    "title":      "title",
    "team":       "department",
    "company":    "company",
    "description": "description",
    "webpage":    "wWWHomePage",
}

# Several values in AD, one comma-separated text here.
MULTI_VALUED_ATTRIBUTES = frozenset({"otherTelephone"})

# Read-only AD attributes (not in AD_ATTR_MAP because users can't write them back)
_AD_READ_ONLY = [
    "givenName", "sn", "userPrincipalName", "sAMAccountName",
    "memberOf", "uidNumber", "gidNumber",
    "userAccountControl", "accountExpires", "lastLogonTimestamp",
]

_AD_ATTRIBUTES = list(AD_ATTR_MAP.values()) + _AD_READ_ONLY


class TlsMode(StrEnum):
    NONE = "none"
    LDAPS = "ldaps"
    START_TLS = "start_tls"


class LdapConfig(BaseModel):
    url: str = Field(
        default="",
        description="Server URL(s), comma-separated. Leave empty to auto-discover from domain via DNS SRV.",
    )
    domain: str = "example.com"
    base_dn: str = "dc=example,dc=com"
    port: int = 389
    tls_mode: TlsMode = TlsMode.NONE
    tls_verify: bool = True
    user_filter: str = ""
    auto_provision: bool = True

    @property
    def effective_urls(self) -> list[str]:
        """Resolved server URLs — from config or DNS SRV auto-discovery."""
        raw = self.url.strip()
        if not raw:
            return _discover_servers_from_dns(self.domain, self.tls_mode)
        urls = [u.strip() for u in raw.split(",") if u.strip()]
        scheme = "ldaps" if self.tls_mode == TlsMode.LDAPS else "ldap"
        return [
            u if u.startswith(("ldap://", "ldaps://")) else f"{scheme}://{u}"
            for u in urls
        ]

    @property
    def effective_url(self) -> str:
        """First resolved URL (for display / backwards compat)."""
        urls = self.effective_urls
        return urls[0] if urls else f"ldap://{self.domain}"


ldap_config = section("ldap", LdapConfig, label="LDAP / Active Directory")


USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")

# Placeholder hash for accounts that authenticate only through AD — pwdlib cannot
# parse it, so any local-password attempt is a guaranteed miss.
NO_LOCAL_PASSWORD = "!ldap-no-local-password"


_ACCOUNTDISABLE = 0x2
_ACCOUNT_EXPIRES_NEVER = {0, 9223372036854775807}
_FILETIME_EPOCH = datetime(1601, 1, 1)


def _ad_account_active(entry) -> bool:
    """Check userAccountControl + accountExpires to determine if the AD account is active."""
    uac = _attr_int(entry, "userAccountControl")
    if uac is not None and uac & _ACCOUNTDISABLE:
        return False
    attr = getattr(entry, "accountExpires", None)
    if attr is not None:
        val = attr.value
        if val is not None:
            if isinstance(val, datetime):
                # ldap3 auto-converts FILETIME to datetime; sentinel values
                # (0 → 1601-01-01, max → 9999+) mean "never expires"
                if val.year > 1601 and val.year < 9999:
                    now = datetime.now(timezone.utc)
                    expires = val if val.tzinfo else val.replace(tzinfo=timezone.utc)
                    if expires < now:
                        return False
            elif isinstance(val, int) and val not in _ACCOUNT_EXPIRES_NEVER:
                expires_dt = _FILETIME_EPOCH + timedelta(microseconds=val // 10)
                if expires_dt < datetime.now(timezone.utc).replace(tzinfo=None):
                    return False
    return True


@dataclass(frozen=True)
class LdapUserInfo:
    email: str
    dn: str
    sam_account_name: str | None = None
    full_name: str | None = None
    given_name: str | None = None
    surname: str | None = None
    phone: str | None = None
    other_phones: str | None = None
    office: str | None = None
    title: str | None = None
    department: str | None = None
    company: str | None = None
    description: str | None = None
    webpage: str | None = None
    member_of: list[str] | None = None
    uid_number: int | None = None
    gid_number: int | None = None
    last_logon_timestamp: datetime | None = None
    is_active: bool = True


def _discover_servers_from_dns(domain: str, tls_mode: TlsMode) -> list[str]:
    """Discover AD domain controllers via DNS SRV records."""
    import dns.resolver

    service = "_ldaps._tcp" if tls_mode == TlsMode.LDAPS else "_ldap._tcp"
    scheme = "ldaps" if tls_mode == TlsMode.LDAPS else "ldap"
    try:
        answers = dns.resolver.resolve(f"{service}.{domain}", "SRV")
        records = sorted(answers, key=lambda r: (r.priority, -r.weight))
        return [f"{scheme}://{r.target.to_text().rstrip('.')}" for r in records]
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers):
        logger.info("DNS SRV lookup for %s.%s failed, falling back to domain name", service, domain)
        return [f"{scheme}://{domain}"]


def _build_tls(ldap_cfg: LdapConfig) -> Tls | None:
    if ldap_cfg.tls_mode == TlsMode.NONE:
        return None
    validate = ssl.CERT_REQUIRED if ldap_cfg.tls_verify else ssl.CERT_NONE
    return Tls(validate=validate)


# A DC that drops packets would otherwise hold a login for the OS TCP timeout (minutes).
CONNECT_TIMEOUT_S = 10
# And one that accepts the connection but never answers would hold a thread forever.
RECEIVE_TIMEOUT_S = 3 * CONNECT_TIMEOUT_S


def _build_server_or_pool(ldap_cfg: LdapConfig) -> Server | ServerPool:
    """Build a Server (single URL) or ServerPool (multiple URLs / SRV discovery)."""
    use_ssl = ldap_cfg.tls_mode == TlsMode.LDAPS
    tls = _build_tls(ldap_cfg)
    urls = ldap_cfg.effective_urls
    if not urls:
        raise LDAPException(f"No LDAP servers found for domain '{ldap_cfg.domain}'")
    servers = [
        Server(url, port=ldap_cfg.port, use_ssl=use_ssl, tls=tls, get_info=ALL,
               connect_timeout=CONNECT_TIMEOUT_S)
        for url in urls
    ]
    if len(servers) == 1:
        return servers[0]
    pool = ServerPool(servers, ROUND_ROBIN, active=True, exhaust=True)
    return pool


def default_ldap_connect(ldap_cfg: LdapConfig, username: str, password: str) -> Connection:
    """Create and bind an AD connection using user@domain.

    Supports plain LDAP, LDAPS (TLS on connect), and StartTLS (upgrade after connect).
    Uses ServerPool for failover when multiple servers are configured or discovered via DNS.
    """
    server = _build_server_or_pool(ldap_cfg)
    bind_user = f"{username}@{ldap_cfg.domain}"
    # Bound by hand, not auto_bind: auto_bind keeps only "invalidCredentials"
    # and drops AD's `data 773` sub-code, the only sign of an expired password.
    conn = Connection(server, user=bind_user, password=password, auto_bind=AUTO_BIND_NONE,
                      receive_timeout=RECEIVE_TIMEOUT_S)
    conn.open()
    # ldap3 reports a refused StartTLS by returning False: binding anyway
    # would send the password in clear.
    if ldap_cfg.tls_mode == TlsMode.START_TLS and not conn.start_tls():
        conn.unbind()
        raise LDAPException("StartTLS failed: refusing to bind in clear")
    if not conn.bind():
        result = conn.result or {}
        conn.unbind()
        raise LDAPBindError(f"bind failed: {result.get('description')} - {result.get('message')}")
    return conn


class BindFailure(StrEnum):
    BAD_CREDENTIALS = "bad_credentials"
    EXPIRED = "expired"
    MUST_CHANGE = "must_change"
    LOCKED = "locked"
    DISABLED = "disabled"


# AD bind sub-codes, see https://ldapwiki.com/wiki/Wiki.jsp?page=Common%20Active%20Directory%20Bind%20Errors
_AD_BIND_SUBCODES = {
    "52e": BindFailure.BAD_CREDENTIALS,
    "532": BindFailure.EXPIRED,
    "773": BindFailure.MUST_CHANGE,
    "775": BindFailure.LOCKED,
    "533": BindFailure.DISABLED,
    "701": BindFailure.DISABLED,
}
_AD_SUBCODE_RE = re.compile(r"data ([0-9a-f]{3}),", re.IGNORECASE)


def bind_failure(exc: Exception) -> BindFailure | None:
    """Why AD refused a bind, from the `data XXX` sub-code in its message."""
    match = _AD_SUBCODE_RE.search(str(exc))
    return _AD_BIND_SUBCODES.get(match.group(1).lower()) if match else None


def password_expired(exc: Exception) -> bool:
    """AD only reports 532/773 when the password itself was right."""
    return bind_failure(exc) in (BindFailure.EXPIRED, BindFailure.MUST_CHANGE)


class AdPasswordExpired(Exception):
    """Right password, but AD requires it to be changed before any login."""


class AdUnavailable(Exception):
    """AD could not be asked: the password was never checked, right or wrong (OPS-3)."""


def _attr_value(entry, name: str) -> str | None:
    attr = getattr(entry, name, None)
    return attr.value if attr is not None else None


def _attr_list(entry, name: str) -> list[str] | None:
    attr = getattr(entry, name, None)
    if attr is None:
        return None
    vals = attr.values if hasattr(attr, "values") else attr.value
    if isinstance(vals, list):
        return [str(v) for v in vals] if vals else None
    return [str(vals)] if vals else None


def _attr_bytes(entry, name: str) -> bytes | None:
    attr = getattr(entry, name, None)
    if attr is None:
        return None
    val = attr.value
    return val if isinstance(val, bytes) else None


def _attr_int(entry, name: str) -> int | None:
    attr = getattr(entry, name, None)
    if attr is None:
        return None
    val = attr.value
    return int(val) if val is not None else None


def _attr_filetime(entry, name: str) -> datetime | None:
    """Parse an AD FILETIME attribute (e.g. lastLogonTimestamp) to UTC datetime.

    ldap3 sometimes auto-converts FILETIME to datetime; otherwise the raw
    value is a 64-bit int counting 100-ns intervals since 1601-01-01 UTC.
    Sentinel 0 / max-int means "never" — returns None.
    """
    attr = getattr(entry, name, None)
    if attr is None:
        return None
    val = attr.value
    if val is None:
        return None
    if isinstance(val, datetime):
        if val.year <= 1601 or val.year >= 9999:
            return None
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, int):
        if val in _ACCOUNT_EXPIRES_NEVER:
            return None
        return (_FILETIME_EPOCH + timedelta(microseconds=val // 10)).replace(tzinfo=timezone.utc)
    return None


def _bind_name_owned_by_another_account(conn: Connection, ldap_cfg: LdapConfig, username: str) -> bool:
    """AD resolves the bind name as an explicit UPN before sam@domain.

    So if another account's UPN equals the bind name, the password checked was
    that account's, not the one the sAMAccountName lookup would return.
    """
    bind_name = escape_filter_chars(f"{username}@{ldap_cfg.domain}")
    conn.search(ldap_cfg.base_dn, f"(userPrincipalName={bind_name})", attributes=["sAMAccountName"])
    owners = {str(_attr_value(e, "sAMAccountName") or "").lower() for e in conn.entries}
    return bool(owners - {username.lower()})


def ldap_authenticate(
    username: str,
    password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> tuple[LdapUserInfo, Connection] | None:
    """Bind to AD, search for user attributes by sAMAccountName.

    Returns (LdapUserInfo, bound Connection) on success, None on auth failure.
    Raises AdUnavailable when AD can't be reached or refuses the search.
    The caller owns the connection and must unbind or store it.
    """
    try:
        conn = connect(ldap_cfg, username, password)
    except LDAPBindError as exc:
        if password_expired(exc):
            raise AdPasswordExpired(username) from exc
        logger.debug("LDAP bind failed for '%s' (bad credentials)", username)
        return None
    except LDAPException as exc:
        logger.warning("LDAP connection error for '%s': %s", username, exc)
        raise AdUnavailable(str(exc)) from exc

    try:
        if _bind_name_owned_by_another_account(conn, ldap_cfg, username):
            logger.warning("LDAP bind name '%s@%s' is another account's UPN; refusing", username, ldap_cfg.domain)
            conn.unbind()
            return None
        safe_username = escape_filter_chars(username)
        account_filter = f"(sAMAccountName={safe_username})"
        if ldap_cfg.user_filter:
            search_filter = f"(&{account_filter}{ldap_cfg.user_filter})"
        else:
            search_filter = account_filter
        conn.search(
            ldap_cfg.base_dn,
            search_filter,
            attributes=_AD_ATTRIBUTES,
        )
        if not conn.entries:
            logger.warning("LDAP search found no entries for '%s' (filter: %s)", username, search_filter)
            conn.unbind()
            return None
        entry = conn.entries[0]
        info = _entry_to_user_info(entry, fallback_email=f"{username}@{ldap_cfg.domain}")
        if info is None:
            conn.unbind()
            return None
        return info, conn
    except LDAPException as exc:
        conn.unbind()
        logger.exception("LDAP search failed for '%s'", username)
        raise AdUnavailable(str(exc)) from exc
    except Exception:
        conn.unbind()
        raise


_ldap_connect: Callable[..., Connection] = default_ldap_connect

# --- Per-user persistent LDAP connections with TTL ---

CONNECTION_TTL_SECONDS = 30 * 60  # 30 minutes
_REAP_INTERVAL_SECONDS = 60

_user_connections: dict[str, tuple[Connection, float]] = {}
_reaper_task: asyncio.Task | None = None


def _unbind_safe(conn: Connection) -> None:
    try:
        if conn.bound:
            conn.unbind()
    except Exception:
        pass


def store_user_connection(user_id: str, conn: Connection) -> None:
    old = _user_connections.pop(user_id, None)
    if old is not None:
        _unbind_safe(old[0])
    _user_connections[user_id] = (conn, time.monotonic())


def get_user_connection(user_id: str) -> Connection | None:
    entry = _user_connections.get(user_id)
    if entry is None:
        return None
    conn, stored_at = entry
    if time.monotonic() - stored_at > CONNECTION_TTL_SECONDS:
        _user_connections.pop(user_id, None)
        _unbind_safe(conn)
        return None
    if not conn.bound:
        _user_connections.pop(user_id, None)
        return None
    return conn


def drop_user_connection(user_id: str) -> None:
    entry = _user_connections.pop(user_id, None)
    if entry is not None:
        _unbind_safe(entry[0])


def drop_all_connections() -> None:
    for entry in _user_connections.values():
        _unbind_safe(entry[0])
    _user_connections.clear()


async def _reap_expired_connections() -> None:
    while True:
        await asyncio.sleep(_REAP_INTERVAL_SECONDS)
        now = time.monotonic()
        expired = [
            uid for uid, (_, stored_at) in _user_connections.items()
            if now - stored_at > CONNECTION_TTL_SECONDS
        ]
        for uid in expired:
            entry = _user_connections.pop(uid, None)
            if entry is not None:
                _unbind_safe(entry[0])
                logger.debug("Reaped expired LDAP connection for user %s", uid)


def start_connection_reaper() -> None:
    global _reaper_task
    if _reaper_task is None or _reaper_task.done():
        _reaper_task = asyncio.create_task(_reap_expired_connections())


def set_ldap_connect(fn: Callable[..., Connection]) -> None:
    """Override the LDAP connection factory (for testing)."""
    global _ldap_connect
    _ldap_connect = fn


def get_ldap_connect() -> Callable[..., Connection]:
    return _ldap_connect


def split_values(text: str | None) -> list[str]:
    return [part.strip() for part in (text or "").split(",") if part.strip()]


def modify_payload(changes: dict[str, str | None]) -> dict[str, list]:
    """AD attribute -> new value (None clears it), as ldap3's `modify` wants it."""
    def values(attr: str, value: str | None) -> list[str]:
        if attr in MULTI_VALUED_ATTRIBUTES:
            return split_values(value)
        return [value] if value else []

    return {attr: [(MODIFY_REPLACE, values(attr, value))] for attr, value in changes.items()}


class LdapModifyError(Exception):
    """Raised when an AD modify fails (bind, permissions, or server error)."""


class UidTakenInAd(LdapModifyError):
    """AD already has an account with this uidNumber, made outside the app."""


_AD_BIND_SCOPE = "ad-bind"


def _ldap_bind(
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> Connection:
    """Bind to AD with typed admin credentials. Raises LdapModifyError on failure.

    Throttled like the login form: every AD credential dialog lands here, and
    each wrong guess also counts towards AD's own lockout of that account.
    All dialogs share one pseudo-IP, so the IP budget caps them globally.
    """
    if login_throttle.retry_after_seconds(bind_username, _AD_BIND_SCOPE):
        raise LdapModifyError("LDAP bind throttled: too many failed attempts, wait a few minutes")
    try:
        conn = connect(ldap_cfg, bind_username, bind_password)
    except LDAPBindError as e:
        login_throttle.record_failure(bind_username, _AD_BIND_SCOPE)
        raise LdapModifyError(f"LDAP bind failed: {e}") from e
    except LDAPException as e:
        raise LdapModifyError(f"LDAP connection error: {e}") from e
    login_throttle.record_success(bind_username, _AD_BIND_SCOPE)
    return conn


def _query_writable_attributes(conn: Connection, dn: str) -> set[str]:
    """Query allowedAttributesEffective on an existing connection."""
    conn.search(dn, "(objectClass=*)", attributes=["allowedAttributesEffective"])
    if not conn.entries:
        return set()
    attr = conn.entries[0].allowedAttributesEffective
    values = attr.values if hasattr(attr, "values") else (attr.value or [])
    return {str(v) for v in values} if values else set()


def ldap_get_writable_attributes(
    dn: str,
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> set[str]:
    """Return the set of AD attribute names the bound user can write on `dn`."""
    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, connect)
    try:
        return _query_writable_attributes(conn, dn)
    finally:
        conn.unbind()


def ldap_check_and_modify(
    dn: str,
    changes: dict[str, str | None],
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> tuple[set[str], list[str]]:
    """Single-connection: query writable attrs, filter, then modify.

    Returns (writable_attrs, skipped_attrs).
    Raises LdapModifyError on bind or modify failure.
    """
    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, connect)
    try:
        writable = _query_writable_attributes(conn, dn)
        allowed = {attr: val for attr, val in changes.items() if attr in writable}
        skipped = [attr for attr in changes if attr not in writable]
        if allowed:
            ok = conn.modify(dn, modify_payload(allowed))
            if not ok:
                raise LdapModifyError(
                    f"modify failed: {conn.result.get('description')} "
                    f"({conn.result.get('message')})"
                )
        return writable, skipped
    finally:
        conn.unbind()


def ldap_set_account_enabled(
    dn: str,
    enabled: bool,
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> None:
    """Bind as bind_username and toggle the ACCOUNTDISABLE bit on dn.

    Reads the current userAccountControl, OR/AND the ACCOUNTDISABLE bit
    (0x2), and writes the new value back via MODIFY_REPLACE. Other UAC
    flags (DONT_EXPIRE_PASSWORD, PASSWD_NOTREQD, etc.) are preserved.
    No-op when the desired state already matches.
    """
    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, connect)
    try:
        ok = conn.search(dn, "(objectClass=*)", attributes=["userAccountControl"])
        if not ok or not conn.entries:
            raise LdapModifyError(f"User not found: {dn}")
        current = conn.entries[0].userAccountControl.value
        if current is None:
            raise LdapModifyError(f"userAccountControl not readable for {dn}")
        current_int = int(current)
        new_int = (current_int & ~_ACCOUNTDISABLE) if enabled else (current_int | _ACCOUNTDISABLE)
        if new_int == current_int:
            return
        ok = conn.modify(dn, {"userAccountControl": [(MODIFY_REPLACE, [str(new_int)])]})
        if not ok:
            raise LdapModifyError(
                f"modify failed: {conn.result.get('description')} "
                f"({conn.result.get('message')})"
            )
    finally:
        conn.unbind()


def ldap_lookup_by_sam(
    sam: str,
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> dict | None:
    """Return {"dn", "mail", "uid_number"} for a sAMAccountName, or None.

    Used to decide whether an AD account that already exists is the one a
    previous, half-finished creation left behind.
    """
    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, connect)
    try:
        ok = conn.search(
            ldap_cfg.base_dn,
            f"(sAMAccountName={escape_filter_chars(sam)})",
            attributes=["mail", "uidNumber"],
        )
        if not ok or not conn.entries:
            return None
        entry = conn.entries[0]
        return {
            "dn": entry.entry_dn,
            "mail": _attr_value(entry, "mail"),
            "uid_number": _attr_int(entry, "uidNumber"),
        }
    finally:
        conn.unbind()


def ldap_modify_user(
    dn: str,
    changes: dict[str, str | None],
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> None:
    """Bind as bind_username and replace attributes on dn.

    `changes` maps AD attribute name to new value. `None` clears the attribute.
    Raises LdapModifyError on bind failure, insufficient rights, or server error.
    """
    if not changes:
        return
    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, connect)
    try:
        ok = conn.modify(dn, modify_payload(changes))
        if not ok:
            raise LdapModifyError(
                f"modify failed: {conn.result.get('description')} "
                f"({conn.result.get('message')})"
            )
    finally:
        conn.unbind()


# LdapUserInfo field name -> User model field name
_INFO_TO_USER: dict[str, str] = {
    "email":             "email",
    "sam_account_name":  "ldap_username",
    "full_name":         "full_name",
    "phone":             "phone",
    "other_phones":      "other_phones",
    "office":            "office",
    "title":             "title",
    "department":        "team",
    "company":           "company",
    "description":       "description",
    "webpage":           "webpage",
    "member_of":         "member_of",
    "uid_number":        "uid_number",
    "gid_number":        "gid_number",
    "last_logon_timestamp": "last_ad_logon",
}


async def sync_user_from_ldap(user_id: uuid.UUID, info: LdapUserInfo) -> None:
    """Overwrite the AD-backed fields of a local user from a freshly-read AD entry.

    Local-only fields (employment_status, start_date, end_date) are untouched.
    """
    from not_dot_net.backend.db import User, session_scope
    from sqlalchemy import func, select

    async with session_scope() as session:
        user = await session.get(User, user_id)
        if user is None:
            return
        taken = await session.scalar(
            select(User.id).where(func.lower(User.email) == info.email.strip().lower(), User.id != user_id)
        )
        if taken:
            logger.warning("AD email %s of '%s' already belongs to account %s; %s keeps its own",
                           info.email, info.sam_account_name, taken, user_id)
        _apply_ldap_info(user, info, keep_email=bool(taken))
        await session.commit()


async def find_local_account(info: LdapUserInfo):
    """The local user who may log in with this AD account, or None for a new person.

    Same matching as the bulk sync. Raises PermissionError when the email is that
    of an account AD may not take over."""
    from not_dot_net.backend.db import User, session_scope
    from sqlalchemy import func, or_, select

    async with session_scope() as session:
        candidates = list(await session.scalars(select(User).where(or_(
            func.lower(User.email) == info.email.strip().lower(),
            func.lower(User.ldap_username) == (info.sam_account_name or "").lower(),
        ))))
    match = _match_existing_user(info, _by_sam(candidates), {u.email.lower(): u for u in candidates})
    if match is _CONFLICT:
        raise PermissionError(f"AD account {info.sam_account_name!r} matches a local account by email only")
    return match


async def provision_ldap_user(user_info: LdapUserInfo, default_role: str) -> "User":
    """Create a local user from AD attributes. Returns the new User.

    Bypasses UserCreate/UserManager to avoid EmailStr validation — AD
    domains like .local are valid internally but rejected by pydantic.
    """
    from not_dot_net.backend.db import User, AuthMethod, session_scope

    async with session_scope() as session:
        user = _new_ldap_user(user_info, default_role)
        session.add(user)
        await session.commit()
        await session.refresh(user)
        logger.info("Auto-provisioned LDAP user '%s' with role '%s'", user.email, default_role)
        return user


def _entry_to_user_info(entry, fallback_email: str | None = None) -> LdapUserInfo | None:
    """Parse a single ldap3 search entry into LdapUserInfo. Returns None if no email."""
    email = (
        _attr_value(entry, "mail")
        or _attr_value(entry, "userPrincipalName")
        or fallback_email
    )
    if not email:
        return None
    return LdapUserInfo(
        email=email,
        dn=entry.entry_dn,
        sam_account_name=_attr_value(entry, "sAMAccountName"),
        full_name=_attr_value(entry, "displayName"),
        given_name=_attr_value(entry, "givenName"),
        surname=_attr_value(entry, "sn"),
        phone=_attr_value(entry, "telephoneNumber"),
        other_phones=", ".join(_attr_list(entry, "otherTelephone") or []) or None,
        office=_attr_value(entry, "physicalDeliveryOfficeName"),
        title=_attr_value(entry, "title"),
        department=_attr_value(entry, "department"),
        company=_attr_value(entry, "company"),
        description=_attr_value(entry, "description"),
        webpage=_attr_value(entry, "wWWHomePage"),
        member_of=_attr_list(entry, "memberOf"),
        uid_number=_attr_int(entry, "uidNumber"),
        gid_number=_attr_int(entry, "gidNumber"),
        last_logon_timestamp=_attr_filetime(entry, "lastLogonTimestamp"),
        is_active=_ad_account_active(entry),
    )


@dataclass
class SyncResult:
    synced: int = 0
    provisioned: int = 0
    skipped: int = 0
    deactivated: int = 0
    errors: list[str] = None

    def __post_init__(self):
        if self.errors is None:
            self.errors = []


_PAGED_RESULTS_OID = "1.2.840.113556.1.4.319"


def paged_search(conn: Connection, search_base: str, search_filter: str, attributes: list[str]) -> list:
    """Every entry of a paged search; raises LdapModifyError if any page fails.

    ldap3's search() returns False both for "no entries" and for an error, so
    only the result code tells them apart. A short list must never pass for a
    full one: the full sync retires every user it didn't see, and the UID seed
    would leave unseen UIDs free to hand out.
    """
    entries: list = []
    cookie = None
    while True:
        try:
            conn.search(search_base, search_filter, attributes=attributes,
                        paged_size=500, paged_cookie=cookie)
        except LDAPException as e:
            raise LdapModifyError(f"LDAP search failed: {e}") from e
        if conn.result.get("result") != 0:
            raise LdapModifyError(
                f"LDAP search failed: {conn.result.get('description')} {conn.result.get('message', '')}".strip()
            )
        entries.extend(conn.entries)
        cookie = conn.result.get("controls", {}).get(_PAGED_RESULTS_OID, {}).get("value", {}).get("cookie")
        if not cookie:
            return entries


def _search_all_user_entries(cfg: LdapConfig, bind_username: str, bind_password: str) -> list:
    """Bind and paged-search every AD user entry. Synchronous (ldap3)."""
    conn = _ldap_bind(bind_username, bind_password, cfg, _ldap_connect)
    try:
        return paged_search(conn, cfg.base_dn,
                            cfg.user_filter or "(&(objectCategory=person)(objectClass=user))",
                            _AD_ATTRIBUTES)
    finally:
        conn.unbind()


async def count_directory_accounts(cfg: LdapConfig, bind_username: str, bind_password: str) -> int:
    """How many accounts `cfg` finds, by the same bind and search as the full sync."""
    return len(await asyncio.to_thread(_search_all_user_entries, cfg, bind_username, bind_password))


_SYNC_BATCH_SIZE = 100


async def _existing_users_by_email(session) -> dict:
    """All users keyed by lowercased email, without the LargeBinary photo."""
    from not_dot_net.backend.db import User
    from sqlalchemy import select
    from sqlalchemy.orm import defer

    result = await session.execute(select(User).options(defer(User.photo)))
    return {u.email.lower(): u for u in result.scalars().all()}


def _ldap_fields(info: LdapUserInfo) -> dict:
    """AD-owned attributes as User kwargs.

    Emails are lowercased on write everywhere else in the codebase; AD returns
    whatever casing it stores, so normalise here — the one place both the
    provision and the sync path go through.
    """
    fields = {user_field: getattr(info, info_field)
              for info_field, user_field in _INFO_TO_USER.items()}
    if fields.get("email"):
        fields["email"] = fields["email"].strip().lower()
    return fields


def _apply_ldap_info(user, info: LdapUserInfo, *, keep_email: bool = False) -> None:
    """Copy AD-owned attributes onto a User. Local-only fields are untouched.
    `keep_email`: AD's address already belongs to another account."""
    fields = _ldap_fields(info)
    if keep_email:
        del fields["email"]
    for user_field, value in fields.items():
        setattr(user, user_field, value)
    user.ldap_dn = info.dn
    user.is_active = info.is_active


def _new_ldap_user(info: LdapUserInfo, default_role: str):
    """Build (but do not persist) a local User from AD attributes."""
    from not_dot_net.backend.db import User, AuthMethod

    return User(
        **_ldap_fields(info),
        hashed_password=NO_LOCAL_PASSWORD,
        auth_method=AuthMethod.LDAP,
        ldap_dn=info.dn,
        role=default_role,
        is_active=info.is_active,
    )


async def sync_all_from_ldap(
    bind_username: str,
    bind_password: str,
    *,
    actor=None,
) -> SyncResult:
    """Search AD for all users and sync/provision them locally.

    Returns counts of synced, provisioned, and skipped entries.
    """
    from not_dot_net.backend.db import User, AuthMethod, session_scope
    from not_dot_net.backend.roles import roles_config
    from sqlalchemy import select

    await check_settings_access(actor, "ldap")
    cfg = await ldap_config.get()
    # ldap3 is synchronous — keep the (potentially long) bulk search off the
    # event loop so the rest of the UI stays responsive.
    entries = await asyncio.to_thread(
        _search_all_user_entries, cfg, bind_username, bind_password,
    )

    roles_cfg = await roles_config.get()
    default_role = roles_cfg.default_role or ""
    result = SyncResult()

    # One session for the whole directory: a per-entry session + commit meant
    # a 1000-user sync cost 1000 of each. Committing per batch keeps a failure
    # from discarding everything already applied.
    async with session_scope() as session:
        users_by_email = await _existing_users_by_email(session)
        users_by_sam = _by_sam(users_by_email.values())
        local_users = list({id(u): u for u in users_by_email.values()}.values())
        seen: set[int] = set()
        pending = 0

        for entry in entries:
            info = _entry_to_user_info(entry)
            if info is None:
                result.skipped += 1
                continue
            match = _match_existing_user(info, users_by_sam, users_by_email)
            if match is _CONFLICT:
                result.errors.append(f"{info.email}: local account is a superuser or linked to another AD account")
                logger.warning("AD sync: '%s' matches a local account AD may not link (superuser or other sAMAccountName)", info.email)
                continue
            holder = users_by_email.get(info.email.lower())
            # Its own email may have changed earlier in this run, which frees the address.
            taken = match is not None and holder not in (None, match) and holder.email.lower() == info.email.lower()
            if taken:
                result.errors.append(f"{info.email}: already used by another account; {match.email} keeps its own")
            if match is not None:
                _apply_ldap_info(match, info, keep_email=taken)
                result.synced += 1
            else:
                match = _new_ldap_user(info, default_role)
                session.add(match)
                result.provisioned += 1
            if not taken:
                users_by_email[info.email.lower()] = match
            if info.sam_account_name:
                users_by_sam[info.sam_account_name.lower()] = match
            seen.add(id(match))

            pending += 1
            if pending >= _SYNC_BATCH_SIZE:
                if not await _commit_sync_batch(session, result):
                    return result
                pending = 0

        if entries:
            result.deactivated = _retire_missing_ad_users(local_users, seen)
        await _commit_sync_batch(session, result)

    return result


_CONFLICT = object()


def _by_sam(users) -> dict:
    """Users keyed by lowercased sAMAccountName; between duplicates, an active one."""
    return {u.ldap_username.lower(): u
            for u in sorted(users, key=lambda u: u.is_active) if u.ldap_username}


def _match_existing_user(info: LdapUserInfo, users_by_sam: dict, users_by_email: dict):
    """The local user an AD entry belongs to, None for a new one, or _CONFLICT.

    sAMAccountName first: it survives a mail change; if two accounts share it,
    the one that also has the email. Email alone only links an
    account not yet tied to another sAMAccountName, and never a superuser's
    (same rule as login: anyone able to set `mail` would take it over).
    """
    sam = (info.sam_account_name or "").lower()
    by_email = users_by_email.get(info.email.strip().lower())
    if sam and by_email is not None and (by_email.ldap_username or "").lower() == sam:
        return by_email
    if sam and sam in users_by_sam:
        return users_by_sam[sam]
    if by_email is None:
        return None
    if by_email.ldap_username:
        return by_email if by_email.ldap_username.lower() == sam else _CONFLICT
    return _CONFLICT if by_email.is_superuser else by_email


def _retire_missing_ad_users(users: list, seen: set[int]) -> int:
    """Deactivate AD-backed users the full sync didn't return; return how many.

    Reversible: a user who reappears is re-activated by _apply_ldap_info.
    Never a superuser (a bad search must not lock out the admins) and never a
    local account.
    """
    from not_dot_net.backend.db import AuthMethod
    retired = [
        u for u in users
        if id(u) not in seen and u.is_active and not u.is_superuser
        and u.auth_method == AuthMethod.LDAP
    ]
    for u in retired:
        u.is_active = False
    return len(retired)


async def _commit_sync_batch(session, result: SyncResult) -> bool:
    """Commit, or record the failure (e.g. an email already taken) and stop."""
    try:
        await session.commit()
        return True
    except Exception as e:
        await session.rollback()
        result.errors.append(f"sync stopped, last batch not saved: {e}")
        logger.warning("AD sync batch commit failed: %s", e)
        return False


@dataclass(frozen=True)
class NewAdUser:
    sam_account: str
    given_name: str
    surname: str
    display_name: str
    mail: str
    description: str | None
    ou_dn: str
    uid_number: int
    gid_number: int
    login_shell: str
    home_directory: str
    initial_password: str
    must_change_password: bool = True


def _ad_encode_password(plain: str) -> bytes:
    """AD requires unicodePwd as UTF-16LE of the quoted password."""
    return f'"{plain}"'.encode("utf-16-le")


_UAC_NORMAL_ACCOUNT = 0x200
_UAC_NORMAL_ACCOUNT_DISABLED = 0x202


def _refuse_uid_in_use(conn: Connection, base_dn: str, uid: int) -> None:
    """A UID may already own files on disk: never give a second account the same one (OPS-2)."""
    found = conn.search(base_dn, f"(uidNumber={int(uid)})", attributes=["sAMAccountName"])
    if found and conn.entries:
        raise UidTakenInAd(f"uidNumber {uid} is already used in AD by {conn.entries[0].entry_dn}")
    if not found and conn.result.get("result", 0) != 0:
        raise LdapModifyError(f"uidNumber check failed: {conn.result.get('description')}")


def ldap_create_user(
    new_user: NewAdUser,
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> str:
    """Create a new AD user and return its DN.

    Order: add disabled → set password → optionally set pwdLastSet=0 → enable account.
    Raises LdapModifyError on any failure.
    """
    from ldap3.utils.dn import escape_rdn

    # RFC 4514: a legitimate name like "Diaz, PhD" would otherwise split the RDN.
    dn = f"CN={escape_rdn(new_user.display_name)},{new_user.ou_dn}"
    object_class = ["top", "person", "organizationalPerson", "user"]
    attrs = {
        "sAMAccountName": new_user.sam_account,
        "userPrincipalName": f"{new_user.sam_account}@{ldap_cfg.domain}",
        "givenName": new_user.given_name,
        "sn": new_user.surname,
        "displayName": new_user.display_name,
        "cn": new_user.display_name,
        "mail": new_user.mail,
        "uidNumber": new_user.uid_number,
        "gidNumber": new_user.gid_number,
        "loginShell": new_user.login_shell,
        "unixHomeDirectory": new_user.home_directory,
        "userAccountControl": str(_UAC_NORMAL_ACCOUNT_DISABLED),
    }
    if new_user.description:
        attrs["description"] = new_user.description

    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, connect)
    try:
        _refuse_uid_in_use(conn, ldap_cfg.base_dn, new_user.uid_number)
        ok = conn.add(dn, object_class, attrs)
        if not ok:
            raise LdapModifyError(
                f"add failed: {conn.result.get('description')} ({conn.result.get('message')})"
            )

        ok = conn.modify(dn, {"unicodePwd": [(MODIFY_REPLACE, [_ad_encode_password(new_user.initial_password)])]})
        if not ok:
            raise LdapModifyError(
                f"set password failed: {conn.result.get('description')} ({conn.result.get('message')})"
            )

        if new_user.must_change_password:
            ok = conn.modify(dn, {"pwdLastSet": [(MODIFY_REPLACE, ["0"])]})
            if not ok:
                raise LdapModifyError(
                    f"pwdLastSet failed: {conn.result.get('description')} ({conn.result.get('message')})"
                )

        ok = conn.modify(dn, {"userAccountControl": [(MODIFY_REPLACE, [str(_UAC_NORMAL_ACCOUNT)])]})
        if not ok:
            raise LdapModifyError(
                f"enable failed: {conn.result.get('description')} ({conn.result.get('message')})"
            )
    finally:
        conn.unbind()
    return dn


def ldap_reset_password(
    dn: str,
    new_password: str,
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
    must_change_password: bool = True,
    unlock: bool = False,
) -> None:
    """Reset an existing AD account's password (unicodePwd MODIFY_REPLACE).

    Used by IT's reset button, and to recover an account created on a prior,
    partially-failed run so the workflow can complete idempotently with a fresh
    temporary password (the original one-time password is unrecoverable).
    Raises LdapModifyError on failure.
    """
    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, connect)
    try:
        ok = conn.modify(dn, {"unicodePwd": [(MODIFY_REPLACE, [_ad_encode_password(new_password)])]})
        if not ok:
            raise LdapModifyError(
                f"reset password failed: {conn.result.get('description')} ({conn.result.get('message')})"
            )
        if must_change_password:
            ok = conn.modify(dn, {"pwdLastSet": [(MODIFY_REPLACE, ["0"])]})
            if not ok:
                raise LdapModifyError(
                    f"pwdLastSet failed: {conn.result.get('description')} ({conn.result.get('message')})"
                )
        if unlock:
            ok = conn.modify(dn, {"lockoutTime": [(MODIFY_REPLACE, ["0"])]})
            if not ok:
                raise LdapModifyError(
                    f"unlock failed: {conn.result.get('description')} ({conn.result.get('message')})"
                )
    finally:
        conn.unbind()


def same_dn(one: str, other: str) -> bool:
    """AD ignores case in a DN; hand-typed ones often have a space after commas."""
    return _comparable_dn(one) == _comparable_dn(other)


def _comparable_dn(dn: str) -> str:
    return ",".join(part.strip() for part in dn.split(",")).casefold()


def _read_account(conn: Connection, dn: str, attribute: str):
    conn.search(dn, "(objectClass=user)", search_scope=BASE, attributes=[attribute])
    if not conn.entries:
        raise LdapModifyError(f"account not found: {dn} ({conn.result.get('description')})")
    return conn.entries[0]


def ldap_unlock_account(
    dn: str,
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> bool:
    """Clear the lock left by too many wrong passwords. Returns whether there was one."""
    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, connect)
    try:
        was_locked = _attr_filetime(_read_account(conn, dn, "lockoutTime"), "lockoutTime") is not None
        if not conn.modify(dn, {"lockoutTime": [(MODIFY_REPLACE, ["0"])]}):
            raise LdapModifyError(
                f"unlock failed: {conn.result.get('description')} ({conn.result.get('message')})"
            )
        return was_locked
    except LDAPException as e:
        raise LdapModifyError(f"unlock failed: {e}") from e
    finally:
        conn.unbind()


def ldap_read_groups(
    dn: str,
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> list[str]:
    """The groups the account is a direct member of (AD leaves out its primary group)."""
    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, connect)
    try:
        return _attr_list(_read_account(conn, dn, "memberOf"), "memberOf") or []
    except LDAPException as e:
        raise LdapModifyError(f"reading groups failed: {e}") from e
    finally:
        conn.unbind()


# (result code, AD message prefix or "") meaning the membership is already in
# the wanted state. Group effects are retried as a whole, so these must count
# as success or a half-done effect never resolves. AD uses its own codes:
# https://learn.microsoft.com/en-us/windows/win32/debug/system-error-codes--1300-1699-
# (0x562 ERROR_MEMBER_IN_GROUP, 0x561 ERROR_MEMBER_NOT_IN_GROUP).
_ALREADY_DONE = {
    MODIFY_ADD: {(20, ""), (68, "00000562")},     # attributeOrValueExists / AD
    MODIFY_DELETE: {(16, ""), (53, "00000561")},  # noSuchAttribute / AD
}


def _membership_already_done(op_kind, result: dict) -> bool:
    code, message = result.get("result"), result.get("message") or ""
    return any(
        code == want and message.startswith(prefix)
        for want, prefix in _ALREADY_DONE[op_kind]
    )


def _modify_group_member(
    op_kind,  # MODIFY_ADD or MODIFY_DELETE
    user_dn: str,
    group_dns: list[str],
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> dict[str, str]:
    """Internal helper: add or remove user_dn from group 'member' attributes.

    Returns {failed_group_dn: error_message} for any groups that failed.
    """
    failures: dict[str, str] = {}
    done: set[str] = set()
    if not group_dns:
        return failures
    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, connect)
    try:
        for gdn in group_dns:
            ok = conn.modify(gdn, {"member": [(op_kind, [user_dn])]})
            done.add(gdn)
            if not ok and not _membership_already_done(op_kind, conn.result):
                failures[gdn] = (
                    f"{conn.result.get('description')} ({conn.result.get('message')})"
                )
    except LDAPException as e:  # connection lost: the groups already done stay done
        failures.update({gdn: str(e) for gdn in group_dns if gdn not in done})
    finally:
        conn.unbind()
    return failures


def ldap_add_to_groups(
    user_dn: str,
    group_dns: list[str],
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> dict[str, str]:
    """Add user_dn to each group's 'member' attribute. Returns {failed_group_dn: msg}."""
    return _modify_group_member(MODIFY_ADD, user_dn, group_dns, bind_username, bind_password, ldap_cfg, connect)


def ldap_remove_from_groups(
    user_dn: str,
    group_dns: list[str],
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> dict[str, str]:
    """Remove user_dn from each group's 'member' attribute. Returns {failed_group_dn: msg}."""
    return _modify_group_member(MODIFY_DELETE, user_dn, group_dns, bind_username, bind_password, ldap_cfg, connect)


@dataclass(frozen=True)
class GroupSummary:
    dn: str
    cn: str
    description: str | None


def ldap_list_groups(
    bind_username: str,
    bind_password: str,
    ldap_cfg: LdapConfig,
    *,
    base_dn: str | None = None,
    connect: Callable[..., Connection] = default_ldap_connect,
) -> list[GroupSummary]:
    """Paged search for (objectClass=group). Returns [{dn, cn, description}]."""
    search_base = base_dn or ldap_cfg.base_dn
    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, connect)
    try:
        return [
            GroupSummary(
                dn=entry.entry_dn,
                cn=_attr_value(entry, "cn") or entry.entry_dn,
                description=_attr_value(entry, "description"),
            )
            for entry in paged_search(conn, search_base, "(objectClass=group)", ["cn", "description"])
        ]
    finally:
        conn.unbind()
