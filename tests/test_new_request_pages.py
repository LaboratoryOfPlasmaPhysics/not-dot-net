"""New request: a page of tiles, then one page per form (asked on 2026-12-22)."""

import asyncio
import uuid

from nicegui import ui
from nicegui.testing import User as UiUser
from sqlalchemy import select

from not_dot_net.backend.db import User as DbUser, session_scope
from not_dot_net.backend.default_workflows import default_workflow_translations, default_workflows
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.backend.workflow_config import WorkflowsConfig, config_texts, workflows_config
from not_dot_net.backend.workflow_service import create_request, list_all_requests
from not_dot_net.config import FieldConfig, WorkflowConfig, WorkflowStepConfig
from not_dot_net.frontend.i18n import t
from tests.test_navigation import _log_in
from tests.test_ux_review_2026_12_22 import ADMIN, _until


def _trip(**kw) -> WorkflowConfig:
    return WorkflowConfig(label="Trip", steps=[
        WorkflowStepConfig(key="ask", label="Ask", type="form", assignee="requester", actions=["submit"], fields=[
            FieldConfig(name="destination", type="text", label="Destination", required=True),
            FieldConfig(name="departure_date", type="date", label="Leaving on"),
        ]),
        WorkflowStepConfig(key="check", label="Boss check", type="approval",
                           assignee_permission="approve_workflows", actions=["approve"]),
    ], **kw)


async def _only_trip(**kw) -> None:
    await workflows_config.set(WorkflowsConfig(workflows={"trip": _trip(**kw)}))


async def _account(email: str) -> DbUser:
    async with session_scope() as session:
        return (await session.scalars(select(DbUser).where(DbUser.email == email))).one()


async def _logged_in(user: UiUser, email: str, *, superuser: bool = True) -> DbUser:
    await _log_in(user, email, superuser=superuser)
    return await _account(email)


def _field(user: UiUser, label: str):
    return next(iter(user.find(label, kind=ui.input).elements))


# The page of tiles


async def test_a_tile_says_what_the_request_is_for_and_links_to_its_form(user: UiUser):
    from not_dot_net.frontend.new_request import render
    await _only_trip(description="A work trip.", icon="flight_takeoff")

    @ui.page("/_tiles")
    async def page():
        await render(ADMIN)

    await user.open("/_tiles")
    await user.should_see("A work trip.")
    tile = next(iter(user.find(marker="request-tile-trip").elements))
    assert isinstance(tile, ui.link)  # Tab, Enter, middle click and "copy link" come with it
    assert tile.props["href"] == "/workflow/new/trip"
    icons = [e for e in tile.descendants() if isinstance(e, ui.icon)]
    assert [i.props["name"] for i in icons] == ["flight_takeoff"]


async def test_a_tile_without_icon_or_sentence_still_shows(user: UiUser):
    from not_dot_net.frontend.new_request import render
    await _only_trip()

    @ui.page("/_plain_tile")
    async def page():
        await render(ADMIN)

    await user.open("/_plain_tile")
    await user.should_see("Trip")


# The page of one form


async def test_the_form_page_shows_one_form_its_steps_and_the_way_back(user: UiUser):
    await _only_trip(description="A work trip.")
    await _logged_in(user, "one@test.com")
    await user.open("/workflow/new/trip")
    await user.should_see("Destination")
    await user.should_see("Boss check")
    await user.should_see("A work trip.")
    await user.should_see(t("all_request_types"))
    assert user.client.title == f"Trip – {t('app_name')}"


async def test_a_visitor_logs_in_then_lands_on_the_form(user: UiUser):
    await _only_trip()
    await user.open("/workflow/new/trip")
    await _until(lambda: user.back_history[-1] == "/login?redirect_to=%2Fworkflow%2Fnew%2Ftrip")


async def test_someone_who_may_not_create_requests_is_told_so(user: UiUser):
    await _only_trip()
    await _logged_in(user, "norights@test.com", superuser=False)
    await user.open("/workflow/new/trip")
    await user.should_see(t("permission_denied"))
    await user.should_not_see("Destination")


async def test_an_unknown_or_empty_request_type_is_not_found(user: UiUser):
    await workflows_config.set(WorkflowsConfig(workflows={"empty": WorkflowConfig(label="Empty", steps=[])}))
    await _logged_in(user, "unknown@test.com")
    for key in ("nope", "empty"):
        await user.open(f"/workflow/new/{key}")
        await user.should_see(t("page_not_found"))


async def test_sending_opens_the_request_and_says_what_comes_next(user: UiUser):
    await _only_trip()
    await _logged_in(user, "send@test.com")
    await user.open("/workflow/new/trip")
    user.find("Destination", kind=ui.input).type("Kyoto")
    user.find(t("submit")).click()
    await _until(lambda: user.back_history[-1].startswith("/workflow/request/"))
    [req] = await list_all_requests(actor=SYSTEM_ACTOR)
    assert user.back_history[-1] == f"/workflow/request/{req.id}"
    await _until(lambda: t("request_created_next", step="Boss check") in user.notify.messages)


async def test_a_refused_request_keeps_the_form(user: UiUser, monkeypatch, caplog):
    from not_dot_net.frontend import new_request
    await _only_trip()
    await _logged_in(user, "refused@test.com")

    async def refuse(*args, **kw):
        raise RuntimeError("database gone")

    monkeypatch.setattr(new_request, "_create_and_submit_request", refuse)
    await user.open("/workflow/new/trip")
    user.find("Destination", kind=ui.input).type("Kyoto")
    user.find(t("submit")).click()
    await _until(lambda: t("request_creation_failed") in user.notify.messages)
    assert _field(user, "Destination").value == "Kyoto"
    caplog.clear()  # the failure is logged on purpose; the user fixture refuses logged errors


# Duplicate


async def test_duplicating_fills_the_form_but_not_the_dates(user: UiUser):
    await _only_trip()
    me = await _logged_in(user, "copy@test.com")
    req = await create_request("trip", me.id, {"destination": "Kyoto", "departure_date": "2027-02-05"}, actor=me)
    await user.open(f"/workflow/request/{req.id}")
    user.find(t("clone_request")).click()
    await _until(lambda: user.back_history[-1] == f"/workflow/new/trip?copy={req.id}")
    await user.should_see("Destination")
    assert _field(user, "Destination").value == "Kyoto"
    assert not _field(user, "Leaving on").value


async def test_nobody_copies_the_request_of_someone_else(user: UiUser):
    """The address carries the request's id: it must not become a way to read it."""
    await _only_trip()
    owner = await _person_row("owner@test.com")
    req = await create_request("trip", owner.id, {"destination": "Secret place"}, actor=SYSTEM_ACTOR)
    await _logged_in(user, "nosy@test.com")
    for copy in (req.id, uuid.uuid4(), "garbage"):
        await user.open(f"/workflow/new/trip?copy={copy}")
        await user.should_see("Destination")
        assert not _field(user, "Destination").value


async def _person_row(email: str) -> DbUser:
    async with session_scope() as session:
        person = DbUser(id=uuid.uuid4(), email=email, hashed_password="x", is_active=True, role="")
        session.add(person)
        await session.commit()
        await session.refresh(person)
        return person


# Sentences and icons, in both languages, also for settings saved before they existed


def test_every_default_request_has_an_icon_and_a_sentence_in_french():
    french = default_workflow_translations()["fr"]
    for key, wf in default_workflows().items():
        assert wf.icon and wf.description, key
        assert wf.description in french, key


def _saved_before_tiles() -> dict:
    saved = WorkflowsConfig().model_dump(mode="json")
    for wf in saved["workflows"].values():
        del wf["description"], wf["icon"]
    for sentence in [wf.description for wf in default_workflows().values()]:
        del saved["translations"]["fr"][sentence]
    return saved


def test_settings_saved_before_get_the_sentences_and_their_french():
    saved = _saved_before_tiles()
    cfg = WorkflowsConfig.model_validate(saved)
    default = default_workflows()["visitor"]
    assert (cfg.workflows["visitor"].icon, cfg.workflows["visitor"].description) == (default.icon, default.description)
    assert cfg.localized("fr").workflows["visitor"].description != default.description
    assert "description" not in saved["workflows"]["visitor"]  # the cached settings are not touched


def test_a_sentence_removed_by_an_admin_stays_removed():
    saved = WorkflowsConfig().model_dump(mode="json")
    saved["workflows"]["visitor"]["description"] = ""
    assert WorkflowsConfig.model_validate(saved).workflows["visitor"].description == ""


def test_the_lab_own_request_types_load_without_a_sentence():
    cfg = WorkflowsConfig.model_validate({"workflows": {"trip": {"label": "Trip", "steps": []}}})
    assert cfg.workflows["trip"].description == ""


def test_the_sentences_are_offered_for_translation():
    texts = config_texts(WorkflowsConfig())
    assert default_workflows()["visitor"].description in texts
    assert "" not in config_texts(WorkflowsConfig(workflows={"trip": _trip()}))


async def test_the_editor_sets_the_sentence_and_the_icon(user: UiUser):
    from not_dot_net.frontend.workflow_editor import WorkflowEditorDialog
    await _only_trip()
    opened = {}

    @ui.page("/_editor")
    async def page():
        opened["dialog"] = await WorkflowEditorDialog.create(ADMIN)
        opened["dialog"].select("trip")

    await user.open("/_editor")
    await asyncio.sleep(0.05)
    _field(user, t("wf_description")).set_value("A work trip.")
    _field(user, t("wf_icon")).set_value("flight")
    trip = opened["dialog"].working_copy.workflows["trip"]
    assert (trip.description, trip.icon) == ("A work trip.", "flight")
