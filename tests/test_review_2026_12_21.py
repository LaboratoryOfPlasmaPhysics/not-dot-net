"""Fixes from the 2026-12-21 review (Mistral Flash 5 pass, checked by hand)."""

import pytest
from nicegui import ui
from nicegui.testing import User
from sqlalchemy import select

from not_dot_net.backend.auth import ldap as ldap_module
from not_dot_net.backend.db import User as UserRow, session_scope
from not_dot_net.backend.workflow_models import WorkflowRequest
from not_dot_net.frontend.i18n import t
from tests.test_ldap_sync_identity import _add, _info, ad_returns  # noqa: F401
from tests.test_token_page_ux import _token_request
from tests.token_helpers import accept_any_code


async def test_sync_never_links_a_superuser_by_email(ad_returns):  # noqa: F811
    """Login refuses this; the bulk sync didn't. Whoever could set `mail` on
    an AD object got the superuser's account at the next sync."""
    await _add("root@example.com", is_superuser=True)
    await ad_returns(_info("mallory", "root@example.com"))

    result = await ldap_module.sync_all_from_ldap("admin", "pw")

    async with session_scope() as session:
        root = (await session.execute(select(UserRow).where(UserRow.email == "root@example.com"))).scalar_one()
    assert root.ldap_username is None
    assert result.synced == 0 and result.errors


async def test_the_ad_account_step_never_takes_over_a_superuser():
    """Same hole as the sync: a request naming a superuser's email would have
    the new AD account written onto the superuser's row."""
    from types import SimpleNamespace
    from not_dot_net.backend.workflow_ad_account import _newcomer_account

    await _add("root@example.com", is_superuser=True)
    request = SimpleNamespace(target_email="root@example.com")

    with pytest.raises(ValueError):
        await _newcomer_account(request, {"mail": "new.person@example.com", "first_name": "N", "last_name": "P"})


def test_a_refused_start_tls_never_sends_the_password(monkeypatch):
    """ldap3 reports a failed StartTLS by returning False, not raising."""
    bound = []

    class FakeConnection:
        def __init__(self, server, **kwargs):
            pass

        def open(self):
            pass

        def start_tls(self):
            return False

        def bind(self):
            bound.append(True)
            return True

        def unbind(self):
            pass

    monkeypatch.setattr(ldap_module, "Connection", FakeConnection)
    cfg = ldap_module.LdapConfig(url="ldap://dc.test", domain="test", tls_mode=ldap_module.TlsMode.START_TLS)
    with pytest.raises(ldap_module.LDAPException):
        ldap_module.default_ldap_connect(cfg, "alice", "pw")
    assert not bound


async def _enter_code(user: User, monkeypatch, tok: str) -> None:
    import not_dot_net.frontend.workflow_token as wt

    async def no_mail(*_a, **_k):
        return None

    monkeypatch.setattr(wt, "send_mail", no_mail)
    monkeypatch.setattr(wt, "verify_code", accept_any_code)
    await user.open(f"/workflow/token/{tok}")
    user.find(t("send_code")).click()
    await user.should_see(t("verification_code"))
    user.find(kind=ui.input).elements.pop().value = "123456"
    user.find(kind=ui.input).trigger("keydown.enter")
    await user.should_see("Phone")


async def test_reloading_the_link_keeps_the_form_open(user: User, monkeypatch):
    """Each reload asked for a new code and burnt the link's code budget."""
    tok = await _token_request()
    await _enter_code(user, monkeypatch, tok)

    await user.open(f"/workflow/token/{tok}")

    await user.should_see("Phone")
    await user.should_not_see(t("send_code"))


async def test_a_code_entered_elsewhere_does_not_open_this_browser(user: User):
    """The verified mark is per browser: a forwarded link still needs the code."""
    tok = await _token_request()
    async with session_scope() as session:
        req = (await session.execute(select(WorkflowRequest))).scalar_one()
    await accept_any_code(req.id, "000000")

    await user.open(f"/workflow/token/{tok}")

    await user.should_see(t("send_code"))
    await user.should_not_see("Phone")
