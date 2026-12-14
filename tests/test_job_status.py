"""Scheduled job failures reach Operations (review 2026-12-14, OPS-8): they only
reached the pod log, so a retention purge failing every night was invisible."""

from datetime import datetime, timedelta, timezone

import pytest

from not_dot_net.backend import scheduled_jobs
from not_dot_net.backend.audit import AuditEvent
from not_dot_net.backend.db import session_scope
from not_dot_net.backend.scheduled_jobs import JOBS, add_scheduled_jobs, jobs_needing_attention, run_recorded


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _ran(job_id: str, outcome: str, ago: timedelta):
    async with session_scope() as session:
        session.add(AuditEvent(category="jobs", action=job_id, detail=outcome, created_at=_now() - ago))
        await session.commit()


async def test_a_job_that_raises_is_recorded_as_failed_and_shown():
    async def broken():
        raise RuntimeError("disk full")

    await run_recorded("retention_purge", broken)

    assert await jobs_needing_attention() == ["retention_purge"]


async def test_a_job_that_succeeds_is_recorded_and_not_shown():
    async def fine():
        return None

    await run_recorded("retention_purge", fine)

    assert await jobs_needing_attention() == []


async def test_a_job_silent_for_more_than_a_day_and_a_bit_is_shown():
    """The scheduler itself may have died: then no job records anything."""
    await _ran("booking_end_reminders", "ok", ago=timedelta(hours=27))
    await _ran("pending_request_digest", "ok", ago=timedelta(hours=2))

    assert await jobs_needing_attention() == ["booking_end_reminders"]


async def test_a_fresh_install_with_no_runs_yet_is_not_an_alarm():
    assert await jobs_needing_attention() == []


async def test_a_job_delayed_by_a_restart_still_runs():
    """APScheduler's default grace is 1 s: a pod restart at 08:15 skipped the digest."""
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    scheduler = AsyncIOScheduler()
    add_scheduled_jobs(scheduler)
    assert {job.misfire_grace_time for job in scheduler.get_jobs()} == {3600}
    assert {job.id for job in scheduler.get_jobs()} == {j.id for j in JOBS}


async def test_the_operations_status_carries_them():
    from not_dot_net.backend.operations import operations_status
    await _ran("retention_purge", "failed: disk full", ago=timedelta(hours=1))
    status = await operations_status(app_dev_mode=False)
    assert status.failing_jobs == ["retention_purge"]


async def test_retention_runs_every_step_then_reports_the_failure(monkeypatch):
    from not_dot_net.backend import retention
    ran = []

    async def boom():
        raise RuntimeError("boom")

    async def step():
        ran.append(1)
        return 0

    monkeypatch.setattr(retention, "cancel_abandoned_requests", boom)
    monkeypatch.setattr(retention, "purge_expired_plain_uploads", step)
    monkeypatch.setattr(retention, "sweep_orphan_files", step)
    with pytest.raises(RuntimeError):
        await retention.run_retention_purge_job()
    assert len(ran) == 2
