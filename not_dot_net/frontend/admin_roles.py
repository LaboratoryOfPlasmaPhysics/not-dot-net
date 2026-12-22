"""Admin roles management UI — create, edit, delete roles and assign permissions."""

import re

from nicegui import ui
from sqlalchemy import select, func


from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.permissions import check_permission, get_permissions, MANAGE_ROLES
from not_dot_net.backend.roles import RoleDefinition, RolesConfig, roles_config
from not_dot_net.backend.text import plain
from not_dot_net.frontend.i18n import t
from not_dot_net.frontend.widgets import confirm_dialog, options_with


async def render(user):
    """Render the roles management section."""
    await check_permission(user, MANAGE_ROLES)

    container = ui.column().classes("w-full")

    async def refresh():
        await _render_roles(container, user)

    ui.timer(0, refresh, once=True)


def role_key_from(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", plain(name)).strip("_")


def role_delete_blocker(role_key: str, cfg: RolesConfig, user_counts: dict[str, int]) -> str | None:
    """Why `role_key` can't be deleted, or None. The default role is still
    assigned to every newly provisioned user even when nobody holds it now."""
    name = cfg.roles[role_key].label if role_key in cfg.roles else role_key
    if role_key == cfg.default_role:
        return t("role_delete_is_default", key=name)
    count = user_counts.get(role_key, 0)
    if count > 0:
        return t("role_delete_in_use", key=name, count=count)
    return None


async def _user_count_by_role() -> dict[str, int]:
    async with session_scope() as session:
        result = await session.execute(
            select(User.role, func.count()).group_by(User.role)
        )
        return {row[0]: row[1] for row in result.all()}


async def _render_roles(container, user):
    container.clear()
    cfg = await roles_config.get()
    all_perms = get_permissions()
    user_counts = await _user_count_by_role()

    with container:
        for role_key, role_def in sorted(cfg.roles.items()):
            count = user_counts.get(role_key, 0)
            with ui.expansion(
                t("role_summary", label=role_def.label, users=count, permissions=len(role_def.permissions))
            ).classes("w-full"):
                await _render_role_editor(container, user, role_key, role_def, all_perms, count)

        # Add role button
        with ui.row().classes("mt-3 gap-2"):
            new_label = ui.input(t("new_role_name")).props("outlined dense").classes("w-64").mark("role-name")

            async def add_role():
                try:
                    await check_permission(user, MANAGE_ROLES)
                except PermissionError:
                    ui.notify(t("permission_denied"), color="negative")
                    return
                label = new_label.value.strip()
                key = role_key_from(label)
                if not key:
                    ui.notify(t("role_name_required"), color="negative")
                    return
                cfg_now = await roles_config.get()
                if key in cfg_now.roles:
                    ui.notify(t("role_exists", key=cfg_now.roles[key].label), color="negative")
                    return
                cfg_now.roles[key] = RoleDefinition(label=label, permissions=[])
                await roles_config.set(cfg_now)
                ui.notify(t("role_created", key=label), color="positive")
                await _render_roles(container, user)

            ui.button(t("add"), icon="add", on_click=add_role).props("flat color=primary").mark("role-add")

        # Default role selector
        ui.label(t("default_role_help")).classes("text-sm text-grey-8 mt-4")
        role_options = options_with({"": t("no_role"), **{key: role.label for key, role in sorted(cfg.roles.items())}},
                                    cfg.default_role)
        default_select = ui.select(
            options=role_options,
            value=cfg.default_role,
            label=t("default_role"),
        ).props("outlined dense").classes("w-64").mark("default-role")

        async def save_default():
            try:
                await check_permission(user, MANAGE_ROLES)
            except PermissionError:
                ui.notify(t("permission_denied"), color="negative")
                return
            cfg_now = await roles_config.get()
            cfg_now.default_role = default_select.value
            await roles_config.set(cfg_now)
            ui.notify(t("settings_saved"), color="positive")

        ui.button(t("save"), on_click=save_default).props("flat color=primary")


async def _render_role_editor(outer_container, user, role_key, role_def, all_perms, user_count):
    """Render permission checkboxes for a single role."""
    checkboxes = {}
    with ui.element("div").classes("grid grid-cols-1 md:grid-cols-2 gap-x-4 gap-y-2"):
        for perm_key in sorted(all_perms, key=lambda key: plain(t(f"perm_{key}"))):
            with ui.column().classes("gap-0"):
                checkboxes[perm_key] = ui.checkbox(t(f"perm_{perm_key}"), value=perm_key in role_def.permissions)
                ui.label(t(f"perm_{perm_key}_help")).classes("text-xs text-grey-8 ml-10 -mt-2")

    with ui.row().classes("mt-2 gap-2"):
        async def save():
            try:
                await check_permission(user, MANAGE_ROLES)
            except PermissionError:
                ui.notify(t("permission_denied"), color="negative")
                return
            cfg = await roles_config.get()
            selected = [k for k, cb in checkboxes.items() if cb.value]
            cfg.roles[role_key].permissions = selected
            await roles_config.set(cfg)

            from not_dot_net.backend.audit import log_audit
            await log_audit(
                "settings", "update_role",
                actor_id=user.id, actor_email=user.email,
                detail=f"role={role_key} permissions={selected}",
            )
            ui.notify(t("settings_saved"), color="positive")

        ui.button(t("save"), on_click=save).props("color=primary")

        async def delete():
            try:
                await check_permission(user, MANAGE_ROLES)
            except PermissionError:
                ui.notify(t("permission_denied"), color="negative")
                return
            cfg = await roles_config.get()
            blocker = role_delete_blocker(role_key, cfg, await _user_count_by_role())
            if blocker:
                ui.notify(blocker, color="negative")
                return
            del cfg.roles[role_key]
            await roles_config.set(cfg)
            ui.notify(t("role_deleted", key=role_def.label), color="positive")
            await _render_roles(outer_container, user)

        delete_dlg = confirm_dialog(
            t("confirm_delete_role", key=role_def.label), delete, confirm_label=t("delete"),
        )
        ui.button(t("delete"), icon="delete", on_click=delete_dlg.open).props(
            "flat color=negative"
        )
