"""Chat actions the sender confirms, queued chat messages, recurring-task completions and
company events (holidays, internal events) that employees can look up."""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from apps.core.app.models.base import Base

ACTION_KINDS = (
    "cancel_request",
    "handoff_reply",
    "announcement",
    "document",
    "company_event",
    "xlsx_edit",
    "pdf_transform",
    "print_file",
)
EVENT_KINDS = ("holiday", "event", "notice")
ACTION_STATUSES = ("awaiting_confirmation", "done", "failed", "cancelled", "expired")
OUTBOX_SOURCES = ("reminder", "announcement")
OUTBOX_STATUSES = ("scheduled", "sent", "failed", "manual", "cancelled")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class AgentAction(Base):
    """A change prepared by the assistant; it runs only after its sender confirms the code.

    The payload is stored encrypted and hashed; confirmation executes exactly that payload.
    """

    __tablename__ = "agent_actions"
    __table_args__ = (
        CheckConstraint(f"kind IN ({_in(ACTION_KINDS)})", name="valid_kind"),
        CheckConstraint(f"status IN ({_in(ACTION_STATUSES)})", name="valid_status"),
        Index("ix_agent_actions_user_status", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payload_enc: Mapped[str] = mapped_column(Text, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    code_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="awaiting_confirmation"
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ChatOutbox(Base):
    """A direct message to send later: a personal reminder or an HR announcement."""

    __tablename__ = "chat_outbox"
    __table_args__ = (
        CheckConstraint(f"source IN ({_in(OUTBOX_SOURCES)})", name="valid_source"),
        CheckConstraint(f"status IN ({_in(OUTBOX_STATUSES)})", name="valid_status"),
        Index("ix_chat_outbox_due", "status", "deliver_at"),
        Index("ix_chat_outbox_user", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    action_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_actions.id", ondelete="SET NULL"), nullable=True
    )
    text_enc: Mapped[str] = mapped_column(Text, nullable=False)
    deliver_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="scheduled")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RecurringTaskCompletion(Base):
    """HR marked one occurrence of a recurring task as done."""

    __tablename__ = "recurring_task_completions"
    __table_args__ = (
        UniqueConstraint("task_id", "occurrence", name="uq_recurring_task_completion"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("recurring_tasks.id", ondelete="CASCADE"), nullable=False
    )
    occurrence: Mapped[date] = mapped_column(Date, nullable=False)
    done_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    done_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CompanyEvent(Base):
    """A company holiday, event or notice HR published; employees can ask about it later.

    A day-off event removes its dates from the working-day calendar.
    """

    __tablename__ = "company_events"
    __table_args__ = (
        CheckConstraint(f"kind IN ({_in(EVENT_KINDS)})", name="valid_kind"),
        CheckConstraint("end_date >= start_date", name="valid_range"),
        Index("ix_company_events_start_date", "start_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_day_off: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id", ondelete="SET NULL"), nullable=True
    )
    announced_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
