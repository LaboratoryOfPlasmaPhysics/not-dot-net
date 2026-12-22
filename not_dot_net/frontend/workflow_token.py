"""Token page with email verification code gate."""

from nicegui import app, ui

from not_dot_net.backend.verification import (
    generate_verification_code,
    has_valid_code,
    is_locked_out,
    verify_code,
)
from not_dot_net.backend.field_definitions import resolve_step_fields
from not_dot_net.backend.workflow_config import workflows_config
from not_dot_net.backend.workflow_service import (
    get_request_by_token,
    hash_token,
    save_draft,
    submit_step,
    token_session_is_verified,
)
from not_dot_net.backend.workflow_engine import get_current_step_config
from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.email_templates import render_email
from not_dot_net.backend.mail import send_mail
from not_dot_net.config import org_config
from not_dot_net.frontend.i18n import apply_client_locale, get_locale, labelled, t
from not_dot_net.frontend.public_page import public_header
from not_dot_net.frontend.errors import notify_error
from not_dot_net.frontend.step_uploads import make_upload_handler
from not_dot_net.frontend.workflow_step import render_step_form
from not_dot_net.frontend.leaving import nothing_unsaved
from not_dot_net.frontend.theme import PAGE_TIMEOUT_S, heading, set_page_title



def _make_submit_handler(request_id, token: str, *, on_success):
    """Submit handler that reports failures instead of dying silently.

    The person on the other end of a token link has no account and no way to
    ask what happened: an unhandled exception here left them staring at a dead
    form with everything they had typed still in it and no idea it had failed.
    """
    async def handle_submit(data):
        try:
            await submit_step(
                request_id, actor_id=None, action="submit", data=data,
                actor_token=token,
            )
        except Exception as exc:
            notify_error(exc)
            return
        on_success()

    return handle_submit


def _make_save_draft_handler(request_id, token: str):
    async def handle_save_draft(data):
        try:
            await save_draft(request_id, data=data, actor_token=token)
        except Exception as exc:
            notify_error(exc)
            return
        nothing_unsaved()
        ui.notify(t("draft_saved"), color="positive")

    return handle_save_draft


def _verified_key(request_id) -> str:
    return f"token_verified:{request_id}"


def _remember_verified(request_id, token: str) -> None:
    app.storage.user[_verified_key(request_id)] = hash_token(token)


async def _verified_in_this_browser(request_id, token: str) -> bool:
    """A reload keeps the form open, but only in the browser that entered the
    code: the backend's verified mark is per request, and a forwarded link
    must still ask for the code."""
    if app.storage.user.get(_verified_key(request_id)) != hash_token(token):
        return False
    return await token_session_is_verified(request_id, token)


def mask_email(address: str) -> str:
    """Enough for the newcomer to recognise their address; not enough to read it off a shoulder."""
    local, at, domain = address.partition("@")
    return f"{local[:1]}•••@{domain}" if local and at else address


async def _requester_name(req) -> str | None:
    if req.created_by is None:
        return None
    async with session_scope() as session:
        requester = await session.get(User, req.created_by)
    return (requester.full_name or requester.email) if requester else None


async def _send_code_mail(req, workflow_label: str, code: str, expiry_minutes: int) -> None:
    org = await org_config.get()
    subject, body = await render_email("verification_code", {
        "app_name": org.app_name,
        "app_url": f"{org.base_url.rstrip('/')}/",
        "recipient_name": "",
        "workflow_label": workflow_label,
        "code": code,
        "expiry_minutes": expiry_minutes,
    })
    await send_mail(req.target_email, subject, body)


def _intro(req, requester: str | None) -> None:
    ui.label(t("token_intro", email=mask_email(req.target_email or ""))).classes("mb-1")
    if requester:
        ui.label(t("token_requested_by", name=requester)).classes("text-sm text-grey-8 mb-4")


def setup():
    @ui.page("/workflow/token/{token}", response_timeout=PAGE_TIMEOUT_S)
    async def token_page(token: str):
        apply_client_locale()
        public_header(home_button=False)
        req = await get_request_by_token(token)

        if req is None:
            with ui.column().classes("absolute-center items-center gap-2 text-center"):
                ui.icon("error", size="xl", color="negative")
                heading(t("token_expired"))
                ui.label(t("token_expired_help")).classes("text-sm text-grey-8")
            return

        cfg = (await workflows_config.get()).localized(get_locale())
        wf = cfg.workflows.get(req.type)
        if not wf:
            ui.label(t("token_expired"))
            return

        step_config = get_current_step_config(req, wf)
        if not step_config:
            ui.label(t("token_expired"))
            return

        set_page_title(wf.label)
        with ui.column().classes("max-w-2xl mx-auto p-6"):
            heading(wf.label, "text-h5 mb-2", level=1)

            container = ui.column().classes("w-full")

            async def send_code():
                try:
                    code = await generate_verification_code(req.id)
                except PermissionError:
                    ui.notify(t("too_many_codes"), color="negative", multi_line=True)
                    return
                if code is None:
                    if await is_locked_out(req.id):
                        ui.notify(t("too_many_attempts"), color="negative")
                    else:
                        ui.notify(t("code_already_sent"), color="info")
                    return
                wf_cfg = await workflows_config.get()
                # The name as written: the mail translates its own French half.
                await _send_code_mail(req, wf_cfg.workflows[req.type].label, code,
                                      wf_cfg.verification_code_expiry_minutes)
                container.clear()
                with container:
                    _render_code_input(container, req, token, step_config, wf, send_code)

            def _render_code_input(cont, request, tok, step, workflow, resend_fn):
                ui.label(t("code_sent_to", email=mask_email(request.target_email or ""))).classes("mb-2")
                code_input = ui.input(label=t("verification_code")).props(
                    "outlined dense maxlength=6 inputmode=numeric autocomplete=one-time-code autofocus"
                )

                async def check_code():
                    try:
                        valid = await verify_code(request.id, code_input.value)
                    except PermissionError as e:
                        notify_error(e)
                        return
                    if valid:
                        _remember_verified(request.id, tok)
                        cont.clear()
                        with cont:
                            await _render_form(cont, request, tok, step, workflow)
                    else:
                        ui.notify(t("invalid_code"), color="negative")

                code_input.on("keydown.enter", check_code)
                with ui.row().classes("gap-2 mt-2"):
                    ui.button(t("verify"), on_click=check_code).props("color=primary")
                    ui.button(t("resend_code"), on_click=resend_fn).props("flat")

            async def _render_form(cont, request, tok, step, workflow):
                status = request.data.get("status", "")
                instructions = workflow.document_instructions.get(
                    status, workflow.document_instructions.get("_default", [])
                )
                if instructions:
                    with ui.card().classes("w-full mb-4 bg-blue-50"):
                        ui.label(labelled(t("required_documents"))).classes("font-bold text-sm")
                        for doc in instructions:
                            ui.label(f"• {doc}").classes("text-sm")

                resolved = await resolve_step_fields(step)

                async def token_still_valid() -> bool:
                    return await token_session_is_verified(request.id, token)

                uploaded_files, handle_file_upload = await make_upload_handler(
                    request.id, step,
                    encrypted_fields={f.name for f in resolved if f.encrypted},
                    uploaded_by=None,
                    authorize=token_still_valid,
                    denied_message="token_expired",
                )
                wf_cfg_form = await workflows_config.get()

                def _show_submitted():
                    nothing_unsaved()
                    cont.clear()
                    with cont:
                        ui.icon("check_circle", size="xl", color="positive")
                        heading(t("token_done_title"))
                        ui.label(t("token_done_help")).classes("text-grey-8")

                handle_submit = _make_submit_handler(
                    request.id, tok, on_success=_show_submitted,
                )
                handle_save_draft = _make_save_draft_handler(request.id, tok)

                await render_step_form(
                    step,
                    request.data,
                    on_submit=handle_submit,
                    on_save_draft=handle_save_draft if step.partial_save else None,
                    files=uploaded_files,
                    on_file_upload=handle_file_upload,
                    max_upload_size_mb=wf_cfg_form.max_upload_size_mb,
                )

            requester = await _requester_name(req)
            with container:
                if await is_locked_out(req.id):
                    _intro(req, requester)
                    ui.label(t("too_many_attempts")).classes("text-negative")
                    ui.label(t("too_many_attempts_help")).classes("text-sm text-grey-8")
                elif await _verified_in_this_browser(req.id, token):
                    await _render_form(container, req, token, step_config, wf)
                elif await has_valid_code(req.id):
                    _render_code_input(container, req, token, step_config, wf, send_code)
                else:
                    _intro(req, requester)
                    ui.button(t("send_code"), on_click=send_code).props("color=primary")
