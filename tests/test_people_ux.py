"""Keyboard access and the People page (review 2026-12-14, UX-5, 8, 11, 16)."""

from types import SimpleNamespace
from uuid import uuid4

from nicegui import ui
from nicegui.testing import User as UiUser

from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.vocabularies import (
    StoredVocabulary, VocabulariesConfig, VocabularyTerm, vocabularies_config,
)
from not_dot_net.frontend.directory import render
from not_dot_net.frontend.i18n import t


async def _person(**kw) -> User:
    async with session_scope() as session:
        person = User(hashed_password="x", is_active=True, **kw)
        session.add(person)
        await session.commit()
        await session.refresh(person)
        return person


def _header_of(user: UiUser, name: str):
    from nicegui.testing.user_interaction import UserInteraction
    element = user.find(name).elements.pop()
    while "person-card-header" not in element._markers:
        element = element.parent_slot.parent
    return UserInteraction(user, {element}, None)


async def _people_page(user: UiUser, viewer: User, path: str):
    @ui.page(path)
    def page():
        render(viewer)

    await user.open(path)


async def test_a_person_card_is_reached_by_tab_and_opened_with_enter(user: UiUser):
    """UX-5: focus went search → toggle → header; no card could get it."""
    anna = await _person(email="anna@test.com", full_name="Anna Keyb")
    await _people_page(user, anna, "/_people_keys")
    await user.should_see("Anna Keyb")

    header = user.find(marker="person-card-header")
    element = header.elements.pop()
    assert element.props.get("tabindex") == "0"
    assert element.props.get("role") == "button"
    assert element.props.get("aria-expanded") == "false"

    user.find(marker="person-card-header").trigger("keydown.enter")
    await user.should_see(t("edit"))
    assert element.props.get("aria-expanded") == "true"


async def test_the_phone_book_shows_and_dials_the_phone(user: UiUser):
    """UX-16: phone and email were behind a click, as plain text; search ignored phone."""
    viewer = await _person(email="viewer@test.com", full_name="Viewer")
    await _person(email="bob@test.com", full_name="Bob Phone", phone="+33 1 69 33 40 19")
    await _people_page(user, viewer, "/_people_phone")
    await user.should_see("Bob Phone")

    phone = user.find(kind=ui.link, content="+33 1 69 33 40 19").elements.pop()
    assert phone.props["href"] == "tel:+33169334019"

    search = next(e for e in user.find(kind=ui.input).elements)
    search.value = "4019"
    await user.should_see("Bob Phone")
    await user.should_not_see("Viewer")


async def test_the_email_is_a_mail_link(user: UiUser):
    viewer = await _person(email="mailer@test.com", full_name="Mailer")
    await _people_page(user, viewer, "/_people_mail")
    await user.should_see("Mailer")
    user.find(marker="person-card-header").trigger("keydown.enter")
    await user.should_see("mailer@test.com")
    link = user.find(kind=ui.link, content="mailer@test.com").elements.pop()
    assert link.props["href"] == "mailto:mailer@test.com"


async def test_delete_says_it_is_permanent_and_what_to_do_instead(user: UiUser):
    """UX-8: the dialog said only "Delete Emma Dubois?"."""
    admin = await _person(email="admin-del@test.com", full_name="Admin", is_superuser=True)
    await _person(email="emma@test.com", full_name="Emma Dubois")
    await _people_page(user, admin, "/_people_delete")
    await user.should_see("Emma Dubois")
    _header_of(user, "Emma Dubois").trigger("keydown.enter")
    await user.should_see(t("delete"))
    user.find(t("delete")).click()
    await user.should_see(t("confirm_delete_person", name="Emma Dubois"))


async def test_the_profile_edit_uses_lists_and_date_pickers_in_a_dialog(user: UiUser):
    """UX-11: free-text team and status split teams in Statistics; ISO dates
    were typed by hand; the form sat in the small card and died on tab switch."""
    await vocabularies_config.set(VocabulariesConfig(vocabularies={
        "teams": StoredVocabulary(key="teams", label={"en": "Teams"},
                                  terms=[VocabularyTerm(code="Space weather", labels={"en": "Space weather"})]),
    }))
    admin = await _person(email="admin-edit@test.com", full_name="Profile Admin", is_superuser=True,
                          team="Space weather")
    await _people_page(user, admin, "/_people_edit")
    await user.should_see("Profile Admin")
    user.find(marker="person-card-header").trigger("keydown.enter")
    await user.should_see(t("edit"))
    user.find(t("edit")).click()

    await user.should_see(marker="profile-team")
    assert any(isinstance(e, ui.dialog) and e.value for e in user.client.elements.values())
    team = user.find(marker="profile-team").elements.pop()
    assert isinstance(team, ui.select) and team.value == "Space weather"
    assert isinstance(user.find(marker="profile-employment_status").elements.pop(), ui.select)
    assert user.find(kind=ui.date).elements


async def test_resource_cards_are_reached_by_tab(user: UiUser):
    from not_dot_net.frontend.bookings import _resource_card
    res = SimpleNamespace(id=uuid4(), name="Laptop-07", resource_type="laptop", specs={},
                          status="available", active=True, description="")

    @ui.page("/_res_keys")
    async def page():
        await _resource_card(ui.column(), res, None, False, {"expanded_id": None})

    await user.open("/_res_keys")
    card = user.find(marker="resource-card").elements.pop()
    assert card.props.get("tabindex") == "0" and card.props.get("role") == "button"


async def test_awaiting_cards_are_links(user: UiUser, monkeypatch):
    """UX-5: unreachable by Tab, and no middle-click to open several in tabs."""
    from not_dot_net.backend.permissions import SYSTEM_ACTOR
    from not_dot_net.backend.workflow_service import create_request
    from not_dot_net.frontend import dashboard
    requester = await _person(email="req-link@test.com", full_name="Requester")
    req = await create_request(workflow_type="vpn_access", created_by=requester.id,
                               data={"target_name": "Anna Link", "target_email": "anna@test.com"},
                               actor=SYSTEM_ACTOR)

    async def actionable(_user):
        return [req]

    monkeypatch.setattr(dashboard, "list_actionable", actionable)

    @ui.page("/_dash_links")
    def page():
        dashboard.render(requester)

    await user.open("/_dash_links")
    await user.should_see("Anna Link")
    assert any(link.props.get("href") == f"/workflow/request/{req.id}"
               for link in user.find(kind=ui.link).elements)
