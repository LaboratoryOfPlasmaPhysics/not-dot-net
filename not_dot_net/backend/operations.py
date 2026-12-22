"""What IT should look at: failures the app can't fix on its own."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from not_dot_net.backend.ad_account_config import ad_account_config
from not_dot_net.backend.app_config import broken_sections
from not_dot_net.backend.scheduled_jobs import jobs_needing_attention
from not_dot_net.backend.audit import AuditEvent, log_audit
from not_dot_net.backend.db import session_scope
from not_dot_net.backend.effect_retry import FailedEffect, pending_effects
from not_dot_net.backend.mail import mail_config
from not_dot_net.backend.mail_outbox import MailOutbox
from not_dot_net.backend.permissions import check_permission
from not_dot_net.backend.tenure_service import MANAGE_USERS

# Retries start after a minute; a mail still queued an hour later is stuck.
STUCK_MAIL_AFTER = timedelta(hours=1)


@dataclass(frozen=True)
class OperationsStatus:
    failed_effects: list[FailedEffect] = field(default_factory=list)
    failed_mails: int = 0
    stuck_mails: int = 0
    last_ad_sync: AuditEvent | None = None
    warnings: list[str] = field(default_factory=list)  # i18n keys
    broken_settings: list[str] = field(default_factory=list)  # section labels
    failing_jobs: list[str] = field(default_factory=list)  # scheduled job ids
    unrecorded_tenures: list[AuditEvent] = field(default_factory=list)

    @property
    def problems(self) -> int:
        return (len(self.failed_effects) + self.failed_mails + self.stuck_mails
                + len(self.warnings) + len(self.broken_settings) + len(self.failing_jobs)
                + len(self.unrecorded_tenures))


async def operations_status(*, app_dev_mode: bool) -> OperationsStatus:
    failed_mails, stuck_mails = await _mail_counts()
    broken = await broken_sections()
    return OperationsStatus(
        failed_effects=await pending_effects(),
        failed_mails=failed_mails,
        stuck_mails=stuck_mails,
        last_ad_sync=await _last_ad_sync(),
        warnings=await _config_warnings(app_dev_mode, {s.prefix for s in broken}),
        broken_settings=[s.label for s in broken],
        failing_jobs=await jobs_needing_attention(),
        unrecorded_tenures=await _unrecorded_tenures(),
    )


async def _unrecorded_tenures() -> list[AuditEvent]:
    """Completed requests whose contract was refused, until someone says it is dealt with."""
    async with session_scope() as session:
        settled = select(AuditEvent.target_id).where(
            AuditEvent.category == "workflow", AuditEvent.action == "tenure_settled")
        return list(await session.scalars(
            select(AuditEvent)
            .where(AuditEvent.category == "workflow", AuditEvent.action == "tenure_not_recorded",
                   AuditEvent.target_id.not_in(settled))
            .order_by(AuditEvent.created_at)
        ))


async def settle_unrecorded_tenure(request_id: str, actor=None) -> None:
    await check_permission(actor, MANAGE_USERS)
    await log_audit("workflow", "tenure_settled", actor_id=actor.id, actor_email=actor.email,
                    target_type="request", target_id=request_id)


async def _mail_counts() -> tuple[int, int]:
    stuck_before = datetime.now(timezone.utc).replace(tzinfo=None) - STUCK_MAIL_AFTER
    pending = (MailOutbox.sent_at.is_(None)) & (MailOutbox.failed_at.is_(None))
    async with session_scope() as session:
        failed = await session.scalar(select(func.count()).where(MailOutbox.failed_at.is_not(None)))
        stuck = await session.scalar(
            select(func.count()).where(pending, MailOutbox.created_at < stuck_before)
        )
    return failed or 0, stuck or 0


async def _last_ad_sync() -> AuditEvent | None:
    async with session_scope() as session:
        return await session.scalar(
            select(AuditEvent)
            .where(AuditEvent.category == "settings", AuditEvent.action == "ldap_sync")
            .order_by(AuditEvent.created_at.desc())
            .limit(1)
        )


async def _config_warnings(app_dev_mode: bool, broken: set[str]) -> list[str]:
    """Checks on sections that load; a broken one is reported as broken instead."""
    warnings = []
    if ad_account_config.prefix not in broken and not (await ad_account_config.get()).users_ous:
        warnings.append("ops_warn_no_user_ou")
    if mail_config.prefix not in broken and (await mail_config.get()).dev_mode and not app_dev_mode:
        warnings.append("ops_warn_mail_not_sent")
    return warnings
