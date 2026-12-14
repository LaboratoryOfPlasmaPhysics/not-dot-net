"""Daily maintenance jobs, and whether they are keeping up (OPS-8).

Each run leaves one audit row (category "jobs", action = job id, detail "ok"
or "failed: ..."), so Operations can show a job that fails or has gone quiet;
before, a purge failing every night only reached the pod log."""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pkgutil import resolve_name

from sqlalchemy import select

from not_dot_net.backend.audit import AuditEvent, log_audit
from not_dot_net.backend.db import session_scope

logger = logging.getLogger(__name__)

AUDIT_CATEGORY = "jobs"
# A daily job, plus slack for a slow run or a restart around the trigger time.
QUIET_LIMIT = timedelta(hours=26)
# APScheduler's default is 1 s: a pod restart at the trigger time skipped the run.
MISFIRE_GRACE_S = 3600


@dataclass(frozen=True)
class Job:
    id: str
    entry: str  # "module:function", imported when scheduled: the job modules import half the app
    hour: int
    minute: int


JOBS = (
    Job("booking_end_reminders", "not_dot_net.backend.booking_service:run_booking_reminder_job", 8, 0),
    Job("pending_request_digest", "not_dot_net.backend.workflow_digest:run_pending_digest_job", 8, 15),
    Job("retention_purge", "not_dot_net.backend.retention:run_retention_purge_job", 3, 30),
)


def add_scheduled_jobs(scheduler) -> None:
    """Cron triggers, not intervals: an interval's clock resets on every pod
    restart, so a daily-restarted deployment would never run the jobs."""
    from apscheduler.triggers.cron import CronTrigger

    for job in JOBS:
        scheduler.add_job(
            run_recorded,
            CronTrigger(hour=job.hour, minute=job.minute),
            args=[job.id, resolve_name(job.entry)],
            id=job.id,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=MISFIRE_GRACE_S,
        )


async def run_recorded(job_id: str, run: Callable[[], Awaitable[None]]) -> None:
    try:
        await run()
    except Exception as exc:
        logger.exception("Scheduled job %s failed", job_id)
        await log_audit(AUDIT_CATEGORY, job_id, detail=f"failed: {exc}")
        return
    await log_audit(AUDIT_CATEGORY, job_id, detail="ok")


async def jobs_needing_attention() -> list[str]:
    """Jobs whose last run failed or that have been quiet too long.
    A job with no run yet is a fresh install, not an alarm."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    attention = []
    for job in JOBS:
        last = await _last_run(job.id)
        if last is not None and (last.detail != "ok" or now - last.created_at > QUIET_LIMIT):
            attention.append(job.id)
    return attention


async def _last_run(job_id: str) -> AuditEvent | None:
    async with session_scope() as session:
        return await session.scalar(
            select(AuditEvent)
            .where(AuditEvent.category == AUDIT_CATEGORY, AuditEvent.action == job_id)
            .order_by(AuditEvent.created_at.desc())
            .limit(1)
        )
