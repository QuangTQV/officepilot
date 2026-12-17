"""Hand a chat the assistant cannot resolve to HR, with its context.

The assistant only drafts a handoff. It reaches HR after the sender confirms the
stored payload with a one-time code. The conversation attached is the recorded
user/assistant text, not text the model writes, so it cannot be rewritten.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.models.assistant import HANDOFF_CATEGORIES, HrHandoff
from apps.core.app.models.hr import Employee, User
from apps.core.app.rbac.authorize import ResourceContext, authorize
from apps.core.app.security.crypto import decrypt_field, encrypt_field
from apps.core.app.services.audit import append_audit
from apps.core.app.services.confirmation_messages import processed_message

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
HANDOFF_TTL = timedelta(minutes=15)
REQUEST_PERMISSION = "hr.handoff.request"
MANAGE_PERMISSION = "hr.handoff.manage"
MAX_ACTIVE_PER_USER = 3
MAX_SUMMARY_CHARS = 1000
MAX_REPLY_CHARS = 2000
CATEGORY_LABELS = {
    "leave": "Nghỉ phép",
    "policy": "Chính sách, quy chế",
    "payroll": "Lương, thuế, bảo hiểm",
    "contract": "Hợp đồng",
    "personal_info": "Thông tin cá nhân",
    "complaint": "Khiếu nại, góp ý",
    "other": "Khác",
}
STATUS_LABELS = {
    "open": "Chờ HR nhận",
    "in_progress": "HR đang xử lý",
    "resolved": "Đã trả lời",
}


class HandoffError(ValueError):
    """A problem the sender can act on; the message is safe to show them."""


class HandoffNotFound(LookupError):
    pass


def _app_key() -> bytes:
    key = get_settings().app_secret_key.get_secret_value().encode()
    if len(key) < 32:
        raise HandoffError("Hệ thống chưa cấu hình khóa xác nhận.")
    return key


def _field_key() -> str:
    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise HandoffError("Hệ thống chưa cấu hình khóa mã hóa.")
    return key


def code_hash(code: str) -> str:
    return hmac.new(_app_key(), f"handoff-code:{code.upper()}".encode(), hashlib.sha256).hexdigest()


def payload_hash(item: HrHandoff) -> str:
    material = json.dumps(
        {
            "id": str(item.id),
            "requester_user_id": str(item.requester_user_id),
            "employee_id": str(item.employee_id) if item.employee_id else None,
            "platform": item.platform,
            "platform_user_id": item.platform_user_id,
            "category": item.category,
            "summary_enc": item.summary_enc,
            "transcript_enc": item.transcript_enc,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hmac.new(_app_key(), material.encode(), hashlib.sha256).hexdigest()


def _clean(text: str | None, limit: int) -> str:
    return " ".join((text or "").split())[:limit]


async def prepare_handoff(
    session: AsyncSession,
    user: User,
    *,
    category: str,
    summary: str,
    conversation: list[dict[str, str]],
    platform: str,
    platform_user_id: int,
) -> dict[str, Any]:
    if platform not in {"telegram", "discord"} or not platform_user_id:
        raise HandoffError("Chỉ chuyển được yêu cầu từ tài khoản chat đã liên kết.")
    expected = user.telegram_user_id if platform == "telegram" else user.discord_user_id
    if expected != platform_user_id:
        raise HandoffError("Tài khoản chat không khớp với người gửi.")
    if category not in HANDOFF_CATEGORIES:
        category = "other"
    clean_summary = _clean(summary, MAX_SUMMARY_CHARS)
    if len(clean_summary) < 10:
        raise HandoffError("Cần tóm tắt rõ vấn đề trước khi chuyển cho HR.")
    employee = await session.get(Employee, user.employee_id) if user.employee_id else None
    decision = await authorize(session, user, REQUEST_PERMISSION, channel="agent_tool")
    if not decision.allowed:
        raise HandoffError("Bạn không có quyền gửi yêu cầu cho HR qua trợ lý.")

    now = datetime.now(UTC)
    active = await session.scalar(
        select(func.count())
        .select_from(HrHandoff)
        .where(
            HrHandoff.requester_user_id == user.id,
            (HrHandoff.status.in_(("open", "in_progress")))
            | ((HrHandoff.status == "awaiting_confirmation") & (HrHandoff.expires_at > now)),
        )
    )
    if (active or 0) >= MAX_ACTIVE_PER_USER:
        raise HandoffError(
            f"Bạn đang có {MAX_ACTIVE_PER_USER} yêu cầu chờ HR. Hãy đợi HR trả lời trước."
        )

    key = _field_key()
    transcript = [
        {"role": t["role"], "text": str(t["text"])[:2000]}
        for t in conversation
        if t.get("role") in {"user", "assistant"} and t.get("text")
    ]
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    item = HrHandoff(
        id=uuid.uuid4(),
        requester_user_id=user.id,
        employee_id=employee.id if employee else None,
        platform=platform,
        platform_user_id=platform_user_id,
        category=category,
        summary_enc=encrypt_field(clean_summary, key),
        transcript_enc=encrypt_field(json.dumps(transcript, ensure_ascii=False), key),
        payload_hash="",
        status="awaiting_confirmation",
        confirmation_code_hash=code_hash(code),
        expires_at=now + HANDOFF_TTL,
        notify_status="none",
        notify_attempts=0,
    )
    item.payload_hash = payload_hash(item)
    session.add(item)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="hr_handoff_prepared",
        object_type="hr_handoff",
        object_id=str(item.id),
        metadata={"category": category, "turns": len(transcript)},
        ip_or_channel=f"{platform}_gateway",
    )
    return {
        "code": code,
        "category": category,
        "category_label": CATEGORY_LABELS[category],
        "expires_in_minutes": int(HANDOFF_TTL.total_seconds() // 60),
    }


async def confirm_handoff(
    session: AsyncSession, user: User, platform: str, platform_user_id: int, code: str
) -> HrHandoff:
    item = await session.scalar(
        select(HrHandoff)
        .where(
            HrHandoff.confirmation_code_hash == code_hash(code),
            HrHandoff.requester_user_id == user.id,
        )
        .with_for_update()
    )
    if item is None or item.platform != platform or item.platform_user_id != platform_user_id:
        raise HandoffNotFound
    if item.status != "awaiting_confirmation":
        raise HandoffError(processed_message(item.status))
    now = datetime.now(UTC)
    if item.expires_at is None or item.expires_at <= now:
        item.status = "expired"
        item.confirmation_code_hash = None
        raise HandoffError("Mã xác nhận đã hết hạn. Hãy nhờ trợ lý chuyển lại cho HR.")
    if not hmac.compare_digest(payload_hash(item), item.payload_hash):
        item.status = "expired"
        item.confirmation_code_hash = None
        raise HandoffError("Dữ liệu yêu cầu không còn hợp lệ. Hãy nhờ trợ lý chuyển lại.")
    decision = await authorize(session, user, REQUEST_PERMISSION, channel="hr_handoff_confirmation")
    if not decision.allowed:
        raise HandoffError("Bạn không còn quyền gửi yêu cầu cho HR qua trợ lý.")
    item.status = "open"
    item.confirmation_code_hash = None
    item.expires_at = None
    item.confirmed_at = now
    item.updated_at = now
    await append_audit(
        session,
        actor_user_id=user.id,
        action="hr_handoff_confirmed",
        object_type="hr_handoff",
        object_id=str(item.id),
        metadata={"category": item.category},
        ip_or_channel=f"{platform}_gateway",
    )
    return item


async def can_manage(session: AsyncSession, user: User, item: HrHandoff) -> bool:
    """Scope-aware: department-scoped managers only see handoffs of their departments."""
    employee = await session.get(Employee, item.employee_id) if item.employee_id else None
    context = (
        ResourceContext(employee_id=employee.id, department_id=employee.department_id)
        if employee
        else None
    )
    decision = await authorize(session, user, MANAGE_PERMISSION, context, channel="dashboard")
    return decision.allowed


def read_summary(item: HrHandoff) -> str:
    return decrypt_field(item.summary_enc, _field_key())


def read_transcript(item: HrHandoff) -> list[dict[str, str]]:
    return json.loads(decrypt_field(item.transcript_enc, _field_key()))


def read_resolution(item: HrHandoff) -> str:
    return decrypt_field(item.resolution_enc, _field_key()) if item.resolution_enc else ""


async def claim_handoff(session: AsyncSession, user: User, item: HrHandoff) -> None:
    if item.status not in {"open", "in_progress"}:
        raise HandoffError("Yêu cầu không còn mở.")
    item.status = "in_progress"
    item.assigned_to = user.id
    item.updated_at = datetime.now(UTC)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="hr_handoff_claimed",
        object_type="hr_handoff",
        object_id=str(item.id),
        ip_or_channel="dashboard",
    )


async def resolve_handoff(
    session: AsyncSession, user: User, item: HrHandoff, reply: str, *, notify: bool = True
) -> None:
    clean_reply = (reply or "").strip()[:MAX_REPLY_CHARS]
    if not clean_reply:
        raise HandoffError("Cần nhập nội dung trả lời cho nhân viên.")
    if item.status not in {"open", "in_progress"}:
        raise HandoffError("Yêu cầu không còn mở.")
    now = datetime.now(UTC)
    item.status = "resolved"
    item.resolution_enc = encrypt_field(clean_reply, _field_key())
    item.resolved_by = user.id
    item.resolved_at = now
    item.assigned_to = item.assigned_to or user.id
    item.updated_at = now
    item.notify_status = "pending" if notify else "manual"
    await append_audit(
        session,
        actor_user_id=user.id,
        action="hr_handoff_resolved",
        object_type="hr_handoff",
        object_id=str(item.id),
        metadata={"notify": notify},
        ip_or_channel="dashboard",
    )
