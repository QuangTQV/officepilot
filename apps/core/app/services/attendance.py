"""Late arrivals, early leaves, absences and remote days reported through chat.

HR used to copy these from Discord messages into a sheet by hand. The assistant now
drafts the record from the sender's own message; it is stored only after the sender
confirms the drafted payload with a one-time code. HR then reviews ("acknowledged")
on the Dashboard. The assistant never decides penalties.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.models.hr import AttendanceException, Employee, User, UserScopeDepartment
from apps.core.app.rbac.authorize import ResourceContext, authorize
from apps.core.app.services.audit import append_audit
from apps.core.app.services.confirmation_messages import processed_message

SUBMIT_PERMISSION = "attendance.exception.submit"
READ_PERMISSION = "attendance.exception.read"
MANAGE_PERMISSION = "attendance.exception.manage"
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CONFIRMATION_TTL = timedelta(minutes=15)
MAX_PENDING_PER_USER = 3
MAX_DAYS_BACK = 31
MAX_DAYS_AHEAD = 90
MAX_MINUTES = 480
MAX_REASON_CHARS = 500
ACTIVE_STATUSES = ("logged", "acknowledged")

TYPE_LABELS = {
    "late": "Đi muộn",
    "early_leave": "Về sớm",
    "absent": "Vắng mặt",
    "wfh": "Làm việc từ xa",
}
SESSION_LABELS = {"full": "cả ngày", "am": "buổi sáng", "pm": "buổi chiều"}
STATUS_LABELS = {
    "awaiting_confirmation": "Chờ người gửi xác nhận",
    "logged": "Chờ HR xem",
    "acknowledged": "HR đã xem",
    "cancelled": "Đã hủy",
    "expired": "Hết hạn",
}
WEEKDAYS = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")


class AttendanceError(ValueError):
    """A problem the sender or HR can act on; the message is safe to show them."""


class AttendanceNotFound(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class Draft:
    exception_type: str
    exception_date: date
    session: str
    minutes: int | None
    reason: str | None


def _app_key() -> bytes:
    key = get_settings().app_secret_key.get_secret_value().encode()
    if len(key) < 32:
        raise AttendanceError("Hệ thống chưa cấu hình khóa xác nhận.")
    return key


def code_hash(code: str) -> str:
    return hmac.new(
        _app_key(), f"attendance-code:{code.upper()}".encode(), hashlib.sha256
    ).hexdigest()


def payload_hash(item: AttendanceException) -> str:
    material = json.dumps(
        {
            "id": str(item.id),
            "employee_id": str(item.employee_id),
            "created_by": str(item.created_by) if item.created_by else None,
            "platform": item.platform,
            "platform_user_id": item.platform_user_id,
            "exception_type": item.exception_type,
            "exception_date": item.exception_date.isoformat(),
            "session": item.session,
            "minutes": item.minutes,
            "reason": item.reason,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hmac.new(_app_key(), material.encode(), hashlib.sha256).hexdigest()


def describe(item: AttendanceException | Draft) -> str:
    """One line a person can check: type, weekday and date, session or minutes."""
    day = item.exception_date
    when = f"{WEEKDAYS[day.weekday()]} {day.strftime('%d/%m/%Y')}"
    label = TYPE_LABELS[item.exception_type]
    if item.exception_type in {"late", "early_leave"}:
        detail = f" khoảng {item.minutes} phút" if item.minutes else ""
        return f"{label}{detail}, {when}"
    return f"{label} {SESSION_LABELS.get(item.session, 'cả ngày')}, {when}"


def validate_draft(
    *,
    exception_type: str,
    exception_date: str | date,
    session: str | None,
    minutes: int | None,
    reason: str | None,
    today: date,
) -> Draft:
    if exception_type not in TYPE_LABELS:
        raise AttendanceError("Loại cần là đi muộn, về sớm, vắng mặt hoặc làm việc từ xa.")
    if isinstance(exception_date, date):
        day = exception_date
    else:
        try:
            day = date.fromisoformat(str(exception_date).strip())
        except ValueError as exc:
            raise AttendanceError("Ngày cần ở dạng YYYY-MM-DD.") from exc
    if day < today - timedelta(days=MAX_DAYS_BACK):
        raise AttendanceError(
            f"Chỉ báo được trong vòng {MAX_DAYS_BACK} ngày gần đây; "
            "trường hợp cũ hơn hãy liên hệ HR."
        )
    if day > today + timedelta(days=MAX_DAYS_AHEAD):
        raise AttendanceError(f"Chỉ báo trước tối đa {MAX_DAYS_AHEAD} ngày.")
    if exception_type in {"late", "early_leave"}:
        part = "full"
        if minutes is not None and not 1 <= int(minutes) <= MAX_MINUTES:
            raise AttendanceError(f"Số phút cần từ 1 đến {MAX_MINUTES}.")
        count = int(minutes) if minutes is not None else None
    else:
        part = (session or "full").strip().lower()
        if part not in SESSION_LABELS:
            raise AttendanceError("Buổi cần là cả ngày, sáng hoặc chiều.")
        count = None
    clean_reason = " ".join((reason or "").split())[:MAX_REASON_CHARS] or None
    return Draft(exception_type, day, part, count, clean_reason)


def _leave_covers(leave: Any, day: date, draft: Draft) -> bool:
    """Whether approved leave already covers the part of the day the report is about."""
    if leave.start_date == leave.end_date:
        sessions = (
            {"am", "pm"}
            if leave.start_session == "full" or leave.start_session != leave.end_session
            else {leave.start_session}
        )
    elif day == leave.start_date:
        sessions = {"am", "pm"} if leave.start_session == "full" else {leave.start_session}
    elif day == leave.end_date:
        sessions = {"am", "pm"} if leave.end_session == "full" else {leave.end_session}
    else:
        sessions = {"am", "pm"}
    # Late arrival or early leave can fall in either half, so only a full day off covers it.
    if draft.exception_type not in {"late", "early_leave"} and draft.session in ("am", "pm"):
        needed = {draft.session}
    else:
        needed = {"am", "pm"}
    return needed <= sessions


async def prepare_exception(
    session: AsyncSession,
    user: User,
    draft: Draft,
    *,
    platform: str,
    platform_user_id: int,
    source_message_id: str | None = None,
) -> dict[str, Any]:
    if platform not in {"telegram", "discord"} or not platform_user_id:
        raise AttendanceError("Chỉ báo được từ tài khoản chat đã liên kết.")
    expected = user.telegram_user_id if platform == "telegram" else user.discord_user_id
    if expected != platform_user_id:
        raise AttendanceError("Tài khoản chat không khớp với người gửi.")
    employee = await session.get(Employee, user.employee_id) if user.employee_id else None
    if employee is None or employee.status == "terminated":
        raise AttendanceError("Tài khoản chưa gắn với hồ sơ nhân viên đang làm việc.")
    decision = await authorize(
        session,
        user,
        SUBMIT_PERMISSION,
        ResourceContext(employee_id=employee.id, department_id=employee.department_id),
        channel="agent_tool",
    )
    if not decision.allowed:
        raise AttendanceError("Bạn không có quyền báo đi muộn, về sớm hoặc vắng mặt qua trợ lý.")

    from apps.core.app.services.tool_configuration import get_leave_calendar_config

    calendar = await get_leave_calendar_config(session)
    day = draft.exception_date
    weekday = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")[
        day.weekday()
    ]
    if day.weekday() not in set(calendar["working_days"]):
        raise AttendanceError(
            f"{weekday} {day:%d/%m/%Y} không phải ngày làm việc theo lịch công ty, "
            "nên không cần báo. Nếu anh/chị muốn báo cho ngày khác, hãy nói rõ ngày."
        )
    if day.isoformat() in set(calendar["holidays"]):
        raise AttendanceError(
            f"{weekday} {day:%d/%m/%Y} là ngày nghỉ của công ty, nên không cần báo."
        )

    from apps.core.app.models.hr import LeaveRequest

    covering = await session.scalar(
        select(LeaveRequest).where(
            LeaveRequest.employee_id == employee.id,
            LeaveRequest.status == "approved",
            LeaveRequest.start_date <= day,
            LeaveRequest.end_date >= day,
        )
    )
    if covering is not None and _leave_covers(covering, day, draft):
        raise AttendanceError(
            f"Anh/chị đã có đơn nghỉ được duyệt vào {weekday} {day:%d/%m/%Y}, nên không cần "
            "báo đi muộn, về sớm hay vắng mặt cho ngày này. Nếu muốn đi làm lại ngày đó, "
            "anh/chị có thể xin hủy đơn nghỉ."
        )

    now = datetime.now(UTC)
    duplicate = await session.scalar(
        select(AttendanceException.id).where(
            AttendanceException.employee_id == employee.id,
            AttendanceException.exception_date == draft.exception_date,
            AttendanceException.exception_type == draft.exception_type,
            AttendanceException.status.in_(ACTIVE_STATUSES),
        )
    )
    if duplicate is not None:
        raise AttendanceError(
            f"Đã có bản ghi {TYPE_LABELS[draft.exception_type].lower()} ngày "
            f"{draft.exception_date.strftime('%d/%m/%Y')}; không cần báo lại."
        )
    # A newer draft for the same day replaces the sender's own unconfirmed one,
    # so a re-sent message never gets stuck behind a code the sender lost.
    await session.execute(
        update(AttendanceException)
        .where(
            AttendanceException.employee_id == employee.id,
            AttendanceException.created_by == user.id,
            AttendanceException.exception_date == draft.exception_date,
            AttendanceException.exception_type == draft.exception_type,
            AttendanceException.status == "awaiting_confirmation",
        )
        .values(status="cancelled")
    )
    pending = await session.scalar(
        select(func.count())
        .select_from(AttendanceException)
        .where(
            AttendanceException.created_by == user.id,
            AttendanceException.status == "awaiting_confirmation",
            AttendanceException.expires_at > now,
        )
    )
    if (pending or 0) >= MAX_PENDING_PER_USER:
        raise AttendanceError("Bạn có vài yêu cầu chưa xác nhận; hãy xác nhận hoặc hủy trước.")

    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    item = AttendanceException(
        id=uuid.uuid4(),
        employee_id=employee.id,
        exception_date=draft.exception_date,
        exception_type=draft.exception_type,
        minutes=draft.minutes,
        session=draft.session,
        reason=draft.reason,
        status="awaiting_confirmation",
        source_channel=platform,
        source_message_id=source_message_id,
        created_by=user.id,
        platform=platform,
        platform_user_id=platform_user_id,
        confirmation_code_hash=code_hash(code),
        expires_at=now + CONFIRMATION_TTL,
    )
    item.payload_hash = payload_hash(item)
    session.add(item)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="attendance_exception_prepared",
        object_type="attendance_exception",
        object_id=str(item.id),
        metadata={"type": draft.exception_type, "date": draft.exception_date.isoformat()},
        ip_or_channel=f"{platform}_gateway",
    )
    return {
        "code": code,
        "summary": describe(item),
        "expires_in_minutes": int(CONFIRMATION_TTL.total_seconds() // 60),
    }


async def confirm_exception(
    session: AsyncSession, user: User, platform: str, platform_user_id: int, code: str
) -> AttendanceException:
    item = await session.scalar(
        select(AttendanceException)
        .where(
            AttendanceException.confirmation_code_hash == code_hash(code),
            AttendanceException.created_by == user.id,
        )
        .with_for_update()
    )
    if item is None or item.platform != platform or item.platform_user_id != platform_user_id:
        raise AttendanceNotFound
    if item.status != "awaiting_confirmation":
        raise AttendanceError(processed_message(item.status))
    now = datetime.now(UTC)
    if item.expires_at is None or item.expires_at <= now:
        item.status = "expired"
        item.confirmation_code_hash = None
        raise AttendanceError("Mã xác nhận đã hết hạn. Hãy nhắn lại cho trợ lý để nhận mã mới.")
    if not item.payload_hash or not hmac.compare_digest(payload_hash(item), item.payload_hash):
        item.status = "expired"
        item.confirmation_code_hash = None
        raise AttendanceError("Dữ liệu không còn hợp lệ. Hãy nhắn lại cho trợ lý.")
    employee = await session.get(Employee, item.employee_id)
    decision = await authorize(
        session,
        user,
        SUBMIT_PERMISSION,
        ResourceContext(
            employee_id=item.employee_id,
            department_id=employee.department_id if employee else None,
        ),
        channel="attendance_confirmation",
    )
    if not decision.allowed:
        raise AttendanceError("Bạn không còn quyền báo đi muộn, về sớm hoặc vắng mặt.")
    item.status = "logged"
    item.confirmation_code_hash = None
    item.expires_at = None
    item.confirmed_at = now
    await append_audit(
        session,
        actor_user_id=user.id,
        action="attendance_exception_confirmed",
        object_type="attendance_exception",
        object_id=str(item.id),
        metadata={"type": item.exception_type, "date": item.exception_date.isoformat()},
        ip_or_channel=f"{platform}_gateway",
    )
    return item


async def scoped_query(
    session: AsyncSession, user: User, permission: str, *, channel: str
) -> tuple[Select[Any], str]:
    """Rows of (AttendanceException, Employee) the caller may see under ``permission``."""
    decision = await authorize(session, user, permission, channel=channel)
    if not decision.allowed:
        raise PermissionError(permission)
    scope = decision.effective_scope or "none"
    query = select(AttendanceException, Employee).join(
        Employee, Employee.id == AttendanceException.employee_id
    )
    if scope == "self":
        query = query.where(AttendanceException.employee_id == user.employee_id)
    elif scope == "department":
        query = query.where(
            Employee.department_id.in_(
                select(UserScopeDepartment.department_id).where(
                    UserScopeDepartment.user_id == user.id
                )
            )
        )
    elif scope != "all":
        query = query.where(AttendanceException.id.is_(None))
    return query, scope


async def acknowledge(
    session: AsyncSession, user: User, item: AttendanceException, note: str | None
) -> None:
    if item.status != "logged":
        raise AttendanceError("Bản ghi này không còn chờ HR xem.")
    now = datetime.now(UTC)
    item.status = "acknowledged"
    item.acknowledged_by = user.id
    item.acknowledged_at = now
    item.hr_note = " ".join((note or "").split())[:MAX_REASON_CHARS] or None
    await append_audit(
        session,
        actor_user_id=user.id,
        action="attendance_exception_acknowledged",
        object_type="attendance_exception",
        object_id=str(item.id),
        metadata={"has_note": bool(item.hr_note)},
        ip_or_channel="dashboard",
    )


def month_bounds(month: str) -> tuple[date, date]:
    try:
        first = date.fromisoformat(f"{month}-01")
    except ValueError as exc:
        raise AttendanceError("Tháng cần ở dạng YYYY-MM.") from exc
    following = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    return first, following
