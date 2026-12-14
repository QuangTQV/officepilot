from __future__ import annotations

import logging
import os

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.models.hr import Role, User
from apps.core.app.models.operations import Incident
from apps.core.app.rbac.authorize import authorize
from apps.core.app.services.audit import append_audit

logger = logging.getLogger("officepilot.incident_alerts")


async def notify_incident(session: AsyncSession, incident: Incident) -> None:
    token = os.getenv("TELEGRAM_EXEC_BOT_TOKEN", "").strip()
    if not token:
        logger.warning("Incident alert skipped: executive bot token is not configured")
        return
    recipients = list((await session.scalars(
        select(User).join(Role, Role.id == User.role_id).where(
            User.is_active.is_(True), User.telegram_user_id.is_not(None),
            Role.code.in_(("superadmin", "ceo")),
        )
    )).all())
    authorized = []
    for recipient in recipients:
        decision = await authorize(session, recipient, "chat.executive_bot.use", channel="operations_alert")
        if decision.allowed:
            authorized.append(recipient.telegram_user_id)
    message = f"OfficePilot: {incident.title}. Mức độ: {incident.severity}. Mở Dashboard để xem và xử lý."
    delivered = 0
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            for chat_id in authorized:
                response = await http.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": message[:1000]},
                )
                response.raise_for_status()
                if response.json().get("ok") is True:
                    delivered += 1
    except (httpx.HTTPError, ValueError):
        logger.warning("Incident alert delivery failed for incident %s", incident.id)
    await append_audit(
        session, action="incident_alert_sent" if delivered else "incident_alert_failed",
        object_type="incident", object_id=str(incident.id),
        metadata={"recipient_count": len(authorized), "delivered_count": delivered},
        ip_or_channel="telegram_executive_bot",
    )
