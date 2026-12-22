"""S4 of docs/ux-review-2026-12-22-settings.md, everywhere in Settings: nothing typed is lost in silence."""

import re

import pytest
from nicegui import ui
from nicegui.testing import User as UiUser

from not_dot_net.backend.field_definitions import FieldDefinition, FieldDefinitionsConfig, field_definitions_config
from not_dot_net.backend.roles import RoleDefinition, RolesConfig, roles_config
from not_dot_net.backend.vocabularies import (
    StoredVocabulary, VocabulariesConfig, VocabularyTerm, vocabularies_config,
)
from not_dot_net.config import ServiceEntry, ServicesConfig, services_config
from not_dot_net.frontend.i18n import t
from tests.test_ux_backlog_2026_12_22 import _one, _settings, _until


@pytest.fixture
def scripts(user: UiUser) -> list[str]:
    seen: list[str] = []
    user.javascript_rules[re.compile(r"(?s).*ndnUnsavedForms.*")] = lambda m: seen.append(m.group(0))
    return seen


async def test_a_note_beside_save_says_there_are_unsaved_changes(user: UiUser):
    await _settings(user, "/_note", "bookings")
    await user.should_not_see(t("unsaved_changes"))
    _one(user, marker="max_booking_days").value = 12
    await user.should_see(t("unsaved_changes"))
    user.find(marker="form-save").click()
    await user.should_see(t("settings_saved"))
    await user.should_not_see(t("unsaved_changes"))


async def _two_roles(user: UiUser, path: str) -> None:
    await roles_config.set(RolesConfig(roles={"a": RoleDefinition(label="Alpha"), "b": RoleDefinition(label="Beta")}))
    await _settings(user, path, "roles")
    await user.should_see(marker="a-manage_pages")


async def test_ticking_a_permission_is_guarded_until_saved(user: UiUser, scripts):
    await _two_roles(user, "/_role")
    _one(user, marker="a-manage_pages").value = True
    await _until(lambda: any('.add("role-a")' in s for s in scripts))
    await user.should_see(t("unsaved_changes"))
    user.find(marker="a-save").click()
    await user.should_see(t("settings_saved"))
    await _until(lambda: 'delete("role-a")' in scripts[-1])
    assert (await roles_config.get()).roles["a"].permissions == ["manage_pages"]


async def test_adding_a_role_keeps_the_ticks_not_yet_saved(user: UiUser):
    await _two_roles(user, "/_role_keep")
    _one(user, marker="a-manage_pages").value = True
    _one(user, marker="role-name").value = "Gamma"
    user.find(marker="role-add").click()
    await user.should_see(marker="gamma-save")
    assert _one(user, marker="a-manage_pages").value is True
    await user.should_see(t("unsaved_changes"))
    assert (await roles_config.get()).roles["a"].permissions == []


async def _lists_fields_services() -> None:
    await vocabularies_config.set(VocabulariesConfig(vocabularies={"colours": StoredVocabulary(
        key="colours", label={"en": "Colours"}, terms=[VocabularyTerm(code="red", labels={})])}))
    await field_definitions_config.set(FieldDefinitionsConfig(
        definitions={"size": FieldDefinition(key="size", type="text", label="Size")}))
    await services_config.set(ServicesConfig(services=[ServiceEntry(name="Cloud", url="https://c.fr")]))


@pytest.mark.parametrize("section, opener, typed, form", [
    ("vocabularies", "vocab-edit-colours", "term-code-0", "vocabulary"),
    ("field_definitions", "field-edit-size", "field-label", "field-definition"),
    ("services", "service-edit-0", "service-name", "service"),
])
async def test_an_edit_window_is_not_lost_by_a_stray_click(user: UiUser, scripts, section, opener, typed, form):
    await _lists_fields_services()
    await _settings(user, f"/_win_{section}", section)
    await user.should_see(marker=opener)
    user.find(marker=opener).click()
    await user.should_see(marker=typed)
    dialog = _one(user, marker=typed)
    while not isinstance(dialog, ui.dialog):
        dialog = dialog.parent_slot.parent
    assert dialog.props.get("persistent")
    _one(user, marker=typed).value = "changed"
    await _until(lambda: any(f'.add("{form}")' in s for s in scripts))
    dialog.close()
    await _until(lambda: f'delete("{form}")' in scripts[-1])


async def test_moving_a_term_counts_as_a_change(user: UiUser, scripts):
    await _lists_fields_services()
    await _settings(user, "/_term", "vocabularies")
    user.find(marker="vocab-edit-colours").click()
    await user.should_see(marker="term-add")
    user.find(marker="term-add").click()
    await _until(lambda: any('.add("vocabulary")' in s for s in scripts))
