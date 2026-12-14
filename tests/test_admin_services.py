"""Services are edited with a form (review 2026-12-14, UX-12): the section the
Services empty state sends admins to was a raw YAML editor."""

import asyncio
import uuid

from nicegui import ui
from nicegui.testing import User as UiUser

from not_dot_net.backend.db import User, session_scope
from not_dot_net.config import ServiceEntry, ServicesConfig, services_config
from not_dot_net.frontend.admin_services import render_services_editor
from not_dot_net.frontend.i18n import t


async def _open(user: UiUser, path: str, services: list[ServiceEntry]):
    await services_config.set(ServicesConfig(services=services, translations={"fr": {"Mail": "Courriel"}}))
    async with session_scope() as session:
        admin = User(id=uuid.uuid4(), email=f"svc-{uuid.uuid4().hex[:6]}@test.com", hashed_password="x",
                     is_active=True, is_superuser=True)
        session.add(admin)
        await session.commit()
        await session.refresh(admin)

    @ui.page(path)
    async def page():
        await render_services_editor(admin)

    await user.open(path)


async def _type(user: UiUser, marker: str, value):
    await user.should_see(marker=marker)
    next(iter(user.find(marker=marker).elements)).set_value(value)


async def test_adding_a_service(user: UiUser):
    await _open(user, "/_svc_add", [])
    user.find(marker="service-add").click()
    await _type(user, "service-name", "Wiki")
    await _type(user, "service-url", "https://wiki.lpp.fr")
    await _type(user, "service-category", "Docs")
    user.find(marker="service-save").click()
    await user.should_see(t("settings_saved"))
    cfg = await services_config.get()
    assert [(s.name, s.url, s.category) for s in cfg.services] == [("Wiki", "https://wiki.lpp.fr", "Docs")]
    assert cfg.translations == {"fr": {"Mail": "Courriel"}}  # the glossary is kept


async def test_editing_and_deleting(user: UiUser):
    await _open(user, "/_svc_edit", [ServiceEntry(name="Mail", url="https://mail.lpp.fr"),
                                     ServiceEntry(name="Wiki", url="https://wiki.lpp.fr")])
    await user.should_see("Wiki")
    user.find(marker="service-edit-1").click()
    await _type(user, "service-name", "Team wiki")
    user.find(marker="service-save").click()
    await user.should_see(t("settings_saved"))
    assert [s.name for s in (await services_config.get()).services] == ["Mail", "Team wiki"]

    user.find(marker="service-delete-0").click()
    user.find(t("delete")).click()
    for _ in range(100):  # the edit's toast is still up: wait for the list itself
        if [s.name for s in (await services_config.get()).services] == ["Team wiki"]:
            break
        await asyncio.sleep(0.01)
    assert [s.name for s in (await services_config.get()).services] == ["Team wiki"]


async def test_a_script_link_is_refused(user: UiUser):
    await _open(user, "/_svc_bad", [])
    user.find(marker="service-add").click()
    await _type(user, "service-name", "Trap")
    await _type(user, "service-url", "javascript:alert(1)")
    user.find(marker="service-save").click()
    await user.should_see("must be an http(s) link")
    assert (await services_config.get()).services == []
