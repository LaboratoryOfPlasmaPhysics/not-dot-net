"""The page shown when an address leads nowhere or a page fails to build."""

from fastapi import Request, Response
from fastapi.exception_handlers import http_exception_handler
from nicegui import Client, app, ui
from starlette.exceptions import HTTPException

from not_dot_net.frontend.i18n import state_page_language, t
from not_dot_net.frontend.theme import heading, set_page_title


def setup() -> None:
    app.on_page_exception(_failed_page)
    app.exception_handler(404)(_unknown_address)


def error_message(title: str, help_text: str = "") -> None:
    set_page_title(title)
    with ui.column().classes("absolute-center items-center gap-3 text-center"):
        ui.icon("error", size="xl", color="negative")
        heading(title, level=1)
        if help_text:
            ui.label(help_text).classes("text-grey-8")
        ui.button(t("back_to_dashboard"), icon="home", on_click=lambda: ui.navigate.to("/"))


def _failed_page() -> None:
    # The cause is already in the server log; it says nothing to the reader.
    state_page_language()
    error_message(t("error_page_title"), t("error_page_help"))


async def _unknown_address(request: Request, exc: Exception) -> Response:
    # An image or a file that is gone answers a program, not a reader.
    endpoint = request.scope.get("endpoint")
    if endpoint is not None and endpoint is not app and isinstance(exc, HTTPException):
        return await http_exception_handler(request, exc)
    with Client(ui.page(""), request=request) as client:
        state_page_language()
        error_message(t("page_not_found"))
    return client.build_response(request, 404)
