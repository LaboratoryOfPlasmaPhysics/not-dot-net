"""Request detail page — timeline-centered view with action panel."""

import logging
import uuid
from typing import Optional

from fastapi import Depends
from nicegui import app, ui

from not_dot_net.backend.book_for import booking_choice_for
from not_dot_net.backend.booking_service import MANAGE_BOOKINGS
from not_dot_net.backend.db import User
from not_dot_net.backend.permissions import has_permissions
from not_dot_net.backend.field_definitions import resolve_step_fields
from not_dot_net.backend.users import current_active_user_optional
from not_dot_net.backend.workflow_engine import can_user_act, get_current_step_config, request_display_name
from not_dot_net.backend.workflow_config import workflows_config
from not_dot_net.backend.workflow_service import (
    cancel_request,
    can_view_request,
    compute_step_age_days,
    delete_request,
    get_request_by_id,
    list_actionable,
    list_events,
    resolve_actor_names,
    save_draft,
    submit_step,
)
from not_dot_net.config import dashboard_config
from not_dot_net.frontend.i18n import apply_client_locale, format_datetime, get_locale, t
from not_dot_net.frontend.bookings import open_booking_for
from not_dot_net.frontend.errors import notify_error
from not_dot_net.frontend.step_uploads import make_upload_handler
from not_dot_net.frontend.widgets import confirm_dialog, show_password_once
from not_dot_net.frontend.workflow_step import (
    event_label,
    render_approval,
    render_status_badge,
    render_step_form,
    render_step_progress,
    resolve_display_values,
    render_urgency_badge,
)

_log = logging.getLogger(__name__)


def setup():
    @ui.page("/workflow/request/{request_id}")
    async def detail_page(
        request_id: str,
        user: Optional[User] = Depends(current_active_user_optional),
    ):
        apply_client_locale()
        if user is None:
            ui.navigate.to("/login")
            return

        try:
            rid = uuid.UUID(request_id)
        except ValueError:
            _render_not_found()
            return

        req = await get_request_by_id(rid)
        if req is None:
            _render_not_found()
            return

        if not await can_view_request(user, req):
            _render_not_found()
            return

        cfg = await workflows_config.get()
        wf = cfg.workflows.get(req.type)
        if wf is None:
            _render_not_found()
            return

        events = await list_events(req.id)
        dash_cfg = await dashboard_config.get()
        age = compute_step_age_days(events, req.current_step)
        actor_names = await resolve_actor_names([ev.actor_id for ev in events])

        ui.colors(primary="#0F52AC")
        with ui.header().classes("row items-center px-4").style(
            "background-color: #0F52AC"
        ):
            ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to("/")).props(
                "flat color=white"
            )
            ui.label(t("app_name")).classes("text-h6 text-white text-weight-light")

        with ui.column().classes("w-full max-w-3xl mx-auto pa-6"):
            _render_header(req, wf, age, dash_cfg, actor_names, user,
                           book_choice=await _booking_choice(req, user))

            await _render_failed_effects(req, user, request_id)

            step_config = get_current_step_config(req, wf)
            render_step_progress(req.current_step, req.status, wf.steps)

            ui.separator().classes("my-4")

            from not_dot_net.backend.field_definitions import field_definitions_config, resolve_step_fields
            from not_dot_net.backend.workflow_files import load_files
            _defs_cfg = await field_definitions_config.get()
            field_labels = {}
            field_order: list[tuple[str, str]] = []
            for step in wf.steps:
                for f in await resolve_step_fields(step, cfg=_defs_cfg):
                    field_labels[f.name] = t(f.label) if f.label else f.name
                    if f.type == "file":
                        field_order.append((step.key, f.name))
            all_files = await load_files(req.id)
            if all_files:
                _render_files_section(all_files, field_order, field_labels, user)
            _render_timeline(events, actor_names, field_labels, wf)

            if step_config and req.status == "in_progress":
                can_act = await can_user_act(user, req, wf)
                if can_act:
                    ui.separator().classes("my-4")
                    action_container = ui.column().classes("w-full")
                    with action_container:
                        await _render_action_panel(
                            action_container, user, req, step_config, wf, request_id,
                        )

            # Resend notification button for admin — even when they can't act on the step
            if (
                step_config
                and req.status == "in_progress"
                and step_config.assignee == "target_person"
                and req.target_email
            ):
                from not_dot_net.backend.workflow_service import can_resend_notification
                if await can_resend_notification(user):
                    with ui.card().classes("w-full q-pa-md mt-2").style(
                        "background: #fff8e1; border: 1px solid #ffe082;"
                    ):
                        with ui.row().classes("items-center gap-2"):
                            async def handle_resend():
                                from not_dot_net.backend.workflow_service import resend_notification
                                try:
                                    await resend_notification(req.id, actor_user=user)
                                except Exception as e:
                                    notify_error(e)
                                    return
                                ui.notify(t("notification_resent"), color="positive")
                                ui.navigate.to(f"/workflow/request/{request_id}")

                            ui.button(
                                t("resend_notification"), icon="send",
                                on_click=handle_resend,
                            ).props("flat color=primary size=sm")
                            ui.label(f"→ {req.target_email}").classes("text-xs text-grey")


async def _render_failed_effects(req, user, request_id: str) -> None:
    """Banner for AD effects that failed after this request's step was committed.

    Retrying binds to AD as the acting admin, so it goes through the same
    credential prompt as any other AD write — there is no service account that
    could drain these in the background.
    """
    from not_dot_net.backend.effect_retry import pending_effects, retry_pending_effects
    from not_dot_net.backend.permissions import has_permissions
    from not_dot_net.frontend.ad_credentials import prompt_ad_credentials

    pending = await pending_effects(req.id)
    if not pending:
        return
    if not (await has_permissions(user, "approve_workflows")
            or await has_permissions(user, "manage_users")):
        return

    async def handle_retry():
        async def _run(bind_user, bind_password):
            try:
                ok, failed = await retry_pending_effects(
                    req.id, ad_creds=(bind_user, bind_password), actor=user,
                )
            except Exception as e:
                notify_error(e)
                return
            ui.notify(
                t("ad_effects_retried", ok=ok, failed=failed),
                color="positive" if not failed else "warning",
            )
            ui.navigate.to(f"/workflow/request/{request_id}")

        await prompt_ad_credentials(user, _run)

    with ui.card().classes("w-full q-pa-md mt-2").style(
        "background: #ffebee; border: 1px solid #ef9a9a;"
    ):
        with ui.row().classes("items-center gap-2 w-full"):
            ui.icon("error_outline").classes("text-negative")
            ui.label(t("ad_effects_failed", count=len(pending))).classes(
                "text-sm text-weight-medium"
            )
            ui.space()
            ui.button(t("retry"), icon="refresh", on_click=handle_retry).props(
                "flat color=negative size=sm"
            )
        for row in pending:
            ui.label(f"{row.kind} — {row.last_error or ''}").classes("text-xs text-grey-8")


def _render_not_found():
    ui.colors(primary="#0F52AC")
    with ui.header().classes("row items-center px-4").style(
        "background-color: #0F52AC"
    ):
        ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to("/")).props(
            "flat color=white"
        )
        ui.label(t("app_name")).classes("text-h6 text-white text-weight-light")
    with ui.column().classes("absolute-center items-center"):
        ui.icon("error", size="xl", color="negative")
        ui.label(t("page_not_found")).classes("text-h6")


async def _booking_choice(req, user) -> dict | None:
    """Same rule as create_booking: the creator or a booking manager."""
    if str(user.id) != str(req.created_by) and not await has_permissions(user, MANAGE_BOOKINGS):
        return None
    return await booking_choice_for(req)


def _render_header(req, wf, age_days, dash_cfg, actor_names, user, book_choice=None):
    target = request_display_name(req)
    creator_name = actor_names.get(req.created_by, req.created_by or "")
    is_creator = str(user.id) == str(req.created_by)

    with ui.row().classes("w-full items-start justify-between"):
        with ui.column().classes("gap-0"):
            ui.label(f"{wf.label} — {target}").classes("text-h5 text-weight-light")
            date_str = format_datetime(req.created_at, "%Y-%m-%d")
            ui.label(f"{t('requested_by')}: {creator_name} · {date_str}").classes(
                "text-sm text-grey"
            )
        with ui.row().classes("items-center gap-2"):
            render_status_badge(req.status)
            if req.status == "in_progress":
                render_urgency_badge(age_days, dash_cfg.urgency_fresh_days, dash_cfg.urgency_aging_days)
                if is_creator:
                    async def handle_cancel():
                        try:
                            await cancel_request(req.id, user.id, actor_user=user)
                        except Exception as e:
                            notify_error(e)
                            return
                        ui.notify(t("request_cancelled"), color="positive")
                        ui.navigate.to(f"/workflow/request/{req.id}")

                    # Labelled "withdraw", not "cancel": every other `cancel` in
                    # the UI dismisses a dialog, and this one is irreversible.
                    cancel_dlg = confirm_dialog(
                        t("confirm_cancel_request"), handle_cancel,
                        confirm_label=t("withdraw_request"), confirm_icon="cancel",
                    )
                    ui.button(
                        t("withdraw_request"), icon="cancel", on_click=cancel_dlg.open,
                    ).props("flat color=negative size=sm")
            if book_choice:
                ui.button(
                    t("book_computer"), icon="computer",
                    on_click=lambda: open_booking_for(book_choice),
                ).props("flat color=primary size=sm")
            if is_creator:
                def handle_clone():
                    app.storage.user["clone_prefill"] = {"type": req.type, "data": dict(req.data)}
                    app.storage.user["active_tab"] = "new_request"
                    ui.navigate.to("/")

                ui.button(t("clone_request"), icon="content_copy", on_click=handle_clone).props(
                    "flat color=primary size=sm"
                )
            if getattr(user, "is_superuser", False):
                with ui.button(icon="more_vert").props(f'flat round size=sm aria-label="{t("more_actions")}"'):
                    with ui.menu():
                        ui.menu_item(t("delete"), on_click=lambda: _confirm_delete(req, user)).classes(
                            "text-negative"
                        )


def _confirm_delete(req, user):
    dlg = ui.dialog()
    with dlg, ui.card():
        ui.label(t("confirm_delete_request")).classes("text-bold")

        async def handle_delete():
            try:
                await delete_request(req.id, actor_user=user)
            except Exception as e:
                notify_error(e)
                return
            dlg.close()
            ui.notify(t("request_deleted"), color="positive")
            ui.navigate.to("/")

        with ui.row():
            ui.button(t("delete"), icon="delete_forever", on_click=handle_delete).props(
                "color=negative"
            )
            ui.button(t("cancel"), on_click=dlg.close).props("flat")
    dlg.open()


def _render_timeline(events, actor_names, field_labels, wf):
    with ui.element("div").classes("relative ml-2 pl-5").style(
        "border-left: 2px solid #e0e0e0"
    ):
        for ev in events:
            is_last = ev == events[-1]
            dot_color = "#1976d2" if is_last else "#4caf50"

            with ui.element("div").classes("relative mb-5"):
                ui.element("div").classes("absolute").style(
                    f"left: -31px; top: 2px; width: 12px; height: 12px; "
                    f"background: {dot_color}; border-radius: 50%;"
                    + (" box-shadow: 0 0 6px rgba(25,118,210,0.5);" if is_last else "")
                )

                ts = format_datetime(ev.created_at)
                actor = (t("by_the_system") if ev.action == "expire"
                         else actor_names.get(ev.actor_id, t("via_token") if ev.actor_id is None else ""))
                ui.label(ts).classes("text-[11px] text-grey")
                ui.label(f"{actor} — {event_label(wf, ev.step_key, ev.action)}").classes("font-semibold text-sm")

                if ev.comment:
                    with ui.element("div").classes("mt-1 pl-3").style(
                        "border-left: 3px solid #1976d2; background: #f5f5f5; "
                        "padding: 6px 10px; border-radius: 4px;"
                    ):
                        ui.label(f'💬 "{ev.comment}"').classes("text-xs text-grey-8")

                if ev.data_snapshot and ev.action not in ("save_draft",):
                    with ui.expansion(t("show_data")).classes("text-xs"):
                        for k, v in ev.data_snapshot.items():
                            if v:
                                label = field_labels.get(k, k)
                                ui.label(f"{label}: {v}").classes("text-xs text-grey-8")


def _is_purged(f) -> bool:
    """The retention purge removed the content; only the row remains."""
    return f.encrypted_file_id is None and f.storage_path in ("encrypted", "purged")


def _render_file_download(f, field_label, user):
    if _is_purged(f):
        with ui.row().classes("items-center gap-1"):
            ui.label(f"{field_label}: {f.filename} — {t('file_purged')}").classes("text-xs text-grey-8")
        return
    if f.encrypted_file_id:
        async def download(fid=f.encrypted_file_id):
            from not_dot_net.backend.permissions import has_permissions
            if not await has_permissions(user, "access_personal_data"):
                ui.notify(t("access_denied"), color="negative")
                return
            from not_dot_net.backend.encrypted_storage import read_encrypted
            try:
                data, name, ctype = await read_encrypted(
                    fid, actor_id=user.id, actor_email=user.email,
                )
            except Exception as e:
                _log.exception("Encrypted download failed (file %s)", fid)
                ui.notify(t("download_failed"), color="negative")
                return
            ui.download(data, name)
    else:
        async def download(fp=f.storage_path, fname=f.filename):
            from not_dot_net.backend.workflow_uploads import _safe_upload_path
            try:
                path = _safe_upload_path(fp)
            except ValueError:
                ui.notify(t("access_denied"), color="negative")
                return
            if path.exists():
                ui.download(path.read_bytes(), fname)
            else:
                _log.error("Workflow file missing on disk: %s", path)
                ui.notify(t("download_failed_missing"), color="negative")
    with ui.row().classes("items-center gap-1"):
        ui.label(f"{field_label}:").classes("text-xs text-grey-8")
        ui.button(f"📎 {f.filename}", on_click=download).props("flat dense size=sm")


def _format_ts(dt) -> str:
    return format_datetime(dt)


def _render_field_group(group, field_labels, user):
    label = field_labels.get(group.field_name, group.field_name)
    with ui.row().classes("items-center gap-2"):
        _render_file_download(group.current, label, user)
        ui.label(_format_ts(group.current.uploaded_at)).classes("text-xs text-grey")
    if group.previous:
        with ui.expansion(
            t("previous_versions").format(count=len(group.previous))
        ).classes("w-full"):
            for f in group.previous:
                with ui.row().classes("items-center gap-2 ml-4"):
                    _render_file_download(f, label, user)
                    ui.label(_format_ts(f.uploaded_at)).classes("text-xs text-grey")


def _render_files_section(files, field_order, field_labels, user):
    """Group uploads per field: current file + collapsible previous versions.

    Files whose (step, field) is no longer in the workflow config fall into a
    trailing "Other files" group so nothing is hidden.
    """
    from not_dot_net.backend.workflow_files import group_files_by_field

    groups = {(g.step_key, g.field_name): g for g in group_files_by_field(files)}
    with ui.card().classes("w-full q-pa-md mb-4").style(
        "background: #f8f9fa; border: 1px solid #e0e0e0;"
    ):
        ui.label(t("uploaded_files")).classes(
            "text-xs text-grey uppercase tracking-wide mb-2"
        )
        rendered = set()
        for key in field_order:
            group = groups.get(key)
            if group is None:
                continue
            _render_field_group(group, field_labels, user)
            rendered.add(key)
        orphans = [g for key, g in groups.items() if key not in rendered]
        if orphans:
            ui.label(t("other_files")).classes("text-xs text-grey mt-2")
            for group in orphans:
                _render_field_group(group, field_labels, user)


async def next_destination(user, request_id) -> str:
    """Where to go once the user has acted: the same request while it still
    waits on them, else their oldest pending one, else the dashboard."""
    pending = sorted(await list_actionable(user), key=lambda r: r.created_at)
    if any(str(r.id) == str(request_id) for r in pending):
        return f"/workflow/request/{request_id}"
    return f"/workflow/request/{pending[0].id}" if pending else "/"


async def _render_action_panel(container, user, req, step_config, wf, request_id_str):
    with ui.card().classes("w-full q-pa-md").style(
        "background: #f8f9fa; border: 1px solid #e0e0e0;"
    ):
        ui.label(t("take_action")).classes(
            "text-xs text-grey uppercase tracking-wide mb-2"
        )

        if step_config.type == "approval":
            from not_dot_net.backend.workflow_effects import AdCredentialsRequired
            from not_dot_net.frontend.ad_credentials import prompt_ad_credentials

            async def handle_approve(comment):
                try:
                    await submit_step(req.id, user.id, "approve", comment=comment, actor_user=user)
                except AdCredentialsRequired:
                    async def _retry_approve(bu, bp):
                        try:
                            await submit_step(req.id, user.id, "approve", comment=comment, actor_user=user, ad_creds=(bu, bp))
                        except Exception as e:
                            notify_error(e)
                            return
                        ui.notify(t("step_submitted"), color="positive")
                        ui.navigate.to(await next_destination(user, req.id))
                    await prompt_ad_credentials(user, _retry_approve)
                    return
                except Exception as e:
                    notify_error(e)
                    return
                ui.notify(t("step_submitted"), color="positive")
                ui.navigate.to(await next_destination(user, req.id))

            async def handle_reject(comment):
                try:
                    await submit_step(req.id, user.id, "reject", comment=comment, actor_user=user)
                except AdCredentialsRequired:
                    async def _retry_reject(bu, bp):
                        try:
                            await submit_step(req.id, user.id, "reject", comment=comment, actor_user=user, ad_creds=(bu, bp))
                        except Exception as e:
                            notify_error(e)
                            return
                        ui.notify(t("step_submitted"), color="positive")
                        ui.navigate.to(await next_destination(user, req.id))
                    await prompt_ad_credentials(user, _retry_reject)
                    return
                except Exception as e:
                    notify_error(e)
                    return
                ui.notify(t("step_submitted"), color="positive")
                ui.navigate.to(await next_destination(user, req.id))

            async def handle_corrections(comment):
                try:
                    await submit_step(req.id, user.id, "request_corrections", comment=comment, actor_user=user)
                except AdCredentialsRequired:
                    async def _retry_corrections(bu, bp):
                        try:
                            await submit_step(req.id, user.id, "request_corrections", comment=comment, actor_user=user, ad_creds=(bu, bp))
                        except Exception as e:
                            notify_error(e)
                            return
                        ui.notify(t("corrections_requested"), color="positive")
                        ui.navigate.to(await next_destination(user, req.id))
                    await prompt_ad_credentials(user, _retry_corrections)
                    return
                except Exception as e:
                    notify_error(e)
                    return
                ui.notify(t("corrections_requested"), color="positive")
                ui.navigate.to(await next_destination(user, req.id))

            corrections_fn = handle_corrections if step_config.corrections_target else None

            display_data = await resolve_display_values(wf, req.data, get_locale())
            render_approval(display_data, wf, step_config, handle_approve, handle_reject, corrections_fn)

        elif step_config.type == "ad_account_creation":
            async def handle_ad_submit(action, data):
                from not_dot_net.frontend.ad_credentials import prompt_ad_credentials

                async def _on_bind(bind_user, bind_pw):
                    out = []
                    try:
                        await submit_step(
                            req.id, user.id, action, data=data, actor_user=user,
                            ad_creds=(bind_user, bind_pw), _out=out,
                        )
                    except Exception as e:
                        notify_error(e)
                        return
                    if out:
                        ad_res = out[0]
                        if ad_res.group_failures:
                            failed = ", ".join(ad_res.group_failures)
                            ui.notify(t("group_add_failures", groups=failed), type="warning")
                        destination = await next_destination(user, req.id)
                        show_password_once(
                            ad_res.initial_password,
                            on_close=lambda: ui.navigate.to(destination),
                        )
                    else:
                        ui.notify(t("step_submitted"), color="positive")
                        ui.navigate.to(await next_destination(user, req.id))

                await prompt_ad_credentials(user, _on_bind)

            await render_step_form(step_config, req.data, on_submit=handle_ad_submit)

        elif step_config.type == "form":
            async def handle_submit(data):
                try:
                    await submit_step(req.id, user.id, "submit", data=data, actor_user=user)
                except Exception as e:
                    notify_error(e)
                    return
                ui.notify(t("step_submitted"), color="positive")
                ui.navigate.to(await next_destination(user, req.id))

            async def handle_save_draft(data):
                try:
                    await save_draft(req.id, data=data, actor_id=user.id, actor_user=user)
                except Exception as e:
                    notify_error(e)
                    return
                ui.notify(t("draft_saved"), color="positive")

            async def user_can_still_act() -> bool:
                fresh = await get_request_by_id(req.id)
                return (
                    fresh is not None
                    and fresh.current_step == step_config.key
                    and await can_user_act(user, fresh, wf)
                )

            resolved = await resolve_step_fields(step_config)
            uploaded_files, handle_file_upload = await make_upload_handler(
                req.id, step_config,
                encrypted_fields={f.name for f in resolved if f.encrypted},
                uploaded_by=user.id,
                authorize=user_can_still_act,
                denied_message="access_denied",
            )
            await render_step_form(
                step_config, req.data,
                on_submit=handle_submit,
                on_save_draft=handle_save_draft if step_config.partial_save else None,
                files=uploaded_files,
                on_file_upload=handle_file_upload,
                max_upload_size_mb=(await workflows_config.get()).max_upload_size_mb,
            )


