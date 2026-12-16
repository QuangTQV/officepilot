"""Replies from the HR mailbox to the sender of a leave email.

Sending is off unless a Superadmin turns it on (Dashboard Gmail settings, or
``GMAIL_SEND_ENABLED=true`` before any are saved). It goes out through the Gmail API or,
in "browser" mode, through the HR person's signed-in Chrome via the Desktop Agent.
A person with ``email.send`` and ``leave.verify.resolve`` prepares the reply, sees
exactly what will go out, then confirms it once; only the stored, hash-checked text is
sent. The recipient is always the address that sent the original email, in the same
Gmail thread.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.email import EmailMessage, OutgoingEmail, VerificationItem
from apps.core.app.models.hr import User
from apps.core.app.rbac.authorize import authorize
from apps.core.app.security.crypto import decrypt_field, encrypt_field
from apps.core.app.services import gmail_client
from apps.core.app.services.audit import append_audit
from apps.core.app.services.tool_configuration import get_gmail_watcher_config

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/email-replies", tags=["email-replies"])
CONFIRMATION_TTL = timedelta(minutes=10)
REQUIRED_PERMISSIONS = ("email.send", "leave.verify.resolve")
SIGNATURE = "Phòng Nhân sự"


class PrepareReply(BaseModel):
    verification_item_id: uuid.UUID
    body: str = Field(min_length=10, max_length=5000)


class SendReply(BaseModel):
    confirmation_hash: str = Field(min_length=64, max_length=64)


def _app_key() -> bytes:
    key = get_settings().app_secret_key.get_secret_value().encode()
    if len(key) < 32:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa xác nhận")
    return key


def _encryption_key() -> str:
    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa mã hóa")
    return key


def payload_hash(to: str, subject: str, body: str, source_email_id: uuid.UUID) -> str:
    encoded = json.dumps(
        {"to": to, "subject": subject, "body": body, "source": str(source_email_id)},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def confirmation_hash(reply_id: uuid.UUID, user_id: uuid.UUID, digest: str) -> str:
    value = f"email-reply:{reply_id}:{user_id}:{digest}"
    return hmac.new(_app_key(), value.encode(), hashlib.sha256).hexdigest()


def draft_body(reason_code: str, subject: str) -> str:
    """A ready-to-edit reply asking for what HR needs; no model is involved."""
    if reason_code == "LEAVE_CANCELLATION_REQUIRES_HR":
        ask = [
            "- Mã nhân viên",
            "- Khoảng ngày của đơn nghỉ cần hủy (dd/mm/yyyy), nghỉ cả ngày hay nửa ngày",
        ]
    elif reason_code == "LEAVE_CHANGE_REQUIRES_HR":
        ask = [
            "- Mã nhân viên",
            "- Khoảng ngày của đơn nghỉ cũ và khoảng ngày mới (dd/mm/yyyy)",
        ]
    else:
        ask = [
            "- Mã nhân viên",
            "- Ngày bắt đầu và ngày kết thúc cụ thể (dd/mm/yyyy)",
            "- Nghỉ cả ngày hay nửa ngày (sáng/chiều)",
        ]
    title = " ".join((subject or "").split())[:200]
    return "\n".join(
        [
            "Chào anh/chị,",
            "",
            f"HR đã nhận email “{title}”. Để xử lý yêu cầu, anh/chị vui lòng trả lời email "
            "này kèm các thông tin sau:",
            *ask,
            "",
            "Cảm ơn anh/chị.",
            SIGNATURE,
        ]
    )


async def _require_send_permission(session: AsyncSession, user: User) -> None:
    for code in REQUIRED_PERMISSIONS:
        if not (await authorize(session, user, code, channel="dashboard")).allowed:
            await session.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền gửi email")


async def _gmail_config(session: AsyncSession) -> dict[str, Any]:
    return await get_gmail_watcher_config(session)


async def _require_enabled(session: AsyncSession) -> dict[str, Any]:
    config = await _gmail_config(session)
    if not config["send_enabled"]:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Gửi email đang tắt. Superadmin bật trong Vận hành → Gmail.",
        )
    return config


async def _source(
    session: AsyncSession, item_id: uuid.UUID
) -> tuple[VerificationItem, EmailMessage]:
    row = (
        await session.execute(
            select(VerificationItem, EmailMessage)
            .join(EmailMessage, EmailMessage.id == VerificationItem.ref_id)
            .where(VerificationItem.id == item_id, VerificationItem.source == "email")
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy email cần trả lời")
    return row[0], row[1]


def _reply_view(row: OutgoingEmail) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "to_address": row.to_address,
        "subject": row.subject,
        "status": row.status,
        "error": row.error,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "sent_at": row.sent_at.isoformat() if row.sent_at else None,
    }


@router.get("/status")
async def reply_status(
    user: User = Depends(get_current_user), session: AsyncSession = Depends(get_db)
) -> dict[str, bool]:
    allowed = True
    for code in REQUIRED_PERMISSIONS:
        allowed = allowed and (await authorize(session, user, code, channel="dashboard")).allowed
    config = await _gmail_config(session)
    await session.commit()
    return {"enabled": config["send_enabled"], "can_send": allowed, "backend": config["backend"]}


@router.get("/draft")
async def reply_draft(
    verification_item_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _require_send_permission(session, user)
    item, email = await _source(session, verification_item_id)
    to = gmail_client.address_only(email.from_address)
    history = (
        await session.scalars(
            select(OutgoingEmail)
            .where(OutgoingEmail.source_email_id == email.id)
            .order_by(OutgoingEmail.created_at.desc())
            .limit(20)
        )
    ).all()
    config = await _gmail_config(session)
    await session.commit()
    return {
        "to_address": to,
        "subject": gmail_client.reply_subject(email.subject),
        "body": draft_body(item.reason_code, email.subject),
        "enabled": config["send_enabled"],
        "backend": config["backend"],
        "history": [_reply_view(row) for row in history],
    }


@router.post("/prepare")
async def prepare_reply(
    payload: PrepareReply,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _require_enabled(session)
    await _require_send_permission(session, user)
    item, email = await _source(session, payload.verification_item_id)
    to = gmail_client.address_only(email.from_address)
    if to is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Địa chỉ người gửi email gốc không hợp lệ"
        )
    subject = gmail_client.reply_subject(email.subject)
    body = payload.body.strip()
    digest = payload_hash(to, subject, body, email.id)
    row = OutgoingEmail(
        id=uuid.uuid4(),
        source_email_id=email.id,
        verification_item_id=item.id,
        created_by=user.id,
        to_address=to,
        subject=subject,
        body_enc=encrypt_field(body, _encryption_key()),
        payload_hash=digest,
        status="pending",
        expires_at=datetime.now(UTC) + CONFIRMATION_TTL,
    )
    session.add(row)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="email_reply_prepared",
        object_type="outgoing_email",
        object_id=str(row.id),
        metadata={
            "source_email_id": str(email.id),
            "recipient_domain": to.split("@")[1],
            "body_chars": len(body),
            "payload_hash": digest,
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "id": str(row.id),
        "confirmation_hash": confirmation_hash(row.id, user.id, digest),
        "to_address": to,
        "subject": subject,
        "body": body,
        "expires_at": row.expires_at.isoformat(),
    }


@router.post("/{reply_id}/send")
async def send_reply(
    reply_id: uuid.UUID,
    payload: SendReply,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    config = await _require_enabled(session)
    row = await session.scalar(
        select(OutgoingEmail).where(OutgoingEmail.id == reply_id).with_for_update()
    )
    if row is None or row.created_by != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy email chờ gửi")
    await _require_send_permission(session, user)
    if row.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Email này đã được xử lý")
    if row.expires_at <= datetime.now(UTC):
        row.status = "expired"
        await session.commit()
        raise HTTPException(status.HTTP_410_GONE, "Bản xem trước đã hết hạn; hãy soạn lại")
    if not hmac.compare_digest(
        confirmation_hash(row.id, user.id, row.payload_hash), payload.confirmation_hash
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Mã xác nhận không khớp với email đã lưu")
    email = await session.get(EmailMessage, row.source_email_id)
    body = decrypt_field(row.body_enc, _encryption_key())
    if email is None or not hmac.compare_digest(
        payload_hash(row.to_address, row.subject, body, row.source_email_id), row.payload_hash
    ):
        row.status = "failed"
        row.error = "payload_integrity"
        await session.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "Nội dung đã lưu không còn hợp lệ")
    row.status = "sending"
    row.confirmed_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="email_reply_confirmed",
        object_type="outgoing_email",
        object_id=str(row.id),
        metadata={"payload_hash": row.payload_hash},
        ip_or_channel="dashboard",
    )
    await session.commit()

    if config["backend"] == "browser":
        error, gmail_id = await _send_in_chrome(row, email, body, config)
    else:
        error, gmail_id = await _send_with_api(row, email, body)

    row.status = "failed" if error else "sent"
    row.error = error
    row.gmail_message_id = gmail_id or None
    row.sent_at = None if error else datetime.now(UTC)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="email_reply_failed" if error else "email_reply_sent",
        object_type="outgoing_email",
        object_id=str(row.id),
        metadata={
            "source_email_id": str(row.source_email_id),
            "recipient_domain": row.to_address.split("@")[1],
            "error": error,
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    if error:
        logger.warning("Email reply %s failed: %s", row.id, error)
        detail = {
            "gmail_not_configured": "Chưa cấu hình Google OAuth cho hòm thư HR.",
            "unknown_outcome_timeout": (
                "Gmail không phản hồi kịp; hãy kiểm tra thư mục Đã gửi trước khi gửi lại."
            ),
            "gmail_http_403": "Token Google chưa có quyền gửi (gmail.send).",
            "browser_recipient_mismatch": (
                "Người nhận trong Gmail không khớp người gửi email gốc; hệ thống đã dừng, chưa gửi."
            ),
            "browser_not_signed_in": "Chrome trên máy HR chưa đăng nhập Gmail.",
            "browser_thread_missing": "Email gốc thiếu mã luồng Gmail nên không trả lời được.",
            "desktop_agent_not_configured": "Chưa cấu hình Desktop Agent cho máy HR.",
            "desktop_agent_unavailable": "Desktop Agent trên máy HR đang không chạy.",
        }.get(error, "Gmail chưa gửi được email. Vui lòng thử lại sau.")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail)
    return _reply_view(row)


async def _send_with_api(
    row: OutgoingEmail, email: EmailMessage, body: str
) -> tuple[str | None, str]:
    try:
        async with httpx.AsyncClient(timeout=30) as http:
            token = await gmail_client.access_token(http)
            try:
                in_reply_to = await gmail_client.original_message_id(
                    http, token, email.gmail_message_id
                )
            except httpx.HTTPError:
                in_reply_to = None  # still sent in the same thread via threadId
            raw = gmail_client.build_raw_message(
                to=row.to_address,
                subject=row.subject,
                body=body,
                sender=None,
                in_reply_to=in_reply_to,
            )
            return None, await gmail_client.send_message(
                http, token, raw=raw, thread_id=email.thread_id
            )
    except gmail_client.GmailNotConfigured:
        return "gmail_not_configured", ""
    except httpx.TimeoutException:
        return "unknown_outcome_timeout", ""
    except httpx.HTTPStatusError as exc:
        return f"gmail_http_{exc.response.status_code}", ""
    except (httpx.HTTPError, ValueError, KeyError):
        return "gmail_unavailable", ""


async def _send_in_chrome(
    row: OutgoingEmail, email: EmailMessage, body: str, config: dict[str, Any]
) -> tuple[str | None, str]:
    """Reply in the thread through the Desktop Agent; it refuses other recipients."""
    if not email.thread_id:
        return "browser_thread_missing", ""
    request: dict[str, Any] = {
        "thread_id": email.thread_id,
        "expected_recipient": row.to_address,
        "body": body,
    }
    if config.get("browser_account"):
        request["account"] = config["browser_account"]
    try:
        await gmail_client.desktop_gmail("/gmail/reply", request)
    except gmail_client.DesktopGmailError as exc:
        codes = {409: "browser_recipient_mismatch", 412: "browser_not_signed_in"}
        return codes.get(exc.status_code or 0, exc.code), ""
    return None, ""
