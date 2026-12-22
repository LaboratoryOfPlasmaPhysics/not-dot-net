"""Leaving a page: a message for the next one, a warning when typed text would be lost."""

import json

from nicegui import app, ui

from not_dot_net.frontend.i18n import t

_MESSAGE_KEY = "message_for_next_page"

# A page with one form uses the flag; Settings holds many forms, each saved alone.
_WARN_BEFORE_LEAVING = (
    "if (!window.ndnGuardsLeaving) { window.ndnGuardsLeaving = true;"
    " window.addEventListener('beforeunload', (e) => {"
    " if (window.ndnUnsaved || window.ndnUnsavedForms?.size) e.preventDefault(); }); }"
)


def leave_to(url: str, message: str, color: str = "positive") -> None:
    """Go to `url` and show `message` there: `ui.notify` dies with this page."""
    app.storage.user[_MESSAGE_KEY] = {"message": message, "color": color}
    nothing_unsaved()
    ui.navigate.to(url)


def show_message_left() -> None:
    """Called by every page that `leave_to` can lead to."""
    left = app.storage.user.pop(_MESSAGE_KEY, None)
    if left:
        ui.notify(left["message"], color=left["color"], multi_line=True)


def guard_unsaved(widgets, form: str | None = None) -> None:
    """The browser asks before leaving once one of `widgets` was changed."""
    ui.run_javascript(_WARN_BEFORE_LEAVING)
    for widget in widgets:
        if hasattr(widget, "on_value_change"):
            widget.on_value_change(lambda _: something_unsaved(form))


def something_unsaved(form: str | None = None) -> None:
    if form is None:
        ui.run_javascript("window.ndnUnsaved = true")
    else:
        ui.run_javascript(f"(window.ndnUnsavedForms ??= new Set()).add({json.dumps(form)})")


def nothing_unsaved(form: str | None = None) -> None:
    """`form`: that one was saved; without it, the whole page may be left."""
    if form is None:
        ui.run_javascript("window.ndnUnsaved = false; window.ndnUnsavedForms?.clear()")
    else:
        ui.run_javascript(f"window.ndnUnsavedForms?.delete({json.dumps(form)})")


class UnsavedChanges:
    """One form of a page holding several: the leave warning, and a note to draw beside its Save."""

    def __init__(self, widgets, form: str):
        self._form = form
        widgets = list(widgets)
        guard_unsaved(widgets, form)
        for widget in widgets:
            widget.on_value_change(lambda _: self._note.set_visibility(True))

    def draw_note(self) -> None:
        self._note = ui.label(t("unsaved_changes")).classes("text-sm text-warning self-center")
        self._note.set_visibility(False)

    def changed(self) -> None:
        something_unsaved(self._form)
        self._note.set_visibility(True)

    def saved(self) -> None:
        nothing_unsaved(self._form)
        self._note.set_visibility(False)


def guard_dialog(dialog: ui.dialog, form: str) -> None:
    """An edit window: only its own buttons close it, and closing it settles the matter."""
    dialog.props("persistent")
    guard_unsaved([e for e in dialog.descendants() if hasattr(e, "on_value_change")], form)
    dialog.on_value_change(lambda e: None if e.value else nothing_unsaved(form))
