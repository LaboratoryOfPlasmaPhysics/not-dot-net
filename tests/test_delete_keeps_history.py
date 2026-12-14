"""Deleting a person must never erase their employment history (OPS-6).

Statistics count people per period from tenures, so a cascade would silently
remove a departed researcher from every past headcount. Deactivate instead;
erasing history is a separate, deliberate step (delete the tenures first).
"""

import uuid
from datetime import date

import pytest
from sqlalchemy import inspect as sa_inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.backend.tenure_service import UserTenure, add_tenure, delete_tenure, list_tenures


async def _person(email: str, superuser: bool = False) -> User:
    async with session_scope() as session:
        user = User(id=uuid.uuid4(), email=email, hashed_password="x", role="", is_superuser=superuser)
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


async def test_the_database_refuses_to_cascade_tenures():
    person = await _person("history@test.com")
    await add_tenure(person.id, "PhD", "CNRS", date(2020, 1, 1), date(2023, 1, 1), actor=SYSTEM_ACTOR)
    with pytest.raises(IntegrityError):
        async with session_scope() as session:
            await session.delete(await session.get(User, person.id))
            await session.commit()
    assert len(await list_tenures(person.id)) == 1


async def test_directory_delete_refuses_a_person_with_history():
    from not_dot_net.frontend.directory import PersonHasHistory, _delete_user

    admin = await _person("admin-del@test.com", superuser=True)
    person = await _person("leaver@test.com")
    await add_tenure(person.id, "PhD", "CNRS", date(2020, 1, 1), date(2023, 1, 1), actor=SYSTEM_ACTOR)
    with pytest.raises(PersonHasHistory):
        await _delete_user(person.id, actor=admin)
    async with session_scope() as session:
        assert await session.get(User, person.id) is not None


async def test_directory_delete_works_once_history_is_removed():
    from not_dot_net.frontend.directory import _delete_user

    admin = await _person("admin-del2@test.com", superuser=True)
    person = await _person("erase-me@test.com")
    tenure = await add_tenure(person.id, "PhD", "CNRS", date(2020, 1, 1), actor=SYSTEM_ACTOR)
    await delete_tenure(tenure.id, actor=SYSTEM_ACTOR)
    await _delete_user(person.id, actor=admin)
    async with session_scope() as session:
        assert await session.get(User, person.id) is None


async def test_drop_users_skips_people_with_history():
    from not_dot_net.cli import _delete_users_without_history

    keep = await _person("keep@test.com")
    gone = await _person("gone@test.com")
    await add_tenure(keep.id, "PhD", "CNRS", date(2020, 1, 1), actor=SYSTEM_ACTOR)
    async with session_scope() as session:
        deleted, kept = await _delete_users_without_history(session)
        await session.commit()
    assert [u.email for u in deleted] == ["gone@test.com"]
    assert [u.email for u in kept] == ["keep@test.com"]
    async with session_scope() as session:
        emails = set((await session.scalars(select(User.email))).all())
    assert "keep@test.com" in emails and "gone@test.com" not in emails


async def test_migration_makes_the_tenure_link_restrict(tmp_path):
    from alembic import command
    from not_dot_net.backend.migrate import _alembic_config, bootstrap_schema

    url = f"sqlite+aiosqlite:///{tmp_path / 'restrict.db'}"
    await bootstrap_schema(url)
    cfg = _alembic_config(url)
    command.downgrade(cfg, "0024")
    assert await _tenure_user_ondelete(url) == "CASCADE"
    command.upgrade(cfg, "head")
    assert await _tenure_user_ondelete(url) == "RESTRICT"


async def _tenure_user_ondelete(url: str) -> str:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            fks = await conn.run_sync(lambda c: sa_inspect(c).get_foreign_keys(UserTenure.__tablename__))
    finally:
        await engine.dispose()
    [fk] = [f for f in fks if f["referred_table"] == "user"]
    return fk["options"].get("ondelete", "").upper()
