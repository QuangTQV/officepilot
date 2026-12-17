import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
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

HANDOFF_CATEGORIES = (
    "leave",
    "policy",
    "payroll",
    "contract",
    "personal_info",
    "complaint",
    "other",
)
HANDOFF_STATUSES = (
    "awaiting_confirmation",
    "open",
    "in_progress",
    "resolved",
    "expired",
    "cancelled",
)
NOTIFY_STATUSES = ("none", "pending", "sent", "failed", "manual")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class AgentSession(Base):
    """Short-lived chat history so a conversation survives worker restarts.

    Messages are stored encrypted; rows expire and are deleted after the TTL.
    """

    __tablename__ = "agent_sessions"
    __table_args__ = (
        UniqueConstraint("platform", "chat_id", "user_id", name="uq_agent_sessions_key"),
        Index("ix_agent_sessions_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    messages_enc: Mapped[str] = mapped_column(Text, nullable=False)
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class HrHandoff(Base):
    """A conversation the assistant could not resolve, handed to HR with its context."""

    __tablename__ = "hr_handoffs"
    __table_args__ = (
        CheckConstraint(f"category IN ({_in(HANDOFF_CATEGORIES)})", name="valid_category"),
        CheckConstraint(f"status IN ({_in(HANDOFF_STATUSES)})", name="valid_status"),
        CheckConstraint(f"notify_status IN ({_in(NOTIFY_STATUSES)})", name="valid_notify_status"),
        Index("ix_hr_handoffs_status_created_at", "status", "created_at"),
        Index("ix_hr_handoffs_requester_user_id", "requester_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    requester_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    employee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="SET NULL"), nullable=True
    )
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    # The assistant's summary and the recorded conversation, both encrypted.
    summary_enc: Mapped[str] = mapped_column(Text, nullable=False)
    transcript_enc: Mapped[str] = mapped_column(Text, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="awaiting_confirmation")
    confirmation_code_hash: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolution_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notify_status: Mapped[str] = mapped_column(String(20), nullable=False, default="none")
    notify_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
