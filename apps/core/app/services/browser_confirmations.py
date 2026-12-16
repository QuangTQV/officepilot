"""Durable, single-use confirmations for browser plans sent from chat.

The plan (URL and steps, including any typed values) is stored encrypted. Audit records
keep only the host, the actions and a hash: typed values never reach the audit log.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from apps.core.app.config import get_settings
from apps.core.app.models.operations import BrowserActionConfirmation
from apps.core.app.security.crypto import decrypt_field, encrypt_field

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CONFIRMATION_TTL = timedelta(minutes=10)
SUBMITTING_ACTIONS = frozenset({"click", "press", "submit"})


class ConfirmationKeyMissing(ValueError):
    """The app secret or the field encryption key is not configured."""


def _app_key() -> bytes:
    key = get_settings().app_secret_key.get_secret_value().encode()
    if len(key) < 32:
        raise ConfirmationKeyMissing("Confirmation key is not configured")
    return key


def _encryption_key() -> str:
    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise ConfirmationKeyMissing("Field encryption key is not configured")
    return key


def canonical_plan(plan: dict[str, Any]) -> tuple[str, str]:
    encoded = json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return encoded, hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def code_hash(code: str) -> str:
    return hmac.new(_app_key(), f"browser-code:{code.upper()}".encode(), hashlib.sha256).hexdigest()


def _confirmation_hash(
    confirmation_id: uuid.UUID,
    user_id: uuid.UUID,
    platform: str,
    platform_user_id: int,
    payload_hash: str,
) -> str:
    value = f"browser:{confirmation_id}:{user_id}:{platform}:{platform_user_id}:{payload_hash}"
    return hmac.new(_app_key(), value.encode(), hashlib.sha256).hexdigest()


def plan_metadata(plan: dict[str, Any]) -> dict[str, Any]:
    """What may be logged about a plan: never the typed values."""
    steps = plan.get("steps") or []
    return {
        "host": urlsplit(str(plan.get("url", ""))).hostname or "unknown",
        "actions": [str(step.get("action")) for step in steps],
        "step_count": len(steps),
        "submits": any(step.get("action") in SUBMITTING_ACTIONS for step in steps),
    }


def new_confirmation(
    *, user_id: uuid.UUID, platform: str, platform_user_id: int, plan: dict[str, Any]
) -> tuple[BrowserActionConfirmation, str]:
    """Build a pending row and return it with the plain one-time code for the user."""
    encoded, payload_hash = canonical_plan(plan)
    meta = plan_metadata(plan)
    confirmation_id = uuid.uuid4()
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    row = BrowserActionConfirmation(
        id=confirmation_id,
        code_hash=code_hash(code),
        confirmation_hash=_confirmation_hash(
            confirmation_id, user_id, platform, platform_user_id, payload_hash
        ),
        payload_hash=payload_hash,
        payload_enc=encrypt_field(encoded, _encryption_key()),
        user_id=user_id,
        platform=platform,
        platform_user_id=platform_user_id,
        host=meta["host"][:253],
        step_count=meta["step_count"],
        submits=meta["submits"],
        status="pending",
        expires_at=datetime.now(UTC) + CONFIRMATION_TTL,
    )
    return row, code


def stored_plan(row: BrowserActionConfirmation) -> dict[str, Any]:
    """Decrypt the stored plan and check it is exactly what the user was shown."""
    expected = _confirmation_hash(
        row.id, row.user_id, row.platform, row.platform_user_id, row.payload_hash
    )
    if not hmac.compare_digest(expected, row.confirmation_hash):
        raise ValueError("confirmation_hash_mismatch")
    encoded = decrypt_field(row.payload_enc, _encryption_key())
    plan = json.loads(encoded)
    again, digest = canonical_plan(plan)
    if again != encoded or not hmac.compare_digest(digest, row.payload_hash):
        raise ValueError("payload_hash_mismatch")
    return plan
