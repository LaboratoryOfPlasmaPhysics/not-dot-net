"""Settings: a grouped, searchable menu and one open section."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from nicegui import ui

from not_dot_net.backend.permissions import check_permission, has_permissions, is_superuser_now
from not_dot_net.backend.text import plain
from not_dot_net.frontend.i18n import get_locale, t
from not_dot_net.frontend.setting_texts import SETTING_TEXTS
from not_dot_net.frontend.theme import heading

SUPERUSER = "superuser"


@dataclass(frozen=True)
class SettingsSection:
    key: str
    title_key: str
    icon: str
    render: Callable[[Any], Awaitable[None] | None]
    needs: str | None = None  # SUPERUSER or a permission, on top of manage_settings


def section_url(key: str) -> str:
    return f"/?tab=settings&section={key}"


def search_text(section: SettingsSection) -> str:
    """Its title and the names and help of its fields: "port" finds the mail server."""
    fields = [" ".join(texts) for name, texts in SETTING_TEXTS.get(get_locale(), {}).items()
              if name.startswith(f"{section.key}.")]
    return plain(" ".join([t(section.title_key), *fields]))


async def _may_open(user, section: SettingsSection) -> bool:
    if section.needs is None:
        return True
    if section.needs == SUPERUSER:
        return await is_superuser_now(user)
    return await has_permissions(user, section.needs)


async def render_settings_menu(user, groups: list[tuple[str, list[SettingsSection]]], wanted: str | None) -> None:
    sections = {section.key: section for _, members in groups for section in members}
    open_to_user = {key for key, section in sections.items() if await _may_open(user, section)}
    first = wanted if wanted in sections else next(key for key in sections if key in open_to_user)

    with ui.row().classes("w-full items-start gap-6 no-wrap"):
        with ui.column().classes("w-64 shrink-0 gap-2 gt-sm"):
            items = _menu(groups, open_to_user, lambda key: pane.open(key))
        with ui.column().classes("flex-1 min-w-0 gap-4"):
            # No room for a menu beside the section on a phone.
            picker = ui.select(
                {key: t(section.title_key) for key, section in sections.items()}, value=first,
                label=t("settings"), on_change=lambda e: pane.open(e.value),
            ).props("outlined dense").classes("w-full lt-md").mark("settings-picker")
            pane = _Pane(user, sections, items, picker)
            await pane.show(first)


def _menu(groups, open_to_user: set[str], on_pick) -> dict[str, ui.item]:
    items: dict[str, ui.item] = {}
    headers: dict[str, ui.item_label] = {}
    texts = {section.key: search_text(section) for _, members in groups for section in members}

    def filter_items(e) -> None:
        needle = plain(e.value or "").strip()
        for group, members in groups:
            found = [s.key for s in members if needle in texts[s.key]]
            for section in members:
                items[section.key].set_visibility(section.key in found)
            headers[group].set_visibility(bool(found))
        no_match.set_visibility(not any(item.visible for item in items.values()))

    search = ui.input(placeholder=t("settings_search"), on_change=filter_items).props(
        "outlined dense clearable").classes("w-full").mark("settings-search")
    search.props["aria-label"] = t("settings_search")
    no_match = ui.label(t("settings_no_match")).classes("text-grey-8")
    no_match.set_visibility(False)
    with ui.list().props("dense").classes("w-full"):
        for group, members in groups:
            headers[group] = ui.item_label(t(group)).props("header").classes("text-grey-8")
            for section in members:
                items[section.key] = _menu_item(section, section.key in open_to_user, on_pick)
    return items


def _menu_item(section: SettingsSection, may_open: bool, on_pick) -> ui.item:
    with ui.item(on_click=lambda: on_pick(section.key)).classes("rounded").mark(f"settings-{section.key}") as item:
        with ui.item_section().props("avatar"):
            ui.icon(section.icon)
        with ui.item_section():
            ui.item_label(t(section.title_key))
        if not may_open:
            with ui.item_section().props("side"):
                ui.icon("lock", size="xs").props(f'aria-label="{t("settings_locked")}"').tooltip(t("settings_locked"))
    return item


class _Pane:
    """The open section. One left for another stays in the page, hidden: typed text survives."""

    def __init__(self, user, sections: dict[str, SettingsSection], items: dict[str, ui.item], picker: ui.select):
        self._user = user
        self._sections = sections
        self._items = items
        self._picker = picker
        self._place = ui.column().classes("w-full")
        self._drawn: dict[str, ui.column] = {}
        self._shown: str | None = None

    async def open(self, key: str) -> None:
        if key == self._shown:
            return
        ui.navigate.history.replace(section_url(key))
        await self.show(key)

    async def show(self, key: str) -> None:
        self._shown = key
        is_new = key not in self._drawn
        if is_new:
            with self._place:
                self._drawn[key] = ui.column().classes("w-full max-w-4xl")
        for other, column in self._drawn.items():
            column.set_visibility(other == key)
        for other, item in self._items.items():
            item.props("active") if other == key else item.props(remove="active")
        self._picker.set_value(key)
        if is_new:
            await self._draw(self._sections[key], self._drawn[key])

    async def _draw(self, section: SettingsSection, column: ui.column) -> None:
        with column:
            heading(t(section.title_key))
            await check_permission(self._user, "manage_settings")
            if not await _may_open(self._user, section):
                ui.label(t("superuser_only_section") if section.needs == SUPERUSER else t("settings_locked")
                         ).classes("text-sm text-grey-8")
                return
            drawing = section.render(self._user)
            if drawing is not None:
                await drawing
