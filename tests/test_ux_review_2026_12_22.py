"""Reproducers for docs/ux-review-2026-12-22.md, one section per finding."""

import asyncio
import re
import uuid
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from nicegui import app, ui
from nicegui.testing import User as UiUser

from not_dot_net.backend.db import User as DbUser, session_scope
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.backend.workflow_config import WorkflowsConfig, workflows_config
from not_dot_net.backend.workflow_service import create_request, submit_step
from not_dot_net.config import FieldConfig, WorkflowConfig, WorkflowStepConfig
from not_dot_net.frontend.i18n import TRANSLATIONS, t
from tests.test_navigation import _log_in

ROOT = Path(__file__).parent.parent / "not_dot_net"
ADMIN = SimpleNamespace(
    id="00000000-0000-0000-0000-000000000001", email="admin@test", full_name="Admin",
    is_superuser=True, is_active=True, role="admin",
)


async def _until(condition, seconds: float = 2):
    for _ in range(int(seconds / 0.02)):
        if condition():
            return
        await asyncio.sleep(0.02)
    assert condition()


async def _form(user: UiUser, path: str, fields: list[FieldConfig], *, on_file_upload=None):
    """A step form on its own page. Returns (its widgets, what was submitted)."""
    from not_dot_net.frontend.workflow_step import render_step_form
    submitted, widgets = [], {}

    @ui.page(path)
    async def page():
        async def on_submit(data):
            submitted.append(data)

        widgets.update(await render_step_form(
            WorkflowStepConfig(key="s", type="form", fields=fields), {}, on_submit,
            files={}, on_file_upload=on_file_upload,
        ))

    await user.open(path)
    return widgets, submitted


async def _panel(user: UiUser, key: str) -> ui.tab_panel:
    """The page is served while its last panels are still being built: wait for this one."""
    def panels():
        return {e.props["name"]: e for e in user.client.elements.values() if isinstance(e, ui.tab_panel)}

    await _until(lambda: key in panels() and panels()[key].default_slot.children)
    return panels()[key]


# 1. A bad email or phone number must not go through


@pytest.mark.parametrize("kind, bad, good", [
    ("email", "bad address", "ada@test.com"),
    ("email", "ada@", "ada@test.com"),
    ("phone", "12", "+33 1 69 33 59 00"),
    ("date", "5/2/2027", "2027-02-05"),
])
async def test_a_form_refuses_a_value_it_cannot_read(user: UiUser, kind, bad, good):
    widgets, submitted = await _form(user, f"/_bad_{kind}", [FieldConfig(name="x", type=kind, label="X")])
    widgets["x"].set_value(bad)
    user.find(t("submit")).click()
    await asyncio.sleep(0.1)
    assert submitted == []
    assert widgets["x"].error

    widgets["x"].set_value(good)
    user.find(t("submit")).click()
    await _until(lambda: submitted)
    assert submitted[0]["x"] == good


def _one_step_workflow(*fields: FieldConfig) -> WorkflowsConfig:
    return WorkflowsConfig(workflows={"w": WorkflowConfig(
        label="W", target_email_field="target_email",
        steps=[WorkflowStepConfig(key="s", type="form", assignee_role="admin", actions=["submit"], fields=list(fields))],
    )})


async def test_the_service_refuses_a_malformed_target_address():
    await workflows_config.set(_one_step_workflow(FieldConfig(name="target_email", type="email")))
    with pytest.raises(ValueError, match="email address"):
        await create_request("w", None, {"target_email": "bad address"}, actor=SYSTEM_ACTOR)


async def test_the_service_refuses_an_unreadable_date_on_submit():
    from tests.test_workflow_service import _create_user, _setup_roles
    await _setup_roles()
    staff = await _create_user(email="date@test.com", role="admin")
    await workflows_config.set(_one_step_workflow(
        FieldConfig(name="target_email", type="email"), FieldConfig(name="start_date", type="date")))
    req = await create_request("w", staff.id, {"target_email": "a@test.com"}, actor=SYSTEM_ACTOR)
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        await submit_step(req.id, staff.id, "submit", data={"start_date": "5/2/2027"}, actor_user=staff)


# 2. Dates: readable format, end after start


async def test_a_contract_cannot_end_before_it_starts(user: UiUser):
    widgets, submitted = await _form(user, "/_dates", [
        FieldConfig(name="start_date", type="date"), FieldConfig(name="end_date", type="date")])
    widgets["start_date"].set_value("2027-02-05")
    widgets["end_date"].set_value("2026-01-01")
    user.find(t("submit")).click()
    await asyncio.sleep(0.1)
    assert submitted == []
    assert widgets["end_date"].error


async def test_a_date_field_says_which_format_it_takes(user: UiUser):
    widgets, _ = await _form(user, "/_date_hint", [FieldConfig(name="start_date", type="date")])
    assert "YYYY-MM-DD" in widgets["start_date"].props["hint"]


async def test_a_help_text_does_not_hide_the_date_format(user: UiUser):
    widgets, _ = await _form(user, "/_date_help", [FieldConfig(name="start_date", type="date", help="First day")])
    assert "First day" in widgets["start_date"].props["hint"]
    assert "YYYY-MM-DD" in widgets["start_date"].props["hint"]


# 3. Request cards work with the keyboard


async def test_a_request_card_opens_with_the_keyboard(user: UiUser):
    from not_dot_net.frontend.new_request import render
    await workflows_config.set(_one_step_workflow(FieldConfig(name="target_email", type="email", label="Who")))

    @ui.page("/_keyboard")
    async def page():
        await render(ADMIN)

    await user.open("/_keyboard")
    opener = next(iter(user.find(marker="open-request-w").elements))
    assert opener.props["tabindex"] == "0" and opener.props["role"] == "button"
    assert opener.props["aria-expanded"] == "false"
    user.find(marker="open-request-w").trigger("keydown.enter")
    await user.should_see("Who")
    assert opener.props["aria-expanded"] == "true"


# 4. A message survives the page change that follows it


async def _two_waiting_requests():
    from tests.test_next_pending import _vpn_waiting_for_approval
    from tests.test_workflow_service import _create_user, _setup_roles
    await _setup_roles()
    staff = await _create_user(email="flash-staff@test.com", role="staff")
    return [await _vpn_waiting_for_approval(staff, name) for name in ("Fatima", "Aisha")]


async def _approve_first(user: UiUser, email: str):
    first, second = await _two_waiting_requests()
    await _log_in(user, email, superuser=True)
    await user.open(f"/workflow/request/{first.id}")
    user.find(t("approve")).click()
    return first, second


async def test_after_approving_the_next_page_says_what_was_done(user: UiUser):
    _, second = await _approve_first(user, "flash-1@test.com")
    await _until(lambda: user.back_history[-1] == f"/workflow/request/{second.id}")
    await _until(lambda: any("Fatima" in m and "approved" in m and "Aisha" in m for m in user.notify.messages))


async def test_the_message_shows_once(user: UiUser):
    from not_dot_net.frontend.leaving import leave_to, show_message_left

    @ui.page("/_leave")
    def leave():
        ui.button("go", on_click=lambda: leave_to("/_arrive", "All done"))

    @ui.page("/_arrive")
    def arrive():
        show_message_left()

    await user.open("/_leave")
    user.find("go").click()
    await _until(lambda: "All done" in user.notify.messages)
    user.notify.messages.clear()
    await user.open("/_arrive")
    await asyncio.sleep(0.05)
    assert user.notify.messages == []


def test_no_page_notifies_and_then_leaves():
    """ui.notify dies with the page: a message followed by a navigation is never read."""
    lost = re.compile(r"ui\.notify\([^\n]*\n(?:[^\n]*\n)?\s*ui\.navigate\.to\(")
    guilty = [p.name for p in (ROOT / "frontend").glob("*.py") if lost.search(p.read_text())]
    assert guilty == []


# 5. The address follows the tab


def _pushed(user: UiUser, monkeypatch) -> list[str]:
    from nicegui.functions.navigate import History
    pushed: list[str] = []
    monkeypatch.setattr(History, "push", lambda self, url: pushed.append(url))
    return pushed


async def test_changing_tab_changes_the_address_and_back_returns(user: UiUser, monkeypatch):
    pushed = _pushed(user, monkeypatch)
    await _log_in(user, "url@test.com", superuser=False)
    await user.open("/?tab=people")
    tabs = next(iter(user.find(kind=ui.tabs).elements))
    tabs.set_value("services")
    await _until(lambda: pushed == ["/?tab=services"])

    from not_dot_net.frontend.shell import HISTORY_EVENT
    with user.client:
        listener = next(e for e in user.client.layout._event_listeners.values() if e.type == HISTORY_EVENT)
        user.client.layout._handle_event({"listener_id": listener.id, "args": "people"})
    await _until(lambda: tabs.value == "people")
    await asyncio.sleep(0.05)
    assert pushed == ["/?tab=services"], "going back must not add a new history entry"


async def test_the_title_keeps_the_page_name_next_to_the_waiting_count(user: UiUser):
    await _two_waiting_requests()
    await _log_in(user, "count@test.com", superuser=True)
    await user.open("/?tab=people")
    await _until(lambda: user.client.title == f"(2) {t('people')} – {t('app_name')}")


async def test_no_link_hides_inside_a_person_card_button(user: UiUser):
    """24: a link inside a role=button is invisible to screen readers."""
    from not_dot_net.frontend.directory import _person_card
    person = await _person(full_name="Ada", phone="+33 1 69 33 59 00")

    @ui.page("/_card")
    def page():
        _person_card(person, ADMIN, {"details": {}, "toggles": {}, "expanded_id": None})

    await user.open("/_card")
    await user.should_see("+33 1 69 33 59 00")
    header = next(iter(user.find(marker="person-card-header").elements))
    assert not [e for e in header.descendants() if isinstance(e, ui.link)]


# 6. Leaving a half-filled form asks first


async def test_typing_in_a_form_arms_the_leave_warning(user: UiUser):
    scripts: list[str] = []
    user.javascript_rules[re.compile(r"(?s).*ndnUnsaved.*")] = lambda m: scripts.append(m.group(0))
    widgets, _ = await _form(user, "/_guard", [FieldConfig(name="x", type="text", label="X")])
    await _until(lambda: any("beforeunload" in s for s in scripts))
    assert not any("ndnUnsaved = true" in s for s in scripts)
    widgets["x"].set_value("typed")
    await _until(lambda: any("ndnUnsaved = true" in s for s in scripts))


# 7. A missing document is marked where it is missing


async def test_a_missing_document_is_marked_at_its_box(user: UiUser):
    async def upload(_name, _event):
        pass

    _, submitted = await _form(user, "/_missing_doc", [
        FieldConfig(name="id_doc", type="file", label="Passport", required=True),
        FieldConfig(name="rib", type="file", label="Bank details"),
    ], on_file_upload=upload)
    await user.should_not_see(marker="upload-error-id_doc")
    user.find(t("submit")).click()
    await user.should_see(marker="upload-error-id_doc")
    await user.should_not_see(marker="upload-error-rib")
    assert submitted == []


async def test_each_upload_box_carries_its_documents_name(user: UiUser):
    async def upload(_name, _event):
        pass

    await _form(user, "/_named_docs", [FieldConfig(name="id_doc", type="file", label="Passport")],
                on_file_upload=upload)
    box = next(iter(user.find(marker="upload-id_doc").elements))
    assert box.props["role"] == "group" and "Passport" in box.props["aria-label"]


# 8. Contrast (WCAG 1.4.3: 4.5 to 1)


def _luminance(color: str) -> float:
    channels = [int(color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("background", ["#f8f9fa", "#f8dede"])  # boxes, overdue cards
def test_every_theme_colour_reads_as_text_and_under_white_text(background):
    from not_dot_net.frontend.theme import COLORS, LINK_COLOR
    background = _luminance(background)
    for name, color in {**COLORS, "link": LINK_COLOR}.items():
        assert (background + 0.05) / (_luminance(color) + 0.05) >= 4.5, name


def test_no_text_uses_a_grey_too_pale_to_read():
    pale = re.compile(r"text-gr[ea]y(?:-[1-6]00|-[1-7])?(?![-\w])|text-gray-400|text_color=\"grey\"")
    found = [f"{p.name}: {m.group(0)}" for p in ROOT.rglob("*.py") for m in pale.finditer(p.read_text())
             if m.group(0) not in ("text-gray-500", "text-gray-600")]
    assert found == []


def test_no_badge_uses_the_pale_orange():
    pale = re.compile(r"color=\"?orange\"?[\s,)']|\"orange\",?$", re.M)
    found = [p.name for p in (ROOT / "frontend").glob("*.py")
             if p.name != "audit_log.py" and pale.search(p.read_text())]  # there "orange" names a severity
    assert found == []


# 9. The employment period dialog


async def _person(**values) -> DbUser:
    person = DbUser(id=uuid.uuid4(), email=f"{uuid.uuid4().hex[:8]}@test.com", hashed_password="x",
                    role="", is_active=True, **values)
    async with session_scope() as session:
        session.add(person)
        await session.commit()
        await session.refresh(person)
    return person


async def test_the_period_dialog_marks_what_is_missing(user: UiUser):
    from not_dot_net.frontend.directory import _tenure_add_dialog
    person = await _person(full_name="Ada")

    @ui.page("/_period")
    async def page():
        await _tenure_add_dialog(person, ADMIN, lambda: None)

    await user.open("/_period")
    selects = user.find(kind=ui.select).elements
    assert all("w-full" in s.classes for s in selects)
    user.find(t("save")).click()
    await asyncio.sleep(0.1)
    marked = {s.props["label"] for s in selects if s.error}
    assert marked == {t("status"), t("employer")}


# 11. Rejecting needs a comment, and the field says so


async def test_the_comment_field_says_rejecting_needs_it(user: UiUser):
    from tests.test_approval_reject import _open_approval
    await _open_approval(user, "/_comment", [])
    comment = next(iter(user.find(marker="comment").elements))
    assert "reject" in comment.props["label"].lower()
    user.find(marker="reject").click()
    await _until(lambda: comment.error)


# 12. The floor plan without a mouse


async def test_every_place_of_the_plan_is_also_in_a_list(user: UiUser, monkeypatch, tmp_path):
    from not_dot_net.backend import floorplan_service
    from not_dot_net.backend.floorplan_models import FloorPlan, MapPoint
    from not_dot_net.frontend import floorplan
    async with session_scope() as session:
        plan = FloorPlan(name="Plan", image_path="p.jpg", width_px=100, height_px=100)
        session.add(plan)
        await session.flush()
        session.add(MapPoint(floor_plan_id=plan.id, label="Room 101", kind="room", x=5, y=5))
        await session.commit()

    async def there(_id):
        return True

    monkeypatch.setattr(floorplan, "floor_plan_image_exists", there)

    @ui.page("/_places")
    async def page():
        floorplan.render(ADMIN)

    await user.open("/_places")
    await user.should_see(t("floorplan_places"))
    await user.should_see(marker="place")
    user.find(marker="place").click()
    await user.should_see(kind=ui.dialog)


# 13. Language, titles, headings


async def test_the_page_states_its_language_and_its_title(user: UiUser):
    await _log_in(user, "lang@test.com", superuser=False)
    await user.open("/?tab=people")
    assert 'documentElement.lang = "en"' in user.client.head_html
    assert user.client.title == f"{t('people')} – {t('app_name')}"
    next(iter(user.find(kind=ui.tabs).elements)).set_value("services")
    await _until(lambda: user.client.title == f"{t('services')} – {t('app_name')}")


async def test_every_place_starts_with_a_real_title(user: UiUser):
    """13 and 22: same heading, same place, on each tab."""
    from not_dot_net.frontend.shell import DESTINATIONS
    await _log_in(user, "titles@test.com", superuser=True)
    for d in DESTINATIONS:
        await user.open(f"/?tab={d.key}")
        titles = [e for e in (await _panel(user, d.key)).descendants() if "page-title" in e._markers]
        assert [e.text for e in titles] == [t(d.label_key)]
        assert titles[0].props["role"] == "heading" and titles[0].props["aria-level"] == "1"


def test_every_big_text_is_a_heading():
    bare = re.compile(r"ui\.label\([^\n]*\)\.classes\([^\n]*text-h[1-6](?![^\n]*text-white)")
    found = [f"{p.name}: {m.group(0)[:80]}" for p in (ROOT / "frontend").glob("*.py")
             if p.name != "theme.py" for m in bare.finditer(p.read_text())]
    assert found == []


# 14. The edit dialog names the person


async def test_the_edit_dialog_names_the_person(user: UiUser):
    from not_dot_net.frontend.directory import _render_edit
    person = await _person(full_name="Ada Lovelace")

    @ui.page("/_edit")
    async def page():
        await _render_edit(ui.column(), person, ADMIN, {})

    await user.open("/_edit")
    await user.should_see("Edit Ada Lovelace")


# 15. Error pages


async def test_an_unknown_address_gets_our_page(user: UiUser):
    await user.open("/login")
    response = await user.http_client.get("/no-such-page")
    assert response.status_code == 404
    assert t("page_not_found") in response.text
    assert t("back_to_dashboard") in response.text
    assert "HTTPException" not in response.text


async def test_a_crash_gets_our_page_without_the_technical_text(user: UiUser, caplog):
    @ui.page("/_crash")
    def page():
        raise RuntimeError("SELECT secret FROM table")

    await user.open("/login")
    response = await user.http_client.get("/_crash")
    assert response.status_code == 500
    assert "SELECT secret" not in response.text
    assert t("error_page_title") in response.text
    caplog.clear()


# 16. French


async def test_french_has_no_english_leftovers(user: UiUser):
    from not_dot_net.frontend.i18n import labelled
    from not_dot_net.frontend.workflow_step import render_urgency_badge

    @ui.page("/_fr")
    def page():
        app.storage.user["locale"] = "fr"
        render_urgency_badge(3)
        ui.label(labelled("Statut", "PostDoc"))

    await user.open("/_fr")
    await user.should_see("3 j")
    await user.should_see("Statut\u00a0: PostDoc")


def test_english_puts_no_space_before_a_colon():
    from not_dot_net.frontend.i18n import labelled
    assert labelled("Status", "PostDoc") == "Status: PostDoc"


def test_no_sentence_hedges_its_plural():
    hedged = [k for texts in TRANSLATIONS.values() for k, v in texts.items() if re.search(r"\((?:s|es|e)\)", v)]
    assert hedged == []


def test_every_email_event_has_a_french_name():
    from not_dot_net.backend.email_templates import EMAIL_EVENTS
    for ev in EMAIL_EVENTS:
        assert f"mail_event_{ev.key}" in TRANSLATIONS["fr"], ev.key
        assert f"mail_group_{ev.group.lower()}" in TRANSLATIONS["fr"], ev.group


# 17. One "New request" on the dashboard


async def test_new_request_is_offered_once(user: UiUser):
    await _log_in(user, "once@test.com", superuser=True)
    await user.open("/")
    await user.should_see(t("quick_find_person"))
    await user.should_see(kind=ui.button, content=t("new_request"))
    assert len(user.find(kind=ui.button, content=t("new_request")).elements) == 1


# 18-19. Bookings


async def _resource(name="Laptop-1"):
    from not_dot_net.backend.booking_service import create_resource
    return await create_resource(name=name, resource_type="laptop", actor=SYSTEM_ACTOR)


async def test_a_booking_marks_the_missing_system_and_notes_no_software(user: UiUser):
    from not_dot_net.frontend.bookings import _render_resource_detail
    res = await _resource()
    booker = await _person(full_name="Ada", is_superuser=True)

    @ui.page("/_book")
    async def page():
        await _render_resource_detail(ui.column(), res, booker, False)

    await user.open("/_book")
    await user.should_not_see(marker="os-missing")
    user.find(marker="book").click()
    await user.should_see(marker="os-missing")

    next(iter(user.find(marker="os-choice").elements)).set_value("Windows")
    await user.should_not_see(marker="os-missing")
    await user.should_see(t("no_software_note"))
    user.find(marker="book").click()
    await user.should_see(t("booking_created"))


async def test_no_equipment_is_not_called_no_bookings(user: UiUser):
    from not_dot_net.frontend.bookings import render

    @ui.page("/_no_equipment")
    def page():
        render(ADMIN)

    await user.open("/_no_equipment")
    await user.should_see(t("no_equipment"))
    await user.should_not_see(t("no_bookings"))


async def test_a_filter_with_no_match_says_so(user: UiUser):
    from not_dot_net.frontend.bookings import _render_resource_list
    res = await _resource("Laptop-2")
    today = date.today()

    @ui.page("/_no_match")
    async def page():
        await _render_resource_list(
            ui.column(), ui.column(), [res], ADMIN, True,
            {"from": str(today), "to": str(today + timedelta(days=1))}, type_filter="desktop")

    await user.open("/_no_match")
    await user.should_see(t("no_equipment_match"))


# 20. An unset filter reads "All"


async def test_unset_filters_read_all(user: UiUser):
    from not_dot_net.frontend import audit_log

    @ui.page("/_audit_filters")
    def page():
        audit_log.render()

    await user.open("/_audit_filters")
    await user.should_see(t("category"))
    category = next(s for s in user.find(kind=ui.select).elements if s.props["label"] == t("category"))
    assert category.options[category.value] == t("all")
    assert "clearable" not in category.props


async def test_unset_request_filters_read_all(user: UiUser):
    await _two_waiting_requests()
    await _log_in(user, "filters@test.com", superuser=True)
    await user.open("/")
    await user.should_see(t("workflow_type"))
    panel = await _panel(user, "dashboard")

    def dashboard_filters():
        return [e for e in panel.descendants() if isinstance(e, ui.select) and "" in e.options]

    await _until(lambda: len(dashboard_filters()) == 2)
    filters = dashboard_filters()
    for select in filters:
        assert select.options[select.value] == t("all") and "clearable" not in select.props


# 21. The floor plan on a phone


async def test_the_plan_frame_has_the_plans_shape(user: UiUser):
    from not_dot_net.frontend.floorplan_leaflet import FloorPlanLeaflet

    @ui.page("/_frame")
    def page():
        FloorPlanLeaflet(image_url="/x", width_px=1600, height_px=900).mark("plan")

    await user.open("/_frame")
    style = next(iter(user.find(marker="plan").elements)).style
    assert style["aspect-ratio"] == "1600 / 900" and "height" not in style


# 23. A failed login keeps the username (and where the person was going)


async def test_a_failed_login_keeps_the_username(user: UiUser):
    await user.open("/login")
    failed = await user.http_client.post(
        "/auth/login", data={"username": "ada\"<b>", "password": "wrong", "redirect_to": "/?tab=people"},
        follow_redirects=False)
    assert "ada" not in failed.headers["location"], "addresses end up in logs"
    page = await user.http_client.get(failed.headers["location"])
    assert "ada" in page.text and "ada\"<b>" not in page.text
    assert "/?tab=people" in page.text.replace("\\u0026", "&")
