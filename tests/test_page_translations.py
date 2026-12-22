"""A page may have a version in the other language: readers get theirs (asked on 2026-12-22)."""

import uuid

import pytest
from nicegui import app, ui
from nicegui.testing import User as UiUser

from not_dot_net.backend.data_io import export_pages, import_pages
from not_dot_net.backend.page_service import (
    create_page, delete_page, for_reader, get_page, link_translation, list_pages, translation_of, update_page,
)
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.frontend.i18n import t
from tests.test_ux_review_2026_12_22 import ADMIN, _until

GUEST = None


async def _page(title: str, language: str = "", *, published: bool = True, content: str = "text"):
    return await create_page(title, title.lower().replace(" ", "-"), content, None, published=published,
                             language=language, actor=SYSTEM_ACTOR)


async def _pair(**english):
    fr = await _page("Infos utiles", "fr", content="texte")
    en = await _page("Useful info", "en", **english)
    await link_translation(fr.id, en.id, actor=SYSTEM_ACTOR)
    return await get_page(fr.slug), await get_page(en.slug)


async def _titles(locale: str) -> list[str]:
    return [p.title for p in for_reader(await list_pages(), locale)]


# Which pages a reader sees


async def test_a_reader_sees_the_version_in_their_language():
    await _pair()
    assert await _titles("fr") == ["Infos utiles"]
    assert await _titles("en") == ["Useful info"]


async def test_a_page_in_one_language_only_is_shown_to_everyone():
    await _page("Reglement", "fr")
    await _page("Undeclared")
    assert await _titles("en") == await _titles("fr") == ["Reglement", "Undeclared"]


async def test_an_unpublished_translation_does_not_hide_the_published_page():
    await _pair(published=False)
    assert await _titles("en") == ["Infos utiles"]


# Declaring them


async def test_linking_a_page_without_language_gives_it_the_other_one():
    fr, other = await _page("Infos utiles", "fr"), await _page("Useful info")
    await link_translation(fr.id, other.id, actor=SYSTEM_ACTOR)
    assert (await get_page(other.slug)).language == "en"
    assert (await translation_of(await get_page(fr.slug))).slug == other.slug
    assert (await translation_of(await get_page(other.slug))).slug == fr.slug


async def test_linking_again_replaces_the_previous_translation():
    fr, old = await _pair()
    new = await _page("Handy info", "en")
    await link_translation(fr.id, new.id, actor=SYSTEM_ACTOR)
    assert (await translation_of(await get_page(fr.slug))).slug == new.slug
    assert await translation_of(await get_page(old.slug)) is None


async def test_a_link_can_be_removed():
    fr, en = await _pair()
    await link_translation(fr.id, None, actor=SYSTEM_ACTOR)
    assert await translation_of(await get_page(fr.slug)) is None
    assert await translation_of(await get_page(en.slug)) is None


async def test_deleting_one_version_keeps_the_other_readable():
    fr, en = await _pair()
    await delete_page(en.id, actor=SYSTEM_ACTOR)
    assert await _titles("en") == ["Infos utiles"]
    assert await translation_of(await get_page(fr.slug)) is None


async def test_changing_the_language_drops_a_link_that_no_longer_makes_sense():
    fr, en = await _pair()
    await update_page(fr.id, actor=SYSTEM_ACTOR, language="")
    assert await translation_of(await get_page(en.slug)) is None


async def test_nonsense_links_are_refused():
    plain, fr, fr2 = await _page("Plain"), await _page("Un", "fr"), await _page("Deux", "fr")
    for page, other in ((plain, fr), (fr, fr), (fr, fr2)):
        with pytest.raises(ValueError):
            await link_translation(page.id, other.id, actor=SYSTEM_ACTOR)
    with pytest.raises(ValueError):
        await update_page(fr.id, actor=SYSTEM_ACTOR, language="klingon")


async def test_only_page_managers_link_pages():
    fr, en = await _pair()
    with pytest.raises(PermissionError):
        await link_translation(fr.id, None, actor=None)


async def test_the_link_survives_export_and_import():
    fr, en = await _pair()
    exported = await export_pages()
    for page in (fr, en):
        await delete_page(page.id, actor=SYSTEM_ACTOR)
    await import_pages(exported)
    assert (await translation_of(await get_page(fr.slug))).slug == en.slug


async def test_a_bundle_made_before_languages_still_imports():
    await import_pages([{"title": "Old", "slug": "old"}, {"title": "Odd", "slug": "odd", "language": "klingon"}])
    assert (await get_page("old")).language == (await get_page("odd")).language == ""


# Reading


def _pages_tab(path: str, viewer, locale: str, open_slug: str | None = None):
    from not_dot_net.frontend.pages import render

    @ui.page(path)
    def page():
        app.storage.user["locale"] = locale
        render(viewer, open_slug=open_slug)


READER = type("Reader", (), {"id": uuid.uuid4(), "email": "r@test", "role": "", "is_superuser": False,
                             "is_active": True})()


async def test_the_pages_tab_lists_one_version(user: UiUser):
    await _pair()
    _pages_tab("/_tab_fr", READER, "fr")
    await user.open("/_tab_fr")
    await user.should_see("Infos utiles")
    await user.should_not_see("Useful info")


async def test_a_search_finds_the_other_language_too(user: UiUser):
    await _pair()
    _pages_tab("/_tab_search", READER, "fr")
    await user.open("/_tab_search")
    await user.should_see("Infos utiles")
    next(iter(user.find(marker="page-search").elements)).set_value("useful")
    await user.should_see("Useful info")


async def test_a_page_not_in_the_readers_language_is_tagged(user: UiUser):
    await _page("Reglement", "fr")
    _pages_tab("/_tab_tag", READER, "en")
    await user.open("/_tab_tag")
    await user.should_see("Reglement")
    assert [b.text for b in user.find(marker="page-language").elements] == ["FR"]


async def test_drafts_are_listed_in_one_language_with_a_way_to_the_other(user: UiUser):
    fr, en = await _pair(published=False)
    await update_page(fr.id, actor=SYSTEM_ACTOR, published=False)
    _pages_tab("/_tab_drafts", ADMIN, "fr")
    await user.open("/_tab_drafts")
    await user.should_see("Infos utiles")
    await user.should_not_see("Useful info")
    await user.should_see(t("page_drafts_section", n=1))
    _pages_tab("/_tab_draft_open", ADMIN, "fr", open_slug=fr.slug)
    await user.open("/_tab_draft_open")
    await user.should_see("Read in English")


async def test_a_draft_stays_listed_when_only_its_translation_is_published(user: UiUser):
    await _pair(published=False)
    _pages_tab("/_tab_half", ADMIN, "fr")
    await user.open("/_tab_half")
    await user.should_see("Infos utiles")
    await user.should_see("Useful info")


async def test_a_shared_link_opens_the_readers_version_with_a_way_to_the_other(user: UiUser):
    await _pair(content="English text")
    _pages_tab("/_tab_link", READER, "en", open_slug="infos-utiles")
    await user.open("/_tab_link")
    await user.should_see("English text")
    await user.should_see("Lire en français")
    user.find(marker="page-other-language").click()
    await user.should_see("Read in English")
    await _until(lambda: "texte" in [m.content for m in user.find(kind=ui.markdown).elements])


async def test_guests_get_their_version_and_may_ask_for_the_other(user: UiUser):
    await _pair(content="English text")
    user.http_client.headers["accept-language"] = "en"
    await user.open("/pages/infos-utiles")
    await user.should_see("English text")
    await user.should_see("Lire en français")
    await user.open("/pages/infos-utiles?exact=1")
    await user.should_see("texte")
    await user.should_see("Read in English")


async def test_a_draft_translation_is_not_offered_to_readers(user: UiUser):
    await _pair(published=False)
    _pages_tab("/_tab_draft_link", READER, "en", open_slug="infos-utiles")
    await user.open("/_tab_draft_link")
    await user.should_see("texte")
    await user.should_not_see(marker="page-other-language")


async def test_the_dashboard_shows_one_version(user: UiUser):
    from not_dot_net.frontend.dashboard import _render_pages_section
    await _pair()

    @ui.page("/_dash")
    async def page():
        app.storage.user["locale"] = "en"
        await _render_pages_section(ui.column())

    await user.open("/_dash")
    await user.should_see("Useful info")
    await user.should_not_see("Infos utiles")


# The editor


async def test_the_editor_links_two_pages(user: UiUser):
    from not_dot_net.frontend.pages import _show_editor
    fr, en = await _page("Infos utiles"), await _page("Useful info")

    @ui.page("/_edit_link")
    async def page():
        await _show_editor(ADMIN, fr)

    await user.open("/_edit_link")
    await user.should_not_see(marker="page-translation-input")
    next(iter(user.find(marker="page-language-input").elements)).set_value("fr")
    await user.should_see(marker="page-translation-input")
    choice = next(iter(user.find(marker="page-translation-input").elements))
    assert choice.options == {str(en.id): "Useful info"}
    choice.set_value(str(en.id))
    user.find(marker="page-save").click()
    await user.should_see(t("page_saved"))
    linked = await translation_of(await get_page(fr.slug))
    assert (linked.slug, linked.language) == ("useful-info", "en")


# Section names


async def _in_sections(**sections: str) -> None:
    for title, section in sections.items():
        await create_page(title, title.lower(), "x", None, published=True, section=section, actor=SYSTEM_ACTOR)


async def _section_titles(user: UiUser, path: str, locale: str) -> list[str]:
    _pages_tab(path, READER, locale)
    await user.open(path)
    await user.should_see(marker="page-section-title")
    return [e.text for e in sorted(user.find(marker="page-section-title").elements, key=lambda e: e.id)]


async def test_a_section_name_follows_the_reader_and_others_stay_as_typed(user: UiUser):
    from not_dot_net.backend.page_service import save_section_names
    await _in_sections(Cluster="Informatique", Rules="JupyterHub")
    await save_section_names({"en": {"Informatique": "IT"}}, actor=SYSTEM_ACTOR)
    assert await _section_titles(user, "/_sec_en", "en") == ["IT", "JupyterHub"]
    assert await _section_titles(user, "/_sec_fr", "fr") == ["Informatique", "JupyterHub"]


async def test_two_names_for_one_section_make_one_group(user: UiUser):
    """An English page typed under "IT" joins the pages of "Informatique"."""
    from not_dot_net.backend.page_service import save_section_names
    await _in_sections(Cluster="IT", Support="Informatique")
    await save_section_names({"en": {"Informatique": "IT"}, "fr": {"IT": "Informatique"}}, actor=SYSTEM_ACTOR)
    assert await _section_titles(user, "/_one_en", "en") == ["IT"]
    assert await _section_titles(user, "/_one_fr", "fr") == ["Informatique"]


async def test_the_dashboard_translates_section_names(user: UiUser):
    from not_dot_net.backend.page_service import save_section_names
    from not_dot_net.frontend.dashboard import _render_pages_section
    await _in_sections(Cluster="Informatique")
    await save_section_names({"en": {"Informatique": "IT"}}, actor=SYSTEM_ACTOR)

    @ui.page("/_dash_sec")
    async def page():
        app.storage.user["locale"] = "en"
        await _render_pages_section(ui.column())

    await user.open("/_dash_sec")
    await user.should_see("IT")
    await user.should_not_see("Informatique")


async def test_an_emptied_name_goes_back_to_what_was_typed():
    from not_dot_net.backend.page_service import save_section_names, section_names_config
    await save_section_names({"en": {"Informatique": "IT", "Divers": "Misc"}}, actor=SYSTEM_ACTOR)
    await save_section_names({"en": {"Informatique": "  "}}, actor=SYSTEM_ACTOR)
    assert (await section_names_config.get()).translations["en"] == {"Divers": "Misc"}


async def test_only_page_managers_name_sections():
    from not_dot_net.backend.page_service import save_section_names
    with pytest.raises(PermissionError):
        await save_section_names({"en": {"Informatique": "IT"}}, actor=None)


async def test_a_manager_translates_the_names_from_the_pages_tab(user: UiUser):
    from not_dot_net.backend.page_service import section_names_config
    await _in_sections(Cluster="Informatique", Loose="")
    _pages_tab("/_sec_edit", ADMIN, "en")
    await user.open("/_sec_edit")
    await user.should_see("Informatique")
    user.find(marker="section-names").click()
    await user.should_see(t("section_names_help"))
    boxes = user.find(marker="translation-en").elements
    assert len(boxes) == 1  # "no section" is not a name
    next(iter(boxes)).set_value("IT")
    user.find(marker="section-names-save").click()
    await _until(lambda: "IT" in [e.text for e in user.find(marker="page-section-title").elements])
    assert (await section_names_config.get()).translations["en"] == {"Informatique": "IT"}


async def test_readers_get_no_button_to_name_sections(user: UiUser):
    await _in_sections(Cluster="Informatique")
    _pages_tab("/_sec_reader", READER, "en")
    await user.open("/_sec_reader")
    await user.should_see("Informatique")
    await user.should_not_see(marker="section-names")
