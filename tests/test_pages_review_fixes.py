"""The Pages-area review of 2026-12-15 (docs/ux-review-2026-12-15-pages.md):
a logged-in reader opens a page inside the Pages tab, a manager edits or
publishes it from there, and the editor guards every field."""

import asyncio

from nicegui import ui
from nicegui.testing import User

from not_dot_net.backend.page_files import page_file_count, save_page_file
from not_dot_net.backend.page_service import create_page, get_page
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.frontend.i18n import t
from not_dot_net.frontend.page_content import PAGE_CSS
from not_dot_net.frontend.pages import page_matches
from tests.test_draft_page_view import _login


async def _page(title: str, content: str = "x", published: bool = True, section: str = ""):
    return await create_page(title=title, slug=title.lower().replace(" ", "-"), content=content,
                             author_id=None, published=published, section=section, actor=SYSTEM_ACTOR)


def _one(user: User, marker: str):
    """The element with this marker, hidden or not (user.find sees visible ones only)."""
    [element] = [e for e in user.client.elements.values() if marker in e._markers]
    return element


async def _open_editor_from_view(user: User, slug: str):
    await user.open(f"/pages/{slug}")
    await user.should_see(marker="page-view-edit")
    user.find(marker="page-view-edit").click()
    await user.should_see(marker="page-save")


# 1 — Edit and Publish where the draft is read

async def test_a_manager_publishes_a_draft_from_its_page(user: User):
    await _page("Secret draft", "Draft body.", published=False)
    await _login(user, "ed@test.dev", role="editor")
    await user.open("/pages/secret-draft")
    await user.should_see(t("page_draft_banner"))
    user.find(marker="page-view-publish").click()
    await user.should_see(t("page_published_now"))
    assert (await get_page("secret-draft")).published is True
    await user.should_not_see(t("page_draft_banner"))


async def test_a_manager_edits_a_page_from_its_view_and_comes_back_to_it(user: User):
    await _page("Wifi", "Old text.")
    await _login(user, "ed@test.dev", role="editor")
    await _open_editor_from_view(user, "wifi")
    _one(user, "page-content-input").value = "New text."
    user.find(marker="page-save").click()
    await user.should_see(t("page_saved"))
    await user.should_see("New text.")
    assert _one(user, "page-view").visible


async def test_a_reader_gets_no_edit_or_publish(user: User):
    await _page("Wifi")
    await _login(user, "plain@test.dev", role="plain")
    await user.open("/pages/wifi")
    await user.should_see(marker="page-view")
    await user.should_not_see(marker="page-view-edit")
    await user.should_not_see(marker="page-view-publish")


async def test_a_published_page_offers_edit_but_not_publish(user: User):
    await _page("Wifi")
    await _login(user, "ed@test.dev", role="editor")
    await user.open("/pages/wifi")
    await user.should_see(marker="page-view-edit")
    await user.should_not_see(marker="page-view-publish")


# 3 — the app frame stays, and Back keeps the search

async def test_a_logged_in_reader_reads_a_page_inside_the_app(user: User):
    await _page("Wifi", "Wifi body.")
    await _login(user, "plain@test.dev", role="plain")
    await user.open("/pages/wifi")
    await user.should_see("Wifi body.")
    await user.should_see(marker="page-view-back")
    await user.should_see(t("dashboard"))  # the tab bar is there


async def test_back_returns_to_the_list_with_the_search_kept(user: User):
    await _page("Vpn access")
    await _page("Payslip")
    await _login(user, "plain@test.dev", role="plain")
    await user.open("/?tab=pages")
    await user.should_see(marker="page-search")
    user.find(marker="page-search").type("vpn")
    user.find(marker="page-open").trigger("click")
    await user.should_see(marker="page-view")
    assert not _one(user, "pages-list").visible
    user.find(marker="page-view-back").click()
    assert _one(user, "pages-list").visible
    assert _one(user, "page-search").value == "vpn"


# 2 — Cancel asks for any changed field

async def test_cancel_asks_when_only_the_published_switch_changed(user: User):
    await _page("Wifi")
    await _login(user, "ed@test.dev", role="editor")
    await _open_editor_from_view(user, "wifi")
    _one(user, "page-published-input").value = False
    user.find(marker="page-cancel").click()
    await user.should_see(t("confirm_discard_changes"))


# 4 — table cells don't break inside words

def test_table_cells_do_not_break_inside_words():
    assert ".page-content th, .page-content td { overflow-wrap: normal" in PAGE_CSS.replace("\n", " ")


# 5 — a missing title is shown on the field

async def test_a_missing_title_is_marked_on_the_field(user: User):
    await _login(user, "ed@test.dev", role="editor")
    await user.open("/?tab=pages")
    await user.should_see(t("new_page"))
    user.find(t("new_page")).click()
    await user.should_see(marker="page-save")
    user.find(marker="page-save").click()
    title = _one(user, "page-title-input")
    for _ in range(40):  # Save runs as a background task
        if title.error:
            break
        await asyncio.sleep(0.05)
    assert title.error == t("required_field")


# 6, 13 — names for assistive technology

async def test_search_and_row_buttons_have_names(user: User):
    await _page("Wifi")
    await _login(user, "ed@test.dev", role="editor")
    await user.open("/?tab=pages")
    await user.should_see(marker="page-search")
    assert _one(user, "page-search").props["aria-label"] == t("page_search")
    assert _one(user, "page-edit").props["aria-label"] == t("edit_named", name="Wifi")
    assert _one(user, "page-delete").props["aria-label"] == t("delete_named", name="Wifi")


# 7 — the search reads the text too, title hits first

def test_search_matches_text_and_puts_title_hits_first():
    class P:
        def __init__(self, title, content):
            self.title, self.content = title, content
    in_text, in_title, neither = P("Charter", "use the VPN"), P("Vpn", ""), P("Wifi", "")
    assert page_matches([in_text, in_title, neither], "vpn") == [in_title, in_text]


# 8 — renaming a published page's address warns

async def test_changing_a_published_slug_warns(user: User):
    await _page("Wifi")
    await _login(user, "ed@test.dev", role="editor")
    await _open_editor_from_view(user, "wifi")
    assert not _one(user, "page-slug-warning").visible
    _one(user, "page-slug-input").value = "wireless"
    assert _one(user, "page-slug-warning").visible


async def test_changing_a_draft_slug_does_not_warn(user: User):
    await _page("Wifi", published=False)
    await _login(user, "ed@test.dev", role="editor")
    await _open_editor_from_view(user, "wifi")
    _one(user, "page-slug-input").value = "wireless"
    assert not _one(user, "page-slug-warning").visible


# 10 — the delete dialog says what it deletes

async def test_deleting_a_draft_names_its_files(user: User, tmp_path, monkeypatch):
    monkeypatch.setenv("NDN_DATA_DIR", str(tmp_path))
    page = await _page("Wifi", published=False)
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        save_page_file(page.id, name, b"x")
    assert page_file_count(page.id) == 3
    await _login(user, "ed@test.dev", role="editor")
    await user.open("/?tab=pages")
    await user.should_see(marker="page-search")
    user.find(marker="page-search").type("wifi")
    user.find(marker="page-delete").click()
    await user.should_see(t("confirm_delete_draft", title="Wifi") + " " + t("confirm_delete_files", n=3))


# 11 — Markdown help in the editor

async def test_the_editor_offers_formatting_help(user: User):
    await _page("Wifi")
    await _login(user, "ed@test.dev", role="editor")
    await _open_editor_from_view(user, "wifi")
    user.find(marker="page-format-help").click()
    await user.should_see(t("page_format_help_title"))


# 12 — no "Draft" badge inside the Drafts block

async def test_drafts_block_rows_have_no_draft_badge(user: User):
    await _page("Wifi", published=False)
    await _login(user, "ed@test.dev", role="editor")
    await user.open("/?tab=pages")
    await user.should_see(marker="page-search")
    assert not [e for e in user.client.elements.values()
                if isinstance(e, ui.badge) and e.text == t("page_draft")]


# A title is data: it must never be parsed into element props.

EVIL = 'x" :onclick="alert(1)'


async def test_a_quote_in_a_title_does_not_inject_props(user: User):
    await create_page(title=EVIL, slug="evil", content="x", author_id=None, actor=SYSTEM_ACTOR)
    await _login(user, "ed@test.dev", role="editor")
    await user.open("/?tab=pages")
    await user.should_see(marker="page-search")
    edit, delete = _one(user, "page-edit"), _one(user, "page-delete")
    assert edit.props["aria-label"] == t("edit_named", name=EVIL)
    assert delete.props["aria-label"] == t("delete_named", name=EVIL)
    assert not [k for e in (edit, delete) for k in e.props if k.startswith(":")]


async def test_a_quote_in_a_title_does_not_inject_props_into_the_editor(user: User):
    await create_page(title=EVIL, slug="evil", content="x", author_id=None, actor=SYSTEM_ACTOR)
    await _login(user, "ed@test.dev", role="editor")
    await user.open("/?tab=pages")
    await user.should_see(marker="page-search")
    user.find(marker="page-edit").click()
    await user.should_see(marker="page-save")
    [editor] = [d for d in user.find(ui.dialog).elements if "maximized" in d.props]
    assert editor.props["aria-label"] == t("edit_named", name=EVIL)
    assert not [k for k in editor.props if k.startswith(":")]
