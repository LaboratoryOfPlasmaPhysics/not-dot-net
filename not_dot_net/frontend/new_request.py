"""New request: a tab to choose a request type, and a page to fill its first step."""

import logging
import shutil
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlencode

from fastapi import Depends
from nicegui import ui
from sqlalchemy import delete as sa_delete, func, select

from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.encrypted_storage import delete_encrypted_by_id, unlink_encrypted_blob
from not_dot_net.backend.field_definitions import resolve_step_fields
from not_dot_net.backend.permissions import has_permissions
from not_dot_net.backend.users import current_active_user_optional
from not_dot_net.backend.workflow_engine import get_current_step_config
from not_dot_net.backend.workflow_models import RequestStatus, WorkflowEvent, WorkflowFile, WorkflowRequest
from not_dot_net.backend.workflow_config import workflows_config
from not_dot_net.backend.workflow_service import create_request, get_request_by_id, submit_step
from not_dot_net.backend.workflow_uploads import (
    UPLOAD_ROOT,
    persist_workflow_upload,
    upload_size_error,
    validate_upload,
)
from not_dot_net.config import WorkflowConfig, WorkflowStepConfig, step_display
from not_dot_net.frontend.error_page import error_message
from not_dot_net.frontend.i18n import apply_client_locale, get_locale, t
from not_dot_net.frontend.workflow_step import render_step_form, render_step_progress
from not_dot_net.frontend.errors import notify_error
from not_dot_net.frontend.leaving import leave_to
from not_dot_net.frontend.theme import PAGE_TIMEOUT_S, heading, set_page_title

_CLONE_DATE_FIELDS = {"departure_date", "return_date", "start_date", "end_date"}

StagedUpload = tuple[bytes, str, str]
logger = logging.getLogger(__name__)


async def _account_id_by_email(email: str | None) -> str | None:
    if not email:
        return None
    async with session_scope() as session:
        account = (await session.execute(
            select(User.id).where(func.lower(User.email) == email.strip().lower())
        )).scalar_one_or_none()
    return str(account) if account else None


async def _persist_staged_uploads(
    request_id: uuid.UUID,
    step: WorkflowStepConfig,
    staged_uploads: dict[str, StagedUpload],
    uploaded_by: uuid.UUID,
) -> None:
    """Persist files uploaded while a new workflow request form was still unsaved."""
    if not staged_uploads:
        return

    resolved_fields = await resolve_step_fields(step)
    encrypted_fields = {f.name for f in resolved_fields if f.encrypted}
    for field_name, (content, filename, content_type) in staged_uploads.items():
        await persist_workflow_upload(
            request_id=request_id,
            step_key=step.key,
            field_name=field_name,
            content=content,
            filename=filename,
            content_type=content_type,
            encrypted=field_name in encrypted_fields,
            uploaded_by=uploaded_by,
        )


async def _discard_failed_request(request_id: uuid.UUID) -> None:
    """Best-effort cleanup for a request created before upload/submit failed."""
    blob_paths: list[Path] = []
    db_cleanup_committed = False
    try:
        async with session_scope() as session:
            files = (
                await session.execute(
                    select(WorkflowFile).where(WorkflowFile.request_id == request_id)
                )
            ).scalars().all()
            encrypted_ids = [f.encrypted_file_id for f in files if f.encrypted_file_id]

            await session.execute(sa_delete(WorkflowFile).where(WorkflowFile.request_id == request_id))
            await session.execute(sa_delete(WorkflowEvent).where(WorkflowEvent.request_id == request_id))

            for encrypted_id in encrypted_ids:
                blob_path = await delete_encrypted_by_id(session, encrypted_id)
                if blob_path is not None:
                    blob_paths.append(blob_path)

            req = await session.get(WorkflowRequest, request_id)
            if req is not None:
                await session.delete(req)
            await session.commit()
            db_cleanup_committed = True
    finally:
        if db_cleanup_committed:
            upload_dir = UPLOAD_ROOT / str(request_id)
            if upload_dir.exists():
                shutil.rmtree(upload_dir, ignore_errors=True)
            for blob_path in blob_paths:
                try:
                    unlink_encrypted_blob(blob_path)
                except OSError:
                    logger.exception("Failed to remove encrypted blob %s", blob_path)


async def _create_and_submit_request(
    user: User,
    workflow_type: str,
    step: WorkflowStepConfig,
    data: dict,
    staged_uploads: dict[str, StagedUpload] | None = None,
):
    req = None
    try:
        req = await create_request(
            workflow_type=workflow_type,
            created_by=user.id,
            data=data,
            actor=user,
        )
        await _persist_staged_uploads(req.id, step, staged_uploads or {}, user.id)
        return await submit_step(
            request_id=req.id,
            actor_id=user.id,
            action="submit",
            data=data,
            actor_user=user,
        )
    except Exception:
        if req is not None:
            try:
                await _discard_failed_request(req.id)
            except Exception:
                logger.exception("Failed to clean up workflow request %s after submit failure", req.id)
        raise


def new_request_url(key: str, *, copy: uuid.UUID | None = None) -> str:
    return f"/workflow/new/{quote(key, safe='')}" + (f"?copy={copy}" if copy else "")


async def render(user: User):
    """The New request tab: one tile per request type, each a link to its form."""
    cfg = (await workflows_config.get()).localized(get_locale())
    ui.button(
        t("back_to_dashboard"), icon="arrow_back",
        on_click=lambda: ui.navigate.to("/?tab=dashboard"),
    ).props("flat dense no-caps")
    heading(t("select_workflow"), "text-h6 mb-4")
    if not await has_permissions(user, "create_workflows"):
        return
    with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4"):
        for key, wf in cfg.workflows.items():
            if wf.steps:
                _render_tile(key, wf)


def _render_tile(key: str, wf: WorkflowConfig) -> None:
    with ui.link(target=new_request_url(key)).classes("block").style(
        "text-decoration: none; color: inherit"
    ).mark(f"request-tile-{key}"):
        with ui.card().classes("w-full h-full hover:shadow-lg"):
            with ui.row().classes("items-center no-wrap gap-4"):
                ui.icon(wf.icon or "description", size="md", color="primary")
                with ui.column().classes("gap-1"):
                    ui.label(wf.label).classes("text-subtitle1 font-bold")
                    if wf.description:
                        ui.label(wf.description).classes("text-sm text-grey-8")


def setup() -> None:
    @ui.page("/workflow/new/{key}", response_timeout=PAGE_TIMEOUT_S)
    async def new_request_page(
        key: str,
        copy: str = "",
        user: Optional[User] = Depends(current_active_user_optional),
    ):
        apply_client_locale()
        if user is None:
            ui.navigate.to("/login?" + urlencode({"redirect_to": new_request_url(key, copy=copy or None)}))
            return
        if not await has_permissions(user, "create_workflows"):
            error_message(t("permission_denied"))
            return
        cfg = (await workflows_config.get()).localized(get_locale())
        wf = cfg.workflows.get(key)
        if wf is None or not wf.steps:
            error_message(t("page_not_found"))
            return
        _form_header()
        set_page_title(wf.label)
        with ui.column().classes("w-full max-w-3xl mx-auto"):
            await render_form(user, key, wf, cfg.max_upload_size_mb, await _copied_data(user, key, copy))


def _form_header() -> None:
    from not_dot_net.frontend.shell import language_toggle  # the shell imports this module
    with ui.header().classes("row items-center justify-between no-wrap px-4").style("background-color: #0F52AC"):
        ui.button(
            t("all_request_types"), icon="arrow_back",
            on_click=lambda: ui.navigate.to("/?tab=new_request"),
        ).props("flat dense no-caps color=white")
        language_toggle()


async def _copied_data(user: User, key: str, copy: str) -> dict:
    """The answers of a request being duplicated; only its creator may, and dates are asked again."""
    try:
        req = await get_request_by_id(uuid.UUID(copy))
    except ValueError:
        return {}
    if req is None or req.type != key or str(req.created_by) != str(user.id):
        return {}
    return {k: v for k, v in req.data.items() if k not in _CLONE_DATE_FIELDS}


async def render_form(user: User, key: str, wf: WorkflowConfig, max_upload_size_mb: int, prefill: dict) -> None:
    """The first step of `wf`; sending it opens the new request."""
    step = wf.steps[0]
    heading(wf.label, "text-h5 text-weight-light", level=1)
    if wf.description:
        ui.label(wf.description).classes("text-grey-8")
    if len(wf.steps) > 1:
        render_step_progress(step.key, "in_progress", wf.steps)

    staged_uploads: dict[str, StagedUpload] = {}
    uploaded_files: dict[str, str] = {}

    async def stage_upload(field_name, event):
        """Kept in memory: there is no request to attach the file to yet."""
        upload = event.file
        if error := upload_size_error(upload.size(), max_upload_size_mb):
            ui.notify(error, color="negative")
            return
        content = await upload.read()
        filename = Path(upload.name).name
        content_type = upload.content_type or "application/octet-stream"
        if error := validate_upload(content, filename, content_type, max_upload_size_mb):
            ui.notify(error, color="negative")
            return
        staged_uploads[field_name] = (content, filename, content_type)
        uploaded_files[field_name] = filename
        ui.notify(t("uploaded").format(filename=filename), color="positive")

    async def send(data):
        try:
            req = await _create_and_submit_request(
                user, key, step, await _linked_to_known_person(wf, data), staged_uploads)
        except ValueError as e:
            notify_error(e)
            return
        except Exception:
            logger.exception("Failed to create workflow request %s", key)
            ui.notify(t("request_creation_failed"), color="negative")
            return
        leave_to(f"/workflow/request/{req.id}", _created_message(wf, req))

    await render_step_form(
        step, prefill, on_submit=send, files=uploaded_files,
        on_file_upload=stage_upload, max_upload_size_mb=max_upload_size_mb,
    )


async def _linked_to_known_person(wf: WorkflowConfig, data: dict) -> dict:
    """A known email is a returning person: their history continues."""
    if wf.tenure is None or not wf.target_email_field:
        return data
    returning = await _account_id_by_email(data.get(wf.target_email_field))
    return {**data, wf.tenure.returning_user_field: returning} if returning else data


def _created_message(wf: WorkflowConfig, req: WorkflowRequest) -> str:
    current = get_current_step_config(req, wf)
    if req.status != RequestStatus.IN_PROGRESS or current is None:
        return t("request_created")
    return t("request_created_next", step=step_display(current))
