"""Logging out or changing the password ends the session (review 2026-12-14, SEC-4).

The session cookie is a stateless JWT valid 12 hours; logout only deleted it
from the browser, so a copied cookie kept working after logout.
"""

from contextlib import asynccontextmanager

from not_dot_net.backend.db import session_scope, get_user_db
from not_dot_net.backend.users import end_sessions, get_jwt_strategy, get_user_manager
from not_dot_net.frontend.login import handle_logout
from tests.test_auth_endpoints import _FakeRequest, _create_user_via_manager


async def _read(token: str):
    async with session_scope() as session:
        async with asynccontextmanager(get_user_db)(session) as user_db:
            async with asynccontextmanager(get_user_manager)(user_db) as manager:
                return await get_jwt_strategy().read_token(token, manager)


async def test_a_fresh_session_token_is_accepted():
    user = await _create_user_via_manager("fresh@test.com", "Password1!")
    token = await get_jwt_strategy().write_token(user)

    assert (await _read(token)).id == user.id


async def test_ending_sessions_kills_tokens_already_handed_out():
    user = await _create_user_via_manager("ended@test.com", "Password1!")
    token = await get_jwt_strategy().write_token(user)

    await end_sessions(user.id)

    assert await _read(token) is None


async def test_logout_ends_the_session_server_side():
    user = await _create_user_via_manager("logout@test.com", "Password1!")
    token = await get_jwt_strategy().write_token(user)

    await handle_logout(_FakeRequest({}, headers={"sec-fetch-site": "same-origin"}), user=user)

    assert await _read(token) is None


async def test_changing_the_password_ends_the_sessions(user, monkeypatch):
    """`user` loads the app, so the page module exists to patch."""
    import sys
    page = sys.modules["not_dot_net.frontend.change_password"]
    monkeypatch.setattr(page, "change_own_password", lambda *a, **k: None)
    person = await _create_user_via_manager("changer@test.com", "Password1!")
    token = await get_jwt_strategy().write_token(person)

    await page._change("changer", "Old!Pass1", "New!Pass2", person, "129.104.1.7")

    assert await _read(token) is None
