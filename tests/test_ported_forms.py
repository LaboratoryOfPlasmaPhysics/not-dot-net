"""Request types ported from the old intranet's forms (2026-12-15): visitor,
external collaborator, gas-bottle purchase, new funding project.
Prod keeps its saved workflows; only missing ones are added."""

import uuid
from contextlib import asynccontextmanager

import pytest

from not_dot_net.backend.db import User, get_async_session
from not_dot_net.backend.default_workflows import (
    PORTED_FORMS,
    default_workflow_translations,
    default_workflows,
    with_missing_defaults,
)
from not_dot_net.backend.roles import RoleDefinition, roles_config
from not_dot_net.backend.workflow_config import WorkflowsConfig
from not_dot_net.backend.workflow_service import create_request, submit_step
from not_dot_net.config import is_field_visible
from not_dot_net.frontend.i18n import TRANSLATIONS

SAMPLE = {
    "visitor": {"last_name": "Doe", "first_name": "Jane", "nationality": "FR", "home_institution": "IRAP",
                "site": "palaiseau", "start_date": "2027-01-04", "end_date": "2027-01-15"},
    "external_collaborator": {"last_name": "Doe", "first_name": "Jane", "email": "jane@example.org",
                              "start_date": "2027-01-04", "end_date": "2027-12-31", "justification": "Joint paper"},
    "gas_bottle_purchase": {"gas_name": "Argon", "room": "01-1005", "funding_source": "anr"},
    "funding_project": {"call_name": "ANR AAPG 2027", "project_title": "Plasma waves",
                        "principal_investigator": "Jane Doe"},
}


async def _user(role: str) -> User:
    async with asynccontextmanager(get_async_session)() as session:
        user = User(id=uuid.uuid4(), email=f"{role}-{uuid.uuid4().hex[:6]}@test.dev", hashed_password="x", role=role)
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


@pytest.fixture
async def people():
    cfg = await roles_config.get()
    cfg.roles["staff"] = RoleDefinition(label="Staff", permissions=["create_workflows"])
    cfg.roles["admin"] = RoleDefinition(label="Admin", permissions=[
        "create_workflows", "approve_workflows", "access_personal_data"])
    await roles_config.set(cfg)
    return await _user("staff"), await _user("admin")


def test_the_four_ported_forms_are_default_workflows():
    assert set(PORTED_FORMS) == set(SAMPLE)
    assert set(PORTED_FORMS) <= set(default_workflows())


def test_no_stay_extension_type_onboarding_covers_it():
    """Onboarding's returning-person picker extends a stay and records the tenure;
    a separate form recorded nothing (removed 2026-12-16)."""
    assert "stay_extension" not in default_workflows()


@pytest.mark.parametrize("key", list(SAMPLE))
async def test_a_ported_request_goes_from_submit_to_completed(people, key):
    staff, admin = people
    req = await create_request(workflow_type=key, created_by=staff.id, data={}, actor=staff)
    req = await submit_step(req.id, staff.id, "submit", data=SAMPLE[key], actor_user=staff)
    assert req.status != "completed"
    req = await submit_step(req.id, admin.id, "approve", actor_user=admin)
    assert req.status == "completed"


def test_every_ported_label_is_translated_in_both_languages():
    wfs = default_workflows()
    labels = {f.label for key in PORTED_FORMS for step in wfs[key].steps for f in step.fields}
    for locale in ("en", "fr"):
        assert labels <= TRANSLATIONS[locale].keys(), (locale, labels - TRANSLATIONS[locale].keys())
    names = {wfs[k].label for k in PORTED_FORMS} | {s.label for k in PORTED_FORMS for s in wfs[k].steps}
    assert names <= default_workflow_translations()["fr"].keys()


def test_visitor_birth_details_only_for_a_restricted_area():
    [step] = [s for s in default_workflows()["visitor"].steps if s.key == "request"]
    birth = [f for f in step.fields if f.name in ("birth_date", "birth_place")]
    assert len(birth) == 2
    assert not any(is_field_visible(f, {"zrr": False}) for f in birth)
    assert all(is_field_visible(f, {"zrr": True}) for f in birth)


def test_missing_defaults_are_added_and_saved_ones_kept():
    saved = WorkflowsConfig(workflows={"vpn_access": default_workflows()["vpn_access"].model_copy(
        update={"label": "Remote access"})}, translations={"fr": {"Visitor": "Visiteur·se"}})
    merged, added = with_missing_defaults(saved)
    assert merged.workflows["vpn_access"].label == "Remote access"
    assert set(added) == set(default_workflows()) - {"vpn_access"}
    assert set(merged.workflows) == set(default_workflows())
    assert merged.translations["fr"]["Visitor"] == "Visiteur·se"  # a saved translation wins
    assert merged.translations["fr"]["Gas bottle purchase"] == "Achat de bouteille de gaz"


def test_nothing_missing_adds_nothing():
    full = WorkflowsConfig()
    merged, added = with_missing_defaults(full)
    assert added == [] and merged == full
