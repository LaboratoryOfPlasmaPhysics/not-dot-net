"""How a page looks: its Markdown, styled the same in the page view and the
editor preview, and the section blocks the Pages tab and dashboard share."""

from nicegui import ui

from not_dot_net.frontend.i18n import get_locale, t

PAGE_EXTRAS = ["fenced-code-blocks", "tables", "cuddled-lists"]

# Greys are translucent so the same rules read in light and dark mode.
PAGE_CSS = """
.page-content { line-height: 1.6; overflow-wrap: anywhere; }
.page-content h1, .page-content h2, .page-content h3, .page-content h4 {
  line-height: 1.25; font-weight: 500; margin: 1.4em 0 .5em; }
.page-content h1 { font-size: 1.75rem; }
.page-content h2 { font-size: 1.45rem; border-bottom: 1px solid rgba(128,128,128,.25); padding-bottom: .2em; }
.page-content h3 { font-size: 1.2rem; }
.page-content h4 { font-size: 1.05rem; }
.page-content > :first-child { margin-top: 0; }
.page-content p { margin: 0 0 .8em; }
.page-content ul, .page-content ol { margin: 0 0 .8em; padding-left: 1.6em; }
.page-content ul { list-style: disc; }
.page-content ol { list-style: decimal; }
.page-content li { margin: .2em 0; }
.page-content li > p { margin: 0; }
.page-content table { border-collapse: collapse; margin: 1em 0; display: block; overflow-x: auto; max-width: 100%; }
.page-content th, .page-content td { overflow-wrap: normal; border: 1px solid rgba(128,128,128,.35); padding: .4em .7em; vertical-align: top; text-align: left; }
.page-content th { background: rgba(15,82,172,.08); font-weight: 600; }
.page-content tr:nth-child(even) td { background: rgba(128,128,128,.05); }
.page-content blockquote { margin: 1em 0; padding: .5em 1em; border-left: 4px solid rgba(15,82,172,.5);
  background: rgba(15,82,172,.05); color: inherit; opacity: .85; }
.page-content blockquote p { margin: .2em 0; }
.page-content code { font-size: .9em; padding: .1em .35em; border-radius: 4px; background: rgba(128,128,128,.15); }
.page-content pre { padding: .8em 1em; border-radius: 6px; overflow-x: auto; background: rgba(128,128,128,.1); }
.page-content pre code { padding: 0; background: none; }
.page-content hr { border: 0; border-top: 1px solid rgba(128,128,128,.3); margin: 1.5em 0; }
.page-content img { max-width: 100%; }
"""


def page_markdown(content: str, *, language: str = "") -> ui.markdown:
    ui.add_css(PAGE_CSS)
    text = ui.markdown(content, extras=PAGE_EXTRAS).classes("page-content w-full")
    return text.props(f"lang={language}") if language else text


def language_tag(page) -> None:
    """Warns that a page is not in the reader's language."""
    if page.language and page.language != get_locale():
        ui.badge(page.language.upper(), color="grey-4", text_color="grey-9").mark("page-language")


def section_block(name: str) -> ui.column:
    """A titled block for the pages of one section; "" is the no-section group."""
    block = ui.column().classes("w-full gap-1 mb-3").mark("page-section")
    with block:
        ui.label(name or t("page_no_section")).classes(
            "text-overline text-grey-8 q-mt-sm").mark("page-section-title")
    return block
