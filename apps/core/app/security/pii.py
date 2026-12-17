from __future__ import annotations

import hashlib
import hmac
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from apps.core.app.security.crypto import decrypt_field, encrypt_field

CHAT_TIER1_DENIED_FIELDS = frozenset(
    {
        "national_id",
        "national_id_enc",
        "base_salary",
        "base_salary_enc",
        "allowances",
        "allowances_enc",
        "bank_account",
        "bank_account_enc",
        "bank_account_masked",
        "address",
        "address_enc",
        "permanent_address",
        "permanent_address_enc",
        "temporary_address",
        "temporary_address_enc",
        "emergency_contact_phone",
        "emergency_contact_phone_enc",
    }
)
CHAT_DASHBOARD_ONLY_MESSAGE = (
    "Thông tin lương, CCCD, tài khoản ngân hàng và địa chỉ nhà chỉ được xem trên "
    "HR Dashboard nội bộ, không gửi qua Discord hoặc Telegram."
)


def strip_chat_tier1_fields(payload: Any) -> Any:
    if isinstance(payload, dict):
        return {
            k: strip_chat_tier1_fields(v)
            for k, v in payload.items()
            if str(k).casefold() not in CHAT_TIER1_DENIED_FIELDS
        }
    if isinstance(payload, list):
        return [strip_chat_tier1_fields(item) for item in payload]
    return payload


@dataclass(frozen=True, slots=True)
class ProtectedField:
    masked: str
    encrypted: str
    hmac: str


def normalize_search_text(value: str) -> str:
    collapsed = " ".join(value.strip().split())
    replaced = collapsed.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", replaced)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return stripped.casefold()


def normalize_plate(plate: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", plate.strip()).upper()


def mask_full_name(name: str) -> str:
    tokens = [part for part in name.strip().split() if part]
    if not tokens:
        return ""
    masked_tokens: list[str] = []
    for index, token in enumerate(tokens):
        visible = 2 if index == 0 and len(token) >= 4 else 1
        stars = "*" * max(len(token) - visible, 2)
        masked_tokens.append(f"{token[:visible]}{stars}")
    return " ".join(masked_tokens)


def mask_vehicle_plate(plate: str) -> str:
    cleaned = " ".join(plate.strip().upper().split())
    if not cleaned:
        return ""
    alnum_indices = [idx for idx, ch in enumerate(cleaned) if ch.isalnum()]
    if len(alnum_indices) <= 4:
        return "*" * len(cleaned)
    keep = set(alnum_indices[:2] + alnum_indices[-2:])
    return "".join(
        ch if (not ch.isalnum() or idx in keep) else "*" for idx, ch in enumerate(cleaned)
    )


def mask_phone(phone: str) -> str:
    cleaned = phone.strip()
    digits = [idx for idx, ch in enumerate(cleaned) if ch.isdigit()]
    if len(digits) <= 4:
        return "*" * len(cleaned)
    keep = set(digits[:3] + digits[-2:])
    return "".join(
        ch if (not ch.isdigit() or idx in keep) else "*" for idx, ch in enumerate(cleaned)
    )


def mask_email(email: str) -> str:
    cleaned = email.strip().casefold()
    if "@" not in cleaned:
        return "[REDACTED]" if cleaned else ""
    local, domain = cleaned.split("@", 1)
    prefix = local[:1] if local else ""
    return f"{prefix}***@{domain}"


def mask_bank_account(account: str) -> str:
    digits = re.sub(r"\s+", "", account.strip())
    if len(digits) <= 4:
        return "*" * len(digits)
    return "*" * (len(digits) - 4) + digits[-4:]


def blind_index(value: str, key: str | bytes, *, purpose: str) -> str:
    key_bytes = key.encode("utf-8") if isinstance(key, str) else key
    payload = f"{purpose}:{value}".encode()
    return hmac.new(key_bytes, payload, hashlib.sha256).hexdigest()


def protect_full_name(name: str, key: str | bytes) -> ProtectedField:
    cleaned = " ".join(name.strip().split())
    return ProtectedField(
        masked=mask_full_name(cleaned),
        encrypted=encrypt_field(cleaned, key),
        hmac=blind_index(normalize_search_text(cleaned), key, purpose="full_name"),
    )


def protect_vehicle_plate(plate: str, key: str | bytes) -> ProtectedField:
    cleaned = " ".join(plate.strip().upper().split())
    return ProtectedField(
        masked=mask_vehicle_plate(cleaned),
        encrypted=encrypt_field(cleaned, key),
        hmac=blind_index(normalize_plate(cleaned), key, purpose="license_plate"),
    )


def protect_phone(phone: str, key: str | bytes) -> ProtectedField:
    cleaned = phone.strip()
    digits = re.sub(r"[^0-9+]", "", cleaned)
    return ProtectedField(
        masked=mask_phone(cleaned),
        encrypted=encrypt_field(cleaned, key),
        hmac=blind_index(digits, key, purpose="phone"),
    )


def protect_email(email: str, key: str | bytes) -> ProtectedField:
    cleaned = email.strip().casefold()
    return ProtectedField(
        masked=mask_email(cleaned),
        encrypted=encrypt_field(cleaned, key),
        hmac=blind_index(cleaned, key, purpose="personal_email"),
    )


def protect_bank_account(account: str, key: str | bytes) -> ProtectedField:
    cleaned = re.sub(r"\s+", "", account.strip())
    return ProtectedField(
        masked=mask_bank_account(cleaned),
        encrypted=encrypt_field(cleaned, key),
        hmac=blind_index(cleaned, key, purpose="bank_account"),
    )


def reveal_field(encrypted: str | None, fallback: str | None, key: str | bytes) -> str | None:
    if encrypted:
        return decrypt_field(encrypted, key)
    return fallback


def reveal_json_dict(encrypted: str | None, key: str | bytes) -> dict[str, Any]:
    if not encrypted or encrypted == "{}":
        return {}
    raw = decrypt_field(encrypted, key)
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else {}
