"""Read Gmail messages and apply configured leave policy with HR verification fallback."""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any

import httpx
from dotenv import load_dotenv
from sqlalchemy import or_, select

from apps.core.app.config import get_settings
from apps.core.app.db import SessionLocal
from apps.core.app.logging import configure_logging
from apps.core.app.models.email import EmailMessage, VerificationItem
from apps.core.app.models.hr import Employee, LeaveBalance, LeaveRequest, User
from apps.core.app.security.crypto import encrypt_field
from apps.core.app.services import gmail_client
from apps.core.app.services.audit import append_audit
from apps.core.app.services.leave_calendar import count_workdays
from apps.core.app.services.tool_configuration import (
    get_gmail_watcher_config,
    get_leave_auto_approval_config,
    get_leave_calendar_config,
)
from apps.workers.heartbeats import heartbeat_loop

load_dotenv(override=False)
logger = logging.getLogger("officepilot.gmail")
GMAIL_API = "https://gmail.googleapis.com/gmail/v1"
LEAVE_TERMS = (
    "xin nghỉ",
    "xin phép nghỉ",
    "nghỉ phép",
    "nghỉ bệnh",
    "nghỉ ốm",
    "nghỉ việc",
    "nghỉ từ ngày",
    "nghỉ ngày",
    "nghỉ chiều",
    "nghỉ sáng",
    "off",
    "day off",
    "leave",
)
CHANGE_TERMS = ("đổi ngày", "điều chỉnh", "thay đổi", "dời ngày", "reschedule", "change my leave")
CANCEL_TERMS = ("hủy nghỉ", "huỷ nghỉ", "hủy đơn", "huỷ đơn", "cancel leave", "cancel my leave")
EMPLOYEE_CODE_PATTERN = re.compile(
    r"(?im)^\s*(?:mã nhân viên|employee(?:_code)?)\s*[:：]\s*([A-Z0-9_-]{2,40})\s*$"
)
DATE_PATTERN = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})\b")


def _decode_body(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _extract_text(payload: dict[str, Any]) -> str:
    mime = payload.get("mimeType", "")
    if mime == "text/plain" and payload.get("body", {}).get("data"):
        return _decode_body(payload["body"]["data"])
    parts = payload.get("parts", [])
    return "\n".join(_extract_text(part) for part in parts if isinstance(part, dict))


def _headers(payload: dict[str, Any]) -> dict[str, str]:
    return {
        str(item.get("name", "")).casefold(): str(item.get("value", ""))
        for item in payload.get("headers", [])
    }


def _normalize_email_text(value: str) -> str:
    folded = unicodedata.normalize("NFD", value.casefold().replace("đ", "d"))
    return "".join(char for char in folded if not unicodedata.combining(char))


def _is_probable_leave(subject: str, body: str, headers: dict[str, str]) -> bool:
    auto_submitted = headers.get("auto-submitted", "no").casefold() != "no"
    bulk_mail = bool(headers.get("list-unsubscribe")) or (
        headers.get("precedence", "").casefold() == "bulk"
    )
    if auto_submitted or bulk_mail:
        return False

    text = _normalize_email_text(f"{subject}\n{body}")
    terms = (_normalize_email_text(term) for term in LEAVE_TERMS + CHANGE_TERMS + CANCEL_TERMS)
    return any(
        re.search(rf"\b{re.escape(term)}\b", text) is not None
        if term in {"off", "leave", "day off"}
        else term in text
        for term in terms
    )


async def _access_token(http: httpx.AsyncClient) -> str:
    return await gmail_client.access_token(http)


def _parse_request(body: str):
    from datetime import date

    employee_match = EMPLOYEE_CODE_PATTERN.search(body)
    dates = DATE_PATTERN.findall(body)
    if employee_match is None or len(dates) != 2:
        return None
    parsed = []
    for value in dates:
        try:
            parsed.append(
                date.fromisoformat(value)
                if "-" in value
                else datetime.strptime(value, "%d/%m/%Y").date()
            )
        except ValueError:
            return None
    start, end = parsed
    if end < start or start.year != end.year:
        return None
    return employee_match.group(1).upper(), start, end


def proposed_leave(body: str) -> dict[str, str] | None:
    """Employee code and dates read by the strict parser, offered to HR as a prefill."""
    parsed = _parse_request(body)
    if parsed is None:
        return None
    employee_code, start, end = parsed
    return {
        "employee_code": employee_code,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "start_session": "full",
        "end_session": "full",
    }


def _workdays(start, end, calendar=None) -> float:
    weekdays = set(calendar["working_days"]) if calendar else None
    holiday_dates = (
        {datetime.fromisoformat(value).date() for value in calendar["holidays"]}
        if calendar
        else None
    )
    return count_workdays(
        start, end, configured_weekdays=weekdays, configured_holidays=holiday_dates
    )


def _change_reason(subject: str, body: str) -> str | None:
    text = _normalize_email_text(f"{subject}\n{body}")
    if any(_normalize_email_text(term) in text for term in CANCEL_TERMS):
        return "LEAVE_CANCELLATION_REQUIRES_HR"
    if any(_normalize_email_text(term) in text for term in CHANGE_TERMS):
        return "LEAVE_CHANGE_REQUIRES_HR"
    return None


async def _find_duplicate(session, parsed, thread_id, received_at):
    if parsed is None:
        return None
    employee_code, start, end = parsed
    employee_id = await session.scalar(
        select(Employee.id).where(Employee.employee_code == employee_code)
    )
    if employee_id is None:
        return None
    within_dedup_window = EmailMessage.received_at >= received_at - timedelta(days=7)
    same_thread = EmailMessage.thread_id == thread_id if thread_id else False
    return await session.scalar(
        select(LeaveRequest.id)
        .join(EmailMessage, EmailMessage.id == LeaveRequest.source_email_id)
        .where(
            LeaveRequest.employee_id == employee_id,
            LeaveRequest.start_date == start,
            LeaveRequest.end_date == end,
            LeaveRequest.status == "approved",
            EmailMessage.received_at <= received_at,
            or_(within_dedup_window, same_thread),
        )
        .limit(1)
    )


async def _auto_approve(
    session, body: str, email_id, subject: str, sender: str, authentication_results: str
) -> bool:
    policy = await get_leave_auto_approval_config(session)
    if not policy["enabled"]:
        return False
    max_days = policy["max_days"]
    parsed = _parse_request(body)
    if max_days < 1 or parsed is None:
        return False
    employee_code, start, end = parsed
    calendar = await get_leave_calendar_config(session)
    days = _workdays(start, end, calendar)
    if days < 1 or days > max_days:
        return False
    employee = await session.scalar(
        select(Employee).where(Employee.employee_code == employee_code).with_for_update()
    )
    if employee is None or employee.status != "active":
        return False
    sender_email = parseaddr(sender)[1].casefold()
    registered_emails = {
        value.casefold() for value in (employee.work_email, employee.personal_email) if value
    }
    if not sender_email or sender_email not in registered_emails:
        return False
    auth_results = authentication_results.casefold()
    dmarc_pass = "dmarc=pass" in auth_results
    sender_auth_pass = "spf=pass" in auth_results and "dkim=pass" in auth_results
    if not dmarc_pass and not sender_auth_pass:
        return False
    balance = await session.scalar(
        select(LeaveBalance)
        .where(LeaveBalance.employee_id == employee.id, LeaveBalance.year == start.year)
        .with_for_update()
    )
    if balance is None or balance.remaining_days < days:
        return False
    overlap = await session.scalar(
        select(LeaveRequest.id)
        .where(
            LeaveRequest.employee_id == employee.id,
            LeaveRequest.status == "approved",
            LeaveRequest.start_date <= end,
            LeaveRequest.end_date >= start,
        )
        .limit(1)
    )
    if overlap:
        return False
    balance.used_days += days
    balance.remaining_days -= days
    request = LeaveRequest(
        employee_id=employee.id,
        start_date=start,
        end_date=end,
        start_session="full",
        end_session="full",
        days=days,
        reason=subject[:500],
        status="approved",
        source_email_id=email_id,
        created_by="system:gmail",
    )
    session.add(request)
    await session.flush()
    await append_audit(
        session,
        action="leave_auto_approved",
        object_type="leave_request",
        object_id=str(request.id),
        metadata={
            "employee_id": str(employee.id),
            "days": days,
            "policy_max_days": max_days,
            "source_email_id": str(email_id),
        },
        ip_or_channel="gmail_auto_approval",
    )
    return True


async def notify_pending_leave_requests() -> int:
    """Send approved leave outcomes through the employee Telegram bot with bounded retries."""
    token = os.getenv("TELEGRAM_EMP_BOT_TOKEN", "").strip()
    now = datetime.now(UTC)
    delivered = 0
    async with SessionLocal() as session:
        rows = (
            await session.execute(
                select(LeaveRequest, Employee, User.telegram_user_id, User.is_active)
                .join(Employee, Employee.id == LeaveRequest.employee_id)
                .outerjoin(User, User.employee_id == Employee.id)
                .where(
                    LeaveRequest.status.in_(("approved", "cancelled")),
                    LeaveRequest.notification_status == "pending",
                    LeaveRequest.notification_attempts < 3,
                    or_(
                        LeaveRequest.notification_next_attempt_at.is_(None),
                        LeaveRequest.notification_next_attempt_at <= now,
                    ),
                )
                .order_by(LeaveRequest.start_date, LeaveRequest.id)
                .limit(100)
                .with_for_update(skip_locked=True, of=LeaveRequest)
            )
        ).all()
        for request, employee, telegram_user_id, user_is_active in rows:
            if (
                employee.status != "active"
                or telegram_user_id is None
                or not user_is_active
                or not token
            ):
                request.notification_status = "manual"
                await append_audit(
                    session,
                    action="leave_notification_requires_manual_delivery",
                    object_type="leave_request",
                    object_id=str(request.id),
                    metadata={"employee_id": str(employee.id)},
                    ip_or_channel="gmail_notification_worker",
                )
                await session.commit()
                continue
            request.notification_attempts += 1
            if request.status == "cancelled":
                text = (
                    f"Đơn nghỉ từ {request.start_date:%d/%m/%Y} đến "
                    f"{request.end_date:%d/%m/%Y} đã được hủy "
                    f"({request.days:g} ngày phép đã hoàn). "
                    f"Mã: LV-{request.id.hex[:8].upper()}. Nếu thông tin chưa đúng, hãy liên hệ HR."
                )
            else:
                text = (
                    f"Đã ghi nhận nghỉ từ {request.start_date:%d/%m/%Y} "
                    f"đến {request.end_date:%d/%m/%Y} ({request.days:g} ngày). "
                    f"Mã: LV-{request.id.hex[:8].upper()}. Nếu thông tin chưa đúng, "
                    "hãy liên hệ HR để được hỗ trợ."
                )
            try:
                async with httpx.AsyncClient(timeout=15) as http:
                    response = await http.post(
                        f"https://api.telegram.org/bot{token}/sendMessage",
                        json={"chat_id": telegram_user_id, "text": text},
                    )
                    response.raise_for_status()
                    if not response.json().get("ok"):
                        raise RuntimeError("Telegram did not accept the notification")
                request.notified_at = datetime.now(UTC)
                request.notification_status = "sent"
                request.notification_next_attempt_at = None
                delivered += 1
                await append_audit(
                    session,
                    action="leave_notification_sent",
                    object_type="leave_request",
                    object_id=str(request.id),
                    metadata={
                        "employee_id": str(employee.id),
                        "attempt": request.notification_attempts,
                    },
                    ip_or_channel="gmail_notification_worker",
                )
            except (httpx.HTTPError, ValueError, RuntimeError):
                if request.notification_attempts >= 3:
                    request.notification_status = "failed"
                    request.notification_next_attempt_at = None
                else:
                    delay_minutes = 5 ** (request.notification_attempts - 1)
                    request.notification_next_attempt_at = now + timedelta(minutes=delay_minutes)
                await append_audit(
                    session,
                    action="leave_notification_failed",
                    object_type="leave_request",
                    object_id=str(request.id),
                    metadata={
                        "attempt": request.notification_attempts,
                        "final": request.notification_status == "failed",
                    },
                    ip_or_channel="gmail_notification_worker",
                )
            await session.commit()
    return delivered


async def notify_rejected_chat_submissions() -> int:
    """Tell employees when HR rejects a leave request they submitted through chat."""
    token = os.getenv("TELEGRAM_EMP_BOT_TOKEN", "").strip()
    delivered = 0
    async with SessionLocal() as session:
        rows = (
            await session.execute(
                select(VerificationItem, User)
                .join(User, User.id == VerificationItem.requester_user_id)
                .where(
                    VerificationItem.source == "chat",
                    VerificationItem.status == "rejected",
                    VerificationItem.payload["decision_notification"].astext == "pending",
                )
                .limit(100)
                .with_for_update(skip_locked=True, of=VerificationItem)
            )
        ).all()
        for item, user in rows:
            payload = dict(item.payload)
            if not token or user.telegram_user_id is None or not user.is_active:
                payload["decision_notification"] = "manual"
                item.payload = payload
                await session.commit()
                continue
            payload["decision_notification_attempts"] = (
                int(payload.get("decision_notification_attempts", 0)) + 1
            )
            note = payload.get("decision_note") or "HR không ghi lý do."
            text = (
                f"HR chưa chấp nhận yêu cầu nghỉ từ {payload['start_date']} đến "
                f"{payload['end_date']}. Lý do: {note} Nếu cần, hãy gửi lại yêu cầu hoặc "
                "liên hệ HR."
            )
            try:
                async with httpx.AsyncClient(timeout=15) as http:
                    response = await http.post(
                        f"https://api.telegram.org/bot{token}/sendMessage",
                        json={"chat_id": user.telegram_user_id, "text": text},
                    )
                    response.raise_for_status()
                    if not response.json().get("ok"):
                        raise RuntimeError("Telegram did not accept the notification")
                payload["decision_notification"] = "sent"
                delivered += 1
            except (httpx.HTTPError, ValueError, RuntimeError):
                if payload["decision_notification_attempts"] >= 3:
                    payload["decision_notification"] = "failed"
            item.payload = payload
            await append_audit(
                session,
                action="leave_submission_rejection_notification",
                object_type="verification_item",
                object_id=str(item.id),
                metadata={
                    "status": payload["decision_notification"],
                    "attempt": payload["decision_notification_attempts"],
                },
                ip_or_channel="gmail_notification_worker",
            )
            await session.commit()
    return delivered


async def _store_message(
    session,
    key: str,
    *,
    gmail_id: str,
    thread_id: str | None,
    from_address: str,
    subject: str,
    received_at: datetime,
    body: str,
    header_map: dict[str, str],
) -> None:
    """Store one message and queue it for HR; shared by the API and Chrome paths."""
    probable_leave = _is_probable_leave(subject, body, header_map)
    row = EmailMessage(
        gmail_message_id=gmail_id,
        thread_id=thread_id,
        from_address=from_address,
        subject=subject,
        received_at=received_at,
        body_text=encrypt_field(body if probable_leave else "", key),
        classification="leave_request" if probable_leave else "other",
        process_status="needs_verification" if probable_leave else "stored",
        parse_result={},
    )
    session.add(row)
    await session.flush()
    if probable_leave:
        intent_reason = _change_reason(subject, body)
        duplicate_id = None
        approved = False
        if intent_reason is None:
            duplicate_id = await _find_duplicate(
                session, _parse_request(body), row.thread_id, row.received_at
            )
        if duplicate_id is not None:
            row.process_status = "duplicate"
            row.parse_result = {"duplicate_of": str(duplicate_id)}
            await append_audit(
                session,
                action="leave_email_duplicate_skipped",
                object_type="email_message",
                object_id=str(row.id),
                metadata={"duplicate_leave_request_id": str(duplicate_id)},
                ip_or_channel="gmail_watcher",
            )
        else:
            if intent_reason is None:
                approved = await _auto_approve(
                    session,
                    body,
                    row.id,
                    subject,
                    from_address,
                    header_map.get("authentication-results", ""),
                )
        if duplicate_id is None and approved:
            row.process_status = "auto_approved"
            row.parse_result = {"auto_approved": True}
        elif duplicate_id is None:
            item_payload: dict[str, object] = {
                "subject": subject,
                "from_address": from_address,
            }
            proposed = proposed_leave(body) if intent_reason is None else None
            if proposed:
                # A prefill for HR to check against the email; never applied alone.
                item_payload["proposed"] = proposed
            session.add(
                VerificationItem(
                    item_type="leave_email",
                    ref_id=row.id,
                    reason_code=intent_reason or "leave_email_requires_hr_review",
                    payload=item_payload,
                    status="open",
                )
            )


async def poll_browser_once(key: str, watcher_config: dict[str, Any]) -> int:
    """Read Gmail in the HR person's signed-in Chrome through the Desktop Agent.

    The page gives no Authentication-Results, so these messages never pass the
    automatic-approval gate and always wait for HR.
    """
    request: dict[str, Any] = {"query": watcher_config["query"], "max_messages": 20}
    if watcher_config.get("browser_account"):
        request["account"] = watcher_config["browser_account"]
    data = await gmail_client.desktop_gmail("/gmail/fetch", request)
    inserted = 0
    async with SessionLocal() as session:
        for item in data.get("messages") or []:
            if not isinstance(item, dict):
                continue
            gmail_id = str(item.get("message_id") or "")[:128]
            if not re.fullmatch(r"[A-Za-z0-9_-]{6,128}", gmail_id) or await session.scalar(
                select(EmailMessage.id).where(EmailMessage.gmail_message_id == gmail_id)
            ):
                continue
            thread_id = str(item.get("thread_id") or "")[:128] or None
            await _store_message(
                session,
                key,
                gmail_id=gmail_id,
                thread_id=thread_id,
                from_address=str(item.get("from_address") or "unknown")[:320],
                subject=str(item.get("subject") or "(không có tiêu đề)")[:1000],
                received_at=datetime.now(UTC),  # when HR's Gmail showed it
                body=str(item.get("body") or "")[:100_000],
                header_map={},
            )
            inserted += 1
        await session.commit()
    return inserted


async def poll_once() -> int:
    settings = get_settings()
    key = settings.field_encryption_key.get_secret_value()
    if not key:
        raise RuntimeError("FIELD_ENCRYPTION_KEY is required before storing Gmail content")
    async with SessionLocal() as config_session:
        watcher_config = await get_gmail_watcher_config(config_session)
    if watcher_config["backend"] == "browser":
        return await poll_browser_once(key, watcher_config)
    async with httpx.AsyncClient(timeout=30) as http:
        token = await _access_token(http)
        mailbox = watcher_config["mailbox"]
        query = watcher_config["query"]
        headers = {"Authorization": f"Bearer {token}"}
        response = await http.get(
            f"{GMAIL_API}/users/{mailbox}/messages",
            headers=headers,
            params={"q": query, "maxResults": 50},
        )
        response.raise_for_status()
        messages = response.json().get("messages", [])
        inserted = 0
        async with SessionLocal() as session:
            for summary in messages:
                gmail_id = str(summary.get("id", ""))
                if not gmail_id or await session.scalar(
                    select(EmailMessage.id).where(EmailMessage.gmail_message_id == gmail_id)
                ):
                    continue
                detail = await http.get(
                    f"{GMAIL_API}/users/{mailbox}/messages/{gmail_id}",
                    headers=headers,
                    params={"format": "full"},
                )
                detail.raise_for_status()
                data = detail.json()
                payload = data.get("payload", {})
                header_map = _headers(payload)
                body = _extract_text(payload)[:100_000]
                subject = header_map.get("subject", "(không có tiêu đề)")[:1000]
                from_address = header_map.get("from", "unknown")[:320]
                timestamp = int(data.get("internalDate", "0")) / 1000
                received_at = datetime.fromtimestamp(timestamp, UTC)
                try:
                    date_header = header_map.get("date")
                    if date_header:
                        received_at = parsedate_to_datetime(date_header).astimezone(UTC)
                except (TypeError, ValueError, OverflowError):
                    pass
                await _store_message(
                    session,
                    key,
                    gmail_id=gmail_id,
                    thread_id=data.get("threadId"),
                    from_address=from_address,
                    subject=subject,
                    received_at=received_at,
                    body=body,
                    header_map=header_map,
                )
                inserted += 1
            await session.commit()
        return inserted


async def run() -> None:
    configure_logging()
    logger.info("Gmail watcher started; automatic leave approval is opt-in and policy-limited")
    heartbeat = asyncio.create_task(heartbeat_loop("gmail_watcher"))
    try:
        while True:
            try:
                count = await poll_once()
                logger.info("Gmail watcher stored %s new messages", count)
            except Exception:
                logger.exception("Gmail polling failed")
            try:
                sent = await notify_pending_leave_requests()
                sent += await notify_rejected_chat_submissions()
                if sent:
                    logger.info("Sent %s leave notifications", sent)
            except Exception:
                logger.exception("Leave notification processing failed")
            async with SessionLocal() as config_session:
                interval = (await get_gmail_watcher_config(config_session))["poll_seconds"]
            await asyncio.sleep(interval)
    finally:
        heartbeat.cancel()


if __name__ == "__main__":
    asyncio.run(run())
