"""Pages carry files: stored under NDN_DATA_DIR, served to whoever sees the page,
and brought in by a zip bundle (bundle.json + files/<slug>/<name>)."""

import io
import json
import zipfile

import pytest
from sqlalchemy import select

from not_dot_net.backend.data_io import import_zip
from not_dot_net.backend.db import session_scope
from not_dot_net.backend.page_files import page_file_path, page_file_url, save_page_file
from not_dot_net.backend.page_models import Page
from not_dot_net.backend.page_service import delete_page, update_page
from not_dot_net.backend.permissions import SYSTEM_ACTOR

OLD = "https://intranet.lpp.polytechnique.fr/InfosLPP/Livret%20Accueil.pdf"


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("NDN_DATA_DIR", str(tmp_path))
    return tmp_path


async def _page(slug="doc", content="", published=True) -> Page:
    async with session_scope() as session:
        page = Page(title=slug.title(), slug=slug, content=content, published=published)
        session.add(page)
        await session.commit()
        await session.refresh(page)
        return page


async def _pages() -> dict[str, Page]:
    async with session_scope() as session:
        return {p.slug: p for p in (await session.execute(select(Page))).scalars()}


def _bundle(pages=None, files=None) -> bytes:
    pages = pages if pages is not None else [{
        "slug": "livret", "title": "Livret d'accueil", "sort_order": 1000,
        "content": f"[Livret Accueil.pdf]({page_file_url('livret', 'Livret Accueil.pdf')})\n\n`{OLD}`",
    }]
    files = files if files is not None else [
        {"page": "livret", "name": "Livret Accueil.pdf", "source_url": OLD, "data": b"%PDF-1 livret"},
    ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        manifest = [{k: v for k, v in f.items() if k != "data"} for f in files]
        zf.writestr("bundle.json", json.dumps({"version": 1, "pages": pages, "files": manifest}))
        for f in files:
            zf.writestr(f"files/{f['page']}/{f['name']}", f["data"])
    return buf.getvalue()


def test_file_names_cannot_leave_the_page_folder(data_dir):
    page_id = "00000000-0000-0000-0000-000000000001"
    for bad in ["../x.pdf", "a/b.pdf", "..", ".", "", "a\\b.pdf", "x\0.pdf"]:
        with pytest.raises(ValueError):
            page_file_path(page_id, bad)
    assert page_file_path(page_id, "Livret Accueil.pdf").parent.parent == data_dir / "page_files"


async def test_published_page_file_is_served(user):
    page = await _page()
    save_page_file(page.id, "Note é.pdf", b"%PDF-1 note")
    response = await user.http_client.get(page_file_url("doc", "Note é.pdf"))
    assert response.status_code == 200
    assert response.content == b"%PDF-1 note"
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_non_pdf_file_is_a_download(user):
    page = await _page()
    save_page_file(page.id, "x.html", b"<script>alert(1)</script>")
    response = await user.http_client.get(page_file_url("doc", "x.html"))
    assert response.headers["content-disposition"].startswith("attachment")


async def test_unpublished_page_file_is_hidden_from_guests(user):
    page = await _page(published=False)
    save_page_file(page.id, "a.pdf", b"x")
    assert (await user.http_client.get(page_file_url("doc", "a.pdf"))).status_code == 404


async def test_missing_file_or_page_is_404(user):
    await _page()
    assert (await user.http_client.get(page_file_url("doc", "none.pdf"))).status_code == 404
    assert (await user.http_client.get(page_file_url("nopage", "a.pdf"))).status_code == 404
    assert (await user.http_client.get("/pages/doc/files/..%2Fsecrets.key")).status_code == 404


async def test_deleting_a_page_deletes_its_files():
    page = await _page()
    save_page_file(page.id, "a.pdf", b"x")
    await delete_page(page.id, actor=SYSTEM_ACTOR)
    assert not page_file_path(page.id, "a.pdf").parent.exists()


async def test_renaming_a_page_keeps_its_own_file_links():
    page = await _page(content=f"[a]({page_file_url('doc', 'a.pdf')})")
    updated = await update_page(page.id, actor=SYSTEM_ACTOR, slug="renamed")
    assert updated.content == f"[a]({page_file_url('renamed', 'a.pdf')})"


async def test_zip_import_creates_unpublished_pages_with_their_files():
    result = await import_zip(_bundle(), actor=SYSTEM_ACTOR)

    page = (await _pages())["livret"]
    assert not page.published
    assert page_file_path(page.id, "Livret Accueil.pdf").read_bytes() == b"%PDF-1 livret"
    assert result["pages"]["created"] == 1
    assert result["files"]["stored"] == 1


async def test_zip_import_is_idempotent():
    await import_zip(_bundle(), actor=SYSTEM_ACTOR)
    again = await import_zip(_bundle(), actor=SYSTEM_ACTOR)
    assert len(await _pages()) == 1
    assert again["pages"]["created"] == 0


async def test_replace_import_keeps_a_page_someone_published():
    await import_zip(_bundle(), actor=SYSTEM_ACTOR)
    page = (await _pages())["livret"]
    await update_page(page.id, actor=SYSTEM_ACTOR, published=True)
    await import_zip(_bundle(), replace=True, actor=SYSTEM_ACTOR)
    assert (await _pages())["livret"].published


async def test_zip_import_repoints_old_links_to_a_copy_on_the_linking_page():
    """A published page must not link to a file of an unpublished one:
    guests would get a 404. So the linking page gets its own copy."""
    old_page = await _page("accueil", content=(
        f"- [Livret]({OLD.replace('InfosLPP', 'infoslpp')})\n"
        "- [Charte](https://intranet.lpp.polytechnique.fr/InfosLPP/gone.pdf)\n"
    ))
    result = await import_zip(_bundle(), actor=SYSTEM_ACTOR)

    content = (await _pages())["accueil"].content
    assert f"[Livret]({page_file_url('accueil', 'Livret Accueil.pdf')})" in content
    assert "(https://intranet.lpp.polytechnique.fr/InfosLPP/gone.pdf)" in content
    assert page_file_path(old_page.id, "Livret Accueil.pdf").read_bytes() == b"%PDF-1 livret"
    assert result["files"]["relinked_pages"] == ["accueil"]


async def test_relinking_leaves_the_source_line_of_the_imported_page_alone():
    await import_zip(_bundle(), actor=SYSTEM_ACTOR)
    assert f"`{OLD}`" in (await _pages())["livret"].content


async def test_zip_import_needs_manage_settings():
    with pytest.raises(PermissionError):
        await import_zip(_bundle(), actor=None)


async def test_zip_import_skips_unsafe_and_orphan_files():
    files = [
        {"page": "livret", "name": "../evil.pdf", "source_url": "", "data": b"x"},
        {"page": "nopage", "name": "a.pdf", "source_url": "", "data": b"x"},
    ]
    result = await import_zip(_bundle(files=files), actor=SYSTEM_ACTOR)
    assert result["files"] == {"stored": 0, "skipped": 2, "relinked_pages": []}
