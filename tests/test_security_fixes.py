"""Reproducers for the 2026-07-02 whole-branch review security findings:
setup-wizard stale-tab superuser creation, spoofable X-Forwarded-For audit IP,
and the Socket.IO CORS lock that disabled origin checks instead of enforcing
same-origin."""

from types import SimpleNamespace

from not_dot_net.backend.db import User, session_scope


# --- setup wizard: a stale /setup tab must not create a second superuser ---


async def _superuser_emails() -> list[str]:
    from sqlalchemy import select

    async with session_scope() as session:
        result = await session.execute(select(User.email).where(User.is_superuser.is_(True)))
        return sorted(result.scalars().all())


async def test_complete_setup_refuses_when_superuser_exists():
    from not_dot_net.frontend.setup_wizard import complete_setup, setup_token

    assert await complete_setup("first@test.dev", "pw12345678", token=setup_token()) is True
    assert await complete_setup("second@test.dev", "pw12345678", token=setup_token()) is False
    assert await _superuser_emails() == ["first@test.dev"]


async def test_complete_setup_creates_first_superuser():
    from not_dot_net.frontend.setup_wizard import complete_setup, setup_token, has_superuser

    assert await has_superuser() is False
    assert await complete_setup("admin@test.dev", "pw12345678", token=setup_token()) is True
    assert await has_superuser() is True


# --- request_ip: X-Forwarded-For is client-suppliable; HAProxy APPENDS the
# real client IP, so only the last element is trustworthy ---


def _request(headers=None, client_host="10.244.0.9", raw=None):
    from starlette.datastructures import Headers

    raw = raw or [(k.encode(), v.encode()) for k, v in (headers or {}).items()]
    return SimpleNamespace(headers=Headers(raw=raw), client=SimpleNamespace(host=client_host))


def test_request_ip_uses_last_forwarded_for_header_line():
    """S2 (review 2026-10-12): HAProxy `option forwardfor` adds its own header
    LINE after the client's; `headers.get` returns the first (spoofed) one."""
    from not_dot_net.backend.audit import request_ip

    spoofed = _request(raw=[
        (b"x-forwarded-for", b"6.6.6.6"),
        (b"x-forwarded-for", b"10.0.0.5"),
    ])
    assert request_ip(spoofed) == "10.0.0.5"


def test_request_ip_uses_last_forwarded_for_element():
    from not_dot_net.backend.audit import request_ip

    spoofed = _request({"x-forwarded-for": "10.0.0.5, 172.16.1.20"})
    assert request_ip(spoofed) == "172.16.1.20"


def test_request_ip_single_forwarded_for_element():
    from not_dot_net.backend.audit import request_ip

    assert request_ip(_request({"x-forwarded-for": "172.16.1.20"})) == "172.16.1.20"


def test_request_ip_falls_back_to_client_host():
    from not_dot_net.backend.audit import request_ip

    assert request_ip(_request()) == "10.244.0.9"
    assert request_ip(None) is None


def test_request_ip_ignores_forwarded_for_from_a_direct_client():
    """SR-3 (review 2026-12-14): only a proxy may tell us who the client is.
    A client reaching the app directly would otherwise pick its audit IP."""
    from not_dot_net.backend.audit import request_ip

    direct = _request({"x-forwarded-for": "6.6.6.6"}, client_host="129.104.27.5")
    assert request_ip(direct) == "129.104.27.5"


def test_trusted_proxies_come_from_the_environment(monkeypatch):
    from not_dot_net.backend import audit

    monkeypatch.setenv("TRUSTED_PROXIES", "129.104.6.0/24")
    audit._trusted_proxies.cache_clear()
    try:
        via_node = _request({"x-forwarded-for": "1.2.3.4"}, client_host="129.104.6.170")
        via_pod = _request({"x-forwarded-for": "1.2.3.4"}, client_host="10.244.0.9")
        assert audit.request_ip(via_node) == "1.2.3.4"
        assert audit.request_ip(via_pod) == "10.244.0.9"
    finally:
        monkeypatch.delenv("TRUSTED_PROXIES")
        audit._trusted_proxies.cache_clear()


# --- Socket.IO CORS: [] is engineio's "disable CORS handling entirely";
# same-origin enforcement needs None ---


def test_socketio_cors_defaults_to_same_origin(monkeypatch):
    from nicegui import core

    from not_dot_net.app import _lock_socketio_cors

    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    monkeypatch.setattr(
        core, "sio",
        SimpleNamespace(eio=SimpleNamespace(cors_allowed_origins="*")),
        raising=False,
    )
    _lock_socketio_cors()
    assert core.sio.eio.cors_allowed_origins is None


def test_socketio_cors_honors_explicit_allowlist(monkeypatch):
    from nicegui import core

    from not_dot_net.app import _lock_socketio_cors

    monkeypatch.setenv("ALLOWED_ORIGINS", "https://a.example, https://b.example")
    monkeypatch.setattr(
        core, "sio",
        SimpleNamespace(eio=SimpleNamespace(cors_allowed_origins="*")),
        raising=False,
    )
    _lock_socketio_cors()
    assert core.sio.eio.cors_allowed_origins == ["https://a.example", "https://b.example"]
