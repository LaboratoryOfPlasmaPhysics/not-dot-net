"""A field can explain itself (review 2026-12-14, UX-14): "Contact email" didn't
say the newcomer gets the link; a secretary may type her own address."""

from nicegui import ui
from nicegui.testing import User

from not_dot_net.config import FieldConfig, WorkflowStepConfig
from not_dot_net.frontend.i18n import t


async def test_a_field_shows_its_help_under_the_input(user: User):
    from not_dot_net.frontend.workflow_step import render_step_form
    step = WorkflowStepConfig(key="s", type="form", fields=[
        FieldConfig(name="contact_email", type="email", label="contact_email", help="contact_email_help"),
        FieldConfig(name="room", type="text", label="Room", help="Plain text from the editor"),
    ])

    @ui.page("/_help")
    async def _page():
        async def noop(_data):
            return None
        await render_step_form(step, {}, on_submit=noop, files={})

    await user.open("/_help")
    hints = {e.props.get("hint") for e in user.find(kind=ui.input).elements}
    assert t("contact_email_help") in hints
    assert "Plain text from the editor" in hints


def test_the_onboarding_email_field_says_who_gets_the_link():
    from not_dot_net.backend.default_workflows import default_workflows
    onboarding = default_workflows()["onboarding"]
    field = next(f for f in onboarding.steps[0].fields if getattr(f, "name", None) == "contact_email")
    assert field.help == "contact_email_help"
    assert "newcomer" in t("contact_email").lower()
