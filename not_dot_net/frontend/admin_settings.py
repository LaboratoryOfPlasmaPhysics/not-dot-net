"""Admin settings page — auto-generated forms from config registry."""

import json
import zipfile
import logging
from enum import Enum
from functools import partial
from typing import get_args, get_origin

from nicegui import ui
from pydantic import BaseModel, ValidationError
from yaml import safe_dump, safe_load

from not_dot_net.backend.app_config import get_registry
from not_dot_net.backend.audit import log_audit
from not_dot_net.backend.data_io import export_all, import_all, import_zip
from not_dot_net.backend.personnel_import import import_personnel, parse_clean_csv_text
from not_dot_net.backend.permissions import (
    MANAGE_ROLES, SUPERUSER_ONLY_SECTIONS, check_permission, check_settings_access, is_superuser_now,
)
from not_dot_net.backend.workflow_config import workflows_config
from not_dot_net.config import services_config
from not_dot_net.frontend.admin_email_templates import render as render_email_templates
from not_dot_net.frontend.admin_mail import render_mail_outbox, render_mail_test
from not_dot_net.frontend.admin_roles import render as render_roles
from not_dot_net.frontend.i18n import get_locale, labelled, t
from not_dot_net.frontend.leaving import guard_unsaved, nothing_unsaved
from not_dot_net.frontend.setting_texts import SETTING_TEXTS
from not_dot_net.frontend.settings_menu import SUPERUSER, SettingsSection, render_settings_menu
from not_dot_net.frontend.admin_services import render_services_editor
from not_dot_net.frontend.errors import notify_error, translated_message
from not_dot_net.frontend.field_definitions_editor import render as render_field_definitions
from not_dot_net.frontend.vocabularies_editor import render as render_vocabularies
from not_dot_net.frontend.widgets import chip_list_editor, confirm_dialog, keyed_chip_editor
from not_dot_net.frontend.theme import heading

logger = logging.getLogger(__name__)



def _is_secret_field(field_info) -> bool:
    """Whether a config field carries a secret, per its schema declaration.

    Declared on the model rather than guessed from the field name: a name
    heuristic silently stops masking the day someone adds `api_key`.
    """
    extra = field_info.json_schema_extra or {}
    return bool(extra.get("secret")) if isinstance(extra, dict) else False


def _is_enum(annotation) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, Enum)


def _is_list_int(annotation) -> bool:
    return get_origin(annotation) is list and get_args(annotation) == (int,)


def _is_complex(schema: type[BaseModel]) -> bool:
    """A schema is complex (needs YAML editor) only if it contains a nested
    BaseModel — directly, in a list, or as a dict value. Plain `dict[str, list[str]]`
    is editable via `keyed_chip_editor` and is NOT complex.
    """
    for field_info in schema.model_fields.values():
        annotation = field_info.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            return True
        args = getattr(annotation, "__args__", ())
        for arg in args:
            if isinstance(arg, type) and issubclass(arg, BaseModel):
                return True
    return False


# Sections edited by a dedicated screen (above, or their own tab for
# ad_account); the generic loop would show them a second time.
_SECTIONS_WITH_OWN_EDITOR = {"vocabularies", "field_definitions", "mail_templates", "roles", "ad_account",
                             "page_sections"}


def _field_texts(prefix: str, name: str, field_info) -> tuple[str, str | None]:
    """(label, help) in the reader's language; else the schema's, else the name (UX-12)."""
    texts = SETTING_TEXTS.get(get_locale(), {}).get(f"{prefix}.{name}")
    if texts:
        return texts
    return field_info.title or name.replace("_", " ").capitalize(), field_info.description


def _widget_kind(field_info) -> str | None:
    extra = field_info.json_schema_extra
    return extra.get("widget") if isinstance(extra, dict) else None


def section_title_key(prefix: str) -> str:
    return f"settings_section_{prefix}"


async def _render_services(user):
    await render_services_editor(user)
    with ui.expansion(t("services_advanced")).classes("w-full"):
        await _render_yaml_editor("services", services_config, await services_config.get(), user)


async def _render_workflows(user):
    from not_dot_net.frontend.workflow_editor import open_workflow_editor
    workflows = (await workflows_config.get()).workflows
    ui.label(t("workflow_counts", workflows=len(workflows), steps=sum(len(w.steps) for w in workflows.values()))
             ).classes("text-sm text-grey-8")
    ui.button(t("edit_workflows"), icon="edit", on_click=lambda: open_workflow_editor(user)).props("color=primary")


async def _render_mail(user):
    await _render_config("mail", user)
    render_mail_test(user)


async def _render_ldap(user):
    await _render_config("ldap", user)
    _render_ldap_sync(user)


async def _render_config(prefix: str, user):
    cfg_section = get_registry()[prefix]
    editor = _render_yaml_editor if _is_complex(cfg_section.schema) else _render_form
    await editor(prefix, cfg_section, await cfg_section.get(), user)


def _config_section(prefix: str, icon: str = "settings", render=None) -> SettingsSection:
    return SettingsSection(
        key=prefix, title_key=section_title_key(prefix), icon=icon,
        render=render or partial(_render_config, prefix),
        needs=SUPERUSER if prefix in SUPERUSER_ONLY_SECTIONS else None,
    )


def _settings_groups() -> list[tuple[str, list[SettingsSection]]]:
    groups = [
        ("settings_group_lists", [
            _config_section("workflows", "account_tree", _render_workflows),
            SettingsSection("vocabularies", "vocabularies", "list", render_vocabularies),
            SettingsSection("field_definitions", "field_definitions", "dynamic_form", render_field_definitions),
            _config_section("services", "apps", _render_services),
        ]),
        ("settings_group_rules", [
            _config_section("bookings", "event_available"),
            _config_section("dashboard", "dashboard"),
            _config_section("files", "folder"),
        ]),
        ("settings_group_people", [
            SettingsSection("roles", "roles", "admin_panel_settings", render_roles, needs=MANAGE_ROLES),
            SettingsSection("personnel_import", "personnel_import", "groups", _render_personnel_import,
                            needs=SUPERUSER),
        ]),
        ("settings_group_emails", [
            SettingsSection("mail_templates", "email_templates", "mail", render_email_templates, needs=SUPERUSER),
            _config_section("mail", "outgoing_mail", _render_mail),
            SettingsSection("outbox", "mail_outbox", "outbox", lambda _user: render_mail_outbox(), needs=SUPERUSER),
        ]),
        ("settings_group_system", [
            _config_section("org", "business"),
            _config_section("ldap", "dns", _render_ldap),
            SettingsSection("import_export", "import_export", "swap_vert", _render_import_export),
        ]),
    ]
    placed = {section.key for _, sections in groups for section in sections}
    # A config section nobody placed still has to be reachable.
    groups[-1][1].extend(_config_section(prefix) for prefix in sorted(get_registry())
                         if prefix not in placed | _SECTIONS_WITH_OWN_EDITOR)
    return groups


async def render(user, section: str | None = None):
    """The Settings tab; `section` opens on that one (`/?tab=settings&section=mail`)."""
    await check_permission(user, "manage_settings")
    await render_settings_menu(user, _settings_groups(), section)


def _shown(field_info, value):
    """A stored value as its widget wants it."""
    if _is_secret_field(field_info):
        return ""  # never sent to the browser
    if _is_list_int(field_info.annotation) and _widget_kind(field_info) != "weekdays":
        return [str(item) for item in value or []]
    return value


async def _render_form(prefix, cfg_section, current, user):
    """Auto-generate form fields from Pydantic model."""
    inputs = {}
    schema = cfg_section.schema
    data = current.model_dump()

    for field_name, field_info in schema.model_fields.items():
        annotation = field_info.annotation
        value = data.get(field_name, field_info.default)

        label, hint = _field_texts(prefix, field_name, field_info)

        if _widget_kind(field_info) == "weekdays":
            widget = ui.select({day: t(f"weekday_{day}") for day in range(7)}, multiple=True,
                               value=list(value or []), label=label).props("use-chips").classes("w-full")
        elif annotation is bool:
            widget = ui.switch(label, value=value)
        elif _is_enum(annotation):
            options = {m.value: m.value for m in annotation}
            widget = ui.select(options, label=label, value=value).classes("w-full")
        elif annotation is int:
            widget = ui.number(label, value=value)
        elif annotation is str and _is_secret_field(field_info):
            widget = ui.input(label, value="", placeholder=t("secret_keep_hint"), password=True).classes("w-full")
        elif annotation is str:
            widget = ui.input(label, value=value).classes("w-full")
        elif _is_list_int(annotation):
            widget = chip_list_editor([str(item) for item in value or []], label=label)
        elif annotation == list[str]:
            widget = chip_list_editor(value if isinstance(value, list) else [], label=label)
        elif annotation == dict[str, list[str]]:
            ui.label(label).classes("text-sm")
            widget = keyed_chip_editor(value if isinstance(value, dict) else {})
        else:
            widget = ui.input(label, value=str(value)).classes("w-full")

        widget.mark(field_name)
        if hint:
            # Visible, not a tooltip: hover help doesn't exist on touch screens.
            ui.label(hint).classes("text-xs text-grey-8 -mt-1 mb-2")
        inputs[field_name] = widget

    guard_unsaved(inputs.values(), form=prefix)

    def show(config) -> None:
        for field_name, field_info in schema.model_fields.items():
            inputs[field_name].value = _shown(field_info, getattr(config, field_name))
        nothing_unsaved(prefix)

    async def save():
        if not await _may_manage_settings(user, prefix):
            return
        try:
            stored = await cfg_section.get()
            update = {}
            for field_name, field_info in schema.model_fields.items():
                widget = inputs[field_name]
                annotation = field_info.annotation
                if annotation is bool:
                    update[field_name] = widget.value
                elif annotation is int:
                    update[field_name] = int(widget.value)
                elif _is_list_int(annotation):
                    update[field_name] = [int(item) for item in widget.value if str(item).strip() != ""]
                elif annotation == list[str]:
                    update[field_name] = list(widget.value)
                elif annotation == dict[str, list[str]]:
                    update[field_name] = widget.value
                elif _is_secret_field(field_info) and not widget.value:
                    update[field_name] = getattr(stored, field_name)
                else:
                    update[field_name] = widget.value
            new_config = schema.model_validate(update)
            await cfg_section.set(new_config)
            await log_audit("settings", "update", actor_id=user.id, actor_email=user.email, detail=f"section={prefix}")
            show(new_config)
            ui.notify(t("settings_saved"), color="positive")
        except (TypeError, ValueError, ValidationError) as e:
            # TypeError: int(None) when a cleared ui.number submits None.
            notify_error(e)

    async def reset():
        if not await _may_manage_settings(user, prefix):
            return
        await cfg_section.reset()
        show(await cfg_section.get())
        await log_audit("settings", "reset", actor_id=user.id, actor_email=user.email, detail=f"section={prefix}")
        ui.notify(t("settings_reset"), color="info")

    reset_dlg = confirm_dialog(
        t("confirm_reset_defaults"), reset,
        confirm_label=t("reset_defaults"), confirm_icon="restart_alt",
    )
    with ui.row():
        ui.button(t("save"), on_click=save).props("color=primary").mark("form-save")
        ui.button(t("reset_defaults"), on_click=reset_dlg.open).props("flat color=grey-8").mark("settings-reset")


async def _render_yaml_editor(prefix, cfg_section, current, user):
    """YAML code editor for complex config sections."""
    yaml_str = safe_dump(current.model_dump(), default_flow_style=False, allow_unicode=True)
    editor = ui.codemirror(yaml_str, language="yaml").classes("w-full").style("min-height: 300px")
    guard_unsaved([editor], form=prefix)

    async def save():
        if not await _may_manage_settings(user, prefix):
            return
        try:
            data = safe_load(editor.value)
            new_config = cfg_section.schema.model_validate(data)
            await cfg_section.set(new_config)
            await log_audit("settings", "update", actor_id=user.id, actor_email=user.email, detail=f"section={prefix}")
            nothing_unsaved(prefix)
            ui.notify(t("settings_saved"), color="positive")
        except Exception as e:
            notify_error(e)

    async def reset():
        if not await _may_manage_settings(user, prefix):
            return
        await cfg_section.reset()
        default = cfg_section.schema()
        editor.value = safe_dump(default.model_dump(), default_flow_style=False, allow_unicode=True)
        nothing_unsaved(prefix)
        await log_audit("settings", "reset", actor_id=user.id, actor_email=user.email, detail=f"section={prefix}")
        ui.notify(t("settings_reset"), color="info")

    reset_dlg = confirm_dialog(
        t("confirm_reset_defaults"), reset,
        confirm_label=t("reset_defaults"), confirm_icon="restart_alt",
    )
    with ui.row():
        ui.button(t("save"), on_click=save).props("color=primary").mark("yaml-save")
        ui.button(t("reset_defaults"), on_click=reset_dlg.open).props("flat color=grey-8").mark("settings-reset")


async def _may_manage_settings(user, prefix: str) -> bool:
    """Callback-time re-check: the tab may outlive the permission."""
    try:
        await check_settings_access(user, prefix)
    except PermissionError:
        ui.notify(t("permission_denied"), color="negative")
        return False
    return True


# The old intranet's documents make a 70 MB bundle; app.upload_ceiling_bytes honours this.
IMPORT_MAX_UPLOAD_MB = 200


def _render_import_export(user):
    ui.label(t("import_export_help")).classes("text-sm text-grey-8 mb-2")

    with ui.row().classes("items-center gap-2"):
        async def do_export():
            data = await export_all(actor=user)
            content = json.dumps(data, indent=2, ensure_ascii=False)
            ui.download(content.encode(), "not-dot-net-export.json")
            await log_audit(
                "settings", "export",
                actor_id=user.id, actor_email=user.email,
                detail=f"pages={len(data.get('pages', []))} resources={len(data.get('resources', []))}",
            )

        ui.button(t("export_all"), icon="download", on_click=do_export).props("color=primary")

    ui.separator().classes("my-3")

    replace_toggle = ui.switch(t("import_replace")).tooltip(t("import_replace_help"))

    async def handle_upload(e):
        await _handle_import_upload(e, replace=replace_toggle.value, user=user)

    ui.upload(
        label=t("import_file"),
        on_upload=handle_upload,
        auto_upload=True,
        max_file_size=IMPORT_MAX_UPLOAD_MB * 1024 * 1024,
    ).props("accept=.json,.zip").classes("w-full max-w-md")


def _summary_line(entity: str, counts: dict) -> str:
    if entity == "files":
        return (f"files: {counts['stored']} stored, {counts['skipped']} skipped, "
                f"{len(counts['relinked_pages'])} pages relinked")
    return (f"{entity}: {counts.get('created', 0)} created, "
            f"{counts.get('updated', 0)} updated, {counts.get('skipped', 0)} skipped")


async def _import_zip_upload(e, *, replace: bool, user) -> dict | None:
    try:
        return await import_zip(await e.file.read(), replace=replace, actor=user)
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        logger.warning("Import: invalid bundle: %s", exc)
        ui.notify(t("import_invalid_json"), color="negative")
        return None


async def _import_json_upload(e, *, replace: bool, user) -> dict | None:
    try:
        data = await e.file.json()
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        logger.warning("Import: invalid JSON: %s", exc)
        ui.notify(t("import_invalid_json"), color="negative")
        return None
    if not isinstance(data, dict):
        logger.warning("Import: invalid JSON root type: %s", type(data).__name__)
        ui.notify(t("import_invalid_json"), color="negative")
        return None
    return await import_all(data, replace=replace, actor=user)


async def _handle_import_upload(e, *, replace: bool, user):
    """A .zip is a bundle with page files (data_io.import_zip); anything else is JSON."""
    is_zip = e.file.name.lower().endswith(".zip")
    try:
        result = await (_import_zip_upload if is_zip else _import_json_upload)(e, replace=replace, user=user)
    except Exception:
        logger.exception("Import failed")
        ui.notify(t("import_failed"), color="negative")
        return
    if result is None:
        return
    if not result:
        ui.notify(t("import_nothing"), color="warning")
        return
    ui.notify("; ".join(_summary_line(entity, c) for entity, c in result.items()),
              color="positive", multi_line=True)
    await log_audit(
        "settings", "import",
        actor_id=user.id, actor_email=user.email,
        detail=json.dumps(result),
    )


def _render_personnel_import(user):
    """Super-user-only: import historical contract history from a clean CSV."""
    ui.label(t("personnel_import_help")).classes("text-sm text-grey-8 mb-2")

    async def handle_upload(e):
        await _handle_personnel_import_upload(e, user=user)

    ui.upload(
        label=t("personnel_import_file"),
        on_upload=handle_upload,
        auto_upload=True,
    ).props("accept=.csv").classes("w-full max-w-md")


async def _handle_personnel_import_upload(e, *, user):
    if not await is_superuser_now(user):
        ui.notify(t("personnel_import_forbidden"), color="negative")
        return
    try:
        text = (await e.file.read()).decode("utf-8")
    except UnicodeDecodeError as exc:
        logger.warning("Personnel import: not UTF-8: %s", exc)
        ui.notify(t("personnel_import_invalid"), color="negative")
        return
    try:
        records = parse_clean_csv_text(text)
    except ValueError as exc:
        logger.warning("Personnel import: invalid CSV: %s", exc)
        ui.notify(labelled(t('personnel_import_invalid'), translated_message(exc, get_locale())), color="negative")
        return
    try:
        summary = await import_personnel(records, actor=user)
    except Exception:
        logger.exception("Personnel import failed")
        ui.notify(t("import_failed"), color="negative")
        return
    ui.notify(str(summary), color="positive", multi_line=True)
    await log_audit(
        "settings", "import_personnel",
        actor_id=user.id, actor_email=user.email,
        detail=str(summary),
    )


def _render_ldap_sync(user):
    """Sync all AD users button — placed inside the LDAP settings expansion."""
    ui.separator().classes("my-3")
    ui.label(t("sync_ad_help")).classes("text-sm text-grey-8 mb-2")

    def open_sync_dialog():
        from not_dot_net.backend.auth.ldap import sync_all_from_ldap, LdapModifyError

        dialog = ui.dialog()
        with dialog, ui.card().classes("w-96"):
            heading(t("sync_ad_users"))
            username_input = ui.input(t("ad_admin_username")).props("outlined dense")
            password_input = ui.input(t("password"), password=True).props("outlined dense")
            error_label = ui.label("").classes("text-negative")
            result_label = ui.label("").classes("text-sm")

            async def do_sync():
                bind_user = username_input.value.strip()
                if not bind_user or not password_input.value:
                    error_label.set_text(t("username_password_required"))
                    return
                error_label.set_text("")
                result_label.set_text(t("sync_ad_running"))
                try:
                    result = await sync_all_from_ldap(bind_user, password_input.value)
                except LdapModifyError as e:
                    msg = str(e)
                    error_label.set_text(
                        t("ad_bind_failed") if "bind" in msg.lower() else msg
                    )
                    result_label.set_text("")
                    return
                summary = t("sync_ad_result",
                            synced=result.synced,
                            provisioned=result.provisioned,
                            skipped=result.skipped,
                            deactivated=result.deactivated)
                if result.errors:
                    summary += f"\n{t('sync_ad_errors', count=len(result.errors))}"
                result_label.set_text(summary)
                ui.notify(summary, color="positive", multi_line=True)
                await log_audit(
                    "settings", "ldap_sync",
                    actor_id=user.id, actor_email=user.email,
                    detail=f"synced={result.synced} provisioned={result.provisioned} "
                           f"skipped={result.skipped} deactivated={result.deactivated} "
                           f"errors={len(result.errors)}",
                )

            with ui.row():
                ui.button(t("sync_ad_users"), on_click=do_sync).props("color=primary")
                ui.button(t("cancel"), on_click=dialog.close).props("flat")

        dialog.open()

    ui.button(t("sync_ad_users"), icon="sync", on_click=open_sync_dialog).props("color=primary")
