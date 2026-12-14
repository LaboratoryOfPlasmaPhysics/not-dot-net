"""The Pages tab keeps drafts out of the way: published pages first, then all
drafts in one closed "Drafts (N)" section. Non-managers never see drafts."""

from nicegui import ui
from nicegui.testing import User

from not_dot_net.backend.page_service import create_page
from not_dot_net.backend.permissions import SYSTEM_ACTOR
from not_dot_net.frontend.i18n import t
from tests.test_draft_page_view import _login


async def _pages(published: list[str], drafts: list[str]) -> None:
    for title in published + drafts:
        await create_page(title=title, slug=title.lower().replace(" ", "-"), content="x",
                          author_id=None, published=title in published, actor=SYSTEM_ACTOR)


def _expansions(user: User) -> list:
    return [e for e in user.client.elements.values() if isinstance(e, ui.expansion)
            and str(e.props.get("label", "")).startswith(t("page_drafts_section", n=0)[:5])]


async def test_manager_gets_drafts_in_one_closed_section(user: User):
    await _pages(["Pub A"], ["Draft A", "Draft B"])
    await _login(user, "editor@test.dev", role="editor")
    await user.open("/?tab=pages")
    await user.should_see("Pub A")

    [drafts] = _expansions(user)
    assert drafts.props["label"] == t("page_drafts_section", n=2)
    assert drafts.value is False
    inside = {e.text for e in drafts.descendants() if isinstance(e, ui.link)}
    assert inside == {"Draft A", "Draft B"}


async def test_no_drafts_no_section(user: User):
    await _pages(["Pub B"], [])
    await _login(user, "editor2@test.dev", role="editor")
    await user.open("/?tab=pages")
    await user.should_see("Pub B")
    assert _expansions(user) == []


async def test_plain_user_sees_no_drafts(user: User):
    await _pages(["Pub C"], ["Draft C"])
    await _login(user, "plain@test.dev", role="plain")
    await user.open("/?tab=pages")
    await user.should_see("Pub C")
    await user.should_not_see("Draft C")
    assert _expansions(user) == []
