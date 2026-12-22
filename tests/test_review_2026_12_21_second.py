"""Reproducers for docs/review-2026-12-21-second.md."""

import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from nicegui import ui
from nicegui.testing import User as UiUser
from sqlalchemy import select

from not_dot_net.backend.audit import AuditEvent
from not_dot_net.backend.auth import ldap
from not_dot_net.backend.booking_models import Booking, Resource
from not_dot_net.backend.booking_service import set_resource_status
from not_dot_net.backend.db import AuthMethod, User, session_scope
from not_dot_net.backend.mail_outbox import MailOutbox
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.backend.tenure_service import add_tenure, list_tenures
from not_dot_net.backend.workflow_config import workflows_config
from not_dot_net.backend.workflow_models import RequestStatus, WorkflowRequest
from not_dot_net.backend.workflow_service import _record_tenure_or_report, create_request, submit_step
from not_dot_net.config import TenureHookConfig


async def _user(email, **fields) -> User:
    async with session_scope() as session:
        user = User(email=email, hashed_password="x", role="", **{"is_active": True, **fields})
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


async def _all_users() -> dict[str, User]:
    async with session_scope() as session:
        return {u.email: u for u in await session.scalars(select(User))}


# --- N1: one person, one account ---

LAB = ldap.LdapUserInfo(email="alice.martin@lab.fr", dn="CN=Alice,DC=x", sam_account_name="amartin")


@pytest.fixture
def ad_login(monkeypatch):
    from not_dot_net.frontend.login import _try_ldap_auth

    async def login(info=LAB):
        conn = SimpleNamespace(bound=True, unbind=lambda: None)
        monkeypatch.setattr(ldap, "ldap_authenticate", lambda *a, **k: (info, conn))
        return await _try_ldap_auth(info.sam_account_name, "pw")
    return login


@pytest.fixture
def ad_sync(monkeypatch):
    async def sync(*infos):
        monkeypatch.setattr(ldap, "_search_all_user_entries", lambda *a: list(infos))
        monkeypatch.setattr(ldap, "_entry_to_user_info", lambda e: e)
        return await ldap.sync_all_from_ldap("a", "b", actor=SYSTEM_ACTOR)
    return sync


async def test_login_finds_the_linked_account_whatever_its_email(ad_login):
    old = await _user("alice@gmail.com", ldap_username="AMartin", ldap_dn=LAB.dn)

    logged = await ad_login()

    assert logged.id == old.id
    assert set(await _all_users()) == {"alice.martin@lab.fr"}


async def test_login_still_refuses_an_inactive_linked_account(ad_login):
    await _user("alice@gmail.com", ldap_username="amartin", is_active=False)

    assert await ad_login() is None
    assert len(await _all_users()) == 1


async def test_an_email_held_by_another_account_does_not_block_login(ad_login):
    linked = await _user("alice@gmail.com", ldap_username="amartin")
    await _user("alice.martin@lab.fr")

    logged = await ad_login()

    assert logged.id == linked.id
    assert set(await _all_users()) == {"alice@gmail.com", "alice.martin@lab.fr"}


async def test_an_email_held_by_another_account_does_not_stop_the_sync(ad_sync):
    await _user("alice@gmail.com", ldap_username="amartin")
    await _user("alice.martin@lab.fr")
    bob = ldap.LdapUserInfo(email="bob@lab.fr", dn="CN=Bob,DC=x", sam_account_name="bob")

    result = await ad_sync(LAB, bob)

    assert "bob@lab.fr" in await _all_users(), "the rest of the batch must be saved"
    assert [e for e in result.errors if "alice.martin@lab.fr" in e]


async def test_login_and_sync_agree_on_an_existing_duplicate(ad_login, ad_sync):
    await _user("alice@gmail.com", ldap_username="amartin", auth_method=AuthMethod.LDAP)
    lab = await _user("alice.martin@lab.fr", ldap_username="amartin", auth_method=AuthMethod.LDAP)
    await _user("a.m@old.fr", ldap_username="amartin", auth_method=AuthMethod.LDAP)

    result = await ad_sync(LAB)

    assert not [e for e in result.errors if "not saved" in e]
    assert (await ad_login()).id == lab.id


async def test_password_change_ends_the_sessions_of_every_duplicate(monkeypatch):
    from not_dot_net.frontend import change_password
    await _user("a@x.fr", ldap_username="amartin")
    await _user("b@x.fr", ldap_username="amartin")
    before = {e: u.session_version for e, u in (await _all_users()).items()}
    monkeypatch.setattr(change_password, "change_own_password", lambda *a, **k: None)

    await change_password._change("AMartin", "old", "new", None, "127.0.0.1")

    after = {e: u.session_version for e, u in (await _all_users()).items()}
    assert all(after[e] != before[e] for e in before)


# --- N2: contracts change together or not at all ---

async def _onboarding(user, **data) -> WorkflowRequest:
    async with session_scope() as session:
        req = WorkflowRequest(
            type="onboarding", current_step="it_account_creation", status=RequestStatus.COMPLETED,
            data={"status": "CDD", "employer": "CNRS", **data}, created_by=user.id, target_email=user.email,
        )
        session.add(req)
        await session.commit()
        await session.refresh(req)
        return req


async def _periods(user) -> list[tuple]:
    return [(x.status, x.start_date, x.end_date) for x in await list_tenures(user.id)]


async def test_a_refused_contract_leaves_the_current_one_alone():
    user = await _user("bob@x.fr")
    await add_tenure(user.id, "PhD", "CNRS", date(2025, 1, 1), date(2027, 12, 31), actor=SYSTEM_ACTOR)
    await add_tenure(user.id, "PostDoc", "CNRS", date(2028, 1, 1), actor=SYSTEM_ACTOR)
    before = await _periods(user)

    await _record_tenure_or_report(await _onboarding(user, start_date="2027-01-01"), TenureHookConfig())

    assert await _periods(user) == before


@pytest.mark.parametrize("start", [None, "", "not-a-date"])
async def test_without_a_start_date_no_contract_changes(start):
    user = await _user("bob@x.fr")
    await add_tenure(user.id, "PhD", "CNRS", date(2025, 1, 1), actor=SYSTEM_ACTOR)
    before = await _periods(user)
    req = await _onboarding(user, start_date=start)

    await _record_tenure_or_report(req, TenureHookConfig())

    assert await _periods(user) == before
    async with session_scope() as session:
        event = await session.scalar(select(AuditEvent).where(AuditEvent.action == "tenure_not_recorded"))
    assert event.target_id == str(req.id)


async def test_the_replaced_end_date_is_kept_in_the_audit_log():
    user = await _user("bob@x.fr")
    await add_tenure(user.id, "PhD", "CNRS", date(2025, 1, 1), date(2027, 12, 31), actor=SYSTEM_ACTOR)

    await _record_tenure_or_report(await _onboarding(user, start_date="2027-06-01"), TenureHookConfig())

    assert (await _periods(user))[0][2] == date(2027, 5, 31)
    async with session_scope() as session:
        event = await session.scalar(select(AuditEvent).where(AuditEvent.action == "tenure_ended_early"))
    assert event.target_id == str(user.id)
    assert "2027-12-31" in event.detail


async def test_operations_lists_unrecorded_contracts_until_settled(user: UiUser, caplog):
    from not_dot_net.backend.operations import operations_status
    from not_dot_net.frontend.operations import render
    person, admin = await _user("bob@x.fr"), await _user("it@x.fr", is_superuser=True)
    await add_tenure(person.id, "PostDoc", "CNRS", date(2028, 1, 1), actor=SYSTEM_ACTOR)
    await _record_tenure_or_report(
        await _onboarding(person, start_date="2027-01-01", first_name="Bob", last_name="Roy"), TenureHookConfig())
    caplog.clear()  # the refusal is logged as an error, which the user fixture would fail on
    assert len((await operations_status(app_dev_mode=True)).unrecorded_tenures) == 1

    @ui.page("/_ops_tenures")
    def _page():
        render(admin)

    await user.open("/_ops_tenures")
    await user.should_see("Bob Roy")
    await user.should_see("Tenure periods cannot overlap")
    user.find(marker="settle-tenure").click()
    await user.should_not_see("Bob Roy")
    assert (await operations_status(app_dev_mode=True)).unrecorded_tenures == []


# --- N4: resource mails go to the person concerned ---

TODAY = date(2027, 3, 10)


async def _laptop(*bookings: tuple[str, int, int]) -> uuid.UUID:
    """A laptop booked by each (email, first day, last day), in days from TODAY."""
    people = {email: await _user(email) for email, _, _ in bookings}
    async with session_scope() as session:
        laptop = Resource(name="laptop-1", resource_type="laptop")
        session.add(laptop)
        await session.flush()
        session.add_all([
            Booking(resource_id=laptop.id, user_id=people[email].id,
                    start_date=TODAY + timedelta(days=first), end_date=TODAY + timedelta(days=last))
            for email, first, last in bookings
        ])
        await session.commit()
        return laptop.id


async def _mailed(resource_id, status: str, day: int = 0) -> list[str]:
    async with session_scope() as session:
        before = set(await session.scalars(select(MailOutbox.id)))
    await set_resource_status(resource_id, status, actor=SYSTEM_ACTOR, today=TODAY + timedelta(days=day))
    async with session_scope() as session:
        return [m.to_address for m in await session.scalars(select(MailOutbox)) if m.id not in before]


async def test_a_late_return_thanks_the_person_who_had_it():
    laptop = await _laptop(("late@x.fr", 0, 5), ("next@x.fr", 6, 12))
    await _mailed(laptop, "ready")
    await _mailed(laptop, "in_use")

    assert await _mailed(laptop, "returned", day=8) == ["late@x.fr"]
    await _mailed(laptop, "available", day=8)
    assert await _mailed(laptop, "ready", day=8) == ["next@x.fr"]


async def test_after_an_early_return_ready_goes_to_the_next_person():
    laptop = await _laptop(("early@x.fr", 0, 5), ("next@x.fr", 6, 12))
    await _mailed(laptop, "ready")
    await _mailed(laptop, "in_use")

    assert await _mailed(laptop, "returned", day=2) == ["early@x.fr"]
    await _mailed(laptop, "available", day=2)
    assert await _mailed(laptop, "ready", day=2) == ["next@x.fr"]


async def test_after_a_repair_ready_goes_back_to_the_same_person():
    laptop = await _laptop(("holder@x.fr", 0, 10), ("next@x.fr", 11, 15))
    for status in ("ready", "in_use", "out_of_service", "available"):
        await _mailed(laptop, status)

    assert await _mailed(laptop, "ready", day=3) == ["holder@x.fr"]


async def test_a_loan_already_out_before_this_version_is_thanked_when_late():
    laptop = await _laptop(("late@x.fr", -10, -2), ("next@x.fr", 5, 9))
    async with session_scope() as session:
        (await session.get(Resource, laptop)).status = "in_use"
        await session.commit()

    assert await _mailed(laptop, "returned") == ["late@x.fr"]


# --- N5: a failed startup is visible ---

async def test_health_fails_when_the_mail_worker_never_started(user: UiUser, monkeypatch):
    from not_dot_net.backend import mail_outbox
    monkeypatch.setattr(mail_outbox, "_worker", None)
    assert (await user.http_client.get("/healthz")).status_code == 503


async def test_a_failing_startup_step_does_not_stop_the_next_ones(caplog):
    from not_dot_net.app import run_startup_steps
    ran = []

    async def broken():
        raise ValueError("bad stored setting")

    async def fine():
        ran.append("fine")

    await run_startup_steps(broken, fine)

    assert ran == ["fine"]
    assert "broken" in caplog.text


# --- N6: a refused contract says why ---

@pytest.mark.parametrize("edit", [False, True])
async def test_an_overlapping_contract_says_so(user: UiUser, edit):
    from not_dot_net.frontend.directory import _tenure_add_dialog, _tenure_edit_dialog
    person, admin = await _user("bob@x.fr"), await _user("it@x.fr", is_superuser=True)
    first = await add_tenure(person.id, "PhD", "CNRS", date(2025, 1, 1), date(2025, 12, 31), actor=SYSTEM_ACTOR)
    await add_tenure(person.id, "PostDoc", "CNRS", date(2026, 1, 1), actor=SYSTEM_ACTOR)

    async def refresh():
        pass

    @ui.page("/_tenure_dialog")
    async def _page():
        if edit:
            await _tenure_edit_dialog(first.id, person, admin, refresh)
        else:
            await _tenure_add_dialog(person, admin, refresh)

    await user.open("/_tenure_dialog")
    if not edit:
        for select_ in user.find(kind=ui.select).elements:
            if "tenure-team" not in select_._markers:
                select_.set_options({"x": "X"}, value="x")
    for field in user.find(kind=ui.input).elements:
        if field.props.get("label") == "Start date":
            field.set_value("2026-06-01")
        elif field.props.get("label") == "End date":
            field.set_value("2026-12-31")
    user.find("Save").click()
    await user.should_see("Tenure periods cannot overlap")


# --- N9: a corrected address is used ---

async def _sent_back_to_requester(boss, **data):
    """An onboarding whose requester is asked to correct what they typed."""
    cfg = (await workflows_config.get()).model_copy(deep=True)
    steps = cfg.workflows["onboarding"].steps
    validation = next(s for s in steps if s.key == "admin_validation")
    validation.corrections_target = "initiation"
    steps.remove(validation)
    steps.insert(1, validation)
    await workflows_config.set(cfg)
    req = await create_request("onboarding", boss.id, data, actor=boss)
    await submit_step(req.id, boss.id, "submit", data=data, actor_user=boss)
    await submit_step(req.id, boss.id, "request_corrections", actor_user=boss)
    return req


async def test_a_corrected_address_replaces_the_mistyped_one():
    boss = await _user("boss@x.fr", is_superuser=True)
    data = {"contact_email": "tpyo@x.fr", "status": "PhD", "employer": "CNRS", "start_date": "2027-01-01"}
    req = await _sent_back_to_requester(boss, **data)

    req = await submit_step(req.id, boss.id, "submit", data={**data, "contact_email": " Typo@x.fr"}, actor_user=boss)

    assert req.target_email == "typo@x.fr"


async def test_a_corrected_address_drops_the_person_found_by_the_old_one():
    boss, wrong = await _user("boss@x.fr", is_superuser=True), await _user("wrong@x.fr")
    data = {"contact_email": "wrong@x.fr", "status": "PhD", "employer": "CNRS", "start_date": "2027-01-01"}
    req = await _sent_back_to_requester(boss, **data, returning_user_id=str(wrong.id))

    req = await submit_step(req.id, boss.id, "submit", data={**data, "contact_email": "right@x.fr"}, actor_user=boss)

    assert "returning_user_id" not in req.data


# --- N10: dev data gets past the newcomer step ---

async def test_dev_seeding_takes_onboardings_past_the_newcomer(monkeypatch, caplog):
    from not_dot_net.backend import seed_data, seeding
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(seed_data, "get_fake_users", lambda: [
        {"email": "s@x.fr", "role": "staff", "full_name": "S"},
        {"email": "d@x.fr", "role": "director", "full_name": "D"},
    ])

    await seeding.seed_fake_users()

    assert "Seed workflow failed" not in caplog.text
    async with session_scope() as session:
        rows = list(await session.scalars(select(WorkflowRequest).where(WorkflowRequest.type == "onboarding")))
    reached = {(r.data["contact_email"], r.current_step, str(r.status)) for r in rows}
    assert ("aisha.patel@imperial.ac.uk", "admin_validation", "in_progress") in reached
    assert ("marco.rossi@inaf.it", "it_account_creation", "in_progress") in reached
    assert ("test@test.com", "admin_validation", "rejected") in reached
