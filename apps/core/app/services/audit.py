import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.logging import redact
from apps.core.app.models.audit import AuditLog


async def append_audit(
    session: AsyncSession,
    *,
    action: str,
    object_type: str,
    actor_user_id: uuid.UUID | None = None,
    object_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    ip_or_channel: str | None = None,
) -> AuditLog:
    previous = await session.scalar(select(AuditLog).order_by(AuditLog.occurred_at.desc()).limit(1))
    previous_hash = previous.entry_hash if previous else None
    safe_metadata = redact(metadata or {})
    canonical = json.dumps(
        {
            "actor_user_id": str(actor_user_id) if actor_user_id else None,
            "action": action,
            "object_type": object_type,
            "object_id": object_id,
            "metadata": safe_metadata,
            "ip_or_channel": ip_or_channel,
            "previous_hash": previous_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    row = AuditLog(
        actor_user_id=actor_user_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        metadata_json=safe_metadata,
        ip_or_channel=ip_or_channel,
        previous_hash=previous_hash,
        entry_hash=hashlib.sha256(canonical.encode()).hexdigest(),
    )
    session.add(row)
    await session.flush()
    return row
