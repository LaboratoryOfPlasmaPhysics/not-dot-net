"""I5 of docs/ux-review-2026-10-14.md: unlock an account, change its groups, from the person's card."""

import uuid
from types import SimpleNamespace

import pytest
from ldap3 import MODIFY_REPLACE
from nicegui import ui
from nicegui.testing import User as UiUser

from not_dot_net.backend import ad_person_actions as actions
from not_dot_net.backend.ad_account_config import AdAccountConfig, ad_account_config
from not_dot_net.backend.audit import list_audit_events
from not_dot_net.backend.auth.ldap import (
    LdapConfig, LdapModifyError, ldap_read_groups, ldap_unlock_account,
)
from not_dot_net.backend.db import AuthMethod, User, session_scope
from not_dot_net.frontend.i18n import t
from tests.test_ldap_create_user import _FakeConn, _FakeEntry, _fake_connect_returning

DN = "CN=carol,OU=Users,DC=x"
VPN, DATA, ADMINS = "CN=vpn,OU=G,DC=x", "CN=data,OU=G,DC=x", "CN=Domain Admins,OU=G,DC=x"
CREDS = ("it-admin", "pw")


@pytest.mark.parametrize("stamp, was_locked", [(0, False), (133_000_000_000_000_000, True)])
def test_unlock_clears_the_lock_and_says_if_there_was_one(stamp, was_locked):
    conn = _FakeConn([_FakeEntry({"lockoutTime": stamp})])
    assert ldap_unlock_account(DN, *CREDS, LdapConfig(), _fake_connect_returning(conn)) is was_locked
    assert ("modify", (DN, {"lockoutTime": [(MODIFY_REPLACE, ["0"])]})) in conn.calls
    assert conn.bound is False


def test_unlock_reports_a_refusal():
    conn = _FakeConn([_FakeEntry({"lockoutTime": 5})], modify_ok=False)
    with pytest.raises(LdapModifyError):
        ldap_unlock_account(DN, *CREDS, LdapConfig(), _fake_connect_returning(conn))


def test_an_account_not_found_is_not_an_account_without_groups():
    with pytest.raises(LdapModifyError):
        ldap_read_groups(DN, *CREDS, LdapConfig(), _fake_connect_returning(_FakeConn()))


async def _people() -> tuple[User, User]:
    root = User(id=uuid.uuid4(), email="root@x.fr", hashed_password="x", is_active=True, is_superuser=True)
    carol = User(id=uuid.uuid4(), email="carol@x.fr", hashed_password="x", is_active=True, full_name="Carol",
                 auth_method=AuthMethod.LDAP, ldap_dn=DN, member_of=[VPN, ADMINS])
    async with session_scope() as session:
        session.add_all([root, carol])
        await session.commit()
    await ad_account_config.set(AdAccountConfig(eligible_groups=[VPN.lower(), DATA]))
    return root, carol


@pytest.fixture
def ad(monkeypatch):
    """An AD that records what it is asked, and refuses the groups in `refuses`."""
    seen = SimpleNamespace(added=[], removed=[], unlocked=[], refuses={})

    def change(log):
        def call(dn, groups, *_):
            log.extend(groups)
            return {g: seen.refuses[g] for g in groups if g in seen.refuses}
        return call

    monkeypatch.setattr(actions, "ldap_read_groups", lambda *a: [VPN, ADMINS])
    monkeypatch.setattr(actions, "ldap_add_to_groups", change(seen.added))
    monkeypatch.setattr(actions, "ldap_remove_from_groups", change(seen.removed))
    monkeypatch.setattr(actions, "ldap_unlock_account", lambda dn, *a: seen.unlocked.append(dn) or True)
    return seen


async def _stored_groups(person: User) -> list[str]:
    async with session_scope() as session:
        return (await session.get(User, person.id)).member_of


async def test_only_the_offered_groups_can_be_ticked(ad):
    root, carol = await _people()
    groups = await actions.read_groups(carol.id, CREDS, actor=root)
    assert groups.offered == {VPN.lower(): True, DATA: False}
    assert groups.others == [ADMINS]


async def test_changing_groups_writes_ad_the_card_and_the_audit_log(ad):
    root, carol = await _people()
    assert await actions.change_groups(carol.id, CREDS, add=[DATA], remove=[VPN.lower()], actor=root) == {}
    assert (ad.added, ad.removed) == ([DATA], [VPN.lower()])
    assert await _stored_groups(carol) == [ADMINS, DATA]
    event = next(e for e in await list_audit_events() if e.action == "change_groups")
    assert "data" in event.detail and "vpn" in event.detail


async def test_a_group_ad_refused_is_reported_and_not_recorded(ad):
    root, carol = await _people()
    ad.refuses[DATA] = "insufficientAccessRights"
    failures = await actions.change_groups(carol.id, CREDS, add=[DATA], remove=[VPN.lower()], actor=root)
    assert failures == {DATA: "insufficientAccessRights"}
    assert await _stored_groups(carol) == [ADMINS]


async def test_a_group_that_is_not_offered_is_refused(ad):
    root, carol = await _people()
    for change in ({"add": [ADMINS], "remove": []}, {"add": [], "remove": [ADMINS]}):
        with pytest.raises(ValueError):
            await actions.change_groups(carol.id, CREDS, **change, actor=root)
    assert ad.added == ad.removed == []


async def test_only_a_superuser_may_do_any_of_it(ad):
    _, carol = await _people()
    for actor in (carol, None):
        with pytest.raises(PermissionError):
            await actions.unlock_account(carol.id, CREDS, actor=actor)
        with pytest.raises(PermissionError):
            await actions.read_groups(carol.id, CREDS, actor=actor)
        with pytest.raises(PermissionError):
            await actions.change_groups(carol.id, CREDS, add=[DATA], remove=[], actor=actor)
    assert ad.added == ad.unlocked == []


async def _open_card(user: UiUser, path: str, monkeypatch, *, as_superuser: bool = True) -> User:
    from not_dot_net.frontend import ad_person_buttons
    from not_dot_net.frontend.directory import _render_detail
    root, carol = await _people()

    async def signed_in(current_user, on_bind):
        await on_bind(*CREDS)

    monkeypatch.setattr(ad_person_buttons, "prompt_ad_credentials", signed_in)

    @ui.page(path)
    async def _page():
        container = ui.column()
        with container:
            await _render_detail(container, carol, root if as_superuser else carol, state={})

    await user.open(path)
    return carol


async def test_the_card_unlocks(user: UiUser, ad, monkeypatch):
    await _open_card(user, "/_unlock", monkeypatch)
    user.find(marker="ad-unlock").click()
    await user.should_see(t("account_unlocked", name="Carol"))
    assert ad.unlocked == [DN]


async def test_the_card_changes_groups(user: UiUser, ad, monkeypatch):
    carol = await _open_card(user, "/_groups", monkeypatch)
    user.find(marker="ad-groups").click()
    await user.should_see(marker=f"group-{DATA}")
    await user.should_see("Domain Admins")
    next(iter(user.find(marker=f"group-{DATA}").elements)).value = True
    user.find(marker="ad-groups-save").click()
    await user.should_see(t("groups_changed", name="Carol"))
    assert (ad.added, ad.removed) == ([DATA], [])
    assert DATA in await _stored_groups(carol)


async def test_the_buttons_are_for_superusers(user: UiUser, ad, monkeypatch):
    await _open_card(user, "/_no_buttons", monkeypatch, as_superuser=False)
    await user.should_not_see(marker="ad-unlock")
    await user.should_not_see(marker="ad-groups")
