"""The newcomer's token page says who is asking and what happens (review
2026-12-14, UX-3, UX-6, UX-7, UX-15, UX-19).

It is the first thing a foreign newcomer sees of the lab: a bare page asking
for ID and bank details, with no lab name, looked like phishing."""

import uuid
from datetime import datetime, timedelta, timezone

from nicegui import ui
from nicegui.testing import User

from not_dot_net.backend.db import session_scope
from not_dot_net.backend.workflow_config import WorkflowsConfig, workflows_config
from not_dot_net.backend.workflow_models import WorkflowRequest
from not_dot_net.backend.workflow_service import hash_token
from not_dot_net.config import FieldConfig, WorkflowConfig, WorkflowStepConfig
from not_dot_net.frontend.i18n import t
from tests.token_helpers import accept_any_code


def test_the_address_is_masked():
    from not_dot_net.frontend.workflow_token import mask_email
    assert mask_email("jdoe@caltech.edu") == "j•••@caltech.edu"
    assert mask_email("") == ""


async def _token_request(fields=None, partial_save=False) -> str:
    await workflows_config.set(WorkflowsConfig(workflows={
        "onboard": WorkflowConfig(label="Onboarding", steps=[
            WorkflowStepConfig(key="info", type="form", assignee="target_person",
                               partial_save=partial_save,
                               fields=fields or [FieldConfig(name="phone", type="text", label="Phone")],
                               actions=["submit"]),
        ]),
    }))
    tok = str(uuid.uuid4())
    async with session_scope() as s:
        s.add(WorkflowRequest(type="onboard", current_step="info", target_email="jdoe@caltech.edu",
                              token=hash_token(tok),
                              token_expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1)))
        await s.commit()
    return tok


async def test_the_first_screen_names_the_lab_and_where_the_code_goes(user: User):
    tok = await _token_request()
    await user.open(f"/workflow/token/{tok}")
    await user.should_see(t("app_name"))
    await user.should_see("j•••@caltech.edu")
    await user.should_not_see("jdoe@caltech.edu")


async def test_the_page_offers_the_language_switch(user: User):
    tok = await _token_request()
    await user.open(f"/workflow/token/{tok}")
    assert user.find(kind=ui.toggle).elements


async def test_the_code_mail_names_the_lab_and_comes_from_the_templates(user: User, monkeypatch):
    import not_dot_net.frontend.workflow_token as wt
    sent = []

    async def capture(to, subject, body):
        sent.append((to, subject, body))

    monkeypatch.setattr(wt, "send_mail", capture)
    tok = await _token_request()
    await user.open(f"/workflow/token/{tok}")
    user.find(t("send_code")).click()
    await user.should_see(t("verification_code"))

    (to, subject, body), = sent
    assert to == "jdoe@caltech.edu"
    assert t("app_name") in subject or "LPP" in subject
    assert "LPP" in body


async def test_enter_checks_the_code_and_the_input_suits_phones(user: User, monkeypatch):
    import not_dot_net.frontend.workflow_token as wt

    async def yes(*_a, **_k):
        return True

    async def no(*_a, **_k):
        return False

    monkeypatch.setattr(wt, "has_valid_code", yes)
    monkeypatch.setattr(wt, "is_locked_out", no)
    monkeypatch.setattr(wt, "verify_code", accept_any_code)
    tok = await _token_request()
    await user.open(f"/workflow/token/{tok}")

    code = user.find(kind=ui.input).elements.pop()
    assert code.props.get("inputmode") == "numeric"
    assert code.props.get("autocomplete") == "one-time-code"
    code.value = "123456"
    user.find(kind=ui.input).trigger("keydown.enter")
    await user.should_see("Phone")


async def test_the_end_screen_says_what_happens_next(user: User, monkeypatch):
    import not_dot_net.frontend.workflow_token as wt

    async def yes(*_a, **_k):
        return True

    async def no(*_a, **_k):
        return False

    async def submitted(*_a, **_k):
        return None

    monkeypatch.setattr(wt, "has_valid_code", yes)
    monkeypatch.setattr(wt, "is_locked_out", no)
    monkeypatch.setattr(wt, "verify_code", accept_any_code)
    monkeypatch.setattr(wt, "submit_step", submitted)
    tok = await _token_request()
    await user.open(f"/workflow/token/{tok}")
    user.find(t("verify")).click()
    await user.should_see("Phone")
    user.find(t("submit")).click()
    await user.should_see(t("token_done_title"))
    await user.should_see(t("token_done_help"))


async def test_progress_counts_in_words_and_follows_typing(user: User):
    """It printed a raw "0.5" and stayed put after typing."""
    from not_dot_net.frontend.workflow_step import render_step_form
    step = WorkflowStepConfig(key="s", type="form", partial_save=True, fields=[
        FieldConfig(name="phone", type="text", label="Phone", required=True),
        FieldConfig(name="office", type="text", label="Office", required=True),
    ])

    @ui.page("/_progress")
    async def _page():
        async def noop(_data):
            return None
        await render_step_form(step, {}, on_submit=noop, files={})

    await user.open("/_progress")
    await user.should_see(t("required_progress", done=0, total=2))
    assert all(not p.props.get("show-value") for p in user.find(kind=ui.linear_progress).elements)

    phone = next(e for e in user.find(kind=ui.input).elements if e.props.get("label", "").startswith("Phone"))
    phone.value = "4019"
    await user.should_see(t("required_progress", done=1, total=2))


async def test_the_map_waits_behind_a_button(user: User):
    """A 450 px map in a phone form traps one-finger scrolling."""
    from not_dot_net.frontend.workflow_step import render_step_form
    step = WorkflowStepConfig(key="s", type="form", fields=[
        FieldConfig(name="address", type="location", label="Address"),
    ])

    @ui.page("/_map")
    async def _page():
        async def noop(_data):
            return None
        await render_step_form(step, {}, on_submit=noop, files={})

    await user.open("/_map")
    expansion = user.find(kind=ui.expansion).elements.pop()
    assert expansion.value is False
    assert user.find(kind=ui.leaflet).elements


async def test_uploads_say_what_they_take(user: User):
    from not_dot_net.frontend.workflow_step import render_step_form
    step = WorkflowStepConfig(key="s", type="form", fields=[
        FieldConfig(name="id_card", type="file", label="ID card"),
    ])

    @ui.page("/_upload")
    async def _page():
        async def noop(_data):
            return None

        async def upload(_name, _e):
            return None
        await render_step_form(step, {}, on_submit=noop, files={}, on_file_upload=upload, max_upload_size_mb=10)

    await user.open("/_upload")
    await user.should_see("10")
    await user.should_see("PDF")
