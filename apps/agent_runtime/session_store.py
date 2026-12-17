"""Encrypted, short-lived chat history stored in PostgreSQL.

The in-memory ``SessionStore`` loses every conversation when the worker restarts.
This store keeps the same trimmed history in ``agent_sessions``, encrypted with
``FIELD_ENCRYPTION_KEY`` and deleted once its TTL passes. Images are not kept:
only a text placeholder replaces them.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agent_runtime.loop import trim_history
from apps.core.app.config import get_settings
from apps.core.app.models.assistant import AgentSession
from apps.core.app.security.crypto import EncryptionError, decrypt_field, encrypt_field
from packages.llm_gateway import Block, Message

logger = logging.getLogger(__name__)

IMAGE_PLACEHOLDER = "[Hình ảnh đã gửi trong hội thoại trước, không còn lưu.]"
DEFAULT_TTL_MINUTES = 8 * 60
MAX_MESSAGES = 40
MAX_CHARS = 20_000
SessionKey = tuple[str, str, Any]


def session_ttl() -> timedelta:
    raw = os.getenv("AGENT_SESSION_TTL_MINUTES", "").strip()
    try:
        minutes = int(raw) if raw else DEFAULT_TTL_MINUTES
    except ValueError:
        minutes = DEFAULT_TTL_MINUTES
    return timedelta(minutes=min(max(minutes, 1), 24 * 60))


def _block_to_dict(block: Block) -> dict[str, Any]:
    if block.type == "image":
        return {"type": "text", "text": IMAGE_PLACEHOLDER}
    data: dict[str, Any] = {"type": block.type}
    for field in ("text", "tool_use_id", "name", "input", "raw_arguments"):
        value = getattr(block, field)
        if value is not None:
            data[field] = value
    if block.is_error:
        data["is_error"] = True
    return data


def serialize_messages(messages: Sequence[Message]) -> str:
    return json.dumps(
        [
            {"role": m.role, "content": [_block_to_dict(b) for b in m.content]}
            for m in messages
            if m.role != "system"
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def deserialize_messages(raw: str) -> list[Message]:
    messages: list[Message] = []
    for item in json.loads(raw):
        if item.get("role") not in {"user", "assistant"}:
            continue
        blocks = []
        for b in item.get("content", []):
            if b.get("type") not in {"text", "tool_use", "tool_result"}:
                continue
            blocks.append(
                Block(
                    type=b["type"],
                    text=b.get("text"),
                    tool_use_id=b.get("tool_use_id"),
                    name=b.get("name"),
                    input=b.get("input"),
                    raw_arguments=b.get("raw_arguments"),
                    is_error=bool(b.get("is_error", False)),
                )
            )
        if blocks:
            messages.append(Message(role=item["role"], content=blocks))
    return messages


def conversation_excerpt(
    history: Sequence[Message], current_text: str | None = None, *, max_chars: int = 6000
) -> list[dict[str, str]]:
    """The plain user/assistant text of a conversation, newest kept, tool data left out.

    Tool results may hold records the HR handler should look up themselves, so only
    what the person wrote and what the assistant answered is handed over.
    """
    turns: list[dict[str, str]] = []
    for message in history:
        if message.role not in {"user", "assistant"}:
            continue
        text = "\n".join(b.text for b in message.content if b.type == "text" and b.text).strip()
        if text:
            turns.append({"role": message.role, "text": text[:2000]})
    if current_text and current_text.strip():
        current = current_text.strip()[:2000]
        if not turns or turns[-1] != {"role": "user", "text": current}:
            turns.append({"role": "user", "text": current})
    kept: list[dict[str, str]] = []
    total = 0
    for turn in reversed(turns):
        total += len(turn["text"])
        if kept and total > max_chars:
            break
        kept.append(turn)
    return list(reversed(kept))


def _key_parts(key: SessionKey) -> tuple[str, str, uuid.UUID]:
    platform, chat_id, user_id = key
    if not isinstance(user_id, uuid.UUID):
        user_id = uuid.UUID(str(user_id))
    return str(platform), str(chat_id), user_id


class PersistentSessionStore:
    """Same contract as ``SessionStore`` but async and backed by the database."""

    def __init__(self, *, max_messages: int = MAX_MESSAGES, max_chars: int = MAX_CHARS) -> None:
        self.max_messages = max_messages
        self.max_chars = max_chars

    @staticmethod
    def _key() -> str:
        return get_settings().field_encryption_key.get_secret_value()

    @classmethod
    def available(cls) -> bool:
        key = cls._key()
        if not key:
            return False
        try:
            encrypt_field("", key)
        except EncryptionError:
            return False
        return True

    async def get(self, session: AsyncSession, key: SessionKey) -> list[Message]:
        platform, chat_id, user_id = _key_parts(key)
        row = await session.scalar(
            select(AgentSession).where(
                AgentSession.platform == platform,
                AgentSession.chat_id == chat_id,
                AgentSession.user_id == user_id,
            )
        )
        if row is None:
            return []
        if row.expires_at <= datetime.now(UTC):
            await session.delete(row)
            return []
        try:
            return deserialize_messages(decrypt_field(row.messages_enc, self._key()))
        except (EncryptionError, ValueError, KeyError, TypeError):
            # A rotated key or corrupt row only costs the context, never the request.
            logger.warning("Discarding unreadable agent session")
            await session.delete(row)
            return []

    async def save(
        self, session: AsyncSession, key: SessionKey, messages: Sequence[Message]
    ) -> None:
        platform, chat_id, user_id = _key_parts(key)
        now = datetime.now(UTC)
        await session.execute(delete(AgentSession).where(AgentSession.expires_at <= now))
        trimmed = trim_history(messages, max_messages=self.max_messages, max_chars=self.max_chars)
        if not trimmed:
            await self.clear(session, key)
            return
        encrypted = encrypt_field(serialize_messages(trimmed), self._key())
        values = {
            "messages_enc": encrypted,
            "message_count": len(trimmed),
            "updated_at": now,
            "expires_at": now + session_ttl(),
        }
        await session.execute(
            pg_insert(AgentSession)
            .values(id=uuid.uuid4(), platform=platform, chat_id=chat_id, user_id=user_id, **values)
            .on_conflict_do_update(constraint="uq_agent_sessions_key", set_=values)
        )

    async def clear(self, session: AsyncSession, key: SessionKey) -> None:
        platform, chat_id, user_id = _key_parts(key)
        await session.execute(
            delete(AgentSession).where(
                AgentSession.platform == platform,
                AgentSession.chat_id == chat_id,
                AgentSession.user_id == user_id,
            )
        )
