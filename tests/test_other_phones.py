"""People working on two sites have a number on each (AD: otherTelephone)."""

from types import SimpleNamespace

from ldap3 import MODIFY_REPLACE
from nicegui import ui
from nicegui.testing import User as UiUser

from not_dot_net.backend.auth.ldap import AD_ATTR_MAP, _entry_to_user_info, _ldap_fields, modify_payload
from not_dot_net.backend.db import User, session_scope
from not_dot_net.frontend.directory import SELF_EDITABLE_FIELDS


def _entry(**attrs):
    return SimpleNamespace(entry_dn="cn=x", **{
        k: SimpleNamespace(value=v, values=v if isinstance(v, list) else [v]) for k, v in attrs.items()})


def test_every_extra_number_is_read_from_ad():
    info = _entry_to_user_info(_entry(mail="a@b.c", otherTelephone=["+33 1 44 27 00 00", "+33 6 00 00 00 00"]))
    assert _ldap_fields(info)["other_phones"] == "+33 1 44 27 00 00, +33 6 00 00 00 00"
    assert _ldap_fields(_entry_to_user_info(_entry(mail="a@b.c")))["other_phones"] is None


def test_each_number_is_written_to_ad_as_its_own_value():
    """One joined string would show as a single broken number in other AD tools."""
    assert modify_payload({"otherTelephone": "+33 1, +33 2 ,", "telephoneNumber": "1, 2"}) == {
        "otherTelephone": [(MODIFY_REPLACE, ["+33 1", "+33 2"])],
        "telephoneNumber": [(MODIFY_REPLACE, ["1, 2"])],
    }
    assert modify_payload({"otherTelephone": None}) == {"otherTelephone": [(MODIFY_REPLACE, [])]}


def test_people_can_change_it_themselves():
    assert "other_phones" in SELF_EDITABLE_FIELDS
    assert AD_ATTR_MAP["other_phones"] == "otherTelephone"


async def test_both_numbers_can_be_called_and_edited(user: UiUser):
    from not_dot_net.frontend.directory import render
    async with session_scope() as session:
        me = User(email="two@test.com", hashed_password="x", is_active=True, full_name="Two Sites",
                  phone="+33 1 69 33 00 00", other_phones="+33 1 44 27 00 00")
        session.add(me)
        await session.commit()
        await session.refresh(me)

    @ui.page("/_phones")
    async def page():
        render(me, focus_id=str(me.id))

    await user.open("/_phones")
    await user.should_see("+33 1 44 27 00 00")
    links = {e.props.get("href") for e in user.find(kind=ui.link).elements}
    assert {"tel:+33169330000", "tel:+33144270000"} <= links
    user.find("Edit").click()
    await user.should_see(marker="profile-other_phones")
    next(iter(user.find(marker="profile-other_phones").elements)).value = "+33 1 44 27 11 11"
    user.find("Save").click()
    # Wait for the message, not on the database: the tests share one connection.
    await user.should_see("Saved")
    async with session_scope() as session:
        assert (await session.get(User, me.id)).other_phones == "+33 1 44 27 11 11"
