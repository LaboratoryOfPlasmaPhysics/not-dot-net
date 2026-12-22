import asyncio
import hmac
import logging
import time
from html import escape as html_escape
from typing import Optional
from urllib.parse import quote, unquote, urlencode, urlparse

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.security import OAuth2PasswordRequestForm
from nicegui import ui
from pwdlib.exceptions import UnknownHashError
from sqlalchemy import func, select

from not_dot_net.backend.audit import (
    log_audit,
    log_request_network_debug,
    request_network_metadata,
    request_ip,
    request_user_agent,
)
from not_dot_net.backend import security_alerts
from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.users import get_user_manager, cookie_transport, end_sessions, get_jwt_strategy, current_active_user_optional
from not_dot_net.frontend.i18n import apply_client_locale, t
from not_dot_net.backend.auth import login_throttle
from not_dot_net.backend.auth.ldap import AdPasswordExpired, AdUnavailable
from not_dot_net.frontend.theme import heading, set_page_title

logger = logging.getLogger("not_dot_net.login")

login_router = APIRouter(tags=["auth"])


def _is_cross_site(request: Request) -> bool:
    """Browsers tag every request with Sec-Fetch-Site; Origin covers older ones.

    "none" is a typed URL or a bookmark. "same-site" is refused too: a sibling
    lab host is still another site.
    """
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None:
        return fetch_site not in ("same-origin", "none")
    origin = request.headers.get("origin")
    return origin is not None and urlparse(origin).netloc != request.headers.get("host")


@login_router.get("/logout")
async def handle_logout(request: Request, user=Depends(current_active_user_optional)):
    from not_dot_net.backend.auth.ldap import drop_user_connection
    if _is_cross_site(request):
        return RedirectResponse("/", status_code=303)
    if user is not None:
        drop_user_connection(str(user.id))
        await end_sessions(user.id)
    response = RedirectResponse("/login", status_code=303)
    logout_response = await cookie_transport.get_logout_response()
    for header_value in logout_response.headers.getlist("set-cookie"):
        response.headers.append("set-cookie", header_value)
    return response


@login_router.post("/auth/login")
async def handle_login(
    request: Request,
    user_manager=Depends(get_user_manager),
):
    if _is_cross_site(request):
        logger.warning("Cross-site login POST refused from %s", request_ip(request) or "unknown")
        return PlainTextResponse("Cross-site login refused", status_code=403)
    form = await request.form()
    redirect_to = _safe_redirect(str(form.get("redirect_to", "/")))
    username = str(form.get("username", ""))
    password = str(form.get("password", ""))

    # Refuse before touching AD: the LDAP fallback binds with whatever arrives,
    # so unthrottled attempts can trip AD-side lockouts on named accounts.
    ip = request_ip(request) or ""
    if login_throttle.retry_after_seconds(username, ip, known_device=_is_known_device(request, username)):
        logger.warning("Throttled login attempt for '%s' from %s", username, ip or "unknown")
        return _back_to_login("throttled", username, redirect_to)

    # Try local auth first
    credentials = OAuth2PasswordRequestForm(
        username=username, password=password, scope="", grant_type="password",
    )
    try:
        user = await user_manager.authenticate(credentials)
    except UnknownHashError:
        # LDAP-provisioned users carry a sentinel hash pwdlib cannot parse;
        # treat as a local-auth miss and fall through to LDAP.
        user = None

    # Fallback to LDAP/AD if local auth failed
    if user is None or not user.is_active:
        try:
            user = await _try_ldap_auth(username, password)
        except AdPasswordExpired:
            # The password was right, so this is no failed attempt.
            return RedirectResponse(
                f"/change-password?{urlencode({'username': username, 'expired': 1})}", status_code=303
            )
        except AdUnavailable:
            # The password was never checked, so this is no failed attempt.
            return _back_to_login("unavailable", username, redirect_to)

    if user is None or not user.is_active:
        login_throttle.record_failure(username, ip)
        await _audit_failed_superuser_login(username, request)
        return _back_to_login("1", username, redirect_to)

    login_throttle.record_success(username, ip)

    strategy = get_jwt_strategy()
    token = await strategy.write_token(user)
    response = RedirectResponse(redirect_to, status_code=303)
    cookie_response = await cookie_transport.get_login_response(token)
    for header_value in cookie_response.headers.getlist("set-cookie"):
        response.headers.append("set-cookie", header_value)
    response.set_cookie(
        DEVICE_COOKIE, _device_cookie(username), max_age=DEVICE_COOKIE_MAX_AGE,
        httponly=True, secure=cookie_transport.cookie_secure, samesite="lax",
    )

    await user_manager.on_after_login(user, request)
    return response


# What was typed as username, for the page that says the login failed. A cookie
# and not the address: addresses are logged, and people type passwords there.
TYPED_NAME_COOKIE = "ndn_typed_name"


def _back_to_login(error: str, username: str, redirect_to: str) -> RedirectResponse:
    query = {"error": error} | ({"redirect_to": redirect_to} if redirect_to != "/" else {})
    response = RedirectResponse(f"/login?{urlencode(query)}", status_code=303)
    if username:
        response.set_cookie(
            TYPED_NAME_COOKIE, quote(username[:254]), max_age=60, path="/login",
            httponly=True, secure=cookie_transport.cookie_secure, samesite="lax",
        )
    return response


# Marks a browser that logged in to an account, so a guesser naming that account
# can't lock its owner out (see login_throttle). Not a session: survives logout.
# "<issued unix time>.<HMAC of account and issue time>", refused once too old.
DEVICE_COOKIE = "ndn_device"
DEVICE_COOKIE_MAX_AGE = 30 * 24 * 3600


def _device_cookie(username: str, issued: int | None = None) -> str:
    issued = int(time.time()) if issued is None else issued
    return f"{issued}.{_device_signature(username, issued)}"


def _device_signature(username: str, issued: int) -> str:
    from not_dot_net.backend import users
    # Own key, derived: a device cookie must never verify as anything signed with the JWT secret.
    key = hmac.new(users._secrets.jwt_secret.encode(), b"ndn-device-cookie", "sha256").digest()
    message = f"{username.strip().lower()}:{issued}".encode()
    return hmac.new(key, message, "sha256").hexdigest()


def _is_known_device(request: Request, username: str) -> bool:
    issued, _, signature = request.cookies.get(DEVICE_COOKIE, "").partition(".")
    if not issued.isdigit() or time.time() - int(issued) > DEVICE_COOKIE_MAX_AGE:
        return False
    return hmac.compare_digest(signature, _device_signature(username, int(issued)))


async def _audit_failed_superuser_login(username: str, request: Request) -> None:
    log_request_network_debug(request, context="login_failed")
    email = username.strip().lower()
    if not email:
        return

    async with session_scope() as session:
        result = await session.execute(
            select(User).where(func.lower(User.email) == email)
        )
        user = result.scalar_one_or_none()

    if user is None or not user.is_superuser:
        return

    ip = request_ip(request)
    user_agent = request_user_agent(request)
    network = request_network_metadata(request)
    await log_audit(
        "auth", "login",
        actor_id=user.id,
        actor_email=user.email,
        detail=f"Login Failed ip={ip or 'unknown'}",
        metadata={
            "ip": ip,
            "user_agent": user_agent,
            "network": network,
            "is_superuser": True,
            "success": False,
        },
    )
    await security_alerts.notify_superuser_login_failed(
        user,
        ip=ip,
        user_agent=user_agent,
    )


async def _try_ldap_auth(username: str, password: str):
    """Attempt LDAP auth. Returns User or None. Syncs AD attrs on success."""
    from not_dot_net.backend.auth.ldap import (
        USERNAME_RE, ldap_config, ldap_authenticate, get_ldap_connect,
        find_local_account, provision_ldap_user, sync_user_from_ldap, store_user_connection,
        NO_LOCAL_PASSWORD,
    )
    from not_dot_net.backend.db import session_scope, User
    from not_dot_net.backend.roles import roles_config

    if not USERNAME_RE.match(username):
        return None

    cfg = await ldap_config.get()
    # ldap3 is blocking; NiceGUI serves every client from one event loop.
    result = await asyncio.to_thread(
        ldap_authenticate, username, password, cfg, get_ldap_connect()
    )
    if result is None:
        return None
    user_info, ldap_conn = result

    try:
        user = await find_local_account(user_info)
    except PermissionError as exc:
        logger.warning("%s; refused", exc)
        ldap_conn.unbind()
        return None

    if user is not None:
        if not user.is_active:
            ldap_conn.unbind()
            return None
        from not_dot_net.backend.db import AuthMethod
        if user.auth_method == AuthMethod.LOCAL:
            logger.info(
                "Upgrading local account '%s' (%s) to LDAP — AD auth succeeded",
                user_info.email, user.id,
            )
            async with session_scope() as session:
                db_user = await session.get(User, user.id)
                db_user.auth_method = AuthMethod.LDAP
                # Revoke the local password too: handle_login tries local auth
                # first, so keeping it would survive AD rotation and lockout.
                db_user.hashed_password = NO_LOCAL_PASSWORD
                await session.commit()
        await sync_user_from_ldap(user.id, user_info)
        store_user_connection(str(user.id), ldap_conn)
        async with session_scope() as session:
            return await session.get(User, user.id)

    if not cfg.auto_provision:
        logger.info("LDAP user '%s' has no local account and auto_provision is off", user_info.email)
        ldap_conn.unbind()
        return None

    roles_cfg = await roles_config.get()
    default_role = roles_cfg.default_role or ""
    new_user = await provision_ldap_user(user_info, default_role)
    store_user_connection(str(new_user.id), ldap_conn)
    return new_user


def _safe_redirect(redirect_to: str) -> str:
    """Only allow plain local paths — reject anything that could redirect off-site."""
    parsed = urlparse(redirect_to)
    if parsed.scheme or parsed.netloc:
        return "/"
    if not redirect_to.startswith("/") or redirect_to.startswith("//") or redirect_to.startswith("/\\"):
        return "/"
    return redirect_to


def setup():
    @ui.page("/login")
    def login(
        request: Request,
        redirect_to: str = "/",
        error: str = "",
        changed: bool = False,
        user: Optional[User] = Depends(current_active_user_optional),
    ) -> Optional[RedirectResponse]:
        apply_client_locale()
        set_page_title(t("log_in"))
        typed_name = unquote(request.cookies.get(TYPED_NAME_COOKIE, "")) if error else ""
        safe_dest = _safe_redirect(redirect_to)

        if user is not None:
            return RedirectResponse(safe_dest)

        with ui.column().classes("absolute-center items-center gap-4"):
            heading(t("app_name"), "text-h4 text-weight-light", level=1).style(
                "color: #0F52AC"
            )
            with ui.card().classes("w-80"):
                if changed:
                    ui.label(t("password_changed_log_in")).classes("text-positive")
                if error == "throttled":
                    ui.label(t("login_throttled")).classes("text-negative")
                elif error == "unavailable":
                    ui.label(t("directory_unavailable")).classes("text-negative")
                elif error:
                    ui.label(t("invalid_credentials")).classes("text-negative")

                ui.html(f"""
                    <form action="/auth/login" method="post"
                          style="display:flex; flex-direction:column; gap:12px; width:100%;">
                        <input type="hidden" name="redirect_to" value="{html_escape(safe_dest)}">
                        <label>{t("email_or_username")}
                            <input name="username" type="text" value="{html_escape(typed_name)}" autocomplete="username"
                                   {"" if typed_name else "autofocus"}
                                   style="width:100%; padding:8px; border:1px solid #ccc; border-radius:4px;">
                        </label>
                        <label>{t("password")}
                            <input name="password" type="password" autocomplete="current-password"
                                   {"autofocus" if typed_name else ""}
                                   style="width:100%; padding:8px; border:1px solid #ccc; border-radius:4px;">
                        </label>
                        <button type="submit"
                                style="padding:10px; background:#0F52AC; color:white; border:none;
                                       border-radius:4px; cursor:pointer; font-size:14px;">
                            {t("log_in")}
                        </button>
                    </form>
                """)
        return None
