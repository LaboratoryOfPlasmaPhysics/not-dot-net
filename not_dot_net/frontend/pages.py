"""Pages tab — list custom pages, inline editor for authorized users."""

import re

from nicegui import ui


from not_dot_net.backend.db import User
from not_dot_net.backend.page_service import (
    MANAGE_PAGES,
    create_page,
    delete_page,
    group_by_section,
    list_pages,
    update_page,
)
from not_dot_net.backend.permissions import check_permission, has_permissions
from not_dot_net.frontend.i18n import t
from not_dot_net.frontend.errors import notify_error
from not_dot_net.frontend.page_content import page_markdown, section_block
from not_dot_net.frontend.widgets import confirm_dialog, one_at_a_time


def _slugify(text: str) -> str:
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_]+", "-", slug)
    return re.sub(r"-+", "-", slug).strip("-")


def render(user: User):
    container = ui.column().classes("w-full")

    @one_at_a_time
    async def refresh():
        await _render_page_list(container, user)

    ui.timer(0, refresh, once=True)
    return refresh


async def _render_page_list(container, user: User):
    container.clear()
    can_manage = await has_permissions(user, MANAGE_PAGES)
    pages = await list_pages(published_only=not can_manage)

    with container:
        with ui.row().classes("items-center justify-between w-full mb-3"):
            ui.label(t("pages")).classes("text-h6")
            if can_manage:
                ui.button(
                    t("new_page"), icon="add",
                    on_click=lambda: _show_editor(container, user),
                ).props("flat color=primary")

        if not pages:
            # Not page_not_found: an empty list is a normal state, not an error.
            ui.label(t("pages_empty")).classes("text-grey")
            return

        search = ui.input(placeholder=t("page_search")).props(
            'outlined dense clearable debounce=200').classes("w-full max-w-md mb-2").mark("page-search")
        with search.add_slot("prepend"):
            ui.icon("search")
        listing = ui.column().classes("w-full gap-0").mark("pages-listing")

    def draw():
        query = (search.value or "").strip().casefold()
        shown = [p for p in pages if query in p.title.casefold()]
        listing.clear()
        with listing:
            _draw_pages(container, user, shown, can_manage, searching=bool(query))

    search.on_value_change(lambda _: draw())
    draw()


def _draw_pages(container, user: User, pages, can_manage: bool, searching: bool) -> None:
    if not pages:
        ui.label(t("page_search_empty")).classes("text-grey")
        return
    drafts = [p for p in pages if not p.published]
    _draw_sections(container, user, [p for p in pages if p.published], can_manage)
    if drafts:
        # Closed by default: dozens of imported drafts must not bury the real pages.
        # A search opens it, or the hits it holds would stay hidden.
        with ui.expansion(t("page_drafts_section", n=len(drafts)), icon="edit_note",
                          value=searching).classes("w-full"):
            _draw_sections(container, user, drafts, can_manage)


def _draw_sections(container, user: User, pages, can_manage: bool) -> None:
    for section, members in group_by_section(pages):
        with section_block(section):
            for page in members:
                _page_card(container, user, page, can_manage)


def _page_card(container, user: User, page, can_manage: bool) -> None:
    with ui.card().classes("w-full q-py-sm q-px-md"):
        with ui.row().classes("items-center justify-between w-full"):
            with ui.row().classes("items-center gap-2"):
                ui.link(page.title, f"/pages/{page.slug}").classes(
                    "text-subtitle1 font-bold"
                )
                if not page.published:
                    ui.badge(t("page_draft"), color="orange").props("dense")
            if can_manage:
                with ui.row().classes("gap-1"):
                    ui.button(
                        icon="edit",
                        on_click=lambda p=page: _show_editor(container, user, p),
                    ).props(
                        f'flat dense round color=primary size=sm aria-label="{t("edit")}"'
                    ).tooltip(t("edit")).mark("page-edit")

                    async def do_delete(p=page):
                        try:
                            await check_permission(user, MANAGE_PAGES)
                        except PermissionError:
                            ui.notify(t("permission_denied"), color="negative")
                            return
                        await delete_page(p.id, actor=user)
                        ui.notify(t("page_deleted"), color="positive")
                        await _render_page_list(container, user)

                    delete_dlg = confirm_dialog(
                        t("confirm_delete_page", title=page.title), do_delete,
                        confirm_label=t("delete"),
                    )
                    ui.button(
                        icon="delete", on_click=delete_dlg.open,
                    ).props(
                        f'flat dense round color=negative size=sm aria-label="{t("delete")}"'
                    ).tooltip(t("delete"))


def _is_dirty(initial: tuple[str, str], current: tuple[str, str]) -> bool:
    return initial != current


async def _show_editor(container, user: User, page=None):
    editing = page is not None
    sections = sorted({p.section for p in await list_pages(published_only=False)} - {""}, key=str.casefold)
    initial = (page.title, page.content) if editing else ("", "")

    def cancel():
        if _is_dirty(initial, (title_input.value, content_input.value)):
            confirm_dialog(
                t("confirm_discard_changes"), dialog.close,
                confirm_label=t("discard"), confirm_icon="delete",
            ).open()
        else:
            dialog.close()

    # Persistent: Escape or a click outside would drop the text typed.
    with ui.dialog().props("maximized persistent") as dialog, ui.card().classes("w-full h-full"):
        # Top bar: metadata + actions
        with ui.row().classes("items-center gap-3 w-full mb-2"):
            title_input = ui.input(
                t("page_title"), value=page.title if editing else "",
            ).props("outlined dense").classes("flex-grow")

            slug_input = ui.input(
                t("page_slug"), value=page.slug if editing else "",
            ).props("outlined dense").classes("w-48")

            section_input = ui.select(
                sections, label=t("page_section"), value=(page.section or None) if editing else None,
                with_input=True, new_value_mode="add-unique", clearable=True,
            ).props("outlined dense").classes("w-56").mark("page-section-input")

            order_input = ui.number(
                t("page_sort_order"), value=page.sort_order if editing else 0,
            ).props("outlined dense").classes("w-28")

            published_toggle = ui.switch(
                t("page_published"), value=page.published if editing else False,
            )

            ui.space()

            ui.button(t("cancel"), on_click=cancel).props("flat")

            async def do_save():
                try:
                    await check_permission(user, MANAGE_PAGES)
                except PermissionError:
                    ui.notify(t("permission_denied"), color="negative")
                    return
                if not title_input.value.strip():
                    ui.notify(t("required_field"), color="negative")
                    return
                slug_val = slug_input.value.strip() or _slugify(title_input.value)
                try:
                    if editing:
                        await update_page(
                            page.id,
                            actor=user,
                            title=title_input.value.strip(),
                            slug=slug_val,
                            content=content_input.value,
                            sort_order=int(order_input.value or 0),
                            published=published_toggle.value,
                            section=section_input.value or "",
                        )
                    else:
                        await create_page(
                            title=title_input.value.strip(),
                            slug=slug_val,
                            content=content_input.value,
                            author_id=user.id,
                            sort_order=int(order_input.value or 0),
                            published=published_toggle.value,
                            section=section_input.value or "",
                            actor=user,
                        )
                except ValueError as e:
                    notify_error(e)
                    return
                ui.notify(t("page_saved"), color="positive")
                dialog.close()
                await _render_page_list(container, user)

            ui.button(t("save"), icon="save", on_click=do_save).props("color=primary").mark("page-save")

        if not editing:
            title_input.on_value_change(
                lambda e: slug_input.set_value(_slugify(e.value))
            )

        # Side-by-side: CodeMirror editor + live preview
        with ui.splitter(value=50).classes("w-full flex-grow") as splitter:
            with splitter.before:
                content_input = ui.codemirror(
                    value=page.content if editing else "",
                    language="Markdown",
                    theme="githubLight",
                    line_wrapping=True,
                ).classes("w-full h-full")

            with splitter.after:
                with ui.element("div").classes("pa-4 w-full h-full overflow-auto"):
                    preview = page_markdown(page.content if editing else "")

        content_input.on_value_change(lambda e: preview.set_content(e.value))

    dialog.open()
