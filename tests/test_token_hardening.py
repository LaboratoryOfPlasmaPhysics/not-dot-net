"""The newcomer link is a password: store only its hash, and let it act only
after the email code was entered (review 2026-12-14, SR-1 and SR-6).

SR-6: the link was stored in clear, so anyone reading the database or a
backup could open every pending newcomer form.
SR-1: the backend accepted the link alone; only the page's structure kept
the form hidden until the code was verified.
"""

import hashlib

import pytest

from not_dot_net.backend.db import session_scope
from not_dot_net.backend.verification import generate_verification_code, verify_code
from not_dot_net.backend.workflow_models import WorkflowRequest
from not_dot_net.backend.workflow_service import (
    get_request_by_token, save_draft, submit_step, token_session_is_verified,
)
from tests.test_token_security import _start_onboarding_to_newcomer


async def _stored_token(request_id) -> str | None:
    async with session_scope() as session:
        return (await session.get(WorkflowRequest, request_id)).token


async def test_the_database_holds_only_a_hash_of_the_link():
    req, link = await _start_onboarding_to_newcomer()

    stored = await _stored_token(req.id)

    assert stored != link
    assert stored == hashlib.sha256(link.encode()).hexdigest()


async def test_the_link_still_opens_its_request():
    req, link = await _start_onboarding_to_newcomer()

    found = await get_request_by_token(link)

    assert found is not None and found.id == req.id
    assert await get_request_by_token(await _stored_token(req.id)) is None, "the hash must not work as a link"


async def test_the_link_alone_cannot_save_or_submit():
    req, link = await _start_onboarding_to_newcomer()

    with pytest.raises(PermissionError):
        await save_draft(req.id, data={"phone": "+33 1 23 45"}, actor_token=link)
    with pytest.raises(PermissionError):
        await submit_step(req.id, actor_id=None, action="submit",
                          data={"first_name": "Bob"}, actor_token=link)
    assert not await token_session_is_verified(req.id, link)


async def test_the_link_acts_once_the_email_code_was_entered():
    req, link = await _start_onboarding_to_newcomer()

    assert await verify_code(req.id, await generate_verification_code(req.id))

    assert await token_session_is_verified(req.id, link)
    saved = await save_draft(req.id, data={"phone": "+33 1 23 45"}, actor_token=link)
    assert saved.data["phone"] == "+33 1 23 45"


async def test_a_new_link_needs_the_code_again():
    from not_dot_net.backend.workflow_service import resend_notification
    from tests.test_workflow_service import _create_user
    req, link = await _start_onboarding_to_newcomer()
    assert await verify_code(req.id, await generate_verification_code(req.id))
    admin = await _create_user(email="resender@test.com", role="admin")

    fresh = await resend_notification(req.id, actor_user=admin)

    assert not await token_session_is_verified(req.id, fresh.link_token)


async def test_migration_hashes_links_already_sent(tmp_path):
    """A link mailed before the upgrade must still open its request after it."""
    import sqlite3
    from alembic import command
    from not_dot_net.backend.migrate import _alembic_config, bootstrap_schema

    db = tmp_path / "tokens.db"
    url = f"sqlite+aiosqlite:///{db}"
    await bootstrap_schema(url)
    cfg = _alembic_config(url)
    command.downgrade(cfg, "0025")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO workflow_request (id, type, current_step, status, data, token, code_attempts)"
                     " VALUES ('r1', 'onboarding', 'newcomer_info', 'in_progress', '{}', 'old-link', 0)")

    command.upgrade(cfg, "head")

    with sqlite3.connect(db) as conn:
        stored = conn.execute("SELECT token FROM workflow_request WHERE id = 'r1'").fetchone()[0]
    assert stored == hashlib.sha256(b"old-link").hexdigest()


async def test_a_link_gets_a_bounded_number_of_codes():
    """SR-8: a code could be re-requested every expiry window for the link's
    whole life, ~14,400 guesses over 30 days. Past the cap, staff must resend."""
    from datetime import datetime, timedelta, timezone
    from not_dot_net.backend.verification import MAX_CODES_PER_LINK
    req, _link = await _start_onboarding_to_newcomer()

    async def expire_current_code():
        async with session_scope() as session:
            row = await session.get(WorkflowRequest, req.id)
            row.code_expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
            await session.commit()

    for _ in range(MAX_CODES_PER_LINK):
        assert await generate_verification_code(req.id) is not None
        await expire_current_code()

    with pytest.raises(PermissionError):
        await generate_verification_code(req.id)
