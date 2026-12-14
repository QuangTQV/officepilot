from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.models.hr import User
from apps.core.app.models.operations import MCPTool, MCPToolConfirmation
from apps.core.app.security.crypto import encrypt_field
from apps.core.app.services.audit import append_audit

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _app_key() -> bytes:
    key = get_settings().app_secret_key.get_secret_value().encode()
    if len(key) < 32:
        raise ValueError("Confirmation key is not configured")
    return key


def canonical_arguments(arguments: dict[str, object]) -> tuple[str, str]:
    encoded = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return encoded, hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _code_hash(code: str) -> str:
    return hmac.new(_app_key(), f"mcp-code:{code.upper()}".encode(), hashlib.sha256).hexdigest()


def _confirmation_hash(
    confirmation_id: uuid.UUID,
    user_id: uuid.UUID,
    platform: str,
    platform_user_id: int,
    tool_id: uuid.UUID,
    definition_hash: str,
    arguments_hash: str,
) -> str:
    payload = ":".join(
        map(
            str,
            (
                confirmation_id,
                user_id,
                platform,
                platform_user_id,
                tool_id,
                definition_hash,
                arguments_hash,
            ),
        )
    )
    return hmac.new(_app_key(), payload.encode(), hashlib.sha256).hexdigest()


async def prepare_mcp_confirmation(
    session: AsyncSession,
    user: User,
    tool: MCPTool,
    platform: str,
    platform_user_id: int,
    arguments: dict[str, object],
) -> str:
    if platform not in {"telegram", "discord"} or platform_user_id <= 0:
        raise ValueError("A linked private-chat identity is required")
    expected_id = user.telegram_user_id if platform == "telegram" else user.discord_user_id
    if expected_id != platform_user_id:
        raise ValueError("Confirmation identity does not match the tool owner")
    encoded, arguments_hash = canonical_arguments(arguments)
    confirmation_id = uuid.uuid4()
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise ValueError("Field encryption key is not configured")
    row = MCPToolConfirmation(
        id=confirmation_id,
        code_hash=_code_hash(code),
        confirmation_hash=_confirmation_hash(
            confirmation_id,
            user.id,
            platform,
            platform_user_id,
            tool.id,
            tool.definition_hash,
            arguments_hash,
        ),
        arguments_hash=arguments_hash,
        arguments_enc=encrypt_field(encoded, key),
        user_id=user.id,
        platform=platform,
        platform_user_id=platform_user_id,
        tool_id=tool.id,
        definition_hash=tool.definition_hash,
        status="pending",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    session.add(row)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="mcp_confirmation_requested",
        object_type="mcp_tool_confirmation",
        object_id=str(row.id),
        metadata={
            "tool_id": str(tool.id),
            "definition_hash": tool.definition_hash,
            "expires_at": row.expires_at.isoformat(),
        },
        ip_or_channel=f"{platform}_gateway",
    )
    return code


def confirmation_code_hash(code: str) -> str:
    return _code_hash(code)


def verify_confirmation_hash(row: MCPToolConfirmation) -> bool:
    expected = _confirmation_hash(
        row.id,
        row.user_id,
        row.platform,
        row.platform_user_id,
        row.tool_id,
        row.definition_hash,
        row.arguments_hash,
    )
    return hmac.compare_digest(expected, row.confirmation_hash)
