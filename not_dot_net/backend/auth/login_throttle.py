"""Failure throttle for POST /auth/login and the AD credential dialogs.

The LDAP fallback binds to AD with whatever username/password arrives, so an
unauthenticated caller could spray passwords at real AD accounts through the
intranet — guessing one eventually, or just tripping AD's own lockout on every
account it names, which is a denial of service against the whole lab.

Keyed on (username, IP) rather than IP alone: the lab NATs behind a handful of
addresses, so an IP-only counter would let one person's fat-fingered password
lock out everyone in the building. A second, larger per-IP budget catches
spraying (one guess per account never reaches the per-user limit); a success
does not refill it, or an attacker would interleave logins to their own account.
A third budget per account, whatever the address, bounds guesses at one AD
account even when the address is a lie: in the cluster every peer is a trusted
proxy, so a LAN client can write any X-Forwarded-For it likes. Anyone can trip
that budget by naming the account, so an address the account recently logged in
from skips it and keeps only its per-address limit.

In-process dict, like the mail outbox worker — single replica.
"""

import time

MAX_FAILURES = 8
MAX_IP_FAILURES = 30
MAX_ACCOUNT_FAILURES = 20
LOCKOUT_S = 300.0
KNOWN_ADDRESS_S = 30 * 24 * 3600.0

# key -> (failure count, timestamp of the last failure). A key is
# (lowercased username, ip) per user, (None, ip) for the IP budget, or
# (lowercased username, "*") for the account budget ("*" is never an address).
_failures: dict[tuple[str | None, str], tuple[int, float]] = {}
# (lowercased username, ip) -> when that account last logged in from there.
# simplify: in-process, so a restart forgets known addresses until the next login.
_known_addresses: dict[tuple[str, str], float] = {}


def _user_key(username: str, ip: str) -> tuple[str, str]:
    return (username.strip().lower(), ip or "")


def _ip_key(ip: str) -> tuple[None, str]:
    return (None, ip or "")


def _account_key(username: str) -> tuple[str, str]:
    return (username.strip().lower(), "*")


def reset() -> None:
    """Drop all counters. For tests."""
    _failures.clear()
    _known_addresses.clear()


def _remaining(key, limit: int) -> int:
    count, last = _failures.get(key, (0, 0.0))
    if count < limit:
        return 0
    return max(0, int(LOCKOUT_S - (time.monotonic() - last)))


def retry_after_seconds(username: str, ip: str) -> int:
    """Seconds the caller must wait, or 0 if the attempt may proceed."""
    account_wait = 0 if _is_known_address(username, ip) else _remaining(_account_key(username), MAX_ACCOUNT_FAILURES)
    return max(
        _remaining(_user_key(username, ip), MAX_FAILURES),
        _remaining(_ip_key(ip), MAX_IP_FAILURES),
        account_wait,
    )


def _is_known_address(username: str, ip: str) -> bool:
    last = _known_addresses.get(_user_key(username, ip))
    return last is not None and (time.monotonic() - last) < KNOWN_ADDRESS_S


def _bump(key, limit: int, now: float) -> None:
    count, last = _failures.get(key, (0, now))
    # A quiet spell as long as a lockout starts a fresh streak: an expired
    # lockout doesn't leave the key one attempt from locking again, and a
    # month of occasional typos doesn't add up to one.
    if (now - last) >= LOCKOUT_S:
        count = 0
    _failures[key] = (count + 1, now)


def record_failure(username: str, ip: str) -> None:
    now = time.monotonic()
    _bump(_user_key(username, ip), MAX_FAILURES, now)
    _bump(_ip_key(ip), MAX_IP_FAILURES, now)
    _bump(_account_key(username), MAX_ACCOUNT_FAILURES, now)


def record_success(username: str, ip: str) -> None:
    _failures.pop(_user_key(username, ip), None)
    _known_addresses[_user_key(username, ip)] = time.monotonic()
