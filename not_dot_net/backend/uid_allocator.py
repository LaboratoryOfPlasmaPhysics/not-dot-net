"""Centralized Unix UID allocator. PK enforces no-reuse."""
from __future__ import annotations
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import String, DateTime, ForeignKey, select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column, MappedAsDataclass

from not_dot_net.backend.db import Base, session_scope


logger = logging.getLogger("not_dot_net.uid_allocator")

_ALLOCATION_ATTEMPTS = 5


class UidAllocationRaced(Exception):
    """A concurrent allocator took the chosen UID. Retrying is safe."""


class UidRangeExhausted(Exception):
    """No free UID left in the configured range."""


class UidAllocation(MappedAsDataclass, Base, kw_only=True):
    __tablename__ = "uid_allocation"

    uid: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False)  # 'allocated' | 'seeded_from_ad'
    # index=True on user_id/acquired_at mirrors migration 0013 so fresh-bootstrap
    # (create_all) schemas match migrated ones.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"), nullable=True, default=None, index=True,
    )
    sam_account: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    acquired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), default=None, index=True,
    )
    note: Mapped[str | None] = mapped_column(String(255), nullable=True, default=None)


@dataclass(frozen=True)
class UidAllocationView:
    uid: int
    source: str
    user_id: uuid.UUID | None
    sam_account: str | None
    acquired_at: datetime
    note: str | None


async def allocate_uid(user_id: uuid.UUID, sam_account: str) -> int:
    """Allocate the next UID after the highest one used in [uid_min, uid_max].

    Gaps are never refilled (OPS-2): a gap is a UID whose account was deleted,
    or one made outside the app, and it may still own files on disk.

    Inserts a row marking the UID consumed; raises UidRangeExhausted if no free slot.
    Audit-logs the allocation with category='ad' action='allocate_uid'.
    """
    from not_dot_net.backend.ad_account_config import ad_account_config
    from not_dot_net.backend.audit import log_audit

    cfg = await ad_account_config.get()
    lo, hi = cfg.uid_min, cfg.uid_max

    # A concurrent allocator taking the UID we picked is a transient race, not a
    # full range: re-scan and take the next one. Reporting it as exhaustion sent
    # operators hunting a capacity problem that did not exist.
    chosen: int | None = None
    for attempt in range(_ALLOCATION_ATTEMPTS):
        async with session_scope() as session:
            highest = (await session.execute(
                select(func.max(UidAllocation.uid)).where(
                    UidAllocation.uid >= lo, UidAllocation.uid <= hi,
                )
            )).scalar_one_or_none()

            chosen = lo if highest is None else highest + 1
            if chosen > hi:
                raise UidRangeExhausted(f"No free UID in [{lo}, {hi}]")

            session.add(UidAllocation(
                uid=chosen, source="allocated",
                user_id=user_id, sam_account=sam_account,
            ))
            try:
                await session.commit()
                break
            except IntegrityError:
                await session.rollback()
                logger.info(
                    "UID %s taken concurrently, retrying (attempt %s)",
                    chosen, attempt + 1,
                )
    else:
        raise UidAllocationRaced(
            f"Could not claim a UID after {_ALLOCATION_ATTEMPTS} attempts — "
            "concurrent allocations are contending; retry the operation"
        )

    await log_audit(
        category="ad", action="allocate_uid",
        actor_id=None, target_id=str(user_id),
        detail=f"uid={chosen} sam={sam_account}",
    )
    return chosen


@dataclass(frozen=True)
class SeedResult:
    seeded: int
    skipped: int




def _search_ad_uids(ldap_cfg, bind_username: str, bind_password: str):
    """Bind and paged-search AD for every entry with a uidNumber.

    Raises on a failed page (see paged_search): a partial list would leave
    taken UIDs free to hand out. Wrapped in its own function so tests can
    monkeypatch it.
    """
    from not_dot_net.backend.auth.ldap import _ldap_bind, get_ldap_connect, paged_search

    conn = _ldap_bind(bind_username, bind_password, ldap_cfg, get_ldap_connect())
    try:
        return paged_search(conn, ldap_cfg.base_dn, "(&(objectClass=user)(uidNumber=*))",
                            ["uidNumber", "sAMAccountName"])
    finally:
        conn.unbind()


async def seed_from_ad(bind_username: str, bind_password: str) -> SeedResult:
    """Lock all existing AD UIDs into the allocation table. Idempotent."""
    from not_dot_net.backend.ad_account_config import ad_account_config
    from not_dot_net.backend.auth.ldap import ldap_config
    from not_dot_net.backend.audit import log_audit

    ldap_cfg = await ldap_config.get()
    _ = await ad_account_config.get()  # ensure section materialized

    import asyncio
    entries = await asyncio.to_thread(_search_ad_uids, ldap_cfg, bind_username, bind_password)
    seeded = 0
    skipped = 0
    async with session_scope() as session:
        existing = set(
            (await session.execute(select(UidAllocation.uid))).scalars().all()
        )
        for entry in entries:
            uid_val = entry.uidNumber.value
            if uid_val is None:
                continue
            uid_int = int(uid_val)
            if uid_int in existing:
                skipped += 1
                continue
            sam = entry.sAMAccountName.value if entry.sAMAccountName.value else None
            session.add(UidAllocation(
                uid=uid_int,
                source="seeded_from_ad",
                user_id=None,
                sam_account=sam,
            ))
            existing.add(uid_int)
            seeded += 1
        await session.commit()

    await log_audit(
        category="ad", action="seed_uids",
        actor_id=None, target_id=None,
        detail=f"seeded={seeded} skipped={skipped}",
    )
    return SeedResult(seeded=seeded, skipped=skipped)


async def list_allocations(*, limit: int = 200) -> list[UidAllocationView]:
    """List all UID allocations, most recent first."""
    async with session_scope() as session:
        rows = (await session.execute(
            select(UidAllocation).order_by(UidAllocation.acquired_at.desc()).limit(limit)
        )).scalars().all()
    return [
        UidAllocationView(
            uid=r.uid, source=r.source, user_id=r.user_id,
            sam_account=r.sam_account, acquired_at=r.acquired_at, note=r.note,
        )
        for r in rows
    ]
