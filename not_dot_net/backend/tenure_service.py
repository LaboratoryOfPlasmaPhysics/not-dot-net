"""User tenure tracking — employment periods with status and employer.

Mutations require `manage_users`, matching the directory UI that offers
them. The workflow engine records a tenure with no acting user and passes
`permissions.SYSTEM_ACTOR` for it.
"""

import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import Date, ForeignKey, String, func, or_, select
from sqlalchemy.orm import Mapped, MappedAsDataclass, mapped_column

from not_dot_net.backend.audit import log_audit
from not_dot_net.backend.db import Base, session_scope
from not_dot_net.backend.permissions import check_permission

# Literal rather than an import: `manage_users` is registered in
# frontend/directory.py, and a backend service must not import from the
# frontend. Same shape as office_availability.py's "manage_bookings".
MANAGE_USERS = "manage_users"


class UserTenure(MappedAsDataclass, Base, kw_only=True):
    __tablename__ = "user_tenure"

    # index=True mirrors migration 0007 so fresh-bootstrap (create_all) schemas
    # match migrated ones. RESTRICT (migration 0025): headcounts are built from
    # tenures, so deleting a person must never silently erase their history.
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(100))
    employer: Mapped[str] = mapped_column(String(200))
    start_date: Mapped[date] = mapped_column(Date)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default_factory=uuid.uuid4)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True, default=None, index=True)
    team: Mapped[str | None] = mapped_column(String(200), nullable=True, default=None)
    notes: Mapped[str | None] = mapped_column(String(1000), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=None)


def _validate_tenure_dates(start_date: date, end_date: date | None) -> None:
    if end_date is not None and end_date < start_date:
        raise ValueError("Tenure end date cannot be before start date")


def periods_overlap(a_start: date, a_end: date | None, b_start: date, b_end: date | None) -> bool:
    """Inclusive date ranges; a missing end is open."""
    return a_start <= (b_end or date.max) and b_start <= (a_end or date.max)


async def _ensure_no_overlap(
    session,
    user_id: uuid.UUID,
    start_date: date,
    end_date: date | None,
    exclude_id: uuid.UUID | None = None,
) -> None:
    result = await session.execute(
        select(UserTenure).where(UserTenure.user_id == user_id)
    )
    for existing in result.scalars().all():
        if exclude_id is not None and existing.id == exclude_id:
            continue
        if periods_overlap(existing.start_date, existing.end_date, start_date, end_date):
            raise ValueError("Tenure periods cannot overlap")


async def add_tenure(
    user_id: uuid.UUID,
    status: str,
    employer: str,
    start_date: date,
    end_date: date | None = None,
    notes: str | None = None,
    team: str | None = None,
    actor=None,
    ends_running: bool = False,
) -> UserTenure:
    """Record a contract. `ends_running`: the one running on `start_date` ends
    the day before, in the same transaction, so a refusal changes nothing."""
    await check_permission(actor, MANAGE_USERS)
    _validate_tenure_dates(start_date, end_date)
    ended = None
    async with session_scope() as session:
        # NOT locked: add_tenure runs inside submit_step's still-open session
        # (workflow_service._record_tenure), and taking a row
        # lock from a nested session deadlocks against it. Closing the
        # read-all-then-insert race properly means either restructuring that
        # post-commit block or a PostgreSQL daterange exclusion constraint —
        # both bigger than a race that needs two admins filing tenures for the
        # same person in the same instant.
        if ends_running:
            ended = await _end_running_tenure(session, user_id, start_date)
        await _ensure_no_overlap(session, user_id, start_date, end_date)
        tenure = UserTenure(
            user_id=user_id,
            status=status,
            employer=employer,
            start_date=start_date,
            end_date=end_date,
            notes=notes,
            team=team,
        )
        session.add(tenure)
        await session.commit()
        await session.refresh(tenure)
    if ended:
        await log_audit("user", "tenure_ended_early", actor_id=getattr(actor, "id", None),
                        target_type="user", target_id=user_id, detail=ended)
    return tenure


async def _end_running_tenure(session, user_id: uuid.UUID, start_date: date) -> str | None:
    """End the contract running on `start_date` the day before (not committed).
    Returns what changed: the replaced end date is stored nowhere else."""
    running = await session.scalar(_running_on(user_id, start_date))
    if running is None:
        return None
    replaced = running.end_date
    running.end_date = start_date - timedelta(days=1)
    return f"{running.status} from {running.start_date}: end {replaced or 'open'} -> {running.end_date}"


async def close_tenure(tenure_id: uuid.UUID, end_date: date, actor=None) -> UserTenure:
    await check_permission(actor, MANAGE_USERS)
    async with session_scope() as session:
        tenure = await session.get(UserTenure, tenure_id)
        if tenure is None:
            raise ValueError(f"Tenure {tenure_id} not found")
        _validate_tenure_dates(tenure.start_date, end_date)
        await _ensure_no_overlap(
            session, tenure.user_id, tenure.start_date, end_date, exclude_id=tenure.id,
        )
        tenure.end_date = end_date
        await session.commit()
        await session.refresh(tenure)
        return tenure


async def list_tenures(user_id: uuid.UUID) -> list[UserTenure]:
    async with session_scope() as session:
        result = await session.execute(
            select(UserTenure)
            .where(UserTenure.user_id == user_id)
            .order_by(UserTenure.start_date.asc())
        )
        return list(result.scalars().all())


async def current_tenure(user_id: uuid.UUID) -> UserTenure | None:
    async with session_scope() as session:
        result = await session.execute(
            select(UserTenure)
            .where(UserTenure.user_id == user_id, UserTenure.end_date == None)  # noqa: E711
            .order_by(UserTenure.start_date.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()


def _running_on(user_id: uuid.UUID, day: date):
    """Selects the contract that started before `day` and is still running on it,
    open-ended or not."""
    return (
        select(UserTenure)
        .where(
            UserTenure.user_id == user_id,
            UserTenure.start_date < day,
            (UserTenure.end_date == None) | (UserTenure.end_date >= day),  # noqa: E711
        )
        .order_by(UserTenure.start_date.desc())
        .limit(1)
    )


async def avg_duration_by_status() -> dict[str, dict]:
    """Average tenure duration per status (only closed tenures)."""
    async with session_scope() as session:
        result = await session.execute(
            select(UserTenure).where(UserTenure.end_date != None)  # noqa: E711
        )
        tenures = result.scalars().all()

    by_status: dict[str, list[int]] = {}
    for t in tenures:
        days = (t.end_date - t.start_date).days
        by_status.setdefault(t.status, []).append(days)

    return {
        status: {
            "count": len(durations),
            "avg_days": round(sum(durations) / len(durations), 1),
        }
        for status, durations in by_status.items()
    }


async def headcount_at_date(target: date) -> int:
    """Count people with an active tenure on a given date."""
    async with session_scope() as session:
        result = await session.execute(
            select(func.count(func.distinct(UserTenure.user_id)))
            .where(
                UserTenure.start_date <= target,
                or_(
                    UserTenure.end_date == None,  # noqa: E711
                    UserTenure.end_date >= target,
                ),
            )
        )
        return result.scalar_one()


async def update_tenure(
    tenure_id: uuid.UUID,
    status: str | None = None,
    employer: str | None = None,
    start_date: date | None = None,
    end_date: date | None = ...,
    notes: str | None = ...,
    team: str | None = ...,
    actor=None,
) -> UserTenure:
    await check_permission(actor, MANAGE_USERS)
    async with session_scope() as session:
        tenure = await session.get(UserTenure, tenure_id)
        if tenure is None:
            raise ValueError(f"Tenure {tenure_id} not found")
        new_start_date = start_date if start_date is not None else tenure.start_date
        new_end_date = end_date if end_date is not ... else tenure.end_date
        _validate_tenure_dates(new_start_date, new_end_date)
        await _ensure_no_overlap(
            session, tenure.user_id, new_start_date, new_end_date, exclude_id=tenure.id,
        )
        if status is not None:
            tenure.status = status
        if employer is not None:
            tenure.employer = employer
        if start_date is not None:
            tenure.start_date = start_date
        if end_date is not ...:
            tenure.end_date = end_date
        if notes is not ...:
            tenure.notes = notes
        if team is not ...:
            tenure.team = team
        await session.commit()
        await session.refresh(tenure)
        return tenure


async def delete_tenure(tenure_id: uuid.UUID, actor=None) -> None:
    await check_permission(actor, MANAGE_USERS)
    async with session_scope() as session:
        tenure = await session.get(UserTenure, tenure_id)
        if tenure is None:
            raise ValueError(f"Tenure {tenure_id} not found")
        await session.delete(tenure)
        await session.commit()
