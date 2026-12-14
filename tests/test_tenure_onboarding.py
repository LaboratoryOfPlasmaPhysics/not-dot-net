from tests.token_helpers import unlocked
import pytest
import uuid
from contextlib import asynccontextmanager
from datetime import date

from not_dot_net.backend.db import User, get_async_session
from not_dot_net.backend.workflow_service import create_request, submit_step
from not_dot_net.backend.workflow_config import workflows_config
from not_dot_net.backend.roles import RoleDefinition, roles_config
from not_dot_net.backend.tenure_service import list_tenures


async def _create_user(email="staff@test.com", role="staff") -> User:
    get_session = asynccontextmanager(get_async_session)
    async with get_session() as session:
        user = User(id=uuid.uuid4(), email=email, hashed_password="x", role=role)
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


async def _setup_roles():
    cfg = await roles_config.get()
    cfg.roles["staff"] = RoleDefinition(label="Staff", permissions=["create_workflows"])
    cfg.roles["admin"] = RoleDefinition(
        label="Admin",
        permissions=[
            "create_workflows",
            "approve_workflows",
            "access_personal_data",
            "manage_users",
        ],
    )
    await roles_config.set(cfg)


async def test_onboarding_initiation_has_employer_field():
    cfg = await workflows_config.get()
    onboarding = cfg.workflows["onboarding"]
    initiation = onboarding.steps[0]
    field_names = [f.name for f in initiation.fields]
    assert "employer" in field_names
    employer_field = next(f for f in initiation.fields if f.name == "employer")
    assert employer_field.type == "select"
    assert employer_field.options_key == "employers"


async def test_onboarding_employer_stored_in_request_data():
    await _setup_roles()
    user = await _create_user()
    req = await create_request(
        workflow_type="onboarding",
        created_by=user.id,
        data={"contact_email": "new@test.com", "status": "PhD", "employer": "CNRS"},
        actor=user,
    )
    assert req.data["employer"] == "CNRS"


async def test_employers_vocabulary_has_cnrs():
    from not_dot_net.backend.vocabularies import (
        vocabularies_config,
        VocabulariesConfig,
        StoredVocabulary,
        VocabularyTerm,
        resolve_terms,
    )
    await vocabularies_config.set(VocabulariesConfig(vocabularies={
        "employers": StoredVocabulary(
            key="employers",
            label={"en": "Employers"},
            terms=[VocabularyTerm(code="CNRS", labels={"en": "CNRS"})],
        ),
    }))
    employers = [term.code for term in await resolve_terms("employers")]
    assert "CNRS" in employers


async def test_create_tenure_from_onboarding_direct():
    """Test _create_tenure_from_onboarding helper directly."""
    from not_dot_net.backend.workflow_service import _record_tenure
    from not_dot_net.config import TenureHookConfig
    from not_dot_net.backend.workflow_models import WorkflowRequest, RequestStatus

    user = await _create_user("newcomer@test.com")

    # Create a mock completed request with onboarding data
    from not_dot_net.backend.db import session_scope
    async with session_scope() as session:
        req = WorkflowRequest(
            type="onboarding",
            current_step="it_account_creation",
            status=RequestStatus.COMPLETED,
            data={"status": "PhD", "employer": "CNRS", "contact_email": "newcomer@test.com"},
            created_by=user.id,
        )
        session.add(req)
        await session.commit()
        await session.refresh(req)

    await _record_tenure(req, TenureHookConfig(), user.id)
    tenures = await list_tenures(user.id)
    assert len(tenures) == 1
    assert tenures[0].status == "PhD"
    assert tenures[0].employer == "CNRS"
    assert tenures[0].start_date == date.today()


async def test_create_tenure_from_onboarding_with_start_date():
    """Test that start_date from request data is used if present."""
    from not_dot_net.backend.workflow_service import _record_tenure
    from not_dot_net.config import TenureHookConfig
    from not_dot_net.backend.workflow_models import WorkflowRequest, RequestStatus

    user = await _create_user("newcomer2@test.com")

    from not_dot_net.backend.db import session_scope
    async with session_scope() as session:
        req = WorkflowRequest(
            type="onboarding",
            current_step="it_account_creation",
            status=RequestStatus.COMPLETED,
            data={"status": "Intern", "employer": "Polytechnique", "start_date": "2026-06-01"},
            created_by=user.id,
        )
        session.add(req)
        await session.commit()
        await session.refresh(req)

    await _record_tenure(req, TenureHookConfig(), user.id)
    tenures = await list_tenures(user.id)
    assert len(tenures) == 1
    assert tenures[0].start_date == date(2026, 6, 1)


async def test_onboarding_initiation_has_a_departure_date():
    cfg = await workflows_config.get()
    initiation = cfg.workflows["onboarding"].steps[0]
    end = next(f for f in initiation.fields if f.name == "end_date")
    assert end.type == "date"
    assert not end.required


async def test_tenure_keeps_the_departure_date():
    from not_dot_net.backend.workflow_service import _record_tenure
    from not_dot_net.config import TenureHookConfig
    from not_dot_net.backend.workflow_models import WorkflowRequest, RequestStatus
    from not_dot_net.backend.db import session_scope

    user = await _create_user("leaver@test.com")
    async with session_scope() as session:
        req = WorkflowRequest(
            type="onboarding", current_step="done", status=RequestStatus.COMPLETED,
            data={"status": "Intern", "employer": "CNRS",
                  "start_date": "2026-06-01", "end_date": "2026-08-31"},
            created_by=user.id,
        )
        session.add(req)
        await session.commit()
        await session.refresh(req)

    await _record_tenure(req, TenureHookConfig(), user.id)
    [tenure] = await list_tenures(user.id)
    assert tenure.end_date == date(2026, 8, 31)


async def test_create_tenure_skipped_without_employer():
    """No tenure created if employer is missing from request data."""
    from not_dot_net.backend.workflow_service import _record_tenure
    from not_dot_net.config import TenureHookConfig
    from not_dot_net.backend.workflow_models import WorkflowRequest, RequestStatus

    user = await _create_user("newcomer3@test.com")

    from not_dot_net.backend.db import session_scope
    async with session_scope() as session:
        req = WorkflowRequest(
            type="onboarding",
            current_step="it_account_creation",
            status=RequestStatus.COMPLETED,
            data={"status": "PhD"},
            created_by=user.id,
        )
        session.add(req)
        await session.commit()
        await session.refresh(req)

    await _record_tenure(req, TenureHookConfig(), user.id)
    tenures = await list_tenures(user.id)
    assert len(tenures) == 0


async def test_create_tenure_skipped_without_status():
    """No tenure created if status is missing from request data."""
    from not_dot_net.backend.workflow_service import _record_tenure
    from not_dot_net.config import TenureHookConfig
    from not_dot_net.backend.workflow_models import WorkflowRequest, RequestStatus

    user = await _create_user("newcomer4@test.com")

    from not_dot_net.backend.db import session_scope
    async with session_scope() as session:
        req = WorkflowRequest(
            type="onboarding",
            current_step="it_account_creation",
            status=RequestStatus.COMPLETED,
            data={"employer": "CNRS"},
            created_by=user.id,
        )
        session.add(req)
        await session.commit()
        await session.refresh(req)

    await _record_tenure(req, TenureHookConfig(), user.id)
    tenures = await list_tenures(user.id)
    assert len(tenures) == 0


async def test_create_tenure_from_onboarding_invalid_start_date_falls_back_to_today():
    """Invalid start_date is ignored instead of crashing tenure creation."""
    from not_dot_net.backend.workflow_service import _record_tenure
    from not_dot_net.config import TenureHookConfig
    from not_dot_net.backend.workflow_models import WorkflowRequest, RequestStatus

    user = await _create_user("newcomer5@test.com")

    from not_dot_net.backend.db import session_scope
    async with session_scope() as session:
        req = WorkflowRequest(
            type="onboarding",
            current_step="it_account_creation",
            status=RequestStatus.COMPLETED,
            data={"status": "PhD", "employer": "CNRS", "start_date": "not-a-date"},
            created_by=user.id,
        )
        session.add(req)
        await session.commit()
        await session.refresh(req)

    await _record_tenure(req, TenureHookConfig(), user.id)
    tenures = await list_tenures(user.id)
    assert len(tenures) == 1
    assert tenures[0].start_date == date.today()


async def test_onboarding_completion_creates_tenure_for_target_email_user(monkeypatch):
    await _setup_roles()
    initiator = await _create_user("initiator@test.com", role="staff")
    admin = await _create_user("admin@test.com", role="admin")
    target = await _create_user("target-newcomer@test.com", role="staff")

    # Monkeypatch AD primitives to bypass LDAP
    import not_dot_net.backend.workflow_ad_account as wa
    import not_dot_net.backend.workflow_service as ws
    monkeypatch.setattr(wa, "ldap_lookup_by_sam", lambda *a, **kw: None)
    monkeypatch.setattr(wa, "ldap_create_user",
                        lambda new_user, bu, bp, cfg, connect=None: f"CN={new_user.display_name},OU=Users,DC=x,DC=y")
    monkeypatch.setattr(wa, "ldap_add_to_groups", lambda *a, **kw: {})

    # Set up AD config
    from not_dot_net.backend.ad_account_config import ad_account_config
    ad_cfg = await ad_account_config.get()
    await ad_account_config.set(ad_cfg.model_copy(update={
        "users_ous": ["OU=Users,DC=x,DC=y"],
        "eligible_groups": [],
    }))

    req = await create_request(
        workflow_type="onboarding",
        created_by=initiator.id,
        data={
            "contact_email": target.email,
            "status": "PhD",
            "employer": "CNRS",
            "start_date": "2026-09-01",
        },
        actor=initiator,
    )
    req = await submit_step(req.id, initiator.id, "submit", data={}, actor_user=initiator)
    req = await submit_step(
        req.id,
        actor_id=None,
        action="submit",
        data={"first_name": "Marie", "last_name": "Curie"},
        actor_token=await unlocked(req),
    )
    req = await submit_step(req.id, admin.id, "approve", data={}, actor_user=admin)
    req = await submit_step(
        req.id, admin.id, "complete",
        data={
            "first_name": "Marie", "last_name": "Curie",
            "sam_account": "mcurie", "ou_dn": "OU=Users,DC=x,DC=y",
            "mail": "marie.curie@example.com", "home_directory": "/home/mcurie",
            "groups": [],
        },
        actor_user=admin,
        ad_creds=("admin", "password"),
    )

    assert req.status == "completed"
    tenures = await list_tenures(target.id)
    assert len(tenures) == 1
    assert tenures[0].status == "PhD"
    assert tenures[0].employer == "CNRS"
    assert tenures[0].start_date == date(2026, 9, 1)


async def test_onboarding_completion_uses_returning_user_id_for_tenure_target(monkeypatch):
    await _setup_roles()
    initiator = await _create_user("initiator-returning@test.com", role="staff")
    admin = await _create_user("admin-returning@test.com", role="admin")
    returning_user = await _create_user("returning@test.com", role="staff")

    # Monkeypatch AD primitives to bypass LDAP
    import not_dot_net.backend.workflow_ad_account as wa
    import not_dot_net.backend.workflow_service as ws
    monkeypatch.setattr(wa, "ldap_lookup_by_sam", lambda *a, **kw: None)
    monkeypatch.setattr(wa, "ldap_create_user",
                        lambda new_user, bu, bp, cfg, connect=None: f"CN={new_user.display_name},OU=Users,DC=x,DC=y")
    monkeypatch.setattr(wa, "ldap_add_to_groups", lambda *a, **kw: {})

    # Set up AD config
    from not_dot_net.backend.ad_account_config import ad_account_config
    ad_cfg = await ad_account_config.get()
    await ad_account_config.set(ad_cfg.model_copy(update={
        "users_ous": ["OU=Users,DC=x,DC=y"],
        "eligible_groups": [],
    }))

    req = await create_request(
        workflow_type="onboarding",
        created_by=initiator.id,
        data={
            "contact_email": returning_user.email,  # Use the returning user's email
            "returning_user_id": str(returning_user.id),
            "status": "CDD",
            "employer": "Polytechnique",
            "start_date": "2026-01-15",
        },
        actor=initiator,
    )
    req = await submit_step(req.id, initiator.id, "submit", data={}, actor_user=initiator)
    req = await submit_step(
        req.id,
        actor_id=None,
        action="submit",
        data={"first_name": "Ada", "last_name": "Lovelace"},
        actor_token=await unlocked(req),
    )
    req = await submit_step(req.id, admin.id, "approve", data={}, actor_user=admin)
    req = await submit_step(
        req.id, admin.id, "complete",
        data={
            "first_name": "Ada", "last_name": "Lovelace",
            "sam_account": "alovelace", "ou_dn": "OU=Users,DC=x,DC=y",
            "mail": "ada.lovelace@example.com", "home_directory": "/home/alovelace",
            "groups": [],
        },
        actor_user=admin,
        ad_creds=("admin", "password"),
    )

    assert req.status == "completed"
    tenures = await list_tenures(returning_user.id)
    assert len(tenures) == 1
    assert tenures[0].status == "CDD"
    assert tenures[0].employer == "Polytechnique"


async def test_tenure_options_from_registry():
    from not_dot_net.backend.vocabularies import (
        vocabularies_config, VocabulariesConfig, StoredVocabulary, VocabularyTerm)
    await vocabularies_config.set(VocabulariesConfig(vocabularies={
        "employment_statuses": StoredVocabulary(
            key="employment_statuses", label={"en": "S"},
            terms=[VocabularyTerm(code="PostDoc", labels={"en": "PostDoc"})]),
        "employers": StoredVocabulary(
            key="employers", label={"en": "E"},
            terms=[VocabularyTerm(code="CNRS", labels={"en": "CNRS"})]),
    }))
    from not_dot_net.frontend.directory import _tenure_options
    status, employer = await _tenure_options("en")
    assert status == {"PostDoc": "PostDoc"}
    assert employer == {"CNRS": "CNRS"}


# --- D5: the tenure hook must be declared, not keyed on the literal "onboarding" ---


async def _clone_onboarding_as(new_key: str):
    """Register a copy of the onboarding workflow under a different key."""
    cfg = await workflows_config.get()
    cfg.workflows[new_key] = cfg.workflows["onboarding"].model_copy(deep=True)
    await workflows_config.set(cfg)
    return cfg.workflows[new_key]


def _bypass_ad(monkeypatch):
    import not_dot_net.backend.workflow_ad_account as wa
    monkeypatch.setattr(wa, "ldap_lookup_by_sam", lambda *a, **kw: None)
    monkeypatch.setattr(
        wa, "ldap_create_user",
        lambda new_user, bu, bp, cfg, connect=None: f"CN={new_user.display_name},OU=Users,DC=x,DC=y",
    )
    monkeypatch.setattr(wa, "ldap_add_to_groups", lambda *a, **kw: {})


async def _configure_ad():
    from not_dot_net.backend.ad_account_config import ad_account_config
    ad_cfg = await ad_account_config.get()
    await ad_account_config.set(ad_cfg.model_copy(update={
        "users_ous": ["OU=Users,DC=x,DC=y"], "eligible_groups": [],
    }))


async def test_rejected_onboarding_does_not_create_a_tenure():
    """A rejected request must not record a tenure — the person never arrived."""
    await _setup_roles()
    initiator = await _create_user("reject-initiator@test.com", role="staff")
    admin = await _create_user("reject-admin@test.com", role="admin")
    target = await _create_user("reject-target@test.com", role="staff")

    req = await create_request(
        workflow_type="onboarding",
        created_by=initiator.id,
        data={"contact_email": target.email, "status": "PhD",
              "employer": "CNRS", "start_date": "2026-09-01"},
        actor=initiator,
    )
    req = await submit_step(req.id, initiator.id, "submit", data={}, actor_user=initiator)
    req = await submit_step(req.id, actor_id=None, action="submit",
                            data={"first_name": "No", "last_name": "Show"},
                            actor_token=await unlocked(req))
    req = await submit_step(req.id, admin.id, "reject", data={}, actor_user=admin)

    assert req.status == "rejected"
    assert await list_tenures(target.id) == [], "a rejected onboarding recorded a tenure"


async def test_tenure_hook_follows_the_config_not_the_workflow_key(monkeypatch):
    """Renaming the workflow key must not silently stop tenure creation."""
    await _setup_roles()
    await _clone_onboarding_as("arrival")
    _bypass_ad(monkeypatch)
    await _configure_ad()

    initiator = await _create_user("arrival-initiator@test.com", role="staff")
    admin = await _create_user("arrival-admin@test.com", role="admin")
    target = await _create_user("arrival-target@test.com", role="staff")

    req = await create_request(
        workflow_type="arrival",
        created_by=initiator.id,
        data={"contact_email": target.email, "status": "PostDoc",
              "employer": "CNRS", "start_date": "2026-10-01"},
        actor=initiator,
    )
    req = await submit_step(req.id, initiator.id, "submit", data={}, actor_user=initiator)
    req = await submit_step(req.id, actor_id=None, action="submit",
                            data={"first_name": "Ada", "last_name": "Lovelace"},
                            actor_token=await unlocked(req))
    req = await submit_step(req.id, admin.id, "approve", data={}, actor_user=admin)
    req = await submit_step(
        req.id, admin.id, "complete",
        data={"first_name": "Ada", "last_name": "Lovelace", "sam_account": "alovelace",
              "ou_dn": "OU=Users,DC=x,DC=y", "mail": "ada@example.com",
              "home_directory": "/home/alovelace", "groups": []},
        actor_user=admin, ad_creds=("admin", "password"),
    )

    assert req.status == "completed"
    tenures = await list_tenures(target.id)
    assert len(tenures) == 1, "tenure creation was keyed on the literal 'onboarding'"
    assert tenures[0].status == "PostDoc"
    assert tenures[0].start_date == date(2026, 10, 1)


# --- W7 (review 2026-10-12): a returning person's open tenure ---


async def _completed_request(user, data):
    from not_dot_net.backend.db import session_scope
    from not_dot_net.backend.workflow_models import WorkflowRequest, RequestStatus

    async with session_scope() as session:
        req = WorkflowRequest(
            type="onboarding", current_step="it_account_creation",
            status=RequestStatus.COMPLETED, data=data, created_by=user.id,
            target_email=user.email,
        )
        session.add(req)
        await session.commit()
        await session.refresh(req)
        return req


async def test_returning_person_open_tenure_is_closed_the_day_before():
    from not_dot_net.backend.permissions import SYSTEM_ACTOR
    from not_dot_net.backend.tenure_service import add_tenure
    from not_dot_net.backend.workflow_service import _record_tenure
    from not_dot_net.config import TenureHookConfig

    user = await _create_user("intern-then-phd@test.com")
    await add_tenure(user.id, "Intern", "CNRS", date(2026, 1, 1), actor=SYSTEM_ACTOR)
    req = await _completed_request(user, {"status": "PhD", "employer": "CNRS", "start_date": "2026-06-01"})

    await _record_tenure(req, TenureHookConfig(), user.id)

    intern, phd = await list_tenures(user.id)
    assert intern.end_date == date(2026, 5, 31)
    assert (phd.status, phd.start_date, phd.end_date) == ("PhD", date(2026, 6, 1), None)


async def test_tenure_that_cannot_be_recorded_leaves_an_audit_trail():
    from sqlalchemy import select

    from not_dot_net.backend.audit import AuditEvent
    from not_dot_net.backend.db import session_scope
    from not_dot_net.backend.permissions import SYSTEM_ACTOR
    from not_dot_net.backend.tenure_service import add_tenure
    from not_dot_net.backend.workflow_service import _record_tenure_or_report
    from not_dot_net.config import TenureHookConfig

    user = await _create_user("clash@test.com")
    await add_tenure(user.id, "Intern", "CNRS", date(2026, 7, 1), actor=SYSTEM_ACTOR)
    req = await _completed_request(user, {"status": "PhD", "employer": "CNRS", "start_date": "2026-06-01"})

    await _record_tenure_or_report(req, TenureHookConfig())

    assert len(await list_tenures(user.id)) == 1
    async with session_scope() as session:
        events = (await session.execute(
            select(AuditEvent).where(AuditEvent.action == "tenure_not_recorded")
        )).scalars().all()
    assert [e.target_id for e in events] == [str(req.id)]
    assert "overlap" in events[0].detail
