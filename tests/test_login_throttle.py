"""S2 — POST /auth/login must throttle repeated failures.

Nothing limited attempts, and the LDAP fallback binds to AD with whatever
username/password arrives, so an unauthenticated attacker could spray passwords
against real AD accounts through the intranet and trip AD-side lockouts.

Throttling is per (username, IP): the AD-lockout DoS is the real exposure, and
locking purely by IP would let one NATed office lock out everyone behind it.
"""
import pytest

from not_dot_net.backend.auth import login_throttle
from not_dot_net.backend.auth.login_throttle import (
    MAX_FAILURES,
    MAX_IP_FAILURES,
    record_failure,
    record_success,
    retry_after_seconds,
)


@pytest.fixture(autouse=True)
def clean_slate():
    login_throttle.reset()
    yield
    login_throttle.reset()


def test_fresh_key_is_not_throttled():
    assert retry_after_seconds("alice", "10.0.0.1") == 0


def test_throttles_after_max_failures():
    for _ in range(MAX_FAILURES):
        record_failure("alice", "10.0.0.1")
    assert retry_after_seconds("alice", "10.0.0.1") > 0


def test_below_the_limit_is_still_allowed():
    for _ in range(MAX_FAILURES - 1):
        record_failure("alice", "10.0.0.1")
    assert retry_after_seconds("alice", "10.0.0.1") == 0


def test_other_users_are_unaffected():
    """One account's lockout must not lock the whole office out."""
    for _ in range(MAX_FAILURES):
        record_failure("alice", "10.0.0.1")
    assert retry_after_seconds("bob", "10.0.0.1") == 0


def test_same_user_from_another_ip_is_tracked_separately():
    for _ in range(MAX_FAILURES):
        record_failure("alice", "10.0.0.1")
    assert retry_after_seconds("alice", "10.0.0.2") == 0


def test_success_clears_the_counter():
    for _ in range(MAX_FAILURES - 1):
        record_failure("alice", "10.0.0.1")
    record_success("alice", "10.0.0.1")
    for _ in range(MAX_FAILURES - 1):
        record_failure("alice", "10.0.0.1")
    assert retry_after_seconds("alice", "10.0.0.1") == 0


def test_username_matching_is_case_insensitive():
    """Otherwise ALICE/alice/AlIcE are free extra attempts."""
    for _ in range(MAX_FAILURES):
        record_failure("Alice", "10.0.0.1")
    assert retry_after_seconds("aLiCe", "10.0.0.1") > 0


def test_window_expires(monkeypatch):
    for _ in range(MAX_FAILURES):
        record_failure("alice", "10.0.0.1")
    assert retry_after_seconds("alice", "10.0.0.1") > 0

    monkeypatch.setattr(login_throttle, "LOCKOUT_S", 0.0)
    assert retry_after_seconds("alice", "10.0.0.1") == 0


async def test_login_endpoint_throttles_after_repeated_failures(user):
    """The endpoint must actually consult the throttle, not just have one."""
    async def attempt():
        return await user.http_client.post(
            "/auth/login",
            data={"username": "nobody@example.com", "password": "wrong"},
            follow_redirects=False,
        )

    for _ in range(MAX_FAILURES):
        response = await attempt()
        assert response.headers["location"] == "/login?error=1"

    response = await attempt()
    assert response.status_code == 303
    assert response.headers["location"] == "/login?error=throttled"


async def test_login_endpoint_does_not_throttle_a_different_user(user):
    for _ in range(MAX_FAILURES + 2):
        await user.http_client.post(
            "/auth/login",
            data={"username": "nobody@example.com", "password": "wrong"},
            follow_redirects=False,
        )

    response = await user.http_client.post(
        "/auth/login",
        data={"username": "someone-else@example.com", "password": "wrong"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/login?error=1"


# --- S3 (review 2026-10-12): spraying and the AD bind dialogs ---


def test_spraying_many_usernames_from_one_ip_is_throttled():
    """One guess per account never reaches the per-user limit."""
    for i in range(MAX_IP_FAILURES):
        record_failure(f"victim{i}", "6.6.6.6")
    assert retry_after_seconds("fresh-victim", "6.6.6.6") > 0
    assert retry_after_seconds("fresh-victim", "10.0.0.1") == 0


def test_a_success_does_not_refill_the_ip_budget():
    for i in range(MAX_IP_FAILURES):
        record_failure(f"victim{i}", "6.6.6.6")
    record_success("attacker-own-account", "6.6.6.6")
    assert retry_after_seconds("fresh-victim", "6.6.6.6") > 0


def test_ad_bind_dialog_failures_are_throttled():
    """The AD credential dialogs bind any typed account with no limit."""
    from ldap3.core.exceptions import LDAPBindError

    from not_dot_net.backend.auth.ldap import LdapConfig, LdapModifyError, _ldap_bind

    calls = []

    def wrong_password(cfg, username, password):
        calls.append(username)
        raise LDAPBindError("invalid credentials")

    cfg = LdapConfig(url="fake", domain="example.com", base_dn="dc=example,dc=com")
    for _ in range(MAX_FAILURES):
        with pytest.raises(LdapModifyError):
            _ldap_bind("Administrator", "guess", cfg, wrong_password)
    with pytest.raises(LdapModifyError, match="throttled"):
        _ldap_bind("administrator", "guess", cfg, wrong_password)
    assert len(calls) == MAX_FAILURES


def test_an_account_is_bounded_however_many_addresses_try_it():
    """A LAN client can write any X-Forwarded-For it likes: a fresh address per
    guess must not mean unlimited guesses at one AD account."""
    from not_dot_net.backend.auth.login_throttle import MAX_ACCOUNT_FAILURES
    for n in range(MAX_ACCOUNT_FAILURES):
        record_failure("alice", f"10.1.{n // 250}.{n % 250}")
    assert retry_after_seconds("alice", "10.9.9.9") > 0
    assert retry_after_seconds("bob", "10.9.9.9") == 0


def test_a_success_does_not_refill_the_account_budget():
    """Otherwise a guesser who also knows one valid login could interleave it."""
    from not_dot_net.backend.auth.login_throttle import MAX_ACCOUNT_FAILURES
    for n in range(MAX_ACCOUNT_FAILURES):
        record_failure("alice", f"10.2.0.{n}")
        record_success("alice", "10.3.0.1")
    assert retry_after_seconds("alice", "10.9.9.9") > 0


def test_failures_far_apart_never_add_up(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(login_throttle.time, "monotonic", lambda: clock[0])
    for _ in range(MAX_FAILURES + 5):
        record_failure("alice", "10.0.0.1")
        clock[0] += login_throttle.LOCKOUT_S
    assert retry_after_seconds("alice", "10.0.0.1") == 0


async def test_an_ad_outage_says_so_and_costs_no_attempt(user, monkeypatch):
    """OPS-3: AD down told every user their password was wrong, and each retry
    counted toward the lockout they then hit once AD came back."""
    import sys
    from not_dot_net.backend.auth.ldap import AdUnavailable
    login_page = sys.modules["not_dot_net.frontend.login"]

    async def ad_down(username, password):
        raise AdUnavailable("dc unreachable")

    monkeypatch.setattr(login_page, "_try_ldap_auth", ad_down)
    for _ in range(MAX_FAILURES + 1):
        response = await user.http_client.post(
            "/auth/login", data={"username": "jdoe", "password": "right"}, follow_redirects=False,
        )
        assert response.headers["location"] == "/login?error=unavailable"


async def test_the_login_page_names_an_ad_outage(user):
    from not_dot_net.frontend.i18n import t
    await user.open("/login?error=unavailable")
    await user.should_see(t("directory_unavailable"))


def test_a_known_device_skips_the_account_budget():
    """The account budget is a lockout anyone can trip by naming the account;
    the owner's browser carries a signed device cookie that skips it."""
    from not_dot_net.backend.auth.login_throttle import MAX_ACCOUNT_FAILURES
    for n in range(MAX_ACCOUNT_FAILURES):
        record_failure("alice", f"10.6.0.{n}")
    assert retry_after_seconds("alice", "10.9.9.9") > 0
    assert retry_after_seconds("alice", "10.9.9.9", known_device=True) == 0


def test_a_known_device_still_has_an_account_cap():
    """A stolen device cookie plus a fresh address per guess must stay bounded."""
    from not_dot_net.backend.auth.login_throttle import MAX_DEVICE_ACCOUNT_FAILURES
    for n in range(MAX_DEVICE_ACCOUNT_FAILURES):
        record_failure("alice", f"10.{n // 250}.0.{n % 250}")
    assert retry_after_seconds("alice", "10.9.9.9", known_device=True) > 0


async def test_login_sets_a_device_cookie_only_the_server_can_make(user):
    """The exemption must rest on something a guesser can't forge: an address
    is client data in the cluster, a signed cookie is not."""
    from not_dot_net.backend.auth.login_throttle import MAX_ACCOUNT_FAILURES
    from tests.test_auth_endpoints import _create_user_via_manager
    await _create_user_via_manager("owner@test.com", "Password1!")

    ok = await user.http_client.post(
        "/auth/login", data={"username": "owner@test.com", "password": "Password1!"}, follow_redirects=False,
    )
    device = ok.cookies.get("ndn_device")
    assert device

    for n in range(MAX_ACCOUNT_FAILURES):
        record_failure("owner@test.com", f"10.7.0.{n}")
    user.http_client.cookies.clear()

    async def attempt(cookie):
        return await user.http_client.post(
            "/auth/login", data={"username": "owner@test.com", "password": "Password1!"},
            cookies={"ndn_device": cookie}, follow_redirects=False,
        )

    assert (await attempt("forged")).headers["location"] == "/login?error=throttled"
    assert (await attempt(device)).headers["location"] == "/"



def test_a_device_cookie_expires_server_side(monkeypatch):
    """A cookie is only as good as its age: the browser's max-age is not a control."""
    import sys
    from types import SimpleNamespace
    login_page = sys.modules.get("not_dot_net.frontend.login") or __import__("not_dot_net.frontend.login", fromlist=["x"])
    issued = login_page._device_cookie("alice")
    request = SimpleNamespace(cookies={login_page.DEVICE_COOKIE: issued})
    assert login_page._is_known_device(request, "alice")
    assert not login_page._is_known_device(request, "bob")

    real_time = login_page.time.time
    monkeypatch.setattr(login_page.time, "time", lambda: real_time() + login_page.DEVICE_COOKIE_MAX_AGE + 1)
    assert not login_page._is_known_device(request, "alice")
