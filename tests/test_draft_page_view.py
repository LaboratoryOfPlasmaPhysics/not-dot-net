"""Page managers open a draft at /pages/<slug>, with a banner saying it is not
published; everyone else still gets "page not found"."""

from contextlib import asynccontextmanager

from nicegui.testing import User

from not_dot_net.backend.db import User as DbUser, get_user_db, session_scope
from not_dot_net.backend.page_service import create_page
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.backend.roles import RoleDefinition, roles_config
from not_dot_net.backend.schemas import UserCreate
from not_dot_net.backend.users import get_jwt_strategy, get_user_manager
from not_dot_net.frontend.i18n import t


async def _login(user: User, email: str, role: str = "", superuser: bool = False) -> None:
    cfg = await roles_config.get()
    cfg.roles["editor"] = RoleDefinition(label="Editor", permissions=["manage_pages"])
    cfg.roles["plain"] = RoleDefinition(label="Plain", permissions=[])
    await roles_config.set(cfg)
    async with session_scope() as session:
        async with asynccontextmanager(get_user_db)(session) as user_db:
            async with asynccontextmanager(get_user_manager)(user_db) as manager:
                created = await manager.create(UserCreate(email=email, password="secret-pw"))
    async with session_scope() as session:
        row = await session.get(DbUser, created.id)
        row.role, row.is_superuser = role, superuser
        await session.commit()
        await session.refresh(row)
    user.http_client.cookies.set("fastapiusersauth", await get_jwt_strategy().write_token(row))


async def _draft() -> None:
    await create_page(title="Secret Draft", slug="secret-draft", content="Draft body.",
                      author_id=None, published=False, actor=SYSTEM_ACTOR)


async def test_page_manager_sees_a_draft_with_a_banner(user: User):
    await _draft()
    await _login(user, "editor@test.dev", role="editor")
    await user.open("/pages/secret-draft")
    await user.should_see("Secret Draft")
    await user.should_see("Draft body.")
    await user.should_see(t("page_draft_banner"))


async def test_superuser_sees_a_draft(user: User):
    await _draft()
    await _login(user, "root@test.dev", superuser=True)
    await user.open("/pages/secret-draft")
    await user.should_see("Draft body.")


async def test_plain_user_does_not_see_a_draft(user: User):
    await _draft()
    await _login(user, "plain@test.dev", role="plain")
    await user.open("/pages/secret-draft")
    await user.should_see(t("page_not_found"))
    await user.should_not_see("Draft body.")


async def test_guest_does_not_see_a_draft(user: User):
    await _draft()
    await user.open("/pages/secret-draft")
    await user.should_see(t("page_not_found"))
    await user.should_not_see("Draft body.")


async def test_published_page_has_no_draft_banner(user: User):
    await create_page(title="Open", slug="open", content="Open body.",
                      author_id=None, published=True, actor=SYSTEM_ACTOR)
    await _login(user, "editor2@test.dev", role="editor")
    await user.open("/pages/open")
    await user.should_see("Open body.")
    await user.should_not_see(t("page_draft_banner"))
