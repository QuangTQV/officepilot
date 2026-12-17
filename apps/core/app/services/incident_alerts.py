from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.models.hr import Role, User
from apps.core.app.models.operations import Incident, IncidentAlertDelivery
from apps.core.app.rbac.authorize import authorize
from apps.core.app.services.audit import append_audit
from apps.core.app.services.direct_messages import send_to_user

logger = logging.getLogger("officepilot.incident_alerts")
RETRY_MINUTES = (1, 5, 15, 60)
MAX_ATTEMPTS = len(RETRY_MINUTES) + 1


async def notify_incident(session: AsyncSession, incident: Incident) -> None:
    recipients = list(
        (
            await session.scalars(
                select(User)
                .join(Role, Role.id == User.role_id)
                .where(
                    User.is_active.is_(True),
                    or_(User.telegram_user_id.is_not(None), User.discord_user_id.is_not(None)),
                    Role.code.in_(("superadmin", "ceo")),
                )
            )
        ).all()
    )
    authorized = []
    for recipient in recipients:
        decision = await authorize(
            session, recipient, "chat.executive_bot.use", channel="operations_alert"
        )
        if decision.allowed:
            authorized.append(recipient)
    now = datetime.now(UTC)
    for recipient in authorized:
        existing = await session.scalar(
            select(IncidentAlertDelivery).where(
                IncidentAlertDelivery.incident_id == incident.id,
                IncidentAlertDelivery.occurrence == incident.occurrence_count,
                IncidentAlertDelivery.recipient_user_id == recipient.id,
            )
        )
        if existing is not None:
            continue
        previous_sent = await session.scalar(
            select(IncidentAlertDelivery.sent_at)
            .where(
                IncidentAlertDelivery.incident_id == incident.id,
                IncidentAlertDelivery.recipient_user_id == recipient.id,
                IncidentAlertDelivery.sent_at.is_not(None),
            )
            .order_by(IncidentAlertDelivery.sent_at.desc())
            .limit(1)
        )
        due = now
        if previous_sent and now - previous_sent < timedelta(hours=1):
            due = previous_sent + timedelta(hours=1)
        session.add(
            IncidentAlertDelivery(
                incident_id=incident.id,
                occurrence=incident.occurrence_count,
                recipient_user_id=recipient.id,
                status="pending",
                attempts=0,
                next_attempt_at=due,
            )
        )
    if not authorized:
        incident.alert_status = "failed"
        await append_audit(
            session,
            action="incident_alert_no_recipient",
            object_type="incident",
            object_id=str(incident.id),
            metadata={"occurrence": incident.occurrence_count},
            ip_or_channel="executive_bot",
        )
        return
    incident.alert_status = "pending"
    incident.alert_next_attempt_at = now
    await session.flush()
    await retry_incident_alerts(session, incident_id=incident.id)


async def retry_incident_alerts(
    session: AsyncSession, *, incident_id: uuid.UUID | None = None, limit: int = 50
) -> int:
    now = datetime.now(UTC)
    query = (
        select(IncidentAlertDelivery, Incident, User)
        .join(Incident, Incident.id == IncidentAlertDelivery.incident_id)
        .join(User, User.id == IncidentAlertDelivery.recipient_user_id)
        .where(
            IncidentAlertDelivery.status == "pending",
            (IncidentAlertDelivery.next_attempt_at.is_(None))
            | (IncidentAlertDelivery.next_attempt_at <= now),
            Incident.status != "resolved",
            IncidentAlertDelivery.occurrence == Incident.occurrence_count,
            User.is_active.is_(True),
        )
        .order_by(IncidentAlertDelivery.next_attempt_at)
        .with_for_update(skip_locked=True)
        .limit(limit)
    )
    if incident_id is not None:
        query = query.where(Incident.id == incident_id)
    rows = list((await session.execute(query)).all())
    async with httpx.AsyncClient(timeout=10) as http:
        for delivery, incident, recipient in rows:
            decision = await authorize(
                session, recipient, "chat.executive_bot.use", channel="operations_alert"
            )
            if not decision.allowed:
                delivery.status = "failed"
                delivery.last_error = "recipient_not_authorized"
            else:
                try:
                    text = (
                        f"OfficePilot: {incident.title}. Mức độ: {incident.severity}. "
                        "Mở Dashboard để xem và xử lý."
                    )[:1000]
                    sent = await send_to_user(http, recipient, text, bot="executive")
                    if sent is None:
                        raise RuntimeError("bot_token_missing")
                    if not sent:
                        raise RuntimeError("chat_rejected")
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
                        delay = RETRY_MINUTES[min(delivery.attempts - 1, len(RETRY_MINUTES) - 1)]
                        delivery.next_attempt_at = now + timedelta(minutes=delay)
            await append_audit(
                session,
                action="incident_alert_sent"
                if delivery.status == "sent"
                else "incident_alert_attempt",
                object_type="incident",
                object_id=str(incident.id),
                metadata={
                    "occurrence": delivery.occurrence,
                    "recipient_user_id": str(recipient.id),
                    "attempt": delivery.attempts + (1 if delivery.status == "sent" else 0),
                    "delivery_status": delivery.status,
                    "error": delivery.last_error,
                },
                ip_or_channel="executive_bot",
            )
    for current_incident_id in {row[1].id for row in rows}:
        incident = next(row[1] for row in rows if row[1].id == current_incident_id)
        states = list(
            (
                await session.scalars(
                    select(IncidentAlertDelivery.status).where(
                        IncidentAlertDelivery.incident_id == incident.id,
                        IncidentAlertDelivery.occurrence == incident.occurrence_count,
                    )
                )
            ).all()
        )
        incident.alert_status = (
            "sent"
            if states and all(item == "sent" for item in states)
            else ("failed" if states and all(item == "failed" for item in states) else "pending")
        )
        incident.alert_attempts = max(
            (row[0].attempts for row in rows if row[1].id == incident.id), default=0
        )
        incident.alert_sent_at = now if incident.alert_status == "sent" else incident.alert_sent_at
        incident.alert_next_attempt_at = await session.scalar(
            select(IncidentAlertDelivery.next_attempt_at)
            .where(
                IncidentAlertDelivery.incident_id == incident.id,
                IncidentAlertDelivery.occurrence == incident.occurrence_count,
                IncidentAlertDelivery.status == "pending",
            )
            .order_by(IncidentAlertDelivery.next_attempt_at)
            .limit(1)
        )
    return len(rows)
