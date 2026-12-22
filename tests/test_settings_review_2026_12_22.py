"""Reproducers for docs/ux-review-2026-12-22-settings.md (IDs S.. and U..)."""

import asyncio
import uuid
from datetime import datetime

import pytest
from nicegui import ui
from nicegui.testing import User as UiUser

from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.email_templates import (
    DEFAULT_TEMPLATES, EmailTemplate, MailTemplatesConfig, mail_templates_config,
)
from not_dot_net.backend.field_definitions import (
    FieldDefinition, FieldDefinitionsConfig, field_definitions_config,
)
from not_dot_net.backend.mail import MailConfig, mail_config
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.backend.vocabularies import StoredVocabulary, VocabulariesConfig, vocabularies_config
from not_dot_net.backend.workflow_config import WorkflowsConfig, workflows_config
from not_dot_net.config import (
    BookingsConfig, DashboardConfig, FieldConfig, WorkflowConfig, WorkflowStepConfig, bookings_config, dashboard_config,
)
from not_dot_net.frontend.admin_settings import _render_form
from not_dot_net.frontend.i18n import t


async def _until(condition, seconds: float = 2):
    for _ in range(int(seconds / 0.02)):
        if condition():
            return
        await asyncio.sleep(0.02)
    assert condition()


async def _root() -> User:
    async with session_scope() as session:
        root = User(email=f"root-{uuid.uuid4().hex[:8]}@test.com", hashed_password="x",
                    is_active=True, is_superuser=True, full_name="Root")
        session.add(root)
        await session.commit()
        await session.refresh(root)
    return root


def _one(user: UiUser, **find):
    return next(iter(user.find(**find).elements))


def _in_open_dialog(user: UiUser, label: str) -> ui.button:
    return next(b for d in user.find(kind=ui.dialog).elements if d.value
                for b in d.descendants() if isinstance(b, ui.button) and b.text == label)


async def _open_form(user: UiUser, path: str, prefix: str, section):
    root = await _root()

    @ui.page(path)
    async def page():
        await _render_form(prefix, section, await section.get(), root)

    await user.open(path)


async def _reset(user: UiUser):
    user.find(marker="settings-reset").click()
    await _until(lambda: any(d.value for d in user.find(kind=ui.dialog).elements))
    dialog = next(d for d in user.find(kind=ui.dialog).elements if d.value)
    with user.client.layout:
        await dialog.confirm()


# --- S1: the form shows the defaults after a reset ---

async def test_reset_shows_the_default_values(user: UiUser):
    await dashboard_config.set(DashboardConfig(urgency_aging_days=99, digest_weekdays=[2, 3]))
    await _open_form(user, "/_s1", "dashboard", dashboard_config)
    await _reset(user)
    assert _one(user, marker="urgency_aging_days").value == DashboardConfig().urgency_aging_days
    assert _one(user, marker="digest_weekdays").value == DashboardConfig().digest_weekdays
    user.find(marker="form-save").click()
    await user.should_see(t("settings_saved"))
    assert await dashboard_config.get() == DashboardConfig()


async def test_reset_shows_the_default_lists(user: UiUser):
    await bookings_config.set(BookingsConfig(os_choices=["Plan9"], software_tags={"Plan9": ["acme"]},
                                             reminder_lead_days=[30]))
    await _open_form(user, "/_s1b", "bookings", bookings_config)
    await _reset(user)
    user.find(marker="form-save").click()
    await user.should_see(t("settings_saved"))
    assert await bookings_config.get() == BookingsConfig()


async def test_saving_twice_keeps_the_new_password(user: UiUser):
    """The second save, password left blank, put back the one read at page load."""
    await mail_config.set(MailConfig(smtp_password="old"))
    await _open_form(user, "/_s1c", "mail", mail_config)
    password = _one(user, kind=ui.input, marker="smtp_password")
    password.value = "new"
    user.find(marker="form-save").click()
    await _until(lambda: password.value == "")
    user.find(marker="form-save").click()
    await asyncio.sleep(0.2)
    assert (await mail_config.get()).smtp_password == "new"


# --- S2: a list in use can't be deleted ---

def _workflow(options_key: str) -> WorkflowsConfig:
    return WorkflowsConfig(workflows={"visit": WorkflowConfig(label="Visit", steps=[
        WorkflowStepConfig(key="ask", type="form", fields=[
            FieldConfig(name="where", type="select", options_key=options_key)])])})


async def _store(*keys: str):
    await vocabularies_config.set(VocabulariesConfig(vocabularies={
        k: StoredVocabulary(key=k, label={"en": k.title()}) for k in keys}))


async def test_a_list_used_by_a_form_is_kept():
    from not_dot_net.backend.vocabulary_usage import VocabularyInUse, delete_vocabulary
    await _store("rooms", "spare")
    await workflows_config.set(_workflow("rooms"))
    with pytest.raises(VocabularyInUse) as refused:
        await delete_vocabulary("rooms", actor=SYSTEM_ACTOR)
    assert refused.value.forms == ["Visit"]
    await delete_vocabulary("spare", actor=SYSTEM_ACTOR)
    assert set((await vocabularies_config.get()).vocabularies) == {"rooms"}


async def test_a_list_used_by_a_field_definition_is_kept():
    from not_dot_net.backend.vocabulary_usage import VocabularyInUse, delete_vocabulary
    await _store("rooms")
    await field_definitions_config.set(FieldDefinitionsConfig(definitions={
        "room": FieldDefinition(key="room", type="select", label="Room", options_key="rooms")}))
    with pytest.raises(VocabularyInUse):
        await delete_vocabulary("rooms", actor=SYSTEM_ACTOR)


@pytest.mark.parametrize("key", ["teams", "sites", "employers", "employment_statuses"])
async def test_a_list_the_app_itself_reads_is_kept(key):
    from not_dot_net.backend.vocabulary_usage import VocabularyInUse, delete_vocabulary
    await _store(key)
    await workflows_config.set(WorkflowsConfig(workflows={}))
    with pytest.raises(VocabularyInUse) as refused:
        await delete_vocabulary(key, actor=SYSTEM_ACTOR)
    assert refused.value.by_app


async def test_the_refusal_names_the_forms(user: UiUser):
    from not_dot_net.frontend.vocabularies_editor import render
    root = await _root()
    await _store("rooms")
    await workflows_config.set(_workflow("rooms"))

    @ui.page("/_s2")
    async def page():
        await render(root)

    await user.open("/_s2")
    user.find(marker="vocab-delete-rooms").click()
    await _until(lambda: any(d.value for d in user.find(kind=ui.dialog).elements))
    user.find(marker="vocab-delete-confirm").click()
    await user.should_see("Visit")
    assert "rooms" in (await vocabularies_config.get()).vocabularies


# --- S3: resetting an email asks first ---

@pytest.mark.parametrize("what, read", [
    ("approve", lambda cfg: cfg.overrides.get("approve")),
    ("layout", lambda cfg: cfg.layout),
])
async def test_resetting_an_email_asks_first(user: UiUser, what, read):
    from not_dot_net.frontend.admin_email_templates import render
    root = await _root()
    key = what if what in DEFAULT_TEMPLATES else next(iter(DEFAULT_TEMPLATES))
    mine = EmailTemplate(subject="Mine", body="<p>mine</p>")
    await mail_templates_config.set(MailTemplatesConfig(overrides={key: mine}, layout="<b>{{ body }}</b>"))
    before = await mail_templates_config.get()
    path = f"/_s3_{what}"

    @ui.page(path)
    async def page():
        await render(root)

    await user.open(path)
    marker = "layout-reset" if what == "layout" else f"{key}-reset"
    user.find(marker=marker).click()
    await _until(lambda: any(d.value for d in user.find(kind=ui.dialog).elements))
    assert await mail_templates_config.get() == before
    dialog = next(d for d in user.find(kind=ui.dialog).elements if d.value)
    with user.client.layout:
        await dialog.confirm()
    after = await mail_templates_config.get()
    assert after != before


# --- S7: the outbox is drawn once ---

async def test_the_outbox_shows_each_mail_once(user: UiUser):
    from not_dot_net.backend.mail_outbox import MailOutbox
    from not_dot_net.frontend.admin_mail import render_mail_outbox
    async with session_scope() as session:
        session.add(MailOutbox(to_address="someone@test.com", subject="Hello", body_html="x",
                               next_attempt_at=datetime(2030, 1, 1)))
        await session.commit()

    @ui.page("/_s7")
    async def page():
        await render_mail_outbox()

    await user.open("/_s7")
    await asyncio.sleep(0.3)
    assert len(user.find(kind=ui.table).elements) == 1


# --- U1: accents don't matter when looking for someone ---

async def test_people_are_found_without_accents(user: UiUser):
    from not_dot_net.frontend.directory import render
    root = await _root()
    async with session_scope() as session:
        session.add(User(email="hm@test.com", hashed_password="x", is_active=True, full_name="Hélène Moreau"))
        await session.commit()

    @ui.page("/_u1")
    async def page():
        render(root)

    await user.open("/_u1")
    await user.should_see("Hélène Moreau")
    search = _one(user, kind=ui.input)
    for typed in ("helene moreau", "HÉLÈNE"):
        search.value = typed
        await user.should_see("Hélène Moreau")
        await user.should_not_see("Root")


# --- S4, S5, S6, S10: the Settings menu ---

async def _open_settings(user: UiUser, path: str, person: User, section: str | None = None):
    from not_dot_net.frontend.admin_settings import render

    @ui.page(path)
    async def page():
        await render(person, section)

    await user.open(path)


def _open_section(user: UiUser) -> str:
    return _one(user, marker="settings-picker").value


async def test_a_link_opens_its_section(user: UiUser):
    await _open_settings(user, "/_s6", await _root(), "org")
    assert _open_section(user) == "org"
    await user.should_see(marker="base_url")


async def test_an_unknown_section_opens_the_first(user: UiUser):
    await _open_settings(user, "/_s6b", await _root(), "nope")
    assert _open_section(user) == "workflows"


async def test_the_menu_opens_a_section_and_keeps_what_was_typed(user: UiUser):
    await _open_settings(user, "/_s5", await _root(), "org")
    _one(user, marker="app_name").value = "Half typed"
    user.find(marker="settings-files").click()
    await user.should_see(marker="profile_photo_max_size_mb")
    await user.should_not_see(marker="app_name")
    user.find(marker="settings-org").click()
    await user.should_see(marker="app_name")
    assert _one(user, marker="app_name").value == "Half typed"


async def test_searching_a_field_finds_its_section(user: UiUser):
    await _open_settings(user, "/_s5b", await _root())
    _one(user, marker="settings-search").value = "smtp server"
    await user.should_see(marker="settings-mail")
    await user.should_not_see(marker="settings-files")
    _one(user, marker="settings-search").value = "zzzz"
    await user.should_see(t("settings_no_match"))


async def test_without_the_right_a_section_is_locked_and_the_rest_works(user: UiUser):
    """Settings rights without the roles right used to refuse the whole page."""
    from not_dot_net.backend.roles import RoleDefinition, RolesConfig, roles_config
    await roles_config.set(RolesConfig(roles={"it": RoleDefinition(label="IT", permissions=["manage_settings"])}))
    async with session_scope() as session:
        person = User(email="it@test.com", hashed_password="x", is_active=True, role="it")
        session.add(person)
        await session.commit()
        await session.refresh(person)
    await _open_settings(user, "/_s10", person)
    assert _open_section(user) == "workflows"
    for locked, says in (("roles", "settings_locked"), ("mail", "superuser_only_section")):
        user.find(marker=f"settings-{locked}").click()
        await user.should_see(kind=ui.label, content=t(says))
    await user.should_not_see(marker="smtp_host")


async def test_every_section_opens(user: UiUser):
    from not_dot_net.frontend.admin_settings import _settings_groups
    await _open_settings(user, "/_s5c", await _root())
    for _, members in _settings_groups():
        for section in members:
            user.find(marker=f"settings-{section.key}").click()
            await _until(lambda: _open_section(user) == section.key)
            await user.should_see(t(section.title_key))


async def test_a_changed_setting_is_guarded_until_saved(user: UiUser):
    import re
    scripts = []
    user.javascript_rules[re.compile(r"(?s).*ndnUnsavedForms.*")] = lambda m: scripts.append(m.group(0))
    await _open_form(user, "/_s4", "bookings", bookings_config)
    _one(user, marker="max_booking_days").value = 12
    await _until(lambda: any('.add("bookings")' in s for s in scripts))
    user.find(marker="form-save").click()
    await user.should_see(t("settings_saved"))
    await _until(lambda: 'delete("bookings")' in scripts[-1])
