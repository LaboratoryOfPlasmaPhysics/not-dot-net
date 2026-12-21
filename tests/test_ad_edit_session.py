"""Editing your own AD fields after the login's AD connection is gone.

The connection kept from login lives 30 minutes (and AD drops idle ones). After
that the edit form greyed every AD field out, said AD was "unreachable", and
the only way back was to log out and in again."""

from nicegui import ui
from nicegui.testing import User

from not_dot_net.backend.auth import ldap as ldap_module
from not_dot_net.backend.db import AuthMethod, User as DbUser, session_scope
from not_dot_net.frontend.i18n import t

DN = "CN=Jean Dupont,OU=Users,DC=lab,DC=fr"


class FakeConn:
    bound = True


async def _ad_user() -> DbUser:
    async with session_scope() as session:
        person = DbUser(email="jean.dupont@lab.fr", hashed_password="x", role="", is_active=True,
                        auth_method=AuthMethod.LDAP, ldap_dn=DN, ldap_username="jdupont",
                        phone="+33100000000")
        session.add(person)
        await session.commit()
        await session.refresh(person)
        return person


async def _open_own_edit(user: User, person: DbUser) -> None:
    from not_dot_net.frontend.directory import _render_edit

    @ui.page("/_own_edit")
    async def _page():
        await _render_edit(ui.column(), person, person, {})

    await user.open("/_own_edit")


def _phone(user: User):
    return user.find(marker="profile-phone").elements.pop()


def _ad_reports_phone_writable(monkeypatch):
    monkeypatch.setattr(ldap_module, "_query_writable_attributes", lambda conn, dn: {"telephoneNumber"})


async def test_an_expired_connection_asks_for_the_password_not_says_unreachable(user: User, monkeypatch):
    monkeypatch.setattr(ldap_module, "get_user_connection", lambda uid: None)
    await _open_own_edit(user, await _ad_user())

    await user.should_see(t("ad_fields_need_password"))
    await user.should_not_see(t("ad_fields_readonly"))


async def test_a_connection_ad_dropped_is_treated_the_same(user: User, monkeypatch):
    def idle_closed(conn, dn):
        raise ldap_module.LDAPException("socket closed")

    monkeypatch.setattr(ldap_module, "get_user_connection", lambda uid: FakeConn())
    monkeypatch.setattr(ldap_module, "_query_writable_attributes", idle_closed)
    await _open_own_edit(user, await _ad_user())

    await user.should_see(t("ad_fields_need_password"))


async def test_entering_the_password_unlocks_the_ad_fields(user: User, monkeypatch):
    import not_dot_net.frontend.ad_credentials as ad_credentials

    connections = {}
    monkeypatch.setattr(ldap_module, "get_user_connection", lambda uid: connections.get(uid))
    monkeypatch.setitem(ad_credentials.prompt_ad_credentials.__globals__, "store_user_connection",
                        lambda uid, conn: connections.__setitem__(uid, conn))
    monkeypatch.setitem(ad_credentials.prompt_ad_credentials.__globals__, "_ldap_bind",
                        lambda name, pw, cfg, connect: FakeConn())
    _ad_reports_phone_writable(monkeypatch)
    person = await _ad_user()
    await _open_own_edit(user, person)
    assert "readonly" in _phone(user).props

    user.find(t("unlock_ad_fields")).click()
    await user.should_see(t("confirm_password_to_save_ad"))
    username = user.find(t("ad_username"), kind=ui.input).elements.pop()
    assert username.value == "jdupont"
    user.find(t("password"), kind=ui.input).type("secret")
    user.find(t("submit")).click()

    await user.should_not_see(t("ad_fields_need_password"))
    assert "readonly" not in _phone(user).props
