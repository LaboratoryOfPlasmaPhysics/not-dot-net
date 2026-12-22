"""One search over everything the person may already see."""

from dataclasses import dataclass

from nicegui import ui

from not_dot_net.backend.page_service import for_reader, list_pages
from not_dot_net.backend.permissions import is_superuser_now
from not_dot_net.backend.text import plain
from not_dot_net.backend.workflow_config import workflows_config
from not_dot_net.backend.workflow_engine import request_display_name
from not_dot_net.backend.workflow_service import list_actionable, list_all_requests, list_user_requests
from not_dot_net.config import services_config
from not_dot_net.frontend.directory import _load_people, person_search_text
from not_dot_net.frontend.i18n import format_datetime, get_locale, t
from not_dot_net.frontend.services import localize

MAX_PER_GROUP = 6


@dataclass(frozen=True)
class Hit:
    title: str
    detail: str
    url: str
    text: str  # what is searched, already plain
    new_tab: bool = False


Groups = list[tuple[str, list[Hit]]]


async def load_groups(user) -> Groups:
    return [
        ("people", await _people()),
        ("pages", await _pages()),
        ("services", await _services()),
        ("search_requests", await _requests(user) if user.is_active else []),
    ]


async def _people() -> list[Hit]:
    return [
        Hit(person.full_name or person.email, " · ".join(filter(None, (person.team, person.office))),
            f"/?tab=people&person={person.id}", person_search_text(person))
        for person in await _load_people()
    ]


async def _pages() -> list[Hit]:
    return [
        Hit(page.title, page.section, f"/pages/{page.slug}", plain(f"{page.title} {page.section} {page.content}"))
        for page in for_reader(await list_pages(published_only=True), get_locale())
    ]


async def _services() -> list[Hit]:
    cfg = await services_config.get()
    entries = [localize(entry, cfg.translations.get(get_locale(), {})) for entry in cfg.services]
    return [
        Hit(e.name, e.description, e.url, plain(f"{e.name} {e.description} {e.category}"), new_tab=True)
        for e in entries if e.url
    ]


async def _requests(user) -> list[Hit]:
    if await is_superuser_now(user):
        visible = await list_all_requests(actor=user)
    else:
        mine_and_waiting = [*await list_user_requests(user.id), *await list_actionable(user)]
        visible = {req.id: req for req in mine_and_waiting}.values()
    workflows = (await workflows_config.get()).localized(get_locale()).workflows
    hits = []
    for req in visible:
        label = workflows[req.type].label if req.type in workflows else req.type
        name = request_display_name(req) or label
        hits.append(Hit(name, f"{label} · {format_datetime(req.created_at, '%Y-%m-%d')}",
                        f"/workflow/request/{req.id}", plain(f"{name} {label} {req.target_email or ''}")))
    return hits


def find(groups: Groups, query: str) -> Groups:
    """Hits holding every word typed, those with them in the title first."""
    words = plain(query).split()
    if not words:
        return []

    def holds(text: str) -> bool:
        return all(word in text for word in words)

    found = [(key, sorted((h for h in hits if holds(h.text)), key=lambda h: not holds(plain(h.title))))
             for key, hits in groups]
    return [(key, hits) for key, hits in found if hits]


def search_button(user) -> None:
    groups: Groups = []

    def draw() -> None:
        found = find(groups, box.value or "")
        results.clear()
        with results:
            for key, hits in found:
                _draw_group(key, hits)
            if not found and (box.value or "").strip():
                ui.label(t("search_nothing")).classes("text-grey-8")

    def open_first() -> None:
        found = find(groups, box.value or "")
        if found:
            hit = found[0][1][0]
            ui.navigate.to(hit.url, new_tab=hit.new_tab)

    async def open_search() -> None:
        nonlocal groups
        dialog.open()
        groups = await load_groups(user)
        draw()

    with ui.dialog().props("position=top") as dialog, ui.card().classes("w-full max-w-xl no-wrap"):
        box = ui.input(t("global_search"), on_change=draw).props(
            "outlined autofocus clearable debounce=150").classes("w-full").mark("global-search")
        box.props["hint"] = t("global_search_hint")
        box.on("keydown.enter", open_first)
        results = ui.column().classes("w-full gap-0 mt-2").props("aria-live=polite")

    button = ui.button(icon="search", on_click=open_search).props("flat round dense color=white").mark("global-search-open")
    button.props["aria-label"] = t("global_search")
    button.tooltip(t("global_search"))


def _draw_group(key: str, hits: list[Hit]) -> None:
    with ui.list().props("dense").classes("w-full"):
        ui.item_label(t(key)).props("header").classes("text-grey-8")
        for hit in hits[:MAX_PER_GROUP]:
            _draw_hit(hit)
        if len(hits) > MAX_PER_GROUP:
            ui.label(t("search_more", count=len(hits) - MAX_PER_GROUP)).classes("text-xs text-grey-8 px-4")


def _draw_hit(hit: Hit) -> None:
    item = ui.item().props("clickable").classes("rounded").mark("search-hit")
    item.props["href"] = hit.url
    if hit.new_tab:
        item.props["target"] = "_blank"
    with item, ui.item_section():
        ui.item_label(hit.title)
        if hit.detail:
            ui.item_label(hit.detail).props("caption lines=1")
