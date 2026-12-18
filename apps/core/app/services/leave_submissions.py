"""Employee leave requests submitted through chat.

The agent only drafts a submission. It enters the HR verification queue after the
sender confirms the stored payload with a one-time code; HR then verifies and
creates the approved leave request through the existing verification flow.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.models.email import VerificationItem
from apps.core.app.models.hr import Employee, LeaveBalance, LeaveRequest, User
from apps.core.app.rbac.authorize import ResourceContext, authorize
from apps.core.app.security.crypto import decrypt_field, encrypt_field
from apps.core.app.services.audit import append_audit
from apps.core.app.services.confirmation_messages import processed_message
from apps.core.app.services.leave_calendar import count_workdays, day_slots
from apps.core.app.services.tool_configuration import get_leave_calendar_config

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
SUBMISSION_TTL = timedelta(minutes=15)
SUBMIT_PERMISSION = "leave.request.submit"
CHAT_REASON_CODE = "CHAT_LEAVE_SUBMISSION"
MAX_PAST_DAYS = 30
MAX_FUTURE_DAYS = 366
SESSIONS = {"full", "am", "pm"}
SESSION_LABELS = {"full": "cả ngày", "am": "buổi sáng", "pm": "buổi chiều"}
_HASHED_FIELDS = (
    "employee_id",
    "employee_code",
    "start_date",
    "end_date",
    "start_session",
    "end_session",
    "days",
    "reason_enc",
    "platform",
    "platform_user_id",
)


class LeaveSubmissionError(ValueError):
    """A submission the sender must correct; the message is safe to show them."""


def _app_key() -> bytes:
    key = get_settings().app_secret_key.get_secret_value().encode()
    if len(key) < 32:
        raise LeaveSubmissionError("Hệ thống chưa cấu hình khóa xác nhận.")
    return key


def code_hash(code: str) -> str:
    return hmac.new(_app_key(), f"leave-code:{code.upper()}".encode(), hashlib.sha256).hexdigest()


def payload_hash(item_id: str, payload: dict[str, Any]) -> str:
    material = json.dumps(
        {"item_id": item_id, **{field: payload.get(field) for field in _HASHED_FIELDS}},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hmac.new(_app_key(), material.encode(), hashlib.sha256).hexdigest()


def _calendar_sets(calendar: dict[str, Any]) -> tuple[set[int], set[date]]:
    return set(calendar["working_days"]), {date.fromisoformat(d) for d in calendar["holidays"]}


def validate_period(
    start: date,
    end: date,
    start_session: str,
    end_session: str,
    today: date,
    calendar: dict[str, Any],
) -> float:
    """Return the working days requested, or raise with a message for the sender."""
    if start_session not in SESSIONS or end_session not in SESSIONS:
        raise LeaveSubmissionError("Buổi nghỉ phải là cả ngày, buổi sáng hoặc buổi chiều.")
    if end < start:
        raise LeaveSubmissionError("Ngày kết thúc phải sau hoặc bằng ngày bắt đầu.")
    if start.year != end.year:
        raise LeaveSubmissionError("Khoảng nghỉ qua năm mới cần tách thành hai đơn.")
    if start == end and start_session != end_session:
        raise LeaveSubmissionError("Nghỉ trong một ngày cần cùng buổi bắt đầu và kết thúc.")
    if start < today - timedelta(days=MAX_PAST_DAYS):
        raise LeaveSubmissionError(
            f"Chỉ gửi bổ sung đơn trong vòng {MAX_PAST_DAYS} ngày; trường hợp khác hãy liên hệ HR."
        )
    if end > today + timedelta(days=MAX_FUTURE_DAYS):
        raise LeaveSubmissionError("Ngày nghỉ quá xa so với hôm nay.")
    weekdays, holidays = _calendar_sets(calendar)
    days = count_workdays(start, end, start_session, end_session, weekdays, holidays)
    if days <= 0:
        raise LeaveSubmissionError("Khoảng ngày này không có ngày làm việc nào.")
    return days


def _overlaps(
    existing: LeaveRequest,
    start: date,
    end: date,
    start_session: str,
    end_session: str,
    calendar: dict[str, Any],
) -> bool:
    weekdays, holidays = _calendar_sets(calendar)
    current = max(existing.start_date, start)
    while current <= min(existing.end_date, end):
        old = day_slots(
            existing.start_date,
            existing.end_date,
            existing.start_session,
            existing.end_session,
            current,
            weekdays,
            holidays,
        )
        new = day_slots(start, end, start_session, end_session, current, weekdays, holidays)
        if old & new:
            return True
        current += timedelta(days=1)
    return False


_WEEKDAYS = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")


def describe_period(start: date, end: date, start_session: str, end_session: str) -> str:
    # The weekday lets the sender catch a wrongly resolved "thứ Sáu tuần sau" before confirming.
    if start == end:
        return f"{SESSION_LABELS[start_session]} {_WEEKDAYS[start.weekday()]} {start:%d/%m/%Y}"
    return (
        f"{SESSION_LABELS[start_session]} {_WEEKDAYS[start.weekday()]} {start:%d/%m/%Y} đến "
        f"{SESSION_LABELS[end_session]} {_WEEKDAYS[end.weekday()]} {end:%d/%m/%Y}"
    )


async def _check_period(
    session: AsyncSession,
    employee: Employee,
    start: date,
    end: date,
    start_session: str,
    end_session: str,
    today: date,
) -> float:
    """Working days of a valid period that no approved leave of the employee overlaps."""
    calendar = await get_leave_calendar_config(session)
    days = validate_period(start, end, start_session, end_session, today, calendar)
    approved = (
        await session.scalars(
            select(LeaveRequest).where(
                LeaveRequest.employee_id == employee.id,
                LeaveRequest.status == "approved",
                LeaveRequest.start_date <= end,
                LeaveRequest.end_date >= start,
            )
        )
    ).all()
    if any(_overlaps(row, start, end, start_session, end_session, calendar) for row in approved):
        raise LeaveSubmissionError("Bạn đã có đơn nghỉ được duyệt trùng khoảng thời gian này.")
    return days


async def _remaining(session: AsyncSession, employee: Employee, year: int):
    balance = await session.scalar(
        select(LeaveBalance).where(
            LeaveBalance.employee_id == employee.id, LeaveBalance.year == year
        )
    )
    return balance.remaining_days if balance else None


# Must stay readable by the Gmail watcher's strict parser: one "Mã nhân viên: X" line and
# exactly two dates in the body.
_DATE_LIKE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?)\b")
_SESSION = {"am": "buổi sáng", "pm": "buổi chiều"}


def _session_note(start_session: str, end_session: str, single_day: bool) -> str:
    if single_day:
        part = _SESSION.get(start_session) or _SESSION.get(end_session)
        return f" ({part})" if part else ""
    notes = []
    if start_session in _SESSION:
        notes.append(f"ngày đầu nghỉ {_SESSION[start_session]}")
    if end_session in _SESSION:
        notes.append(f"ngày cuối nghỉ {_SESSION[end_session]}")
    return f" ({', '.join(notes)})" if notes else ""


async def prepare_leave_email(
    session: AsyncSession,
    employee: Employee,
    *,
    start: date,
    end: date,
    start_session: str,
    end_session: str,
    reason: str | None,
    today: date,
    email_to: str,
) -> dict[str, Any]:
    """A leave email the employee sends to HR themselves; nothing is stored or sent."""
    days = await _check_period(session, employee, start, end, start_session, end_session, today)
    remaining = await _remaining(session, employee, start.year)
    first, last = start.strftime("%d/%m/%Y"), end.strftime("%d/%m/%Y")
    clean_reason = _DATE_LIKE.sub("", " ".join((reason or "").split()))
    clean_reason = " ".join(clean_reason.split()).strip(" ,.;-")[:300]
    days_text = f"{days:g}".replace(".", ",")
    lines = [
        "Kính gửi Phòng Hành chính – Nhân sự,",
        "",
        f"Em là {employee.full_name}.",
        f"Mã nhân viên: {employee.employee_code}",
        f"Em xin nghỉ phép từ ngày {first} đến ngày {last}"
        f"{_session_note(start_session, end_session, start == end)}, "
        f"tổng cộng {days_text} ngày công.",
    ]
    if clean_reason:
        lines.append(f"Lý do: {clean_reason}.")
    lines += ["", "Em xin cảm ơn.", "Trân trọng,", employee.full_name]
    period = first if start == end else f"{first} – {last}"
    return {
        "days": days,
        "remaining_days": remaining,
        "insufficient_balance": remaining is not None and float(remaining) < float(days),
        "email_to": email_to,
        "subject": f"Xin nghỉ phép – {employee.full_name} ({employee.employee_code}) – {period}",
        "body": "\n".join(lines),
    }


async def prepare_leave_submission(
    session: AsyncSession,
    user: User,
    employee: Employee,
    *,
    start: date,
    end: date,
    start_session: str,
    end_session: str,
    reason: str | None,
    platform: str,
    platform_user_id: int,
    today: date,
) -> dict[str, Any]:
    if platform not in {"telegram", "discord"} or not platform_user_id:
        raise LeaveSubmissionError("Chỉ gửi được đơn từ tài khoản chat đã liên kết.")
    expected = user.telegram_user_id if platform == "telegram" else user.discord_user_id
    if expected != platform_user_id:
        raise LeaveSubmissionError("Tài khoản chat không khớp với người gửi.")
    days = await _check_period(session, employee, start, end, start_session, end_session, today)

    waiting = (
        await session.scalars(
            select(VerificationItem).where(
                VerificationItem.source == "chat",
                VerificationItem.requester_user_id == user.id,
                VerificationItem.status.in_(("awaiting_confirmation", "open")),
            )
        )
    ).all()
    now = datetime.now(UTC)
    for row in waiting:
        if row.status == "awaiting_confirmation" and row.expires_at and row.expires_at <= now:
            continue
        if (
            row.payload.get("start_date") == start.isoformat()
            and row.payload.get("end_date") == end.isoformat()
        ):
            raise LeaveSubmissionError(
                "Đã có yêu cầu nghỉ cùng ngày đang chờ xác nhận hoặc HR xử lý."
            )

    remaining = await _remaining(session, employee, start.year)

    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise LeaveSubmissionError("Hệ thống chưa cấu hình khóa mã hóa.")
    clean_reason = " ".join((reason or "").split())[:500]
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    item = VerificationItem(
        item_type="leave_request",
        source="chat",
        ref_id=None,
        reason_code=CHAT_REASON_CODE,
        status="awaiting_confirmation",
        requester_user_id=user.id,
        confirmation_code_hash=code_hash(code),
        expires_at=now + SUBMISSION_TTL,
        payload={},
    )
    session.add(item)
    await session.flush()
    payload: dict[str, Any] = {
        "employee_id": str(employee.id),
        "employee_code": employee.employee_code,
        "employee_name": employee.full_name,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "start_session": start_session,
        "end_session": end_session,
        "days": days,
        "reason_enc": encrypt_field(clean_reason, key) if clean_reason else None,
        "platform": platform,
        "platform_user_id": platform_user_id,
        "remaining_days_at_submission": remaining,
    }
    payload["payload_hash"] = payload_hash(str(item.id), payload)
    item.payload = payload
    await append_audit(
        session,
        actor_user_id=user.id,
        action="leave_submission_prepared",
        object_type="verification_item",
        object_id=str(item.id),
        metadata={"days": days, "expires_at": item.expires_at.isoformat()},
        ip_or_channel=f"{platform}_gateway",
    )
    period = describe_period(start, end, start_session, end_session)
    return {
        "code": code,
        "period": period,
        "days": days,
        "remaining_days": remaining,
        "insufficient_balance": remaining is not None and remaining < days,
        "expires_in_minutes": int(SUBMISSION_TTL.total_seconds() // 60),
    }


class SubmissionNotFound(LookupError):
    pass


async def confirm_leave_submission(
    session: AsyncSession, user: User, platform: str, platform_user_id: int, code: str
) -> VerificationItem:
    """Move a confirmed submission into the HR queue; raises LeaveSubmissionError otherwise."""
    item = await session.scalar(
        select(VerificationItem)
        .where(
            VerificationItem.confirmation_code_hash == code_hash(code),
            VerificationItem.requester_user_id == user.id,
            VerificationItem.source == "chat",
        )
        .with_for_update()
    )
    if (
        item is None
        or item.payload.get("platform") != platform
        or item.payload.get("platform_user_id") != platform_user_id
    ):
        raise SubmissionNotFound
    if item.status != "awaiting_confirmation":
        raise LeaveSubmissionError(processed_message(item.status))
    now = datetime.now(UTC)
    if item.expires_at is None or item.expires_at <= now:
        item.status = "expired"
        item.confirmation_code_hash = None
        raise LeaveSubmissionError("Mã xác nhận đã hết hạn. Hãy gửi lại yêu cầu nghỉ.")
    if not hmac.compare_digest(
        payload_hash(str(item.id), item.payload), str(item.payload.get("payload_hash", ""))
    ):
        item.status = "expired"
        item.confirmation_code_hash = None
        raise LeaveSubmissionError("Dữ liệu yêu cầu không còn hợp lệ. Hãy gửi lại yêu cầu nghỉ.")
    employee = await session.get(Employee, item.payload["employee_id"])
    if employee is None or employee.status != "active" or employee.id != user.employee_id:
        raise LeaveSubmissionError("Không tìm thấy hồ sơ nhân viên đang hoạt động của bạn.")
    decision = await authorize(
        session,
        user,
        SUBMIT_PERMISSION,
        ResourceContext(employee_id=employee.id, department_id=employee.department_id),
        channel="leave_submission_confirmation",
    )
    if not decision.allowed:
        raise LeaveSubmissionError("Bạn không còn quyền gửi yêu cầu nghỉ phép.")
    item.status = "open"
    item.confirmation_code_hash = None
    item.expires_at = None
    await append_audit(
        session,
        actor_user_id=user.id,
        action="leave_submission_confirmed",
        object_type="verification_item",
        object_id=str(item.id),
        metadata={"days": item.payload.get("days")},
        ip_or_channel=f"{platform}_gateway",
    )
    return item


def submission_summary(item: VerificationItem) -> dict[str, Any]:
    payload = item.payload
    start = date.fromisoformat(payload["start_date"])
    end = date.fromisoformat(payload["end_date"])
    return {
        "employee_code": payload["employee_code"],
        "employee_name": payload.get("employee_name"),
        "start_date": payload["start_date"],
        "end_date": payload["end_date"],
        "start_session": payload["start_session"],
        "end_session": payload["end_session"],
        "days": payload["days"],
        "period": describe_period(start, end, payload["start_session"], payload["end_session"]),
    }


def submission_reason(item: VerificationItem) -> str:
    encrypted = item.payload.get("reason_enc")
    if not encrypted:
        return ""
    return decrypt_field(encrypted, get_settings().field_encryption_key.get_secret_value())
