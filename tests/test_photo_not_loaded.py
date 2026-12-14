"""Mail fan-out never loads profile photos (review 2026-12-14, OPS-14):
`select(User)` dragged every photo blob through memory on each digest."""

from sqlalchemy import inspect

from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.workflow_digest import _active_users


async def test_the_digest_loads_users_without_their_photo():
    async with session_scope() as session:
        session.add(User(email="photo@test.com", hashed_password="x", is_active=True, photo=b"\x89PNG" * 1000))
        await session.commit()

    users = await _active_users()

    assert users and all("photo" in inspect(u).unloaded for u in users)
