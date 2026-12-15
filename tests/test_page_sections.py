"""Pages carry one level of sections: the Pages tab and the dashboard group by
it, the Pages tab filters by title, and import/export keep it."""

from nicegui import ui
from nicegui.testing import User

from not_dot_net.backend.data_io import export_pages, import_pages
from not_dot_net.backend.page_service import create_page, get_page, group_by_section, update_page
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.frontend.i18n import t
from tests.test_draft_page_view import _login


async def _page(title: str, section: str = "", published: bool = True):
    return await create_page(title=title, slug=title.lower().replace(" ", "-"), content="x",
                             author_id=None, section=section, published=published, actor=SYSTEM_ACTOR)


def _sections(user: User, scope: str) -> list[tuple[str, list[str]]]:
    """(header, link titles) of each section block inside the `scope` marker, in order."""
    [root] = [e for e in user.client.elements.values() if scope in e._markers]
    blocks = [e for e in root.descendants() if "page-section" in e._markers]
    return [
        (next(d.text for d in b.descendants() if isinstance(d, ui.label) and "page-section-title" in d._markers),
         [d.text for d in b.descendants() if isinstance(d, ui.link)])
        for b in blocks if b.visible
    ]


async def test_section_is_stored_and_editable():
    page = await _page("Mission", section="Missions")
    assert (await get_page("mission")).section == "Missions"
    await update_page(page.id, actor=SYSTEM_ACTOR, section="Travel")
    assert (await get_page("mission")).section == "Travel"


async def test_section_defaults_to_none():
    await _page("Lonely")
    assert (await get_page("lonely")).section == ""


async def test_group_by_section_sorts_sections_and_puts_unsectioned_last():
    a, b, c, d = [await _page(n, s) for n, s in
                  [("A", "IT"), ("B", ""), ("C", "HR"), ("D", "IT")]]
    assert [(s, [p.title for p in ps]) for s, ps in group_by_section([a, b, c, d])] == [
        ("HR", ["C"]), ("IT", ["A", "D"]), ("", ["B"]),
    ]


async def test_export_and_import_carry_the_section():
    await _page("Exported", section="IT")
    [item] = await export_pages()
    assert item["section"] == "IT"
    await import_pages([{"slug": "imported", "title": "Imported", "section": "HR"}])
    assert (await get_page("imported")).section == "HR"


async def test_reimport_updates_a_draft_in_place_and_keeps_it_a_draft():
    await _page("Draft doc", section="", published=False)
    result = await import_pages(
        [{"slug": "draft-doc", "title": "Draft doc", "content": "new", "section": "IT"}], replace=True)
    assert result["updated"] == 1
    page = await get_page("draft-doc")
    assert (page.content, page.section, page.published) == ("new", "IT", False)


async def test_pages_tab_groups_published_pages_by_section(user: User):
    await _page("Vpn", "IT")
    await _page("Payslip", "HR")
    await _page("Misc")
    await _login(user, "reader@test.dev", role="plain")
    await user.open("/?tab=pages")
    await user.should_see("Vpn")
    assert _sections(user, "pages-listing") == [("HR", ["Payslip"]), ("IT", ["Vpn"]), (t("page_no_section"), ["Misc"])]


async def test_pages_tab_search_filters_by_title(user: User):
    await _page("Vpn access", "IT")
    await _page("Wifi", "IT")
    await _page("Payslip", "HR")
    await _login(user, "searcher@test.dev", role="plain")
    await user.open("/?tab=pages")
    await user.should_see("Wifi")
    user.find(marker="page-search").type("vpn")
    assert _sections(user, "pages-listing") == [("IT", ["Vpn access"])]


async def test_dashboard_groups_published_pages_by_section(user: User):
    await _page("Vpn", "IT")
    await _page("Payslip", "HR")
    await _page("Hidden draft", "HR", published=False)
    await _login(user, "dash@test.dev", role="plain")
    await user.open("/")
    await user.should_see("Payslip")
    assert _sections(user, "dashboard-pages") == [("HR", ["Payslip"]), ("IT", ["Vpn"])]


async def test_page_view_and_editor_share_the_styled_renderer(user: User):
    await create_page(title="Styled", slug="styled", content="| a | b |\n|---|---|\n| 1 | 2 |",
                      author_id=None, published=True, actor=SYSTEM_ACTOR)
    await user.open("/pages/styled")
    [md] = [e for e in user.client.elements.values() if isinstance(e, ui.markdown)]
    assert "page-content" in md.classes
    assert {"tables", "fenced-code-blocks"} <= set(md.extras)



async def test_a_search_opens_the_drafts_block(user: User):
    await _page("Vpn draft", "IT", published=False)
    await _login(user, "ed@test.dev", role="editor")
    await user.open("/?tab=pages")
    await user.should_see(marker="page-search")
    [drafts] = [e for e in user.client.elements.values() if isinstance(e, ui.expansion)]
    assert drafts.value is False
    user.find(marker="page-search").type("vpn")
    [drafts] = [e for e in user.client.elements.values() if isinstance(e, ui.expansion)]
    assert drafts.value is True


async def test_the_editor_saves_a_new_section(user: User):
    await _page("Wifi", "IT", published=False)
    await _login(user, "ed2@test.dev", role="editor")
    await user.open("/?tab=pages")
    await user.should_see(marker="page-search")
    user.find(marker="page-search").type("wifi")
    user.find(marker="page-edit").click()
    await user.should_see(marker="page-section-input")
    [select] = user.find(marker="page-section-input").elements
    assert select.value == "IT"
    select.value = select._handle_new_value("Network")  # what a typed new value does in the browser
    user.find(marker="page-save").click()
    await user.should_see(t("page_saved"))
    assert (await get_page("wifi")).section == "Network"
