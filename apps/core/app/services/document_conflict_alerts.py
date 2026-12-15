from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from apps.core.app.config import get_settings
from apps.core.app.models.documents import (
    Document,
    DocumentConflict,
    DocumentConflictAlertDelivery,
)
from apps.core.app.models.hr import User
from apps.core.app.rbac.authorize import authorize
from apps.core.app.services.audit import append_audit

RETRY_MINUTES = (1, 5, 15, 60)
MAX_ATTEMPTS = len(RETRY_MINUTES) + 1


def format_conflict_alert(document_a: Document, document_b: Document) -> str:
    return (
        "OfficePilot phát hiện xung đột tài liệu cần quyết định.\n"
        + f"A: {document_a.title} "
        + f"({document_a.document_no or 'không có số hiệu'}, "
        + f"phiên bản {document_a.version or 'chưa rõ'}).\n"
        + f"B: {document_b.title} "
        + f"({document_b.document_no or 'không có số hiệu'}, "
        + f"phiên bản {document_b.version or 'chưa rõ'}).\n"
        + "Mở Dashboard để xem bằng chứng và quyết định; AI không chọn tài liệu có hiệu lực."
    )[:3000]


async def enqueue_conflict_alerts(
    session: AsyncSession, conflict: DocumentConflict
) -> int:
    recipients = list(
        (
            await session.scalars(
                select(User).where(
                    User.is_active.is_(True), User.telegram_user_id.is_not(None)
                )
            )
        ).all()
    )
    queued = 0
    for recipient in recipients:
        decide = await authorize(
            session, recipient, "docs.conflict.decide", channel="document_conflict_alert"
        )
        executive_bot = await authorize(
            session, recipient, "chat.executive_bot.use", channel="document_conflict_alert"
        )
        if not decide.allowed or not executive_bot.allowed:
            continue
        session.add(
            DocumentConflictAlertDelivery(
                conflict_id=conflict.id,
                recipient_user_id=recipient.id,
                status="pending",
                attempts=0,
                next_attempt_at=datetime.now(UTC),
            )
        )
        queued += 1
    await session.flush()
    await append_audit(
        session,
        action="document_conflict_alerts_queued",
        object_type="document_conflict",
        object_id=str(conflict.id),
        metadata={"recipient_count": queued},
        ip_or_channel="telegram_executive_bot",
    )
    return queued


async def retry_document_conflict_alerts(
    session: AsyncSession, *, conflict_id: uuid.UUID | None = None, limit: int = 50
) -> int:
    now = datetime.now(UTC)
    document_a = aliased(Document, name="document_a")
    document_b = aliased(Document, name="document_b")
    query = (
        select(
            DocumentConflictAlertDelivery,
            DocumentConflict,
            document_a,
            document_b,
            User,
        )
        .join(DocumentConflict, DocumentConflict.id == DocumentConflictAlertDelivery.conflict_id)
        .join(document_a, document_a.id == DocumentConflict.document_a_id)
        .join(document_b, document_b.id == DocumentConflict.document_b_id)
        .join(User, User.id == DocumentConflictAlertDelivery.recipient_user_id)
        .where(
            DocumentConflictAlertDelivery.status == "pending",
            (DocumentConflictAlertDelivery.next_attempt_at.is_(None))
            | (DocumentConflictAlertDelivery.next_attempt_at <= now),
            DocumentConflict.status == "open",
            User.is_active.is_(True),
        )
        .order_by(DocumentConflictAlertDelivery.next_attempt_at)
        .with_for_update(skip_locked=True)
        .limit(limit)
    )
    if conflict_id is not None:
        query = query.where(DocumentConflict.id == conflict_id)
    rows = list((await session.execute(query)).all())
    token = get_settings().telegram_exec_bot_token.get_secret_value().strip()
    async with httpx.AsyncClient(timeout=10) as client:
        for delivery, conflict, row_a, row_b, recipient in rows:
            can_decide = await authorize(
                session, recipient, "docs.conflict.decide", channel="document_conflict_alert"
            )
            can_use_bot = await authorize(
                session, recipient, "chat.executive_bot.use", channel="document_conflict_alert"
            )
            if (
                not can_decide.allowed
                or not can_use_bot.allowed
                or recipient.telegram_user_id is None
            ):
                delivery.status = "failed"
                delivery.last_error = "recipient_not_authorized"
            else:
                try:
                    if not token:
                        raise RuntimeError("bot_token_missing")
                    response = await client.post(
                        "https://api.telegram.org/bot"
                        + token
                        + "/sendMessage",
                        json={
                            "chat_id": recipient.telegram_user_id,
                            "text": format_conflict_alert(row_a, row_b),
                        },
                    )
                    response.raise_for_status()
                    if response.json().get("ok") is not True:
                        raise RuntimeError("telegram_rejected")
                    delivery.status = "sent"
                    delivery.sent_at = now
                    delivery.last_error = None
                except (httpx.HTTPError, ValueError, RuntimeError) as exc:
                    delivery.attempts += 1
                    delivery.last_error = (
                        "bot_token_missing"
                        if str(exc) == "bot_token_missing"
                        else type(exc).__name__.casefold()[:100]
                    )
                    if delivery.attempts >= MAX_ATTEMPTS:
                        delivery.status = "failed"
                    else:
                        delay = RETRY_MINUTES[
                            min(delivery.attempts - 1, len(RETRY_MINUTES) - 1)
                        ]
                        delivery.next_attempt_at = now + timedelta(minutes=delay)
            await append_audit(
                session,
                action="document_conflict_alert_sent"
                if delivery.status == "sent"
                else "document_conflict_alert_attempt",
                object_type="document_conflict",
                object_id=str(conflict.id),
                metadata={
                    "recipient_user_id": str(recipient.id),
                    "attempt": delivery.attempts + (1 if delivery.status == "sent" else 0),
                    "delivery_status": delivery.status,
                    "error": delivery.last_error,
                },
                ip_or_channel="telegram_executive_bot",
            )
    return len(rows)
