"""Remind each approver, on set weekdays, of the requests waiting on them.

The dashboard turns a card red, but only for someone who opens the app.
"""

import logging
from datetime import date

from sqlalchemy.orm import defer
from sqlalchemy import select

from not_dot_net.backend import mail
from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.email_templates import render_email
from not_dot_net.backend.workflow_config import workflows_config
from not_dot_net.backend.workflow_engine import get_current_step_config, request_display_name
from not_dot_net.backend.workflow_service import compute_step_age_days, list_actionable, list_events_batch
from not_dot_net.config import dashboard_config, org_config, step_display

logger = logging.getLogger("not_dot_net.workflow_digest")


async def send_pending_digests(today: date | None = None) -> int:
    """Queue one email per user with pending requests. Returns how many were queued."""
    today = today or date.today()
    if today.weekday() not in (await dashboard_config.get()).digest_weekdays:
        return 0
    queued = 0
    for user in await _active_users():
        items, items_fr = await _pending_items(user)
        if items:
            await _send(user, items, items_fr)
            queued += 1
    return queued


async def run_pending_digest_job() -> None:
    """APScheduler entrypoint; failures reach scheduled_jobs."""
    queued = await send_pending_digests()
    if queued:
        logger.info("Queued %d pending-request digest(s)", queued)


async def _active_users() -> list[User]:
    async with session_scope() as session:
        rows = await session.scalars(select(User).options(defer(User.photo)).where(User.is_active.is_(True), User.email != ""))
        return list(rows)


async def _pending_items(user) -> tuple[list[dict], list[dict]]:
    """The waiting requests, oldest first: with names as written, then in French."""
    requests = await list_actionable(user)
    if not requests:
        return [], []
    cfg = await workflows_config.get()
    events = await list_events_batch([r.id for r in requests])
    base_url = (await org_config.get()).base_url.rstrip("/")
    ages = {req.id: compute_step_age_days(events.get(req.id, []), req.current_step) for req in requests}
    oldest_first = sorted(requests, key=lambda r: ages[r.id], reverse=True)
    return tuple(
        [_item(req, workflows.get(req.type), ages[req.id], base_url) for req in oldest_first]
        for workflows in (cfg.workflows, cfg.localized("fr").workflows)
    )


def _item(req, wf, age_days: int, base_url: str) -> dict:
    step = get_current_step_config(req, wf) if wf else None
    return {
        "label": f"{wf.label if wf else req.type} — {request_display_name(req)}",
        "step": step_display(step) if step else req.current_step,
        "age_days": age_days,
        "url": f"{base_url}/workflow/request/{req.id}",
    }


async def _send(user, items: list[dict], items_fr: list[dict]) -> None:
    org = await org_config.get()
    subject, body = await render_email("pending_digest", {
        "app_name": org.app_name,
        "app_url": f"{org.base_url.rstrip('/')}/",
        "recipient_name": user.full_name or user.email,
        "count": len(items),
        "oldest_days": items[0]["age_days"],
        "items": items,
    }, fr={"items": items_fr})
    await mail.send_mail(user.email, subject, body)
