"""Switching language asks first when something was typed (review 2026-12-14,
UX-21): the switch reloads the page, and a half-filled form was lost."""

import asyncio
import re

from nicegui import app, ui
from nicegui.testing import User as UiUser

from not_dot_net.frontend.i18n import t


async def _page_with_toggle(user: UiUser, path: str, *, typed: bool):
    from not_dot_net.frontend.shell import language_toggle
    user.javascript_rules[re.compile(r".*ndnTyped === true")] = lambda _m: typed

    @ui.page(path)
    def page():
        language_toggle()

    await user.open(path)


def _locale(user: UiUser):
    with user.client:
        return app.storage.user.get("locale")


async def test_with_nothing_typed_the_switch_is_immediate(user: UiUser):
    await _page_with_toggle(user, "/_lang_clean", typed=False)
    user.find(kind=ui.toggle).elements.pop().set_value("fr")
    for _ in range(100):
        if _locale(user) == "fr":
            break
        await asyncio.sleep(0.02)
    assert _locale(user) == "fr"


async def test_with_typed_text_it_asks_and_waits(user: UiUser):
    await _page_with_toggle(user, "/_lang_dirty", typed=True)
    user.find(kind=ui.toggle).elements.pop().set_value("fr")
    await user.should_see(t("switch_language_confirm"))
    assert _locale(user) != "fr"
