"""Colours, shared CSS and titles, the same on every page."""

from nicegui import app, ui

from not_dot_net.frontend.i18n import t

# Each one keeps 4.5:1 (WCAG 1.4.3) under white text, and as text on our palest
# backgrounds: the light grey boxes and the pink of an overdue card.
COLORS = {
    "primary": "#0F52AC",
    "positive": "#17692B",
    "warning": "#994400",
    "negative": "#C10015",
}
LINK_COLOR = "#0F52AC"

SHARED_CSS = f"""
@layer nicegui {{ .nicegui-link {{ color: {LINK_COLOR}; }} }}

/* Quasar's "0.0B / 0.00%" upload counter says nothing; each uploader states its limits (UX-19). */
.q-uploader__subtitle {{ display: none; }}

/* Messages show under the header and its tabs: at the bottom they covered the form buttons. */
.q-notifications__list--bottom {{ top: 108px; bottom: auto; }}

/* A phone link is a target for a finger: 24 px at least (WCAG 2.5.8). */
.ndn-tap {{ display: inline-flex; align-items: center; min-height: 24px; }}
"""


# A slow minute must show a slow page: past this, NiceGUI answers with its own
# English error page, which can't be replaced (its default is 3 s).
PAGE_TIMEOUT_S = 20


def apply_theme() -> None:
    """Once, at startup."""
    app.colors(**COLORS)
    ui.add_css(SHARED_CSS, shared=True)


def heading(text: str, classes: str = "text-h6", *, level: int = 2) -> ui.label:
    """A title that screen readers can list and jump to, unlike a big label."""
    return ui.label(text).classes(classes).props(f"role=heading aria-level={level}")


def page_heading(text: str) -> ui.label:
    return heading(text, "text-h5 text-weight-light mb-2", level=1).mark("page-title")


def set_page_title(name: str, *, waiting: int = 0) -> None:
    """`waiting`: how many requests wait for the reader, seen from another browser tab."""
    count = f"({waiting}) " if waiting else ""
    ui.page_title(f"{count}{name} – {t('app_name')}")
