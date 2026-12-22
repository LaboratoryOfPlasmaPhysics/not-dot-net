"""Bespoke admin editor for stored vocabularies (Settings -> Vocabularies)."""

from nicegui import ui

from not_dot_net.backend.permissions import check_permission, check_settings_access
from not_dot_net.backend.vocabularies import (
    VocabulariesConfig, StoredVocabulary, VocabularyTerm,
    vocabularies_config, list_vocabularies,
)
from not_dot_net.backend.vocabulary_usage import VocabularyInUse, delete_vocabulary
from not_dot_net.frontend.i18n import t, get_locale
from not_dot_net.frontend.leaving import guard_dialog, guard_unsaved, something_unsaved
from not_dot_net.frontend.errors import notify_error
from not_dot_net.frontend.workflow_editor_options import display_name_to_key
from not_dot_net.frontend.theme import heading


async def save_vocabulary(vocabulary: StoredVocabulary, *, actor) -> None:
    """Validate (unique codes) and upsert one stored vocabulary."""
    await check_settings_access(actor, "vocabularies")
    codes = [term.code for term in vocabulary.terms]
    dupes = {c for c in codes if codes.count(c) > 1}
    if dupes:
        raise ValueError(f"duplicate code(s): {', '.join(sorted(dupes))}")
    cfg = await vocabularies_config.get()
    cfg.vocabularies[vocabulary.key] = vocabulary
    await vocabularies_config.set(cfg)


async def render(user) -> None:
    await check_permission(user, "manage_settings")
    container = ui.column().classes("w-full")

    async def refresh():
        container.clear()
        views = await list_vocabularies()
        cfg = await vocabularies_config.get()
        with container:
            for view in sorted(views, key=lambda v: v.key):
                with ui.row().classes("w-full items-center gap-2"):
                    name = view.label.get(get_locale()) or view.key
                    ui.label(name).classes("font-medium")
                    if view.source == "builtin":
                        ui.badge(t("vocab_system")).props("color=grey-8")
                    else:
                        stored = cfg.vocabularies[view.key]
                        ui.button(t("edit"),
                                  on_click=lambda s=stored: _open_term_editor(s, refresh, user)
                                  ).props("flat dense").mark(f"vocab-edit-{view.key}")
                        remove = ui.button(
                            icon="delete", on_click=lambda k=view.key, n=name: _confirm_delete(k, n, refresh, user),
                        ).props("flat dense color=negative").mark(f"vocab-delete-{view.key}")
                        remove.props["aria-label"] = f"{t('delete')} {name}"
            ui.button(t("vocab_new"), icon="add",
                      on_click=lambda: _prompt_new_vocabulary(cfg, refresh, user)).props("flat")

    await refresh()


def _prompt_new_vocabulary(cfg: VocabulariesConfig, on_done, user) -> None:
    dlg = ui.dialog()
    with dlg, ui.card():
        ui.label(t("vocab_new"))
        name = ui.input(t("vocab_name")).props("outlined dense")

        async def create():
            if not (name.value or "").strip():
                ui.notify(t("vocab_name_required"), color="warning")
                return
            key = display_name_to_key(name.value, set(cfg.vocabularies), fallback_prefix="vocab")
            try:
                await save_vocabulary(StoredVocabulary(key=key, label={get_locale(): name.value}), actor=user)
            except PermissionError as exc:
                notify_error(exc)
                return
            dlg.close()
            await on_done()

        ui.button(t("save"), on_click=create).props("color=primary")
    dlg.open()


def _usage_text(exc: VocabularyInUse) -> str:
    app_itself = [t("vocab_used_by_app")] if exc.by_app else []
    return t("vocab_in_use", usages=", ".join([*exc.forms, *app_itself]))


def _confirm_delete(key: str, name: str, on_done, user) -> None:
    dlg = ui.dialog()
    with dlg, ui.card():
        ui.label(t("vocab_confirm_delete", key=name))

        async def do():
            try:
                await delete_vocabulary(key, actor=user)
            except PermissionError as exc:
                notify_error(exc)
                return
            except VocabularyInUse as exc:
                ui.notify(_usage_text(exc), color="negative", multi_line=True)
                dlg.close()
                return
            dlg.close()
            await on_done()

        with ui.row():
            ui.button(t("delete"), on_click=do).props("color=negative").mark("vocab-delete-confirm")
            ui.button(t("cancel"), on_click=dlg.close).props("flat")
    dlg.open()


def _open_term_editor(vocabulary: StoredVocabulary, on_done, user) -> None:
    """Edit the terms table (code | en | fr | active) + allow_custom, then save."""
    dlg = ui.dialog().props("maximized")
    working = vocabulary.model_copy(deep=True)
    with dlg, ui.card().classes("w-full h-full"):
        heading(working.key)
        allow = ui.switch(t("vocab_allow_custom"), value=working.allow_custom)
        rows = ui.column().classes("w-full")

        def render_rows():
            rows.clear()
            last = len(working.terms) - 1
            with rows:
                for i, term in enumerate(working.terms):
                    with ui.row().classes("items-center gap-2"):
                        ui.input(t("vocab_code"), value=term.code,
                                 on_change=lambda e, i=i: _set(working, i, "code", e.value)
                                 ).props("outlined dense").mark(f"term-code-{i}")
                        ui.input(t("vocab_term_label_en"), value=term.labels.get("en", ""),
                                 on_change=lambda e, i=i: _set_label(working, i, "en", e.value)
                                 ).props('outlined dense placeholder="optional"')
                        ui.input(t("vocab_term_label_fr"), value=term.labels.get("fr", ""),
                                 on_change=lambda e, i=i: _set_label(working, i, "fr", e.value)
                                 ).props('outlined dense placeholder="optional"')
                        ui.switch(t("active"), value=term.active,
                                  on_change=lambda e, i=i: _set(working, i, "active", e.value))
                        up_btn = ui.button(icon="keyboard_arrow_up",
                                           on_click=lambda i=i: (_move(working, i, -1), changed())
                                           ).props("flat dense")
                        up_btn.tooltip(t("move_up"))
                        if i == 0:
                            up_btn.props("disable")
                        down_btn = ui.button(icon="keyboard_arrow_down",
                                             on_click=lambda i=i: (_move(working, i, +1), changed())
                                             ).props("flat dense")
                        down_btn.tooltip(t("move_down"))
                        if i == last:
                            down_btn.props("disable")
                        ui.button(icon="delete",
                                  on_click=lambda i=i: (_del(working, i), changed())
                                  ).props("flat dense color=negative").tooltip(t("delete"))

        def changed():
            something_unsaved("vocabulary")
            render_rows()
            guard_unsaved([e for e in rows.descendants() if hasattr(e, "on_value_change")], "vocabulary")

        def add_row():
            working.terms.append(VocabularyTerm(code="", labels={}))
            changed()

        async def save():
            working.allow_custom = allow.value
            try:
                await save_vocabulary(working, actor=user)
            except (ValueError, PermissionError) as exc:
                notify_error(exc)
                return
            dlg.close()
            await on_done()

        ui.button(t("vocab_add_term"), icon="add", on_click=add_row).props("flat").mark("term-add")
        render_rows()
        with ui.row():
            ui.button(t("save"), on_click=save).props("color=primary")
            ui.button(t("cancel"), on_click=dlg.close).props("flat")
    guard_dialog(dlg, "vocabulary")
    dlg.open()


def _set(voc: StoredVocabulary, i: int, attr: str, value) -> None:
    setattr(voc.terms[i], attr, value)


def _set_label(voc: StoredVocabulary, i: int, locale: str, value: str) -> None:
    if value:
        voc.terms[i].labels[locale] = value
    else:
        voc.terms[i].labels.pop(locale, None)


def _del(voc: StoredVocabulary, i: int) -> None:
    del voc.terms[i]


def _move(voc: StoredVocabulary, i: int, delta: int) -> None:
    j = i + delta
    if 0 <= j < len(voc.terms):
        voc.terms[i], voc.terms[j] = voc.terms[j], voc.terms[i]
