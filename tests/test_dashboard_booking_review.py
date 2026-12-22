"""docs/ux-review-2026-12-22-settings.md, U2 to U4: dashboard shortcuts and the booking card."""

from datetime import date, timedelta

from nicegui import ui
from nicegui.testing import User as UiUser

from not_dot_net.backend.booking_service import create_resource, list_bookings_for_user
from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.backend.roles import RoleDefinition, roles_config
from not_dot_net.backend.workflow_service import create_request, submit_step
from not_dot_net.frontend.i18n import t


async def _person(email: str, role: str = "") -> User:
    async with session_scope() as session:
        person = User(email=email, full_name=email, hashed_password="x", is_active=True, role=role)
        session.add(person)
        await session.commit()
        await session.refresh(person)
        return person


async def _director_with_a_waiting_request() -> User:
    roles = await roles_config.get()
    roles.roles["director"] = RoleDefinition(
        label="Director", permissions=["create_workflows", "approve_workflows"])
    await roles_config.set(roles)
    director, asker = await _person("director@test.com", "director"), await _person("asker@test.com")
    req = await create_request(
        workflow_type="vpn_access", created_by=asker.id, actor=SYSTEM_ACTOR,
        data={"target_name": "Waiting Person", "target_email": "w@test.com"})
    await submit_step(req.id, asker.id, "submit", data={}, actor_user=asker)
    return director


async def _open_dashboard(user: UiUser, path: str, person: User) -> None:
    from not_dot_net.frontend.dashboard import render

    @ui.page(path)
    def page():
        render(person)

    await user.open(path)


# U2


async def test_shortcuts_stay_when_something_waits(user: UiUser):
    await _open_dashboard(user, "/_u2", await _director_with_a_waiting_request())
    await user.should_see("Waiting Person")
    for key in ("new_request", "quick_find_person", "quick_book", "quick_services"):
        await user.should_see(kind=ui.button, content=t(key))
    assert len(user.find(kind=ui.button, content=t("new_request")).elements) == 1


async def test_nothing_waiting_takes_no_room(user: UiUser):
    await _open_dashboard(user, "/_u2b", await _person("student@test.com"))
    await user.should_see(t("quick_find_person"))
    await user.should_not_see(t("awaiting_action"))
    await user.should_not_see(kind=ui.button, content=t("new_request"))  # no create_workflows


# U3, U4


async def _open_card(user: UiUser, path: str, book_range=None) -> User:
    from not_dot_net.frontend.bookings import _render_resource_detail
    res = await create_resource(name="Laptop-U3", resource_type="laptop", actor=SYSTEM_ACTOR)
    booker = await _person("booker@test.com")

    @ui.page(path)
    async def page():
        await _render_resource_detail(ui.column(), res, booker, False, book_range=book_range)

    await user.open(path)
    return booker


def _one(user: UiUser, marker: str):
    return next(iter(user.find(marker=marker).elements))


async def test_the_dates_are_chosen_in_the_card(user: UiUser):
    booker = await _open_card(user, "/_u3")
    start = date.today() + timedelta(days=30)
    _one(user, "card-dates").set_value({"from": str(start), "to": str(start + timedelta(days=2))})
    await user.should_see(f"{start} → {start + timedelta(days=2)}")
    _one(user, "os-choice").set_value("Windows")
    user.find(marker="book").click()
    await user.should_see(t("booking_created"))
    [booking] = await list_bookings_for_user(booker.id)
    assert (booking.start_date, booking.end_date) == (start, start + timedelta(days=3))


async def test_dates_too_early_are_moved_in_the_card(user: UiUser):
    await _open_card(user, "/_u3b")
    today = date.today()
    _one(user, "card-dates").set_value({"from": str(today), "to": str(today + timedelta(days=2))})
    earliest = today + timedelta(days=7)
    await user.should_see(f"{earliest} → {earliest + timedelta(days=2)}")


async def test_the_system_is_a_visible_choice(user: UiUser):
    await _open_card(user, "/_u4")
    assert isinstance(_one(user, "os-choice"), ui.radio)
