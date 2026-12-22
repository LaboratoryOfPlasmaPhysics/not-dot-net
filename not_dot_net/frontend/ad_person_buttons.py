"""The buttons of a person's card that act on their AD account."""

import re

from nicegui import ui

from not_dot_net.backend.ad_person_actions import PersonGroups, change_groups, read_groups, unlock_account
from not_dot_net.backend.auth.ldap import LdapModifyError
from not_dot_net.backend.db import User
from not_dot_net.frontend.ad_credentials import prompt_ad_credentials
from not_dot_net.frontend.errors import notify_error
from not_dot_net.frontend.i18n import labelled, t
from not_dot_net.frontend.leaving import guard_dialog
from not_dot_net.frontend.theme import heading
from not_dot_net.frontend.widgets import action_button

_REFUSALS = (LdapModifyError, PermissionError, ValueError)


def group_name(dn: str) -> str:
    """The CN; a comma inside a name is escaped in a DN."""
    match = re.match(r"cn=((?:\\.|[^,\\])+)", dn, re.IGNORECASE)
    return re.sub(r"\\(.)", r"\1", match[1]) if match else dn


def render_unlock_button(person: User, current_user: User) -> None:
    name = person.full_name or person.email

    async def unlock(*credentials: str) -> None:
        try:
            was_locked = await unlock_account(person.id, credentials, actor=current_user)
        except _REFUSALS as exc:
            notify_error(exc)
            return
        if was_locked:
            ui.notify(t("account_unlocked", name=name), color="positive")
        else:
            ui.notify(t("account_was_not_locked", name=name), color="primary", multi_line=True)

    async def ask():
        await prompt_ad_credentials(current_user, unlock)

    ui.button(t("unlock_account"), icon="lock_open", on_click=ask).props(
        "flat dense color=primary").mark("ad-unlock")


def render_groups_button(person: User, current_user: User, on_done) -> None:
    async def show(*credentials: str) -> None:
        try:
            groups = await read_groups(person.id, credentials, actor=current_user)
        except _REFUSALS as exc:
            notify_error(exc)
            return
        _open_groups(person, current_user, credentials, groups, on_done)

    async def ask():
        await prompt_ad_credentials(current_user, show)

    ui.button(t("ad_groups"), icon="group", on_click=ask).props("flat dense color=primary").mark("ad-groups")


def _open_groups(person: User, current_user: User, credentials, groups: PersonGroups, on_done) -> None:
    name = person.full_name or person.email
    with ui.dialog() as dialog, ui.card().classes("w-full max-w-lg"):
        heading(t("ad_groups_of", name=name))
        ui.label(t("ad_groups_help") if groups.offered else t("ad_groups_none_offered")).classes(
            "text-sm text-grey-8")
        boxes = {
            dn: ui.checkbox(group_name(dn), value=member).mark(f"group-{dn}")
            for dn, member in sorted(groups.offered.items(), key=lambda item: group_name(item[0]).lower())
        }
        if groups.others:
            others = ", ".join(sorted(map(group_name, groups.others), key=str.lower))
            ui.label(labelled(t("ad_groups_others"), others)).classes("text-sm text-grey-8")

        async def save():
            changed = [dn for dn, box in boxes.items() if box.value != groups.offered[dn]]
            if not changed:
                dialog.close()
                return
            try:
                failures = await change_groups(
                    person.id, credentials, actor=current_user,
                    add=[dn for dn in changed if boxes[dn].value],
                    remove=[dn for dn in changed if not boxes[dn].value],
                )
            except _REFUSALS as exc:
                notify_error(exc)
                return
            dialog.close()
            if failures:
                ui.notify(t("groups_refused", groups=", ".join(map(group_name, failures))),
                          color="negative", multi_line=True)
            else:
                ui.notify(t("groups_changed", name=name), color="positive")
            await on_done()

        with ui.row():
            if boxes:
                action_button(t("save"), save).props("color=primary").mark("ad-groups-save")
            ui.button(t("cancel"), on_click=dialog.close).props("flat")
    guard_dialog(dialog, "ad-groups")
    dialog.open()
