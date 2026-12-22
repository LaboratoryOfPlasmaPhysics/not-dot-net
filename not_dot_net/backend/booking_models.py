"""Booking system models — resources and reservations."""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import Date, ForeignKey, JSON, String, Text, func
from sqlalchemy.orm import Mapped, MappedAsDataclass, mapped_column

from not_dot_net.backend.db import Base


class ResourceStatus(StrEnum):
    AVAILABLE = "available"           # nothing physical in flight
    BOOKED = "booked"                 # reserved, IT hasn't prepped it
    READY = "ready"                   # prepped → ready for pickup
    IN_USE = "in_use"                 # picked up by the user
    RETURNED = "returned"             # brought back, awaiting IT checkup
    OUT_OF_SERVICE = "out_of_service" # broken / cleanup


class Resource(MappedAsDataclass, Base, kw_only=True):
    __tablename__ = "resource"

    name: Mapped[str] = mapped_column(String(200), unique=True)
    resource_type: Mapped[str] = mapped_column(String(50))  # desktop, laptop
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default_factory=uuid.uuid4)
    description: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    location: Mapped[str | None] = mapped_column(String(200), nullable=True, default=None)
    specs: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)  # {cpu, ram, hdd, gpu}
    active: Mapped[bool] = mapped_column(default=True)
    status: Mapped[str] = mapped_column(
        String(20), default="available", server_default="available"
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        # Named as migration 0018 names it, so a create_all database can downgrade too.
        ForeignKey("user.id", ondelete="SET NULL", name="fk_resource_owner_user_id"), nullable=True, default=None
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=None)


class Booking(MappedAsDataclass, Base, kw_only=True):
    __tablename__ = "booking"

    resource_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("resource.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), index=True
    )
    start_date: Mapped[date] = mapped_column(Date, index=True)
    end_date: Mapped[date] = mapped_column(Date, index=True)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default_factory=uuid.uuid4)
    os_choice: Mapped[str | None] = mapped_column(String(50), nullable=True, default=None)
    software_tags: Mapped[list | None] = mapped_column(JSON, nullable=True, default=None)
    note: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    reminder_sent_lead_days: Mapped[list | None] = mapped_column(JSON, nullable=True, default=None)
    # When IT handed the resource over and got it back: may differ from the booked days.
    picked_up_on: Mapped[date | None] = mapped_column(Date, nullable=True, default=None)
    returned_on: Mapped[date | None] = mapped_column(Date, nullable=True, default=None)
    # Booked for a newcomer whose onboarding is pending. SET NULL: deleting a
    # request (superuser test cleanup) must not take the computer away.
    workflow_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workflow_request.id", ondelete="SET NULL", name="fk_booking_workflow_request_id"),
        nullable=True, default=None, index=True,
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=None)
