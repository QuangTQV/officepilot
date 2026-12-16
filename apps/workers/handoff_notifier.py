"""Deliver HR replies to handoff requests back to the employee's own chat.

Delivery is retried a limited number of times. A reply that cannot be delivered is
marked ``failed`` (or ``manual`` when no bot is configured) and stays visible in the
Dashboard, so it is never reported as sent.
"""

from __future__ import annotations

import logging
import os

import httpx
from sqlalchemy import select

from apps.core.app.db import SessionLocal
from apps.core.app.models.assistant import HrHandoff
from apps.core.app.models.hr import User
from apps.core.app.services.audit import append_audit
from apps.core.app.services.hr_handoffs import CATEGORY_LABELS, read_resolution

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
TOKEN_NAMES = {
    "telegram": ("TELEGRAM_EMP_BOT_TOKEN", "TELEGRAM_EXEC_BOT_TOKEN"),
    "discord": ("DISCORD_EMP_BOT_TOKEN", "DISCORD_EXEC_BOT_TOKEN"),
}


def reply_text(item: HrHandoff, reply: str) -> str:
    return f"HR đã trả lời yêu cầu của bạn ({CATEGORY_LABELS[item.category]}):\n{reply}"


async def _send_telegram(http: httpx.AsyncClient, token: str, chat_id: int, text: str) -> bool:
    response = await http.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": text[:4000]},
    )
    return response.is_success and bool(response.json().get("ok"))


async def _send_discord(http: httpx.AsyncClient, token: str, user_id: int, text: str) -> bool:
    headers = {"Authorization": f"Bot {token}"}
    channel = await http.post(
        "https://discord.com/api/v10/users/@me/channels",
        headers=headers,
        json={"recipient_id": str(user_id)},
    )
    if not channel.is_success:
        return False
    response = await http.post(
        f"https://discord.com/api/v10/channels/{channel.json()['id']}/messages",
        headers=headers,
        json={"content": text[:1900]},
    )
    return response.is_success


async def deliver(platform: str, platform_user_id: int, text: str) -> bool | None:
    """True when delivered, False when every bot failed, None when no bot is configured."""
    tokens = [os.getenv(name, "").strip() for name in TOKEN_NAMES.get(platform, ())]
    tokens = [token for token in tokens if token]
    if not tokens:
        return None
    send = _send_telegram if platform == "telegram" else _send_discord
    async with httpx.AsyncClient(timeout=15) as http:
        for token in tokens:
            # The requester may only have opened one of the two bots; try each in turn.
            try:
                if await send(http, token, platform_user_id, text):
                    return True
            except (httpx.HTTPError, ValueError, KeyError):
                continue
    return False


async def _notify_next() -> bool | None:
    """Handle one pending reply under its own row lock; None when nothing is pending."""
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(HrHandoff, User)
                .join(User, User.id == HrHandoff.requester_user_id)
                .where(HrHandoff.status == "resolved", HrHandoff.notify_status == "pending")
                .order_by(HrHandoff.resolved_at)
                .limit(1)
                .with_for_update(skip_locked=True, of=HrHandoff)
            )
        ).first()
        if row is None:
            return None
        item, user = row
        expected = user.telegram_user_id if item.platform == "telegram" else user.discord_user_id
        if not user.is_active or expected != item.platform_user_id:
            # The chat account changed hands; do not send HR data to it.
            outcome: bool | None = None
        else:
            outcome = await deliver(
                item.platform, item.platform_user_id, reply_text(item, read_resolution(item))
            )
        item.notify_attempts += 1
        if outcome is True:
            item.notify_status = "sent"
        elif outcome is None:
            item.notify_status = "manual"
        elif item.notify_attempts >= MAX_ATTEMPTS:
            item.notify_status = "failed"
        await append_audit(
            session,
            action="hr_handoff_reply_notification",
            object_type="hr_handoff",
            object_id=str(item.id),
            metadata={"status": item.notify_status, "attempt": item.notify_attempts},
            ip_or_channel="handoff_notifier",
        )
        await session.commit()
        return outcome is True


async def notify_resolved_handoffs(limit: int = 50) -> int:
    """Send pending HR replies; a failed attempt is retried on the next pass."""
    delivered = 0
    for _ in range(limit):
        outcome = await _notify_next()
        if outcome is None:
            break
        delivered += int(outcome)
    return delivered
