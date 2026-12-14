"""Workflow texts in the reader's language (review 2026-12-14, UX-4).

Workflow, step and document names were one plain string each: a French
reader saw "Newcomer information" and "Bank details (RIB)".
"""

import pytest

from not_dot_net.backend.workflow_config import WorkflowsConfig


@pytest.fixture
async def admin_user():
    from types import SimpleNamespace
    return SimpleNamespace(id="00000000-0000-0000-0000-000000000001", email="admin@test",
                           is_superuser=True, is_active=True, role="admin")


def test_french_readers_get_french_names():
    fr = WorkflowsConfig().localized("fr")
    onboarding = fr.workflows["onboarding"]
    assert onboarding.label == "Arrivée"
    assert [s.label for s in onboarding.steps][:2] == ["Lancement", "Informations de la personne qui arrive"]
    assert "RIB (relevé d'identité bancaire)" in onboarding.document_instructions["PhD"]


def test_keys_and_logic_are_untouched():
    cfg = WorkflowsConfig()
    fr = cfg.localized("fr")
    assert fr.workflows.keys() == cfg.workflows.keys()
    assert [s.key for s in fr.workflows["onboarding"].steps] == [s.key for s in cfg.workflows["onboarding"].steps]
    assert cfg.workflows["onboarding"].label == "Onboarding"  # a copy, not an edit


def test_english_and_unknown_texts_stay_as_written():
    cfg = WorkflowsConfig()
    assert cfg.localized("en").workflows["onboarding"].label == "Onboarding"
    assert cfg.localized("de").workflows["onboarding"].label == "Onboarding"


def test_a_config_stored_before_translations_gets_the_built_in_ones():
    stored = WorkflowsConfig().model_dump()
    del stored["translations"]
    assert WorkflowsConfig.model_validate(stored).localized("fr").workflows["onboarding"].label == "Arrivée"


def test_the_admin_can_name_things_their_way():
    cfg = WorkflowsConfig()
    cfg.translations["fr"]["Onboarding"] = "Accueil"
    assert cfg.localized("fr").workflows["onboarding"].label == "Accueil"


def test_an_unlabelled_step_is_translated_by_its_shown_name():
    cfg = WorkflowsConfig()
    step = cfg.workflows["onboarding"].steps[0]
    step.label = ""
    cfg.translations["fr"]["Initiation"] = "Lancement"
    assert cfg.localized("fr").workflows["onboarding"].steps[0].label == "Lancement"


async def test_the_new_request_page_names_workflows_in_french(user):
    import uuid
    from nicegui import app, ui
    from not_dot_net.backend.db import User, session_scope
    from not_dot_net.frontend.new_request import render
    async with session_scope() as session:
        admin = User(id=uuid.uuid4(), email="fr-reader@test.com", hashed_password="x",
                     is_active=True, is_superuser=True)
        session.add(admin)
        await session.commit()
        await session.refresh(admin)

    @ui.page("/_new_fr")
    async def page():
        app.storage.user["locale"] = "fr"
        await render(admin)

    await user.open("/_new_fr")
    await user.should_see("Arrivée")
    await user.should_see("Accès VPN")


def test_every_shown_name_is_offered_for_translation_once():
    from not_dot_net.backend.workflow_config import config_texts
    texts = config_texts(WorkflowsConfig())
    assert {"Onboarding", "Newcomer information", "Bank details (RIB)"} <= set(texts)
    assert len(texts) == len(set(texts))


async def test_the_editor_saves_a_translation_and_an_empty_one_removes_it(user, admin_user):
    from nicegui import ui
    from not_dot_net.backend.workflow_config import workflows_config
    from not_dot_net.frontend.i18n import t
    from not_dot_net.frontend.workflow_editor import WorkflowEditorDialog
    captured = {}

    @ui.page("/_we_tr")
    async def page():
        captured["dlg"] = await WorkflowEditorDialog.create(admin_user)

    await user.open("/_we_tr")
    dlg = captured["dlg"]
    dlg.set_translation("fr", "Onboarding", "Accueil")
    dlg.set_translation("fr", "Photo", "")
    assert dlg.is_dirty()
    with user.client.layout:
        await dlg.save()
    saved = await workflows_config.get()
    assert saved.localized("fr").workflows["onboarding"].label == "Accueil"
    assert "Photo" not in saved.translations["fr"]

    dlg.dialog.open()
    user.find(marker="workflow-translations").click()
    await user.should_see(t("workflow_translations_help"))
