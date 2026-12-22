"""Change your own AD password — reachable logged out, for an expired one."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Optional

from fastapi import Depends, Request
from nicegui import ui
from sqlalchemy import func, select

from not_dot_net.backend.audit import log_audit, request_ip
from not_dot_net.backend.auth.ad_password import PasswordChangeError, change_own_password
from not_dot_net.backend.auth.ldap import ldap_config
from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.users import current_active_user_optional, end_sessions
from not_dot_net.frontend.i18n import apply_client_locale, t
from not_dot_net.frontend.widgets import action_button
from not_dot_net.frontend.theme import heading, set_page_title

# impacket's kpasswd sets no socket timeout; a firewalled port 464 would hang.
CHANGE_TIMEOUT_S = 30
# impacket's kpasswd sets no socket timeout, so a timed-out change keeps its
# thread. Its own small pool means hung changes can't starve logins (OPS-9).
_CHANGE_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="password-change")


def setup():
    @ui.page("/change-password")
    async def change_password_page(
        request: Request,
        username: str = "",
        expired: bool = False,
        user: Optional[User] = Depends(current_active_user_optional),
    ):
        apply_client_locale()
        set_page_title(t("change_password"))
        if user is not None and user.ldap_username:
            username = user.ldap_username
        with ui.column().classes("absolute-center items-center gap-4"):
            heading(t("change_password"), "text-h5 text-weight-light", level=1).style("color: #0F52AC")
            with ui.card().classes("w-80 gap-2"):
                _render_form(username, expired, user, request_ip(request) or "")


def _render_form(username: str, expired: bool, user: Optional[User], client_ip: str) -> None:
    if expired:
        ui.label(t("password_expired_explain")).classes("text-warning")
    username_input = ui.input(t("ad_username"), value=username).props("outlined dense").classes("w-full")
    if user is not None and user.ldap_username:
        username_input.props("readonly")
    current = _password_input(t("current_password"), "cp-current")
    new = _password_input(t("new_password"), "cp-new")
    confirm = _password_input(t("confirm_new_password"), "cp-confirm")
    ui.label(t("password_rules_hint")).classes("text-xs text-grey-8")
    error = ui.label("").classes("text-negative")

    async def submit():
        if new.value != confirm.value:
            error.set_text(t("passwords_do_not_match"))
            return
        if not (username_input.value and current.value and new.value):
            error.set_text(t("all_fields_required"))
            return
        error.set_text("")
        try:
            await _change(username_input.value.strip(), current.value, new.value, user, client_ip)
        except PasswordChangeError as exc:
            error.set_text(t(f"password_change_{exc.reason}"))
            return
        ui.navigate.to("/login?changed=1")

    button = action_button(t("change_password"), submit).props("color=primary").classes("w-full").mark("cp-submit")
    # Through a client-side click, so Enter honours the disabled state too.
    confirm.on("keydown.enter", lambda: button.run_method("click"))
    ui.link(t("back_to_login") if user is None else t("back_home"), "/login" if user is None else "/").classes("ndn-tap")


def _password_input(label: str, marker: str) -> ui.input:
    return (
        ui.input(label, password=True, password_toggle_button=True)
        .props("outlined dense").classes("w-full").mark(marker)
    )


async def _local_accounts(username: str) -> list[User]:
    """Normally one; an old duplicate must not make the page fail after the change."""
    async with session_scope() as session:
        return list(await session.scalars(
            select(User).where(func.lower(User.ldap_username) == username.lower())
        ))


async def _change(username: str, old: str, new: str, user: Optional[User], client_ip: str) -> None:
    cfg = await ldap_config.get()
    # ldap3 and impacket are blocking; NiceGUI serves every client from one event loop.
    try:
        await asyncio.wait_for(
            asyncio.get_running_loop().run_in_executor(
                _CHANGE_POOL, partial(change_own_password, username, old, new, cfg, client_ip=client_ip),
            ),
            CHANGE_TIMEOUT_S,
        )
    except TimeoutError as exc:
        raise PasswordChangeError("unavailable") from exc
    accounts = await _local_accounts(username)
    # Whoever held a session before the change must not keep it (SEC-4),
    # logged in here or not: the expired-password path has no session.
    for user_id in {a.id for a in accounts} | ({user.id} if user else set()):
        await end_sessions(user_id)
    user = user or next(iter(accounts), None)
    await log_audit(
        "auth", "password_change",
        actor_id=user.id if user else None,
        actor_email=user.email if user else username,
        detail=f"username={username}",
    )
