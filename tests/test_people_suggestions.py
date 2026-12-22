"""Fields naming a lab member suggest people from the directory as you type."""

from nicegui import ui
from nicegui.testing import User

from not_dot_net.backend.db import User as DbUser, session_scope
from not_dot_net.backend.default_workflows import default_workflows
from not_dot_net.config import FieldConfig, WorkflowStepConfig
from not_dot_net.frontend.workflow_step import render_step_form


async def _people():
    async with session_scope() as session:
        session.add_all([
            DbUser(email="jean.dupont@lab.fr", full_name="Jean Dupont", hashed_password="x", role=""),
            DbUser(email="no.name@lab.fr", full_name=None, hashed_password="x", role=""),
        ])
        await session.commit()


async def _form(user: User, *fields: FieldConfig, assignee: str = "requester") -> dict:
    step = WorkflowStepConfig(key="s", type="form", assignee=assignee, fields=list(fields), actions=["submit"])
    rendered = {}

    @ui.page("/_people_form")
    async def _page():
        async def submit(_data):
            return None
        rendered.update(await render_step_form(step, {}, on_submit=submit))

    await user.open("/_people_form")
    return rendered


async def test_a_name_field_suggests_full_names_and_an_email_field_emails(user: User):
    await _people()
    rendered = await _form(
        user,
        FieldConfig(name="pi", type="text", label="pi", suggest_people=True),
        FieldConfig(name="mail", type="email", label="mail", suggest_people=True),
        FieldConfig(name="plain", type="text", label="plain"),
    )

    assert rendered["pi"].props["_autocomplete"] == ["Jean Dupont"]
    assert rendered["mail"].props["_autocomplete"] == ["jean.dupont@lab.fr", "no.name@lab.fr"]
    assert rendered["plain"].props["_autocomplete"] == []


def test_the_default_forms_suggest_people_where_a_lab_member_goes():
    flagged = {
        (key, f.name)
        for key, wf in default_workflows().items()
        for step in wf.steps for f in step.fields
        if getattr(f, "suggest_people", False)
    }
    assert {
        ("vpn_access", "target_name"), ("vpn_access", "target_email"),
        ("onboarding", "contact_email"), ("funding_project", "principal_investigator"),
    } <= flagged


async def test_the_newcomer_form_never_gets_the_staff_list(user: User):
    """That form is on the internet: the switch must do nothing there."""
    await _people()
    rendered = await _form(
        user,
        FieldConfig(name="supervisor", type="text", label="supervisor", suggest_people=True),
        FieldConfig(name="mail", type="email", label="mail", suggest_people=True),
        assignee="target_person",
    )

    assert rendered["supervisor"].props["_autocomplete"] == []
    assert rendered["mail"].props["_autocomplete"] == []
