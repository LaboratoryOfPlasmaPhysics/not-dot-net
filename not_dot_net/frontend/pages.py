"""Pages tab — list custom pages, read one in place, inline editor for authorized users."""

import json
import re
import uuid
from functools import partial
from urllib.parse import quote

from nicegui import ui


from not_dot_net.backend.db import User
from not_dot_net.backend.page_files import list_page_files, page_file_count, page_file_url
from not_dot_net.backend.page_service import (
    MANAGE_PAGES,
    PAGE_FILE_MAX_MB,
    attach_page_file,
    create_page,
    remove_page_file,
    delete_page,
    for_reader,
    group_by_section,
    link_translation,
    list_pages,
    other_language,
    save_section_names,
    section_glossary,
    section_names_config,
    translation_of,
    update_page,
)
from not_dot_net.backend.permissions import check_permission, has_permissions
from not_dot_net.backend.text import plain
from not_dot_net.frontend.i18n import get_locale, t
from not_dot_net.frontend.errors import notify_error
from not_dot_net.frontend.page_content import language_tag, page_markdown, section_block
from not_dot_net.frontend.public_page import other_version, read_in_label, reader_version, visible_page
from not_dot_net.frontend.widgets import confirm_dialog, one_at_a_time, translation_grid
from not_dot_net.frontend.theme import heading

# A plain click opens the page in place, so the list keeps its search; a
# ctrl/middle click still follows the href into a new tab.
_IN_PLACE_CLICK = """(e) => {
  if (e.button === 0 && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey) { e.preventDefault(); emit(); }
}"""


def _slugify(text: str) -> str:
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_]+", "-", slug)
    return re.sub(r"-+", "-", slug).strip("-")


def page_in_tab_url(slug: str) -> str:
    return f"/?tab=pages&page={quote(slug, safe='')}"


def _section_names(pages) -> list[str]:
    return sorted({p.section for p in pages} - {""}, key=str.casefold)


def page_matches(pages, query: str) -> list:
    """Pages whose title holds the query, then those whose text does."""
    q = plain(query).strip()
    if not q:
        return list(pages)
    by_title = [p for p in pages if q in plain(p.title)]
    in_title = {id(p) for p in by_title}
    return by_title + [p for p in pages if id(p) not in in_title and q in plain(p.content)]


def render(user: User, open_slug: str | None = None):
    tab = _PagesTab(user)
    pending = [open_slug]

    @one_at_a_time
    async def refresh():
        await tab.draw_list()
        if pending[0]:
            slug, pending[0] = pending[0], None
            await tab.open_address(slug)

    ui.timer(0, refresh, once=True)
    return refresh


class _PagesTab:
    """The list and the page being read share one place; Back shows the list
    as it was left (search, open drafts)."""

    def __init__(self, user: User):
        self.user = user
        self.can_manage = False
        self.section_glossary: dict[str, str] = {}
        self.query = ""
        self.drafts_open = False
        self.list_box = ui.column().classes("w-full").mark("pages-list")
        self.view_box = ui.column().classes("w-full max-w-3xl").mark("page-view")
        self.view_box.set_visibility(False)

    async def draw_list(self) -> None:
        self.can_manage = await has_permissions(self.user, MANAGE_PAGES)
        pages = await list_pages(published_only=not self.can_manage)
        self.section_glossary = await section_glossary(get_locale())
        sections = _section_names(pages)
        self.list_box.clear()
        with self.list_box:
            with ui.row().classes("items-center justify-end w-full mb-3"):
                if self.can_manage and sections:
                    ui.button(t("section_names"), icon="translate",
                              on_click=lambda: self.name_sections(sections)).props(
                        "flat color=primary").mark("section-names")
                if self.can_manage:
                    ui.button(t("new_page"), icon="add", on_click=lambda: self.edit(None)).props(
                        "flat color=primary")
            if not pages:
                # Not page_not_found: an empty list is a normal state, not an error.
                ui.label(t("pages_empty")).classes("text-grey-8")
                return
            search = ui.input(placeholder=t("page_search"), value=self.query).props(
                "outlined dense clearable debounce=200"
            ).classes("w-full max-w-md mb-2").mark("page-search")
            search.props["aria-label"] = t("page_search")
            with search.add_slot("prepend"):
                ui.icon("search")
            listing = ui.column().classes("w-full gap-0").mark("pages-listing")

        def draw():
            self.query = search.value or ""
            listing.clear()
            with listing:
                self._draw_pages(page_matches(pages, self.query), searching=bool(self.query.strip()))

        search.on_value_change(lambda _: draw())
        draw()

    def _draw_pages(self, pages, searching: bool) -> None:
        if not pages:
            ui.label(t("page_search_empty")).classes("text-grey-8")
            return
        # Apart from the published pages: a draft whose translation is already out must stay listed.
        drafts = for_reader([p for p in pages if not p.published], get_locale())
        self._draw_sections(for_reader([p for p in pages if p.published], get_locale()))
        if drafts:
            # Closed by default: dozens of imported drafts must not bury the real pages.
            # A search opens it, or the hits it holds would stay hidden.
            block = ui.expansion(t("page_drafts_section", n=len(drafts)), icon="edit_note",
                                 value=searching or self.drafts_open).classes("w-full")
            block.on_value_change(lambda e: setattr(self, "drafts_open", e.value))
            with block:
                self._draw_sections(drafts)

    def _draw_sections(self, pages) -> None:
        for section, members in group_by_section(pages, self.section_glossary):
            with section_block(section):
                for page in members:
                    self._page_card(page)

    def _page_card(self, page) -> None:
        with ui.card().classes("w-full q-py-sm q-px-md"):
            with ui.row().classes("items-center justify-between w-full no-wrap"):
                with ui.row().classes("items-center gap-2"):
                    ui.link(page.title, page_in_tab_url(page.slug)).classes(
                        "text-subtitle1 font-bold").mark("page-open").on(
                        "click", partial(self.open_slug, page.slug), js_handler=_IN_PLACE_CLICK)
                    language_tag(page)
                if self.can_manage:
                    with ui.row().classes("gap-1 no-wrap"):
                        edit = ui.button(icon="edit", on_click=lambda p=page: self.edit(p)).props(
                            "flat dense round color=primary size=sm").tooltip(t("edit")).mark("page-edit")
                        delete = ui.button(icon="delete", on_click=lambda p=page: self.ask_delete(p)).props(
                            "flat dense round color=negative size=sm").tooltip(t("delete")).mark("page-delete")
                        # Set, not parsed from a props string: a quote in a title would inject props.
                        edit.props["aria-label"] = t("edit_named", name=page.title)
                        delete.props["aria-label"] = t("delete_named", name=page.title)

    async def name_sections(self, sections: list[str]) -> None:
        changes: dict[str, dict[str, str]] = {}
        with ui.dialog() as dialog, ui.card().classes("w-full max-w-2xl"):
            dialog.props["aria-label"] = t("section_names")
            heading(t("section_names"))
            ui.label(t("section_names_help")).classes("text-sm text-grey-8")
            translation_grid(sections, (await section_names_config.get()).translations,
                             lambda locale, typed, shown: changes.setdefault(locale, {}).update({typed: shown}))

            async def save():
                try:
                    await save_section_names(changes, actor=self.user)
                except PermissionError as e:
                    notify_error(e)
                    return
                dialog.close()
                ui.notify(t("section_names_saved"), color="positive")
                await self.draw_list()

            with ui.row().classes("w-full justify-end"):
                ui.button(t("cancel"), on_click=dialog.close).props("flat")
                ui.button(t("save"), on_click=save).props("color=primary").mark("section-names-save")
        dialog.open()

    def ask_delete(self, page) -> None:
        question = t("confirm_delete_page" if page.published else "confirm_delete_draft", title=page.title)
        if files := page_file_count(page.id):
            question += " " + t("confirm_delete_files", n=files)

        async def do_delete():
            if not await self._allowed():
                return
            await delete_page(page.id, actor=self.user)
            ui.notify(t("page_deleted"), color="positive")
            await self.draw_list()

        confirm_dialog(question, do_delete, confirm_label=t("delete")).open()

    async def _allowed(self) -> bool:
        try:
            await check_permission(self.user, MANAGE_PAGES)
            return True
        except PermissionError:
            ui.notify(t("permission_denied"), color="negative")
            return False

    async def open_slug(self, slug: str) -> None:
        await self._show(await visible_page(slug, self.user))

    async def open_address(self, slug: str) -> None:
        """A shared link leads each reader to the version in their language."""
        await self._show(await reader_version(slug, self.user))

    def back(self) -> None:
        self.view_box.set_visibility(False)
        self.list_box.set_visibility(True)

    async def _show(self, page) -> None:
        other = await other_version(page, self.user) if page is not None else None
        self.view_box.clear()
        with self.view_box:
            with ui.row().classes("items-center w-full gap-2"):
                ui.button(t("back_to_pages"), icon="arrow_back", on_click=self.back).props(
                    "flat").mark("page-view-back")
                ui.space()
                if other is not None:
                    ui.button(read_in_label(other.language), icon="translate",
                              on_click=lambda: self.open_slug(other.slug)).props(
                        f"flat no-caps color=primary lang={other.language}").mark("page-other-language")
                if page is not None and self.can_manage:
                    ui.button(t("edit"), icon="edit", on_click=lambda: self.edit(page)).props(
                        "flat color=primary").mark("page-view-edit")
                    if not page.published:
                        ui.button(t("page_publish"), icon="publish", on_click=lambda: self.publish(page)).props(
                            "unelevated color=primary").mark("page-view-publish")
            if page is None:
                heading(t("page_not_found"))
            else:
                heading(page.title, "text-h4 text-weight-light").style("color: #0F52AC")
                if not page.published:
                    ui.label(t("page_draft_banner")).classes(
                        "w-full q-pa-sm text-weight-medium bg-orange-2 text-warning rounded-borders")
                page_markdown(page.content, language=page.language)
        self.list_box.set_visibility(False)
        self.view_box.set_visibility(True)

    async def publish(self, page) -> None:
        if not await self._allowed():
            return
        await update_page(page.id, actor=self.user, published=True)
        ui.notify(t("page_published_now"), color="positive")
        await self.draw_list()
        await self.open_slug(page.slug)

    async def edit(self, page) -> None:
        await _show_editor(self.user, page, on_saved=self._saved)

    async def _saved(self, page) -> None:
        reading = self.view_box.visible
        await self.draw_list()
        if reading:
            await self.open_slug(page.slug)


_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>])")


def markdown_file_link(slug: str, name: str) -> str:
    """A Markdown link to a page file; the name is escaped so `_` or `*` stay literal."""
    return f"[{_MD_SPECIAL.sub(r'\\\1', name)}]({page_file_url(slug, name)})"


def _size(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{max(1, round(n / 1024))} kB"


def _files_strip(user: User, page) -> None:
    """The page's files: open, copy a Markdown link, remove; and an upload button."""
    with ui.row().classes("items-center gap-2 w-full"):
        ui.label(t("page_files")).classes("text-caption text-grey-8")
        if page is None:
            ui.label(t("page_files_after_save")).classes("text-caption text-grey-8")
            return
        box = ui.row().classes("items-center gap-1").mark("page-files")

        def draw() -> None:
            box.clear()
            with box:
                for name, size in list_page_files(page.id):
                    with ui.row().classes("items-center gap-0 q-px-sm rounded-borders bg-grey-2 no-wrap"):
                        ui.link(name, page_file_url(page.slug, name), new_tab=True).classes("text-body2")
                        ui.label(_size(size)).classes("text-caption text-grey-8 q-ml-xs")
                        copy = ui.button(icon="content_copy", on_click=lambda n=name: copy_link(n)).props(
                            "flat dense round size=sm").mark("page-file-copy")
                        remove = ui.button(icon="close", on_click=lambda n=name: ask_remove(n)).props(
                            "flat dense round size=sm color=negative").mark("page-file-remove")
                        # Set, not parsed from a props string: a file name may hold a quote.
                        copy.props["aria-label"] = t("page_file_copy", name=name)
                        remove.props["aria-label"] = t("page_file_remove", name=name)

        def copy_link(name: str) -> None:
            ui.clipboard.write(markdown_file_link(page.slug, name))
            ui.notify(t("page_file_copied"), color="positive")

        def ask_remove(name: str) -> None:
            async def do_remove():
                try:
                    await remove_page_file(page.id, name, actor=user)
                except (PermissionError, ValueError) as e:
                    notify_error(e)
                    return
                ui.notify(t("page_file_removed"), color="positive")
                draw()

            confirm_dialog(t("confirm_remove_page_file", name=name), do_remove,
                           confirm_label=t("delete")).open()

        async def on_upload(e) -> None:
            # Size before read: max_file_size is only enforced in the browser.
            if e.file.size() > PAGE_FILE_MAX_MB * 1024 * 1024:
                ui.notify(t("page_file_too_large", max_mb=PAGE_FILE_MAX_MB), color="negative")
                return
            try:
                stored = await attach_page_file(page.id, e.file.name, await e.file.read(), actor=user)
            except (PermissionError, ValueError) as exc:
                notify_error(exc)
                return
            ui.notify(t("page_file_added", name=stored), color="positive")
            draw()

        uploader = ui.upload(on_upload=on_upload, auto_upload=True, multiple=True,
                             max_file_size=PAGE_FILE_MAX_MB * 1024 * 1024).classes("hidden")
        ui.button(t("page_file_upload"), icon="attach_file", on_click=lambda: uploader.run_method("pickFiles")).props(
            "flat dense size=sm color=primary").mark("page-file-upload")
        draw()


def _format_help() -> ui.dialog:
    with ui.dialog() as dialog, ui.card().classes("w-full max-w-lg"):
        heading(t("page_format_help_title"))
        page_markdown(t("page_format_help_body"))
        with ui.row().classes("w-full justify-end"):
            ui.button(t("close"), on_click=dialog.close).props("flat")
    return dialog


def _possible_translations(pages, page, language: str) -> dict[str, str]:
    """Pages that may be the version of `page` in the other language: those in
    that language or in none declared, and not already linked to a third page."""
    own_group = page.translation_group if page else ""
    return {
        str(p.id): p.title for p in pages
        if (page is None or p.id != page.id)
        and p.language in ("", other_language(language))
        and p.translation_group in ("", own_group)
    }


async def _show_editor(user: User, page=None, on_saved=None):
    editing = page is not None
    all_pages = await list_pages(published_only=False)
    sections = _section_names(all_pages)
    translation = await translation_of(page) if editing else None
    name = t("edit_named", name=page.title) if editing else t("new_page")

    def values() -> tuple:
        return (title_input.value, slug_input.value, section_input.value or "", order_input.value,
                published_toggle.value, content_input.value, language_input.value, translation_input.value)

    def cancel():
        if values() != initial:
            confirm_dialog(
                t("confirm_discard_changes"), dialog.close,
                confirm_label=t("discard"), confirm_icon="delete",
            ).open()
        else:
            dialog.close()

    # Persistent: Escape or a click outside would drop the text typed.
    with ui.dialog().props("maximized persistent") as dialog, ui.card().classes("w-full h-full"):
        dialog.props["aria-label"] = name  # set, not parsed: the title may hold a quote
        with ui.row().classes("items-start gap-3 w-full"):
            title_input = ui.input(
                t("page_title"), value=page.title if editing else "",
                validation={t("required_field"): lambda v: bool((v or "").strip())},
            ).props("outlined dense").classes("flex-grow").mark("page-title-input")

            slug_input = ui.input(
                t("page_slug"), value=page.slug if editing else "",
            ).props('outlined dense prefix="/pages/"').classes("w-72").mark("page-slug-input")

            section_input = ui.select(
                sections, label=t("page_section"), value=(page.section or None) if editing else None,
                with_input=True, new_value_mode="add-unique", clearable=True,
            ).props("outlined dense").classes("w-56").mark("page-section-input")

            language_input = ui.select(
                {"": t("page_language_none"), "en": "English", "fr": "Français"},
                label=t("page_language"), value=page.language if editing else "",
            ).props("outlined dense").classes("w-40").mark("page-language-input")

            translation_input = ui.select(
                {}, label=t("page_translation"), with_input=True, clearable=True,
            ).props("outlined dense").classes("w-64").mark("page-translation-input")

            def offer_translations(chosen=None):
                language = language_input.value
                translation_input.set_visibility(bool(language))
                options = _possible_translations(all_pages, page, language) if language else {}
                translation_input.set_options(options, value=chosen if chosen in options else None)

            offer_translations(str(translation.id) if translation else None)
            language_input.on_value_change(lambda _: offer_translations(translation_input.value))

            order_input = ui.number(
                t("page_sort_order"), value=page.sort_order if editing else 0,
            ).props("outlined dense").classes("w-36")

            published_toggle = ui.switch(
                t("page_published"), value=page.published if editing else False,
            ).mark("page-published-input")

            ui.space()

            ui.button(t("cancel"), on_click=cancel).props("flat").mark("page-cancel")

            async def do_save():
                try:
                    await check_permission(user, MANAGE_PAGES)
                except PermissionError:
                    ui.notify(t("permission_denied"), color="negative")
                    return
                if not title_input.validate():
                    title_input.run_method("focus")
                    return
                fields = dict(
                    title=title_input.value.strip(),
                    slug=slug_input.value.strip() or _slugify(title_input.value),
                    content=content_input.value,
                    sort_order=int(order_input.value or 0),
                    published=published_toggle.value,
                    section=section_input.value or "",
                    language=language_input.value,
                )
                chosen = uuid.UUID(translation_input.value) if translation_input.value else None
                try:
                    if editing:
                        saved = await update_page(page.id, actor=user, **fields)
                    else:
                        saved = await create_page(author_id=user.id, actor=user, **fields)
                    linked = await translation_of(saved)
                    if chosen != (linked.id if linked else None):
                        await link_translation(saved.id, chosen, actor=user)
                except ValueError as e:
                    notify_error(e)
                    return
                ui.notify(t("page_saved"), color="positive")
                dialog.close()
                if on_saved is not None:
                    await on_saved(saved)

            ui.button(t("save"), icon="save", on_click=do_save).props("color=primary").mark("page-save")

        slug_warning = ui.label(t("page_slug_warning")).classes(
            "text-caption text-warning").mark("page-slug-warning")

        def warn_on_rename():
            slug_warning.set_visibility(
                editing and page.published and slug_input.value.strip() != page.slug)

        slug_input.on_value_change(lambda _: warn_on_rename())
        warn_on_rename()

        if not editing:
            title_input.on_value_change(
                lambda e: slug_input.set_value(_slugify(e.value))
            )

        _files_strip(user, page)

        help_dialog = _format_help()
        with ui.row().classes("items-center w-full gap-2"):
            ui.label(t("page_content")).classes("text-caption text-grey-8")
            ui.button(t("page_format_help"), icon="help_outline", on_click=help_dialog.open).props(
                "flat dense size=sm color=primary").mark("page-format-help")

        # Side-by-side: CodeMirror editor + live preview
        with ui.splitter(value=50).classes("w-full flex-grow") as splitter:
            with splitter.before:
                content_input = ui.codemirror(
                    value=page.content if editing else "",
                    language="Markdown",
                    theme="githubLight",
                    line_wrapping=True,
                ).classes("w-full h-full").mark("page-content-input")

            with splitter.after:
                with ui.element("div").classes("pa-4 w-full h-full overflow-auto"):
                    preview = page_markdown(page.content if editing else "")

        content_input.on_value_change(lambda e: preview.set_content(e.value))

    initial = values()
    dialog.open()
    # CodeMirror builds its editable area after mount; name it for screen readers then.
    ui.run_javascript(
        f'setTimeout(() => getElement({content_input.id})?.$el?.querySelector(".cm-content")'
        f'?.setAttribute("aria-label", {json.dumps(t("page_content"))}), 500)'
    )
