"""Reusable input widgets used in admin settings forms."""

import asyncio
import inspect
from datetime import date

from nicegui import ui

from not_dot_net.frontend.i18n import SUPPORTED_LOCALES, t
from not_dot_net.frontend.theme import heading


def activatable(element, on_activate, *, keys_on_self: bool = False):
    """Tab reaches it, Enter or Space activates it, screen readers call it a button (UX-5).

    `keys_on_self` when the element holds inputs of its own: Enter typed in
    them must not bubble up and toggle it."""
    suffix = ".self" if keys_on_self else ""
    element.props("tabindex=0 role=button")
    element.on("click", on_activate)
    element.on(f"keydown.enter{suffix}", on_activate)
    element.on(f"keydown.space.prevent{suffix}", on_activate)
    return element


def date_input(label: str, value: str = "") -> ui.input:
    """A date field with a calendar; the text stays editable as YYYY-MM-DD."""
    readable = {t("invalid_date"): lambda v: not v or iso_date(v) is not None}
    with ui.input(label=label, value=value, validation=readable).props("outlined dense") as inp:
        with ui.menu().props("no-parent-event") as menu:
            ui.date(on_change=lambda e: (inp.set_value(e.value), menu.close()))
        with inp.add_slot("append"):
            ui.icon("edit_calendar").on("click", menu.open).classes("cursor-pointer")
    inp.props["hint"] = t("date_format_hint")
    return inp


def iso_date(value) -> date | None:
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def one_at_a_time(refresh):
    """Make overlapping calls of a page refresh run one after the other.

    A refresh empties its container, awaits the database, then draws. The
    page's own first load and the shell's tab refresh overlap, and two runs
    that both emptied the container both draw into it: everything twice.
    """
    lock = asyncio.Lock()

    async def serialized():
        async with lock:
            await refresh()

    return serialized


class ConfirmDialog(ui.dialog):
    """Dialog that runs `on_confirm` only after the user confirms.

    `confirm()` is the same entry point the button uses, so tests exercise the
    real path. A raising action leaves the dialog open — the caller's notify
    would otherwise disappear along with it.
    """

    def __init__(self, message: str, on_confirm, *, confirm_label: str, confirm_icon: str):
        super().__init__()
        self._on_confirm = on_confirm
        with self, ui.card():
            ui.label(message).classes("text-bold")
            with ui.row():
                action_button(confirm_label, self.confirm, icon=confirm_icon).props(
                    "color=negative"
                )
                ui.button(t("cancel"), on_click=self.close).props("flat")

    async def confirm(self) -> None:
        result = self._on_confirm()
        if inspect.isawaitable(result):
            await result
        self.close()


def confirm_dialog(
    message: str,
    on_confirm,
    *,
    confirm_label: str | None = None,
    confirm_icon: str = "delete_forever",
) -> ConfirmDialog:
    """Build (but do not open) a confirmation dialog. Call `.open()` to show it."""
    return ConfirmDialog(
        message, on_confirm,
        confirm_label=confirm_label or t("confirm"),
        confirm_icon=confirm_icon,
    )


def action_button(text: str, on_click, *, group: list | None = None, **kwargs) -> ui.button:
    """A button that can't run its action twice at once.

    Every button in `group` (shared list, e.g. Approve/Reject) is disabled
    while the action runs. Disabling happens in a synchronous handler on
    purpose: NiceGUI runs an async handler's body later, as a background
    task, so a second queued click would still find the button enabled.
    NiceGUI drops events from disabled elements server-side.
    """
    siblings = group if group is not None else []

    def start():
        for b in siblings:
            b.disable()
        button.props("loading")
        return run()

    async def run():
        try:
            result = on_click()
            if inspect.isawaitable(result):
                await result
        finally:
            button.props(remove="loading")
            for b in siblings:
                b.enable()

    button = ui.button(text, on_click=start, **kwargs)
    siblings.append(button)
    return button


def as_date_range(value) -> dict[str, str] | None:
    """A `ui.date(range)` value as {"from", "to"}, or None when empty.

    QDate in range mode emits a plain date string, not a dict, when the start
    and end are the same day (quasar.umd.js: `initHash === finalHash ? day`).
    """
    if isinstance(value, str):
        return {"from": value, "to": value} if value else None
    return value or None


def options_with(options, value, *, label: str | None = None):
    """`options` plus `value` if it is missing, so ui.select can show it.

    ui.select raises ValueError on a value outside its options, and stored
    data outlives what is offered: a deactivated term, an inactive owner, a
    deleted role. Dict options get `label` (default: the value as text).
    """
    if value is None or value in options:
        return options
    if isinstance(options, dict):
        return {**options, value: label if label is not None else str(value)}
    return [*options, value]


def chip_list_editor(
    value: list[str],
    *,
    label: str = "",
    suggestions: list[str] | None = None,
):
    """Chip-style multi-value text input. Reads/writes a `list[str]`.

    Without suggestions: a free-form tags editor (`ui.input_chips`).
    With suggestions: a Quasar q-select in `use-chips` + `use-input` mode.
    Current values are merged into the options — QSelect only renders chips
    for values present in options, so out-of-list values would otherwise
    be invisible in the browser.
    """
    if suggestions is None:
        return ui.input_chips(
            label or None,
            value=list(value),
            new_value_mode="add-unique",
        ).props("outlined dense stack-label").classes("w-full")
    options = list(dict.fromkeys([*suggestions, *value]))
    select = ui.select(
        options=options,
        value=list(value),
        label=label or None,
        multiple=True,
        new_value_mode="add-unique",
    ).props('use-chips use-input outlined dense stack-label input-debounce=0').classes("w-full")
    return select



class SidePanel:
    """One item's details at the right edge of the page, over most of it on a phone."""

    def __init__(self):
        self._dialog = ui.dialog().props("position=right full-height").mark("side-panel")
        with self._dialog, ui.card().classes("w-full sm:w-[30rem] max-w-full no-wrap overflow-auto"):
            with ui.row().classes("w-full items-center justify-between no-wrap"):
                self._title = heading("")
                close = ui.button(icon="close", on_click=self.close).props("flat round dense").mark("side-panel-close")
                close.props["aria-label"] = t("close")
            self._body = ui.column().classes("w-full gap-2")

    def open(self, title: str) -> ui.column:
        """Empty, titled and shown; draw into the column returned."""
        self._title.set_text(title)
        self._body.clear()
        self._dialog.open()
        return self._body

    def close(self) -> None:
        self._dialog.close()


class KeyedChipEditor:
    """Editor for `dict[str, list[str]]`.

    Renders a vertical stack of rows: `[key input | chip_list_editor | trash]`,
    plus an "Add" row at the bottom. The current value is exposed via the
    `value` property.
    """

    def __init__(self, value: dict[str, list[str]], *, key_label: str = "Key"):
        self._key_label = key_label
        self._rows: dict[str, dict] = {}
        self._on_change = []
        self._container = ui.column().classes("w-full gap-2")
        with self._container:
            for k, vs in (value or {}).items():
                self._add_row(k, list(vs))
            self._add_button = ui.button(t("add_row"), on_click=self._on_add).props("flat dense color=primary")

    @property
    def value(self) -> dict[str, list[str]]:
        """Current contents, keyed by whatever the key inputs now say.

        Two rows can end up sharing a key (the admin renames one to match
        another); a plain dict comprehension silently kept only the last, losing
        the other row's values on save. Merge instead, and drop blank keys
        rather than producing a "" entry.
        """
        merged: dict[str, list[str]] = {}
        for row in self._rows.values():
            key = (row["key_input"].value or "").strip()
            if not key:
                continue
            existing = merged.setdefault(key, [])
            existing.extend(v for v in row["chip"].value if v not in existing)
        return merged

    @value.setter
    def value(self, new: dict[str, list[str]]) -> None:
        for key in list(self._rows):
            self.remove_key(key)
        for key, values in new.items():
            self.add_key(key, list(values))

    def on_value_change(self, callback) -> None:
        self._on_change.append(callback)

    def _changed(self, _event=None) -> None:
        for callback in self._on_change:
            callback(self)

    def add_key(self, key: str, values: list[str] | None = None) -> None:
        with self._container:
            self._add_row(key, values or [])
            self._add_button.move(self._container)

    def remove_key(self, key: str) -> None:
        row = self._rows.pop(key, None)
        if row:
            row["container"].delete()
            self._changed()

    def set_values(self, key: str, values: list[str]) -> None:
        row = self._rows.get(key)
        if row:
            row["chip"].value = list(values)

    def _add_row(self, key: str, values: list[str]):
        row_container = ui.row().classes("w-full items-center gap-2 no-wrap")
        with row_container:
            key_input = ui.input(label=self._key_label, value=key).props("dense outlined stack-label").classes("w-40")
            chip = chip_list_editor(values)
            key_input.on_value_change(self._changed)
            chip.on_value_change(self._changed)
            ui.button(
                icon="delete", on_click=lambda k=key: self.remove_key(k),
            ).props("flat dense round color=negative").tooltip(t("delete"))
        self._rows[key] = {"container": row_container, "key_input": key_input, "chip": chip}

    def _on_add(self):
        new_key = f"key_{len(self._rows) + 1}"
        self.add_key(new_key, [])

    def mark(self, *markers: str) -> "KeyedChipEditor":
        self._container.mark(*markers)
        return self

    def tooltip(self, text: str) -> "KeyedChipEditor":
        self._container.tooltip(text)
        return self


def keyed_chip_editor(value: dict[str, list[str]], *, key_label: str = "Key") -> KeyedChipEditor:
    return KeyedChipEditor(value, key_label=key_label)


def show_password_once(password: str, on_close=None, message_key: str = "initial_password_copy_now"):
    """Show a generated password once. Not stored anywhere in the frontend.

    Persistent: Esc or a backdrop click would lose the password for good and
    skip `on_close`, so the only way out is the Close button."""
    dlg = ui.dialog().props("persistent")
    with dlg, ui.card():
        ui.label(t(message_key)).classes("text-bold")
        ui.label(password).classes("font-mono text-lg p-2 bg-grey-2")

        def _copy():
            ui.run_javascript(f"navigator.clipboard.writeText({password!r})")
            ui.notify(t("copied"), type="positive")

        def _close():
            dlg.close()
            if on_close:
                on_close()

        with ui.row():
            ui.button(t("copy"), on_click=_copy).props("color=primary")
            ui.button(t("close"), on_click=_close).props("flat")
    dlg.open()
    return dlg


def translation_grid(texts, glossaries: dict[str, dict[str, str]], on_change) -> None:
    """One row per text, one box per language; `on_change(locale, text, shown)`."""
    with ui.grid(columns=1 + len(SUPPORTED_LOCALES)).classes("w-full items-center gap-2"):
        ui.label("")
        for locale in SUPPORTED_LOCALES:
            ui.label(locale.upper()).classes("text-bold")
        for text in texts:
            ui.label(text)
            for locale in SUPPORTED_LOCALES:
                box = ui.input(
                    value=glossaries.get(locale, {}).get(text, ""), placeholder=text,
                    on_change=lambda e, loc=locale, txt=text: on_change(loc, txt, e.value or ""),
                ).props("dense outlined").mark(f"translation-{locale}")
                box.props["aria-label"] = f"{text} ({locale.upper()})"
