"""Booking service — resource CRUD and reservation management."""

import logging
import uuid
from datetime import date, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from not_dot_net.backend.booking_models import Booking, Resource, ResourceStatus
from not_dot_net.backend.db import User, session_scope
from not_dot_net.backend.mail import send_mail
from not_dot_net.backend.office_availability import is_covered, list_availability_windows
from not_dot_net.backend.permissions import check_permission, has_permissions, permission
from not_dot_net.backend.workflow_models import RequestStatus, WorkflowRequest
from not_dot_net.config import bookings_config, org_config
from not_dot_net.backend.user_errors import user_error

MANAGE_BOOKINGS = permission("manage_bookings", "Manage bookings", "Create/edit/delete resources and software")

ALLOWED_TRANSITIONS: dict[ResourceStatus, set[ResourceStatus]] = {
    ResourceStatus.AVAILABLE:      {ResourceStatus.BOOKED, ResourceStatus.READY, ResourceStatus.OUT_OF_SERVICE},
    ResourceStatus.BOOKED:         {ResourceStatus.READY, ResourceStatus.AVAILABLE, ResourceStatus.OUT_OF_SERVICE},
    ResourceStatus.READY:          {ResourceStatus.IN_USE, ResourceStatus.AVAILABLE, ResourceStatus.OUT_OF_SERVICE},
    ResourceStatus.IN_USE:         {ResourceStatus.RETURNED, ResourceStatus.OUT_OF_SERVICE},
    ResourceStatus.RETURNED:       {ResourceStatus.AVAILABLE, ResourceStatus.OUT_OF_SERVICE},
    ResourceStatus.OUT_OF_SERVICE: {ResourceStatus.AVAILABLE},
}


def available_transitions(status: str) -> list[str]:
    """Legal next status values from the given status, sorted for stable UI.
    Unknown (legacy/corrupt) statuses yield no transitions instead of crashing."""
    try:
        nexts = ALLOWED_TRANSITIONS[ResourceStatus(status)]
    except ValueError:
        return []
    return sorted(s.value for s in nexts)


logger = logging.getLogger("not_dot_net.booking_service")


class BookingConflictError(Exception):
    pass


class BookingValidationError(Exception):
    pass


# --- Resources ---


async def list_resources(active_only: bool = True) -> list[Resource]:
    async with session_scope() as session:
        query = select(Resource).order_by(Resource.name)
        if active_only:
            query = query.where(Resource.active == True)  # noqa: E712
        result = await session.execute(query)
        return list(result.scalars().all())


async def create_resource(name: str, resource_type: str, description: str = "",
                          location: str = "", specs: dict | None = None,
                          owner_user_id: uuid.UUID | None = None,
                          actor=None) -> Resource:
    await check_permission(actor, MANAGE_BOOKINGS)
    async with session_scope() as session:
        resource = Resource(
            name=name,
            resource_type=resource_type,
            description=description or None,
            location=location or None,
            specs=specs,
            owner_user_id=owner_user_id,
        )
        session.add(resource)
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise user_error(ValueError, "Resource name '{name}' already exists", name=name) from exc
        await session.refresh(resource)

    from not_dot_net.backend.audit import log_audit
    await log_audit(
        "resource", "create",
        target_type="resource", target_id=resource.id,
        detail=f"name={name} type={resource_type}",
    )
    return resource


_RESOURCE_MUTABLE = frozenset({"name", "resource_type", "description", "location", "specs", "active", "owner_user_id"})


async def update_resource(resource_id: uuid.UUID, actor=None, **kwargs) -> Resource:
    await check_permission(actor, MANAGE_BOOKINGS)
    async with session_scope() as session:
        resource = await session.get(Resource, resource_id)
        if resource is None:
            raise ValueError(f"Resource {resource_id} not found")
        for key, value in kwargs.items():
            if key not in _RESOURCE_MUTABLE:
                raise ValueError(f"Cannot update field '{key}'")
            setattr(resource, key, value)
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise ValueError("Resource update violates a uniqueness constraint") from exc
        await session.refresh(resource)
        return resource


async def delete_resource(resource_id: uuid.UUID, actor=None) -> None:
    await check_permission(actor, MANAGE_BOOKINGS)
    async with session_scope() as session:
        # Same lock create_booking takes: without it a booking committing
        # between the guard below and the DELETE gets CASCADE-deleted silently.
        resource = await session.get(Resource, resource_id, with_for_update=True)
        if resource is None:
            raise ValueError(f"Resource {resource_id} not found")
        if resource.active:
            raise BookingValidationError("Retire the resource before deleting it")
        upcoming = await session.execute(
            select(Booking).where(
                Booking.resource_id == resource_id,
                Booking.end_date >= date.today(),
            ).limit(1)
        )
        if upcoming.scalars().first() is not None:
            # The FK would CASCADE-delete them silently; force an explicit choice.
            raise BookingValidationError(
                "Resource has upcoming bookings — migrate or cancel them first"
            )
        deleted_name = resource.name
        await session.delete(resource)
        await session.commit()

    from not_dot_net.backend.audit import log_audit
    await log_audit(
        "resource", "delete",
        actor_id=actor.id,
        target_type="resource", target_id=resource_id,
        detail=f"name={deleted_name}",
    )


async def restore_resource(resource_id: uuid.UUID, actor=None) -> Resource:
    """Un-retire a resource. Forces status back to AVAILABLE, deliberately
    bypassing the FSM: the resource may have been retired from any state, and
    whatever physical state it held is stale after sitting out of the pool."""
    await check_permission(actor, MANAGE_BOOKINGS)
    async with session_scope() as session:
        resource = await session.get(Resource, resource_id)
        if resource is None:
            raise ValueError(f"Resource {resource_id} not found")
        resource.active = True
        resource.status = ResourceStatus.AVAILABLE.value
        await session.commit()
        await session.refresh(resource)

    from not_dot_net.backend.audit import log_audit
    await log_audit(
        "resource", "restore",
        actor_id=actor.id,
        target_type="resource", target_id=resource_id,
        detail="",
    )
    return resource


_STATUS_NOTICE: dict[ResourceStatus, tuple[str, str]] = {
    ResourceStatus.READY: (
        "Your resource is ready for pickup",
        "Your booked resource is ready for pickup.",
    ),
    ResourceStatus.IN_USE: (
        "Resource pickup confirmed",
        "We've recorded that you picked up your booked resource.",
    ),
    ResourceStatus.RETURNED: (
        "Resource return confirmed",
        "We've recorded the return of your booked resource. Thank you.",
    ),
}
# The French half of the same mails (UX-4).
_STATUS_NOTICE_FR: dict[ResourceStatus, tuple[str, str]] = {
    ResourceStatus.READY: (
        "Votre ressource est prête à être récupérée",
        "La ressource que vous avez réservée est prête à être récupérée.",
    ),
    ResourceStatus.IN_USE: (
        "Retrait de la ressource confirmé",
        "Nous avons noté que vous avez récupéré la ressource réservée.",
    ),
    ResourceStatus.RETURNED: (
        "Retour de la ressource confirmé",
        "Nous avons noté le retour de la ressource réservée. Merci.",
    ),
}


def _resource_status_context(*, user, resource, subject_line, headline, bookings_url) -> dict:
    return {
        "recipient_name": user.full_name or user.email,
        "subject_line": subject_line,
        "headline": headline,
        "resource_name": resource.name,
        "location": resource.location or "-",
        "bookings_url": bookings_url,
    }


async def _on_loan(session, resource_id: uuid.UUID, today: date) -> Booking | None:
    """The booking whose user has the resource, however late they are."""
    not_returned = (
        select(Booking)
        .where(Booking.resource_id == resource_id, Booking.returned_on.is_(None))
        .limit(1)
    )
    picked_up = await session.scalar(
        not_returned.where(Booking.picked_up_on.is_not(None)).order_by(Booking.picked_up_on.desc())
    )
    # Picked up before pickups were recorded: the latest one that had started.
    return picked_up or await session.scalar(
        not_returned.where(Booking.start_date <= today).order_by(Booking.start_date.desc())
    )


async def _next_to_serve(session, resource_id: uuid.UUID, today: date) -> Booking | None:
    """The current or nearest booking not handed back yet (end_date is the hand-back day)."""
    return await session.scalar(
        select(Booking)
        .where(Booking.resource_id == resource_id, Booking.end_date >= today, Booking.returned_on.is_(None))
        .order_by(Booking.start_date)
        .limit(1)
    )


async def _booking_concerned(session, resource_id: uuid.UUID, old: ResourceStatus,
                             new: ResourceStatus, today: date) -> Booking | None:
    """Whose booking this status change is about; records the pickup and the return on it."""
    if old is not ResourceStatus.IN_USE:
        booking = await _next_to_serve(session, resource_id, today)
        if booking is not None and new is ResourceStatus.IN_USE:
            booking.picked_up_on = today
        return booking
    booking = await _on_loan(session, resource_id, today)
    if booking is not None and new is ResourceStatus.RETURNED:
        booking.returned_on = today
    elif booking is not None:
        booking.picked_up_on = None  # broken while on loan: theirs again once repaired
    return booking


async def _out_of_service_recipients(session) -> list[User]:
    from not_dot_net.backend.permissions import users_with_permission

    return await users_with_permission(session, MANAGE_BOOKINGS)


async def _booking_email_env() -> tuple[str, str, str]:
    cfg = await org_config.get()
    app_name = (cfg.app_name or "not-dot-net").strip() or "not-dot-net"
    base_url = cfg.base_url.rstrip("/")
    return app_name, f"{base_url}/?tab=bookings", f"{base_url}/"


async def _notify_status_change(resource: Resource, new_status: ResourceStatus,
                                booking_user: User | None) -> None:
    from not_dot_net.backend.email_templates import render_email
    app_name, bookings_url, app_url = await _booking_email_env()
    async with session_scope() as session:
        if new_status in _STATUS_NOTICE:
            if booking_user is None or not booking_user.email:
                return
            subject_line, headline = _STATUS_NOTICE[new_status]
            ctx = _resource_status_context(user=booking_user, resource=resource,
                                           subject_line=subject_line, headline=headline,
                                           bookings_url=bookings_url)
            ctx["app_name"] = app_name
            ctx["app_url"] = app_url
            subject_fr, headline_fr = _STATUS_NOTICE_FR[new_status]
            subject, body = await render_email("resource_status", ctx,
                                               fr={"subject_line": subject_fr, "headline": headline_fr})
            await send_mail(booking_user.email, subject, body)
            return

        if new_status is ResourceStatus.OUT_OF_SERVICE:
            targets = await _out_of_service_recipients(session)
            if booking_user is not None:
                targets.append(booking_user)
            seen: set[str] = set()
            headline = f"{resource.name} has been marked out of service."
            for u in targets:
                if not u.email or u.email in seen:
                    continue
                seen.add(u.email)
                ctx = _resource_status_context(user=u, resource=resource,
                                               subject_line="", headline=headline,
                                               bookings_url=bookings_url)
                ctx["app_name"] = app_name
                ctx["app_url"] = app_url
                subject, body = await render_email(
                    "resource_out_of_service", ctx,
                    fr={"headline": f"{resource.name} a été mis hors service."})
                await send_mail(u.email, subject, body)


async def set_resource_status(resource_id: uuid.UUID, new_status, actor=None,
                              today: date | None = None) -> Resource:
    await check_permission(actor, MANAGE_BOOKINGS)
    target = ResourceStatus(new_status)
    today = today or date.today()
    async with session_scope() as session:
        resource = await session.get(Resource, resource_id, with_for_update=True)
        if resource is None:
            raise ValueError(f"Resource {resource_id} not found")
        current = ResourceStatus(resource.status)
        if target not in ALLOWED_TRANSITIONS[current]:
            raise user_error(BookingValidationError, "Cannot change status from {current} to {target}",
                             current=current.value, target=target.value)
        old = resource.status
        resource.status = target.value
        booking = await _booking_concerned(session, resource_id, current, target, today)
        booking_user = await session.get(User, booking.user_id) if booking else None
        await session.commit()
        await session.refresh(resource)

    from not_dot_net.backend.audit import log_audit
    await log_audit(
        "resource", "status",
        actor_id=actor.id,
        target_type="resource", target_id=resource_id,
        detail=f"{old}→{target.value}",
    )
    await _notify_status_change(resource, target, booking_user)
    return resource


# --- Bookings ---


async def list_bookings_for_resource(
    resource_id: uuid.UUID, from_date: date | None = None, to_date: date | None = None,
) -> list[Booking]:
    async with session_scope() as session:
        query = (
            select(Booking)
            .where(Booking.resource_id == resource_id)
            .order_by(Booking.start_date)
        )
        if from_date:
            query = query.where(Booking.end_date >= from_date)
        if to_date:
            query = query.where(Booking.start_date <= to_date)
        result = await session.execute(query)
        return list(result.scalars().all())


async def list_bookings_for_resources(
    resource_ids: list[uuid.UUID],
    from_date: date | None = None,
    to_date: date | None = None,
) -> dict[uuid.UUID, list[Booking]]:
    """Bookings for many resources in one query, grouped by resource_id.

    Every listed id gets a key, so callers never need a `.get(id, [])` dance.
    """
    if not resource_ids:
        return {}
    async with session_scope() as session:
        query = (
            select(Booking)
            .where(Booking.resource_id.in_(resource_ids))
            .order_by(Booking.start_date)
        )
        if from_date:
            query = query.where(Booking.end_date >= from_date)
        if to_date:
            query = query.where(Booking.start_date <= to_date)
        result = await session.execute(query)
        grouped: dict[uuid.UUID, list[Booking]] = {rid: [] for rid in resource_ids}
        for booking in result.scalars().all():
            grouped[booking.resource_id].append(booking)
        return grouped


async def list_bookings_for_user(user_id: uuid.UUID) -> list[Booking]:
    async with session_scope() as session:
        result = await session.execute(
            select(Booking)
            .where(Booking.user_id == user_id, Booking.end_date >= date.today())
            .order_by(Booking.start_date)
        )
        return list(result.scalars().all())


def _setup_buffer_days(resource: Resource, cfg) -> int:
    """Equipment is prepared between loans; an office needs no preparation."""
    return 0 if resource.resource_type == "office" else cfg.resource_setup_buffer_days


async def _check_may_book_for_request(request_id, user_id, actor, is_manager: bool) -> None:
    """A newcomer's booking is held by its maker until they arrive, and only
    the request's creator or a booking manager may make it."""
    if user_id != actor.id:
        raise PermissionError("A booking for a newcomer belongs to whoever makes it")
    async with session_scope() as session:
        req = await session.get(WorkflowRequest, request_id)
    if req is None or (req.created_by != actor.id and not is_manager):
        raise PermissionError("Not your request")
    if req.status != RequestStatus.IN_PROGRESS:
        raise BookingValidationError("This request is no longer pending")


async def release_request_bookings(session, request_id: uuid.UUID) -> None:
    """The newcomer will not come: give their computer back."""
    await session.execute(delete(Booking).where(Booking.workflow_request_id == request_id))


async def create_booking(
    resource_id: uuid.UUID, user_id: uuid.UUID,
    start_date: date, end_date: date, note: str = "",
    os_choice: str | None = None, software_tags: list[str] | None = None,
    actor=None, workflow_request_id: uuid.UUID | None = None,
) -> Booking:
    if actor is None:
        raise PermissionError("No actor provided")
    is_manager = await has_permissions(actor, MANAGE_BOOKINGS)
    if user_id != actor.id and not is_manager:
        raise PermissionError("Can only create bookings for yourself")
    if workflow_request_id is not None:
        await _check_may_book_for_request(workflow_request_id, user_id, actor, is_manager)
    if start_date >= end_date:
        raise BookingValidationError("End date must be after start date")
    if start_date < date.today():
        raise BookingValidationError("Cannot book in the past")
    cfg = await bookings_config.get()
    minimum_lead_days = cfg.minimum_lead_days
    earliest_start = date.today() + timedelta(days=minimum_lead_days)
    if start_date < earliest_start:
        raise user_error(BookingValidationError, "Bookings must start at least {days} days from today",
                         days=minimum_lead_days)
    max_booking_days = cfg.max_booking_days
    if (end_date - start_date).days > max_booking_days:
        raise user_error(BookingValidationError, "Booking cannot exceed {days} days", days=max_booking_days)

    async with session_scope() as session:
        async with session.begin():
            # Lock the resource row so concurrent create_booking calls serialize:
            # FOR UPDATE on the conflicts query alone can't stop a phantom insert
            # when no conflicting rows exist yet. No-op on SQLite, real on PostgreSQL.
            resource = await session.get(Resource, resource_id, with_for_update=True)
            if resource is None:
                raise ValueError(f"Resource {resource_id} not found")
            if not resource.active:
                raise BookingValidationError("Resource is not active")

            setup_buffer_days = _setup_buffer_days(resource, cfg)
            if resource.resource_type == "office":
                windows = await list_availability_windows(resource_id)
                if not is_covered(windows, start_date, end_date):
                    raise BookingValidationError(
                        "Requested dates are outside the offered availability window"
                    )

            conflicts = await session.execute(
                select(Booking).where(
                    Booking.resource_id == resource_id,
                    Booking.start_date < end_date + timedelta(days=setup_buffer_days),
                    Booking.end_date > start_date - timedelta(days=setup_buffer_days),
                )
            )
            if conflicts.scalars().first():
                raise user_error(BookingConflictError,
                                 "This resource is already booked or within the {days}-day setup buffer",
                                 days=setup_buffer_days)

            booking = Booking(
                resource_id=resource_id,
                user_id=user_id,
                start_date=start_date,
                end_date=end_date,
                os_choice=os_choice,
                software_tags=software_tags or None,
                note=note or None,
                workflow_request_id=workflow_request_id,
            )
            session.add(booking)
        await session.refresh(booking)

    from not_dot_net.backend.audit import log_audit
    await log_audit(
        "booking", "create",
        # SYSTEM_ACTOR has no id: attribute a system-made booking to the person
        # it was made for rather than leaving the trail blank.
        actor_id=actor.id or user_id,
        target_type="resource", target_id=resource_id,
        detail=f"{start_date} → {end_date}",
    )
    return booking


async def cancel_booking(booking_id: uuid.UUID, actor=None) -> None:
    async with session_scope() as session:
        booking = await session.get(Booking, booking_id)
        if booking is None:
            raise ValueError("Booking not found")

        if actor is None:
            raise PermissionError("No actor provided")
        is_owner = booking.user_id == actor.id
        if not is_owner and not await has_permissions(actor, MANAGE_BOOKINGS):
            raise PermissionError("Can only cancel your own bookings")

        resource_id = booking.resource_id
        await session.delete(booking)
        await session.commit()

    from not_dot_net.backend.audit import log_audit
    await log_audit(
        "booking", "cancel",
        actor_id=actor.id,
        target_type="resource", target_id=resource_id,
        detail=f"booking={booking_id}",
    )


async def migrate_booking(booking_id: uuid.UUID, new_resource_id: uuid.UUID,
                          actor=None) -> Booking:
    """Move a booking to another resource (e.g. before deleting the old one).

    Conflict-checked against the target with the same setup buffer as
    create_booking; the booking's user is notified by email."""
    await check_permission(actor, MANAGE_BOOKINGS)
    cfg = await bookings_config.get()
    async with session_scope() as session:
        async with session.begin():
            booking = await session.get(Booking, booking_id)
            if booking is None:
                raise ValueError("Booking not found")
            if booking.resource_id == new_resource_id:
                raise BookingValidationError("Booking is already on this resource")
            # Same lock as create_booking: serialize bookings per target resource.
            target = await session.get(Resource, new_resource_id, with_for_update=True)
            if target is None:
                raise ValueError(f"Resource {new_resource_id} not found")
            if not target.active:
                raise BookingValidationError("Target resource is not active")
            old_resource = await session.get(Resource, booking.resource_id)
            buffer_days = timedelta(days=_setup_buffer_days(target, cfg))
            conflicts = await session.execute(
                select(Booking).where(
                    Booking.resource_id == new_resource_id,
                    Booking.id != booking.id,
                    Booking.start_date < booking.end_date + buffer_days,
                    Booking.end_date > booking.start_date - buffer_days,
                )
            )
            if conflicts.scalars().first():
                raise user_error(BookingConflictError,
                                 "'{name}' is already booked or within the setup buffer in that period",
                                 name=target.name)
            user = await session.get(User, booking.user_id)
            old_name = old_resource.name if old_resource else "?"
            booking.resource_id = new_resource_id
        await session.refresh(booking)

    from not_dot_net.backend.audit import log_audit
    await log_audit(
        "booking", "migrate",
        actor_id=actor.id,
        target_type="resource", target_id=new_resource_id,
        detail=f"booking={booking_id} {old_name} → {target.name}",
    )
    await _notify_booking_migrated(booking, old_name, target, user)
    return booking


async def _notify_booking_migrated(booking: Booking, old_name: str,
                                   target: Resource, user: User | None) -> None:
    if user is None or not user.email:
        return
    from not_dot_net.backend.email_templates import render_email
    app_name, bookings_url, app_url = await _booking_email_env()
    ctx = {
        "recipient_name": user.full_name or user.email,
        "old_resource_name": old_name,
        "new_resource_name": target.name,
        "location": target.location or "-",
        "start_date": booking.start_date.isoformat(),
        "last_day": booking_last_day(booking.end_date).isoformat(),
        "bookings_url": bookings_url,
        "app_name": app_name,
        "app_url": app_url,
    }
    subject, body = await render_email("booking_migrated", ctx)
    await send_mail(user.email, subject, body)


async def get_resource_by_id(resource_id: uuid.UUID) -> Resource | None:
    async with session_scope() as session:
        return await session.get(Resource, resource_id)


# --- Booking reminders ---


def booking_last_day(end_date: date) -> date:
    """Bookings store an exclusive end (hand-back day); users think in
    inclusive last-usage days. All user-facing dates use this."""
    return end_date - timedelta(days=1)


_DELAY_LABELS = {  # locale -> (today, one day, n days)
    "en": ("today", "in 1 day", "in {n} days"),
    "fr": ("aujourd'hui", "dans 1 jour", "dans {n} jours"),
}


def _booking_reminder_delay_label(days_until_end: int, locale: str = "en") -> str:
    today, one_day, n_days = _DELAY_LABELS[locale]
    if days_until_end == 0:
        return today
    if days_until_end == 1:
        return one_day
    return n_days.format(n=days_until_end)


def _booking_reminder_context(*, user, booking, resource, delay_label, bookings_url) -> dict:
    return {
        "recipient_name": user.full_name or user.email,
        "delay_label": delay_label,
        "resource_name": resource.name,
        "start_date": str(booking.start_date),
        "end_date": str(booking_last_day(booking.end_date)),
        "os": booking.os_choice or "-",
        "software": ", ".join(booking.software_tags or []) or "-",
        "bookings_url": bookings_url,
    }


async def send_booking_end_reminders(today: date | None = None) -> int:
    """Queue reminder emails for bookings ending on configured lead days.

    Returns the number of reminder emails queued. Each booking stores the lead
    days already notified to avoid duplicate mails across multiple reminders.
    """
    today = today or date.today()
    lead_days = (await bookings_config.get()).reminder_lead_days
    if not lead_days:
        return 0
    # end_date is exclusive: a last usage day `lead` days out means
    # end_date = today + lead + 1.
    latest_end = today + timedelta(days=max(lead_days) + 1)
    queued = 0

    async with session_scope() as session:
        result = await session.execute(
            select(Booking, User, Resource)
            .join(User, Booking.user_id == User.id)
            .join(Resource, Booking.resource_id == Resource.id)
            .where(
                Booking.end_date >= today,
                Booking.end_date <= latest_end,
                User.is_active.is_(True),
                User.email.is_not(None),
                User.email != "",
            )
            .order_by(Booking.end_date, Resource.name)
        )
        rows = list(result.all())

        from not_dot_net.backend.email_templates import render_email
        app_name, bookings_url, app_url = await _booking_email_env()
        for booking, user, resource in rows:
            days_until_end = (booking_last_day(booking.end_date) - today).days
            if days_until_end < 0:
                continue
            sent_lead_days = set(booking.reminder_sent_lead_days or [])
            # Catch up on lead days the job missed (e.g. it wasn't running on
            # the exact day) — one email covers every lead that has passed.
            due_leads = [
                lead for lead in lead_days
                if days_until_end <= lead and lead not in sent_lead_days
            ]
            if not due_leads:
                continue
            delay_label = _booking_reminder_delay_label(days_until_end)
            ctx = _booking_reminder_context(user=user, booking=booking, resource=resource,
                                            delay_label=delay_label, bookings_url=bookings_url)
            ctx["app_name"] = app_name
            ctx["app_url"] = app_url
            subject, body = await render_email(
                "booking_reminder", ctx,
                fr={"delay_label": _booking_reminder_delay_label(days_until_end, "fr")})
            await send_mail(user.email, subject, body)
            sent_lead_days.update(due_leads)
            booking.reminder_sent_lead_days = sorted(sent_lead_days)
            await session.commit()
            queued += 1

    return queued


async def run_booking_reminder_job() -> None:
    """APScheduler entrypoint for booking reminder emails; failures reach scheduled_jobs."""
    queued = await send_booking_end_reminders()
    if queued:
        logger.info("Queued %d booking reminder email(s)", queued)
