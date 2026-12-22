"""Admin settings page — auto-generated forms from config registry."""

import json
import zipfile
import logging
from enum import Enum
from typing import get_args, get_origin

from nicegui import ui
from pydantic import BaseModel, ValidationError
from yaml import safe_dump, safe_load

from not_dot_net.backend.app_config import get_registry
from not_dot_net.backend.audit import log_audit
from not_dot_net.backend.data_io import export_all, import_all, import_zip
from not_dot_net.backend.personnel_import import import_personnel, parse_clean_csv_text
from not_dot_net.backend.permissions import SUPERUSER_ONLY_SECTIONS, check_settings_access, is_superuser_now
from not_dot_net.frontend.admin_email_templates import render as render_email_templates
from not_dot_net.frontend.admin_roles import render as render_roles
from not_dot_net.frontend.i18n import format_datetime, get_locale, labelled, t
from not_dot_net.frontend.setting_texts import SETTING_TEXTS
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


# Whoever sets the LDAP url receives every password the login form relays to AD.


_SECTION_ICON = {
    "bookings": "event_available",
    "dashboard": "dashboard",
    "files": "folder",
    "ldap": "dns",
    "mail": "outgoing_mail",
    "org": "business",
    "services": "apps",
    "workflows": "account_tree",
}


async def render(user):
    """Render the admin settings tab content."""
    from not_dot_net.backend.permissions import check_permission
    await check_permission(user, "manage_settings")

    with ui.expansion(t("roles"), icon="admin_panel_settings").classes("w-full"):
        await render_roles(user)

    with ui.expansion(t("import_export"), icon="swap_vert").classes("w-full"):
        _render_import_export(user)

    if getattr(user, "is_superuser", False):
        with ui.expansion(t("personnel_import"), icon="groups").classes("w-full"):
            _render_personnel_import(user)

    with ui.expansion(t("vocabularies"), icon="list").classes("w-full"):
        await render_vocabularies(user)

    with ui.expansion(t("field_definitions"), icon="dynamic_form").classes("w-full"):
        await render_field_definitions(user)

    with ui.expansion(t("email_templates"), icon="mail").classes("w-full"):
        if await is_superuser_now(user):
            await render_email_templates(user)
        else:
            ui.label(t("superuser_only_section")).classes("text-sm text-grey-8")

    registry = get_registry()

    for prefix, cfg_section in sorted(registry.items()):
        if prefix in _SECTIONS_WITH_OWN_EDITOR:
            continue
        current = await cfg_section.get()
        schema = cfg_section.schema

        icon = _SECTION_ICON.get(prefix, "settings")
        with ui.expansion(t(section_title_key(prefix)), icon=icon).classes("w-full"):
            if prefix == "workflows":
                from not_dot_net.frontend.workflow_editor import open_workflow_editor
                wf_count = len(current.workflows)
                step_count = sum(len(w.steps) for w in current.workflows.values())
                ui.label(t("workflow_counts", workflows=wf_count, steps=step_count)).classes("text-sm text-grey-8 mb-2")
                ui.button(
                    t("edit_workflows"),
                    icon="edit",
                    on_click=lambda u=user: open_workflow_editor(u),
                ).props("color=primary")
            elif prefix in SUPERUSER_ONLY_SECTIONS and not await is_superuser_now(user):
                ui.label(t("superuser_only_section")).classes("text-sm text-grey-8")
            elif prefix == "services":
                await render_services_editor(user)
                with ui.expansion(t("services_advanced")).classes("w-full"):
                    await _render_yaml_editor(prefix, cfg_section, current, user)
            elif _is_complex(schema):
                await _render_yaml_editor(prefix, cfg_section, current, user)
            else:
                await _render_form(prefix, cfg_section, current, user)

            if prefix == "ldap":
                _render_ldap_sync(user)
            if prefix == "mail":
                _render_mail_test(user)
                await _render_mail_outbox(user)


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

    async def save():
        if not await _may_manage_settings(user, prefix):
            return
        try:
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
                    update[field_name] = data[field_name]
                else:
                    update[field_name] = widget.value
            new_config = schema.model_validate(update)
            await cfg_section.set(new_config)
            await log_audit("settings", "update", actor_id=user.id, actor_email=user.email, detail=f"section={prefix}")
            ui.notify(t("settings_saved"), color="positive")
        except (TypeError, ValueError, ValidationError) as e:
            # TypeError: int(None) when a cleared ui.number submits None.
            notify_error(e)

    async def reset():
        if not await _may_manage_settings(user, prefix):
            return
        await cfg_section.reset()
        await log_audit("settings", "reset", actor_id=user.id, actor_email=user.email, detail=f"section={prefix}")
        ui.notify(t("settings_reset"), color="info")

    reset_dlg = confirm_dialog(
        t("confirm_reset_defaults"), reset,
        confirm_label=t("reset_defaults"), confirm_icon="restart_alt",
    )
    with ui.row():
        ui.button(t("save"), on_click=save).props("color=primary").mark("form-save")
        ui.button(t("reset_defaults"), on_click=reset_dlg.open).props("flat color=grey-8")


async def _render_yaml_editor(prefix, cfg_section, current, user):
    """YAML code editor for complex config sections."""
    yaml_str = safe_dump(current.model_dump(), default_flow_style=False, allow_unicode=True)
    editor = ui.codemirror(yaml_str, language="yaml").classes("w-full").style("min-height: 300px")

    async def save():
        if not await _may_manage_settings(user, prefix):
            return
        try:
            data = safe_load(editor.value)
            new_config = cfg_section.schema.model_validate(data)
            await cfg_section.set(new_config)
            await log_audit("settings", "update", actor_id=user.id, actor_email=user.email, detail=f"section={prefix}")
            ui.notify(t("settings_saved"), color="positive")
        except Exception as e:
            notify_error(e)

    async def reset():
        if not await _may_manage_settings(user, prefix):
            return
        await cfg_section.reset()
        default = cfg_section.schema()
        editor.value = safe_dump(default.model_dump(), default_flow_style=False, allow_unicode=True)
        await log_audit("settings", "reset", actor_id=user.id, actor_email=user.email, detail=f"section={prefix}")
        ui.notify(t("settings_reset"), color="info")

    reset_dlg = confirm_dialog(
        t("confirm_reset_defaults"), reset,
        confirm_label=t("reset_defaults"), confirm_icon="restart_alt",
    )
    with ui.row():
        ui.button(t("save"), on_click=save).props("color=primary").mark("yaml-save")
        ui.button(t("reset_defaults"), on_click=reset_dlg.open).props("flat color=grey-8")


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


def _render_mail_test(user):
    """Synchronous SMTP test: bypasses dev_mode and the outbox queue so
    the admin gets immediate success/failure feedback for the current
    SMTP config."""
    with ui.row().classes("w-full items-center gap-2 mt-4"):
        recipient = ui.input(
            t("mail_test_recipient"),
            value=getattr(user, "email", "") or "",
        ).props("dense outlined stack-label").classes("grow")

        async def _send():
            from not_dot_net.backend.mail_outbox import send_test_mail
            target = (recipient.value or "").strip()
            if not target:
                ui.notify(t("recipient_required"), color="negative")
                return
            try:
                await send_test_mail(target)
            except Exception as exc:
                ui.notify(labelled(t('mail_test_failed'), exc), color="negative", multi_line=True)
                return
            ui.notify(t("mail_test_success"), color="positive")

        ui.button(t("mail_test_send"), icon="send", on_click=_send).props("color=primary")


async def _render_mail_outbox(user):
    """Read-only outbox table: pending + failed mails."""
    from sqlalchemy import select
    from not_dot_net.backend.db import session_scope
    from not_dot_net.backend.mail_outbox import MailOutbox

    ui.label(t("mail_outbox")).classes("text-subtitle1 mt-4")

    async def _load_rows(state: str) -> list[dict]:
        async with session_scope() as session:
            stmt = select(MailOutbox).limit(100)
            if state == "pending":
                stmt = stmt.where(
                    MailOutbox.sent_at.is_(None),
                    MailOutbox.failed_at.is_(None),
                ).order_by(MailOutbox.created_at)
            else:
                stmt = stmt.where(MailOutbox.failed_at.is_not(None)).order_by(
                    MailOutbox.failed_at.desc()
                )
            rows = (await session.execute(stmt)).scalars().all()
        return [
            {
                "id": str(r.id),
                "to": r.to_address,
                "subject": r.subject[:100],
                "attempts": r.attempts,
                "next_attempt_at": format_datetime(r.next_attempt_at),
                "failed_at": format_datetime(r.failed_at),
                "last_error": (r.last_error or "")[:200],
            }
            for r in rows
        ]

    table_container = ui.column().classes("w-full")
    pending_columns = [
        {"name": "to", "label": t("mail_outbox_recipient"), "field": "to", "align": "left"},
        {"name": "subject", "label": t("mail_outbox_subject"), "field": "subject", "align": "left"},
        {"name": "attempts", "label": t("mail_outbox_attempts"), "field": "attempts", "align": "center"},
        {"name": "next_attempt_at", "label": t("mail_outbox_next_attempt"), "field": "next_attempt_at", "align": "left"},
        {"name": "last_error", "label": t("mail_outbox_last_error"), "field": "last_error", "align": "left"},
    ]
    failed_columns = [
        {"name": "to", "label": t("mail_outbox_recipient"), "field": "to", "align": "left"},
        {"name": "subject", "label": t("mail_outbox_subject"), "field": "subject", "align": "left"},
        {"name": "attempts", "label": t("mail_outbox_attempts"), "field": "attempts", "align": "center"},
        {"name": "failed_at", "label": t("mail_outbox_failed_at"), "field": "failed_at", "align": "left"},
        {"name": "last_error", "label": t("mail_outbox_last_error"), "field": "last_error", "align": "left"},
    ]

    async def render_tab(state: str):
        table_container.clear()
        rows = await _load_rows(state)
        with table_container:
            if not rows:
                ui.label(t("mail_outbox_empty")).classes("text-grey-8")
                return
            cols = pending_columns if state == "pending" else failed_columns
            ui.table(columns=cols, rows=rows, row_key="id").props("flat bordered dense").classes("w-full")

    with ui.tabs() as tabs:
        ui.tab("pending", label=t("mail_outbox_pending"))
        ui.tab("failed", label=t("mail_outbox_failed"))
    async def _on_tab_change(e):
        await render_tab(e.value)

    tabs.on_value_change(_on_tab_change)
    tabs.value = "pending"
    await render_tab("pending")
