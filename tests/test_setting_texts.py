"""Settings say what each field is, in the reader's language (review 2026-12-14,
UX-12): labels were Python names ("Smtp host", "Urgency fresh days") and the
digest days a list of numbers (0 = Monday)."""

import uuid

import pytest
from nicegui import app, ui
from nicegui.testing import User as UiUser

from not_dot_net.backend.app_config import get_registry
from not_dot_net.backend.db import User, session_scope
from not_dot_net.frontend.admin_settings import _render_form
from not_dot_net.frontend.setting_texts import SETTING_TEXTS

FORM_SECTIONS = ["ad_account", "bookings", "dashboard", "files", "ldap", "mail", "org"]


def _fields():
    import not_dot_net.app  # noqa: F401  (registers every section)
    return [(prefix, name, info) for prefix in FORM_SECTIONS
            for name, info in get_registry()[prefix].schema.model_fields.items()]


@pytest.mark.parametrize("prefix, name, info", _fields(), ids=lambda v: v if isinstance(v, str) else "")
def test_every_field_has_a_label_and_help_in_both_languages(prefix, name, info):
    key = f"{prefix}.{name}"
    assert key in SETTING_TEXTS["fr"], key
    assert key in SETTING_TEXTS["en"] or info.title, key
    label_fr, help_fr = SETTING_TEXTS["fr"][key]
    assert label_fr and help_fr


def test_no_text_for_a_field_that_is_gone():
    known = {f"{p}.{n}" for p, n, _ in _fields()}
    assert set(SETTING_TEXTS["fr"]) - known == set()
    assert set(SETTING_TEXTS["en"]) - known == set()


async def _admin() -> User:
    async with session_scope() as session:
        root = User(id=uuid.uuid4(), email=f"st-{uuid.uuid4().hex[:6]}@test.com", hashed_password="x",
                    is_active=True, is_superuser=True)
        session.add(root)
        await session.commit()
        await session.refresh(root)
    return root


async def test_a_french_admin_reads_french_labels_and_help(user: UiUser):
    from not_dot_net.backend.mail import mail_config
    root = await _admin()

    @ui.page("/_st_fr")
    async def page():
        app.storage.user["locale"] = "fr"
        await _render_form("mail", mail_config, await mail_config.get(), root)

    await user.open("/_st_fr")
    label, help_text = SETTING_TEXTS["fr"]["mail.smtp_host"]
    await user.should_see(label)
    await user.should_see(help_text)


async def test_digest_days_are_picked_by_name_and_saved_as_numbers(user: UiUser):
    from not_dot_net.config import dashboard_config
    from not_dot_net.frontend.i18n import t
    root = await _admin()

    @ui.page("/_st_days")
    async def page():
        await _render_form("dashboard", dashboard_config, await dashboard_config.get(), root)

    await user.open("/_st_days")
    picker = next(iter(user.find(marker="digest_weekdays").elements))
    assert picker.options[0] == t("weekday_0")
    picker.set_value([0, 4])
    user.find(marker="form-save").click()
    await user.should_see(t("settings_saved"))
    assert (await dashboard_config.get()).digest_weekdays == [0, 4]
