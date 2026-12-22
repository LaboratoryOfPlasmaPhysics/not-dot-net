"""Settings, Emails: the SMTP test and the mails waiting or failed."""

from nicegui import ui
from sqlalchemy import select

from not_dot_net.backend.db import session_scope
from not_dot_net.backend.mail_outbox import MailOutbox, send_test_mail
from not_dot_net.backend.permissions import check_settings_access
from not_dot_net.frontend.errors import notify_error
from not_dot_net.frontend.i18n import format_datetime, labelled, t


def render_mail_test(user, on_screen):
    """Synchronous SMTP test: bypasses dev_mode and the outbox queue so
    the admin gets immediate success/failure feedback. `on_screen` gives the
    config typed in the form, saved or not."""
    ui.label(t("mail_test_help")).classes("text-sm text-grey-8 mt-4")
    with ui.row().classes("w-full items-center gap-2"):
        recipient = ui.input(
            t("mail_test_recipient"),
            value=getattr(user, "email", "") or "",
        ).props("dense outlined stack-label").classes("grow")

        async def _send():
            target = (recipient.value or "").strip()
            if not target:
                ui.notify(t("recipient_required"), color="negative")
                return
            try:
                # The stored password goes to the host on screen: re-check the right now.
                await check_settings_access(user, "mail")
                cfg = await on_screen()
            except (PermissionError, TypeError, ValueError) as exc:
                notify_error(exc)
                return
            try:
                await send_test_mail(target, cfg)
            except Exception as exc:
                ui.notify(labelled(t('mail_test_failed'), exc), color="negative", multi_line=True)
                return
            ui.notify(t("mail_test_success"), color="positive")

        ui.button(t("mail_test_send"), icon="send", on_click=_send).props("outline color=primary").mark("mail-test")


async def render_mail_outbox():
    """Read-only outbox table: pending + failed mails."""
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
        rows = await _load_rows(state)
        table_container.clear()
        with table_container:
            if not rows:
                ui.label(t("mail_outbox_empty")).classes("text-grey-8")
                return
            cols = pending_columns if state == "pending" else failed_columns
            ui.table(columns=cols, rows=rows, row_key="id").props("flat bordered dense").classes("w-full")

    with ui.tabs(value="pending", on_change=lambda e: render_tab(e.value)):
        ui.tab("pending", label=t("mail_outbox_pending"))
        ui.tab("failed", label=t("mail_outbox_failed"))
    table_container = ui.column().classes("w-full")
    await render_tab("pending")
