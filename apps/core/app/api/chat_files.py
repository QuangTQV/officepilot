"""Files a person sends the bot so the assistant can read or analyse them.

The gateway uploads the file with the sender's platform identity; Core checks the same
account rules as a chat job, reads the text once, and stores both the file and the text
encrypted for ``CHAT_FILE_TTL_HOURS`` (24 by default). Only the sender's own jobs can
read it back. File contents are untrusted data, never instructions.
"""

from __future__ import annotations

import base64
import hashlib
import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile, status
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

import packages.file_reader as file_text
from apps.core.app.api.jobs import _authorized_gateway_user, _require_internal_token
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.jobs import ChatFile
from apps.core.app.rbac.authorize import authorize
from apps.core.app.schemas.jobs import Bot, GatewayIdentityPayload, Platform
from apps.core.app.security.crypto import encrypt_field
from apps.core.app.services.audit import append_audit

router = APIRouter(prefix="/chat-files", tags=["chat-files"])


def ttl() -> timedelta:
    try:
        hours = int(os.getenv("CHAT_FILE_TTL_HOURS", "24"))
    except ValueError:
        hours = 24
    return timedelta(hours=max(1, min(168, hours)))


def safe_filename(name: str) -> str:
    base = os.path.basename((name or "").replace("\\", "/")).strip()
    base = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"|?*')
    return base[:200] or "file"


@router.post("", status_code=status.HTTP_201_CREATED)
async def upload_chat_file(
    platform: Platform = Form(...),
    bot: Bot = Form(...),
    telegram_user_id: int | None = Form(default=None),
    discord_user_id: int | None = Form(default=None),
    file: UploadFile = File(...),  # noqa: B008
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_internal_token(x_internal_token)
    identity = GatewayIdentityPayload(
        platform=platform,
        bot=bot,
        telegram_user_id=telegram_user_id,
        discord_user_id=discord_user_id,
    )
    user = await _authorized_gateway_user(session, identity)
    if not (await authorize(session, user, "chat.files.read", channel="chat_files")).allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền gửi file")
    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa mã hóa")
    filename = safe_filename(file.filename or "")
    raw = await file.read(file_text.MAX_BYTES + 1)
    try:
        extracted = file_text.extract(raw, filename)
    except file_text.FileReadError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

    now = datetime.now(UTC)
    await session.execute(delete(ChatFile).where(ChatFile.expires_at < now))
    row = ChatFile(
        id=uuid.uuid4(),
        user_id=user.id,
        platform=platform,
        filename=filename,
        kind=extracted.kind,
        size_bytes=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
        content_enc=encrypt_field(base64.b64encode(raw).decode("ascii"), key),
        text_enc=encrypt_field(extracted.text, key),
        text_chars=len(extracted.text),
        meta=extracted.meta,
        expires_at=now + ttl(),
    )
    session.add(row)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="chat_file_received",
        object_type="chat_file",
        object_id=str(row.id),
        metadata={"kind": row.kind, "size_bytes": row.size_bytes, "text_chars": row.text_chars},
        ip_or_channel=f"{platform}_gateway",
    )
    await session.commit()
    return {
        "id": str(row.id),
        "filename": row.filename,
        "kind": row.kind,
        "text_chars": row.text_chars,
        "meta": row.meta,
    }
