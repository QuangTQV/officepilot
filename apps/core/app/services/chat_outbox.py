"""Direct messages sent later: personal reminders and HR announcements.

Rows are written encrypted; the queue worker delivers due rows through the employee bot,
retrying a few times. A row whose recipient has no linked chat is marked ``manual``.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.models.actions import ChatOutbox
from apps.core.app.models.hr import User
from apps.core.app.security.crypto import decrypt_field, encrypt_field
from apps.core.app.services.audit import append_audit

MAX_REMINDER_CHARS = 500
MAX_SCHEDULED_REMINDERS = 10
MAX_REMINDER_DAYS_AHEAD = 90
MAX_ATTEMPTS = 3


class OutboxError(ValueError):
    """A problem the sender can act on; the message is safe to show them."""


def local_zone() -> str:
    return os.getenv("TZ", "Asia/Ho_Chi_Minh")


def _key() -> str:
    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise OutboxError("Hệ thống chưa cấu hình khóa mã hóa.")
    return key


def reminder_text(text: str) -> str:
    return f"⏰ Nhắc việc: {text}"


def announcement_text(text: str) -> str:
    return f"📢 Thông báo từ Phòng HCNS:\n{text}"


def parse_local_time(value: str, now: datetime) -> datetime:
    """'YYYY-MM-DD HH:MM' (or with 'T') in the company's time zone, as an aware datetime."""
    text = (value or "").strip().replace("T", " ")
    try:
        naive = datetime.strptime(text[:16], "%Y-%m-%d %H:%M")
    except ValueError as exc:
        raise OutboxError("Thời điểm nhắc phải có dạng YYYY-MM-DD HH:MM.") from exc
    moment = naive.replace(tzinfo=ZoneInfo(local_zone()))
    if moment <= now + timedelta(minutes=1):
        raise OutboxError("Thời điểm nhắc phải ở tương lai.")
    if moment > now + timedelta(days=MAX_REMINDER_DAYS_AHEAD):
        raise OutboxError(f"Chỉ hẹn nhắc trong vòng {MAX_REMINDER_DAYS_AHEAD} ngày tới.")
    return moment


async def schedule_reminder(
    session: AsyncSession, user: User, text: str, when: str, *, channel: str
) -> ChatOutbox:
    clean = " ".join((text or "").split())[:MAX_REMINDER_CHARS]
    if len(clean) < 2:
        raise OutboxError("Cần nội dung cần nhắc.")
    if user.telegram_user_id is None and user.discord_user_id is None:
        raise OutboxError("Tài khoản chưa liên kết Telegram hoặc Discord để nhận nhắc.")
    now = datetime.now(UTC)
    moment = parse_local_time(when, now)
    scheduled = await session.scalar(
        select(func.count())
        .select_from(ChatOutbox)
        .where(
            ChatOutbox.user_id == user.id,
            ChatOutbox.source == "reminder",
            ChatOutbox.status == "scheduled",
        )
    )
    if (scheduled or 0) >= MAX_SCHEDULED_REMINDERS:
        raise OutboxError(
            f"Bạn đã có {MAX_SCHEDULED_REMINDERS} lời nhắc đang chờ; hãy hủy bớt trước."
        )
    row = ChatOutbox(
        id=uuid.uuid4(),
        user_id=user.id,
        source="reminder",
        text_enc=encrypt_field(reminder_text(clean), _key()),
        deliver_at=moment.astimezone(UTC),
        status="scheduled",
        attempts=0,
        created_by=user.id,
    )
    session.add(row)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="chat_reminder_scheduled",
        object_type="chat_outbox",
        object_id=str(row.id),
        metadata={"deliver_at": row.deliver_at.isoformat()},
        ip_or_channel=channel,
    )
    return row


async def _deliver_next(http: httpx.AsyncClient) -> bool | None:
    """Send one due row under its own lock; None when nothing is due, else whether it went."""
    from apps.core.app.db import SessionLocal
    from apps.core.app.services.direct_messages import send_to_user

    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(ChatOutbox, User)
                .join(User, User.id == ChatOutbox.user_id)
                .where(ChatOutbox.status == "scheduled", ChatOutbox.deliver_at <= func.now())
                .order_by(ChatOutbox.deliver_at)
                .limit(1)
                .with_for_update(skip_locked=True, of=ChatOutbox)
            )
        ).first()
        if row is None:
            return None
        item, user = row
        outcome: bool | None = None
        if user.is_active:
            outcome = await send_to_user(http, user, decrypt_field(item.text_enc, _key()))
        item.attempts += 1
        if outcome is True:
            item.status = "sent"
            item.sent_at = datetime.now(UTC)
        elif outcome is None:
            item.status = "manual"
        elif item.attempts >= MAX_ATTEMPTS:
            item.status = "failed"
        else:
            item.deliver_at = datetime.now(UTC) + timedelta(minutes=2 * item.attempts)
        await append_audit(
            session,
            action="chat_outbox_delivery",
            object_type="chat_outbox",
            object_id=str(item.id),
            metadata={"source": item.source, "status": item.status, "attempt": item.attempts},
            ip_or_channel="chat_outbox",
        )
        await session.commit()
        return outcome is True


async def deliver_due(limit: int = 50) -> int:
    """Send due reminders and announcements; failures are retried on later passes."""
    delivered = 0
    async with httpx.AsyncClient(timeout=15) as http:
        for _ in range(limit):
            outcome = await _deliver_next(http)
            if outcome is None:
                break
            delivered += int(outcome)
    return delivered
