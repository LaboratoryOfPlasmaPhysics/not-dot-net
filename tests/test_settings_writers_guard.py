"""Settings writers check who is writing, at write time (review 2026-12-14).

SEC-5: the field-definition, vocabulary and email-template saves trusted the
tab that rendered them, so a demoted admin's open tab could still write.
SEC-2: mail, org and the email templates decide where token links and codes
go, so like LDAP they are superuser-only; switching a field's encryption off
is too, since it moves ID and bank files out of `access_personal_data`.
"""

import pytest

from not_dot_net.backend.email_templates import EmailTemplate, MailTemplatesConfig, save_mail_templates
from not_dot_net.backend.field_definitions import (
    FieldDefinition, delete_field_definition, save_field_definition,
)
from not_dot_net.backend.permissions import SYSTEM_ACTOR, check_settings_access
from not_dot_net.frontend.vocabularies_editor import delete_vocabulary, save_vocabulary
from not_dot_net.backend.vocabularies import StoredVocabulary
from tests.test_workflow_service import _create_user, _setup_roles


@pytest.fixture
async def staff():
    await _setup_roles()
    return await _create_user(email="staff-guard@test.com", role="staff")


@pytest.fixture
async def settings_admin():
    await _setup_roles()
    return await _create_user(email="settings-guard@test.com", role="admin")


async def test_field_definitions_need_manage_settings(staff):
    with pytest.raises(PermissionError):
        await save_field_definition(FieldDefinition(key="job", type="text"), actor=staff)
    await save_field_definition(FieldDefinition(key="job", type="text"), actor=SYSTEM_ACTOR)
    with pytest.raises(PermissionError):
        await delete_field_definition("job", actor=staff)


async def test_vocabularies_need_manage_settings(staff):
    with pytest.raises(PermissionError):
        await save_vocabulary(StoredVocabulary(key="v", label={"en": "V"}), actor=staff)
    with pytest.raises(PermissionError):
        await delete_vocabulary("v", actor=staff)


@pytest.mark.parametrize("prefix", ["ldap", "mail", "org", "mail_templates"])
async def test_link_routing_sections_are_superuser_only(settings_admin, prefix):
    with pytest.raises(PermissionError):
        await check_settings_access(settings_admin, prefix)
    await check_settings_access(SYSTEM_ACTOR, prefix)


async def test_other_sections_stay_open_to_settings_admins(settings_admin):
    await check_settings_access(settings_admin, "bookings")


async def test_email_templates_are_superuser_only(settings_admin):
    cfg = MailTemplatesConfig(overrides={"token_link": EmailTemplate(subject="s", body="b")})
    with pytest.raises(PermissionError):
        await save_mail_templates(cfg, actor=settings_admin)
    await save_mail_templates(cfg, actor=SYSTEM_ACTOR)


async def test_switching_encryption_off_is_superuser_only(settings_admin):
    await save_field_definition(FieldDefinition(key="id_doc", type="file", encrypted=True), actor=SYSTEM_ACTOR)

    with pytest.raises(PermissionError):
        await save_field_definition(FieldDefinition(key="id_doc", type="file", encrypted=False),
                                    actor=settings_admin)
    await save_field_definition(FieldDefinition(key="id_doc", type="file", encrypted=True, label="ID"),
                                actor=settings_admin)


async def test_a_workflow_edit_that_drops_encryption_is_detected():
    from not_dot_net.backend.field_definitions import encryption_dropped
    from not_dot_net.backend.workflow_config import workflows_config
    stored = await workflows_config.get()
    edited = stored.model_copy(deep=True)
    step = next(s for s in edited.workflows["onboarding"].steps if s.key == "newcomer_info")
    id_doc = next(f for f in step.fields if getattr(f, "name", None) == "id_document")

    assert not await encryption_dropped(stored, edited)
    id_doc.encrypted = False
    assert await encryption_dropped(stored, edited)


async def test_renaming_an_encrypted_field_to_a_plain_one_is_dropping_encryption():
    """Removing `id_document` and adding a plain `id_document2` stores the same
    files in clear: any encrypted field that disappears needs a superuser."""
    from not_dot_net.backend.field_definitions import encryption_dropped
    from not_dot_net.backend.workflow_config import workflows_config
    from not_dot_net.config import FieldConfig
    stored = await workflows_config.get()
    edited = stored.model_copy(deep=True)
    step = next(s for s in edited.workflows["onboarding"].steps if s.key == "newcomer_info")
    step.fields = [f for f in step.fields if getattr(f, "name", None) != "id_document"]
    step.fields.append(FieldConfig(name="id_document2", type="file", label="ID"))

    assert await encryption_dropped(stored, edited)


async def test_adding_a_plain_field_is_not_dropping_encryption():
    from not_dot_net.backend.field_definitions import encryption_dropped
    from not_dot_net.backend.workflow_config import workflows_config
    from not_dot_net.config import FieldConfig
    stored = await workflows_config.get()
    edited = stored.model_copy(deep=True)
    step = next(s for s in edited.workflows["onboarding"].steps if s.key == "newcomer_info")
    step.fields.append(FieldConfig(name="invitation", type="file", label="Invitation"))

    assert not await encryption_dropped(stored, edited)


async def test_a_demoted_superuser_cannot_delete_requests(settings_admin):
    """The flag on the tab's User object is stale; the row is the truth."""
    from not_dot_net.backend.workflow_service import delete_request
    import uuid
    settings_admin.is_superuser = True  # what the open tab still believes

    with pytest.raises(PermissionError):
        await delete_request(uuid.uuid4(), settings_admin)


async def test_personnel_import_is_superuser_only(settings_admin):
    from not_dot_net.backend.personnel_import import import_personnel
    settings_admin.is_superuser = True

    with pytest.raises(PermissionError):
        await import_personnel([], actor=settings_admin)
    await import_personnel([], actor=SYSTEM_ACTOR)


@pytest.fixture
async def settings_only():
    """manage_settings without manage_users: may move pages, not HR history."""
    from not_dot_net.backend.roles import RoleDefinition, roles_config
    await _setup_roles()
    cfg = await roles_config.get()
    cfg.roles["settings_only"] = RoleDefinition(label="Settings", permissions=["manage_settings"])
    await roles_config.set(cfg)
    return await _create_user(email="settings-only@test.com", role="settings_only")


async def test_the_export_needs_manage_settings(staff):
    """SEC-10: export_all checked nothing itself."""
    from not_dot_net.backend.data_io import export_all
    with pytest.raises(PermissionError):
        await export_all(actor=staff)


async def test_the_export_leaves_tenures_out_without_manage_users(settings_only):
    """SEC-7: tenures need manage_users everywhere else."""
    from not_dot_net.backend.data_io import export_all
    data = await export_all(actor=settings_only)
    assert "tenures" not in data
    assert "tenures" in await export_all(actor=SYSTEM_ACTOR)


async def test_importing_tenures_needs_manage_users(settings_only):
    from not_dot_net.backend.data_io import import_all
    await import_all({"pages": []}, actor=settings_only)
    with pytest.raises(PermissionError):
        await import_all({"tenures": []}, actor=settings_only)


async def test_reading_an_encrypted_file_needs_access_personal_data(staff):
    """SEC-10: only the page checked; the next caller of read_encrypted inherited nothing."""
    from not_dot_net.backend.encrypted_storage import read_encrypted, store_encrypted
    enc = await store_encrypted(b"%PDF-1.4 id", "id.pdf", "application/pdf", None)
    with pytest.raises(PermissionError):
        await read_encrypted(enc.id, actor=staff)
    data, _name, _ctype = await read_encrypted(enc.id, actor=SYSTEM_ACTOR)
    assert data == b"%PDF-1.4 id"
