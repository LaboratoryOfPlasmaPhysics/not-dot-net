"""Page managers attach and remove a page's files from the editor
(Pages review #14). Files are stored by page id, so a new page is saved first."""

import pytest
from nicegui import ui
from nicegui.testing import User

from not_dot_net.backend.page_files import list_page_files, page_file_path
from not_dot_net.backend.page_service import (
    PAGE_FILE_MAX_MB, attach_page_file, create_page, remove_page_file,
)
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.frontend.i18n import t
from tests.test_draft_page_view import _login


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("NDN_DATA_DIR", str(tmp_path))
    return tmp_path


async def _page(published: bool = False):
    return await create_page(title="Wifi", slug="wifi", content="x", author_id=None,
                             published=published, actor=SYSTEM_ACTOR)


async def test_attach_lists_and_remove_deletes():
    page = await _page()
    await attach_page_file(page.id, "guide.pdf", b"%PDF", actor=SYSTEM_ACTOR)
    await attach_page_file(page.id, "a.txt", b"hello", actor=SYSTEM_ACTOR)
    assert list_page_files(page.id) == [("a.txt", 5), ("guide.pdf", 4)]
    await remove_page_file(page.id, "guide.pdf", actor=SYSTEM_ACTOR)
    assert list_page_files(page.id) == [("a.txt", 5)]


async def test_attach_keeps_only_the_base_name():
    page = await _page()
    stored = await attach_page_file(page.id, "C:\\Users\\me\\guide.pdf", b"x", actor=SYSTEM_ACTOR)
    assert stored == "guide.pdf"
    assert page_file_path(page.id, "guide.pdf").is_file()


async def test_attach_refuses_a_name_that_leaves_the_folder():
    page = await _page()
    with pytest.raises(ValueError):
        await attach_page_file(page.id, "..", b"x", actor=SYSTEM_ACTOR)


async def test_attach_refuses_a_file_over_the_limit():
    page = await _page()
    with pytest.raises(ValueError):
        await attach_page_file(page.id, "big.bin", b"x" * (PAGE_FILE_MAX_MB * 1024 * 1024 + 1),
                               actor=SYSTEM_ACTOR)
    assert list_page_files(page.id) == []


async def test_attach_and_remove_need_manage_pages():
    page = await _page()
    with pytest.raises(PermissionError):
        await attach_page_file(page.id, "x.pdf", b"x", actor=None)
    await attach_page_file(page.id, "x.pdf", b"x", actor=SYSTEM_ACTOR)
    with pytest.raises(PermissionError):
        await remove_page_file(page.id, "x.pdf", actor=None)


async def test_attach_to_a_missing_page_is_refused():
    import uuid
    with pytest.raises(ValueError):
        await attach_page_file(uuid.uuid4(), "x.pdf", b"x", actor=SYSTEM_ACTOR)


async def _open_editor(user: User):
    await _login(user, "ed@test.dev", role="editor")
    await user.open("/pages/wifi")
    await user.should_see(marker="page-view-edit")
    user.find(marker="page-view-edit").click()
    await user.should_see(marker="page-save")


async def test_the_editor_lists_the_files_with_their_markdown_links(user: User):
    page = await _page()
    await attach_page_file(page.id, "guide.pdf", b"%PDF", actor=SYSTEM_ACTOR)
    await _open_editor(user)
    await user.should_see("guide.pdf")
    await user.should_see(marker="page-file-copy")


async def test_the_editor_removes_a_file_after_asking(user: User):
    page = await _page()
    await attach_page_file(page.id, "guide.pdf", b"%PDF", actor=SYSTEM_ACTOR)
    await _open_editor(user)
    user.find(marker="page-file-remove").click()
    await user.should_see(t("confirm_remove_page_file", name="guide.pdf"))
    user.find(t("delete")).click()
    await user.should_see(t("page_file_removed"))
    assert list_page_files(page.id) == []


async def test_a_new_page_says_to_save_before_attaching(user: User):
    await _login(user, "ed@test.dev", role="editor")
    await user.open("/?tab=pages")
    await user.should_see(t("new_page"))
    user.find(t("new_page")).click()
    await user.should_see(t("page_files_after_save"))
    assert not [e for e in user.client.elements.values() if isinstance(e, ui.upload)]


def test_the_copied_link_shows_the_file_name_as_written():
    import markdown2
    from not_dot_net.frontend.page_content import PAGE_EXTRAS
    from not_dot_net.frontend.pages import markdown_file_link
    name = "00-Livret_Accueil_2025*final*.pdf"
    html = markdown2.markdown(markdown_file_link("wifi", name), extras=PAGE_EXTRAS)
    assert f">{name}</a>" in html
    assert 'href="/pages/wifi/files/00-Livret_Accueil_2025%2Afinal%2A.pdf"' in html
