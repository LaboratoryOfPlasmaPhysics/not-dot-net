"""Public page route — renders markdown pages inside the app UI."""

import mimetypes

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from nicegui import ui

from not_dot_net.backend.page_files import page_file_path
from not_dot_net.backend.page_service import MANAGE_PAGES, get_page
from not_dot_net.backend.permissions import has_permissions
from not_dot_net.backend.users import current_active_user_optional
from not_dot_net.frontend.error_page import error_message
from not_dot_net.frontend.i18n import apply_client_locale, t
from not_dot_net.frontend.page_content import page_markdown
from not_dot_net.frontend.theme import heading, set_page_title


page_files_router = APIRouter()


async def visible_page(slug: str, viewer):
    """The page if this viewer may see it: anyone for a published page,
    page managers (and superusers) for a draft."""
    page = await get_page(slug)
    if page is None or not (page.published or await has_permissions(viewer, MANAGE_PAGES)):
        return None
    return page


@page_files_router.get("/pages/{slug}/files/{name}")
async def serve_page_file(slug: str, name: str, viewer=Depends(current_active_user_optional)):
    """Whoever sees the page sees its files."""
    page = await visible_page(slug, viewer)
    if page is None:
        raise HTTPException(status_code=404)
    try:
        path = page_file_path(page.id, name)
    except ValueError:
        raise HTTPException(status_code=404)
    if not path.is_file():
        raise HTTPException(status_code=404)
    media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return FileResponse(
        path, media_type=media_type, filename=name,
        # Only PDFs open in the browser: an .html attachment rendered inline would run in our origin.
        content_disposition_type="inline" if media_type == "application/pdf" else "attachment",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-cache"},
    )


def public_header(*, home_button: bool) -> None:
    """Lab colour, name and language switch for pages seen without logging in."""
    from not_dot_net.frontend.shell import language_toggle
    with ui.header().classes("row items-center px-4 gap-2").style("background-color: #0F52AC"):
        if home_button:
            ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to("/")).props(
                f'flat color=white aria-label="{t("back_to_dashboard")}"')
        ui.label(t("app_name")).classes("text-h6 text-white text-weight-light")
        ui.space()
        language_toggle()


def setup():
    @ui.page("/pages/{slug}")
    async def page_view(slug: str, viewer=Depends(current_active_user_optional)):
        if viewer is not None:
            # Logged in: read it inside the app, so the tabs stay and Back keeps the list.
            from not_dot_net.frontend.pages import page_in_tab_url
            return RedirectResponse(page_in_tab_url(slug))
        apply_client_locale()
        page = await visible_page(slug, viewer)

        public_header(home_button=True)

        if page is None:
            error_message(t("page_not_found"))
            return
        set_page_title(page.title)

        with ui.column().classes("w-full max-w-3xl mx-auto pa-6"):
            heading(page.title, "text-h4 text-weight-light mb-4", level=1).style(
                "color: #0F52AC"
            )
            if not page.published:
                ui.label(t("page_draft_banner")).classes(
                    "w-full q-pa-sm q-mb-md text-weight-medium bg-orange-2 text-warning rounded-borders"
                )
            page_markdown(page.content)
