import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.email import EmailMessage, VerificationItem
from apps.core.app.models.hr import Employee, LeaveBalance, LeaveRequest, User
from apps.core.app.rbac.authorize import authorize
from apps.core.app.security.crypto import decrypt_field
from apps.core.app.services.audit import append_audit
from apps.core.app.services.leave_calendar import count_workdays, day_slots
from apps.core.app.services.leave_submissions import (
    CHAT_REASON_CODE,
    submission_reason,
    submission_summary,
)
from apps.core.app.services.tool_configuration import get_leave_calendar_config

router = APIRouter(prefix="/verification-items", tags=["verification"])


class BatchApproveRequest(BaseModel):
    item_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)


class VerificationDecision(BaseModel):
    status: Literal["resolved", "rejected"]
    note: str | None = None
    create_leave_request: bool = False
    cancel_leave_request: bool = False
    replace_leave_request: bool = False
    employee_code: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    start_session: Literal["full", "am", "pm"] = "full"
    end_session: Literal["full", "am", "pm"] = "full"
    previous_start_date: date | None = None
    previous_end_date: date | None = None
    previous_start_session: Literal["full", "am", "pm"] = "full"
    previous_end_session: Literal["full", "am", "pm"] = "full"

    @field_validator(
        "start_date", "end_date", "previous_start_date", "previous_end_date", mode="before"
    )
    @classmethod
    def _blank_date_is_missing(cls, value: object) -> object:
        # Dashboard forms send "" for date fields the chosen action does not use.
        return None if value == "" else value


def _day_slots(
    start: date,
    end: date,
    start_session: str,
    end_session: str,
    day: date,
    calendar: dict | None = None,
) -> set[str]:
    weekdays = set(calendar["working_days"]) if calendar else None
    holiday_dates = (
        {date.fromisoformat(value) for value in calendar["holidays"]} if calendar else None
    )
    return day_slots(start, end, start_session, end_session, day, weekdays, holiday_dates)


def _workdays(
    start: date,
    end: date,
    start_session: str = "full",
    end_session: str = "full",
    calendar: dict | None = None,
) -> float:
    weekdays = set(calendar["working_days"]) if calendar else None
    holiday_dates = (
        {date.fromisoformat(value) for value in calendar["holidays"]} if calendar else None
    )
    return count_workdays(start, end, start_session, end_session, weekdays, holiday_dates)


def _periods_overlap(
    first: LeaveRequest,
    start: date,
    end: date,
    start_session: str,
    end_session: str,
    calendar: dict | None = None,
) -> bool:
    current = max(first.start_date, start)
    last = min(first.end_date, end)
    while current <= last:
        first_slots = _day_slots(
            first.start_date,
            first.end_date,
            first.start_session,
            first.end_session,
            current,
            calendar,
        )
        second_slots = _day_slots(start, end, start_session, end_session, current, calendar)
        if first_slots & second_slots:
            return True
        current += timedelta(days=1)
    return False


async def _require_verification_permission(session: AsyncSession, user: User) -> None:
    decision = await authorize(session, user, "leave.verify.resolve", channel="dashboard")
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không có quyền xử lý mục xác minh")


@router.get("")
async def list_verification_items(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, object]]:
    await _require_verification_permission(session, user)
    rows = (
        await session.execute(
            select(VerificationItem, EmailMessage)
            .outerjoin(EmailMessage, EmailMessage.id == VerificationItem.ref_id)
            .where(VerificationItem.status == "open")
            .order_by(VerificationItem.created_at)
            .limit(200)
        )
    ).all()
    await session.commit()
    return [_list_entry(item, email) for item, email in rows]


def _list_entry(item: VerificationItem, email: EmailMessage | None) -> dict[str, object]:
    if item.source == "chat" or email is None:
        summary = submission_summary(item)
        return {
            "id": str(item.id),
            "source": "chat",
            "reason_code": item.reason_code,
            "subject": f"Đơn nghỉ qua chat: {summary['period']}",
            "from_address": f"{summary['employee_name']} ({summary['employee_code']})",
            "received_at": item.created_at.isoformat(),
            "created_at": item.created_at.isoformat(),
            "days": summary["days"],
            "remaining_days_at_submission": item.payload.get("remaining_days_at_submission"),
        }
    return {
        "id": str(item.id),
        "source": "email",
        "reason_code": item.reason_code,
        "subject": email.subject,
        "from_address": email.from_address,
        "received_at": email.received_at.isoformat(),
        "created_at": item.created_at.isoformat(),
    }


@router.get("/{item_id}")
async def get_verification_item(
    item_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    await _require_verification_permission(session, user)
    try:
        item_uuid = uuid.UUID(item_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy mục xác minh") from exc
    row = await session.execute(
        select(VerificationItem, EmailMessage)
        .outerjoin(EmailMessage, EmailMessage.id == VerificationItem.ref_id)
        .where(VerificationItem.id == item_uuid, VerificationItem.status != "awaiting_confirmation")
    )
    result = row.first()
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy mục xác minh")
    item, email = result
    if item.source == "chat" or email is None:
        return await _chat_detail(session, user, item)
    key = get_settings().field_encryption_key.get_secret_value()
    body = decrypt_field(email.body_text, key)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="verification_email_read",
        object_type="verification_item",
        object_id=str(item.id),
        metadata={"email_message_id": str(email.id)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "id": str(item.id),
        "status": item.status,
        "reason_code": item.reason_code,
        "subject": email.subject,
        "from_address": email.from_address,
        "received_at": email.received_at.isoformat(),
        "body_text": body,
        "source": "email",
        "proposed": _email_proposal(item),
    }


def _email_proposal(item: VerificationItem) -> dict[str, str] | None:
    """The watcher's strict parse of the email, shown to HR as a prefill to check."""
    proposed = item.payload.get("proposed") if isinstance(item.payload, dict) else None
    keys = ("employee_code", "start_date", "end_date", "start_session", "end_session")
    if not isinstance(proposed, dict) or not all(isinstance(proposed.get(k), str) for k in keys):
        return None
    try:
        date.fromisoformat(proposed["start_date"])
        date.fromisoformat(proposed["end_date"])
    except ValueError:
        return None
    if proposed["start_session"] not in {"full", "am", "pm"} or proposed["end_session"] not in {
        "full",
        "am",
        "pm",
    }:
        return None
    return {key: proposed[key][:40] for key in keys}


async def _chat_detail(
    session: AsyncSession, user: User, item: VerificationItem
) -> dict[str, object]:
    summary = submission_summary(item)
    reason = submission_reason(item)
    remaining = item.payload.get("remaining_days_at_submission")
    lines = [
        f"Nhân viên: {summary['employee_name']} ({summary['employee_code']})",
        f"Khoảng nghỉ: {summary['period']}",
        f"Số ngày làm việc: {summary['days']}",
        "Số dư khi gửi: " + (f"{remaining} ngày" if remaining is not None else "chưa có dữ liệu"),
        f"Lý do: {reason or '(không nêu)'}",
        "Nguồn: nhân viên tự gửi qua chat và đã xác nhận bằng mã một lần.",
    ]
    await append_audit(
        session,
        actor_user_id=user.id,
        action="verification_chat_read",
        object_type="verification_item",
        object_id=str(item.id),
        metadata={},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "id": str(item.id),
        "source": "chat",
        "status": item.status,
        "reason_code": item.reason_code,
        "subject": f"Đơn nghỉ qua chat: {summary['period']}",
        "from_address": f"{summary['employee_name']} ({summary['employee_code']})",
        "received_at": item.created_at.isoformat(),
        "body_text": "\n".join(lines),
        "proposed": {
            key: summary[key]
            for key in ("employee_code", "start_date", "end_date", "start_session", "end_session")
        },
    }


@router.patch("/{item_id}")
async def resolve_verification_item(
    item_id: str,
    payload: VerificationDecision,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await _require_verification_permission(session, user)
    calendar = await get_leave_calendar_config(session)
    try:
        item_uuid = uuid.UUID(item_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy mục xác minh") from exc
    item = await session.scalar(
        select(VerificationItem).where(VerificationItem.id == item_uuid).with_for_update()
    )
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy mục xác minh")
    if item.status != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, "Mục xác minh đã được xử lý")
    if payload.status == "rejected" and not (payload.note or "").strip():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Cần ghi lý do khi đánh dấu email không hợp lệ"
        )
    leave_request = None
    cancelled_request = None
    replaced_request = None
    requested_actions = sum(
        (payload.create_leave_request, payload.cancel_leave_request, payload.replace_leave_request)
    )
    if requested_actions > 1:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Chỉ được chọn một thao tác nghỉ phép"
        )
    if payload.cancel_leave_request:
        if payload.status != "resolved" or item.reason_code != "LEAVE_CANCELLATION_REQUIRES_HR":
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Email này không phải yêu cầu hủy nghỉ đã được phân loại",
            )
        if not payload.employee_code or payload.start_date is None or payload.end_date is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Cần mã nhân viên và khoảng nghỉ cần hủy"
            )
        employee = await session.scalar(
            select(Employee)
            .where(
                Employee.employee_code == payload.employee_code.strip().upper(),
                Employee.status == "active",
            )
            .with_for_update()
        )
        if employee is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Không tìm thấy nhân viên đang hoạt động với mã này",
            )
        candidates = list(
            (
                await session.scalars(
                    select(LeaveRequest)
                    .where(
                        LeaveRequest.employee_id == employee.id,
                        LeaveRequest.status == "approved",
                        LeaveRequest.start_date == payload.start_date,
                        LeaveRequest.end_date == payload.end_date,
                        LeaveRequest.start_session == payload.start_session,
                        LeaveRequest.end_session == payload.end_session,
                    )
                    .with_for_update()
                )
            ).all()
        )
        if len(candidates) != 1:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Không tìm thấy đúng một đơn nghỉ khớp nhân viên và khoảng ngày",
            )
        cancelled_request = candidates[0]
        balance = await session.scalar(
            select(LeaveBalance)
            .where(
                LeaveBalance.employee_id == employee.id,
                LeaveBalance.year == cancelled_request.start_date.year,
            )
            .with_for_update()
        )
        if balance is None or balance.used_days < cancelled_request.days:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Không thể hoàn số dư phép cho đơn nghỉ này"
            )
        cancelled_request.status = "cancelled"
        balance.used_days -= cancelled_request.days
        balance.remaining_days += cancelled_request.days
        cancelled_request.notification_status = "pending"
        cancelled_request.notification_attempts = 0
        cancelled_request.notification_next_attempt_at = None
        cancelled_request.notified_at = None
    if payload.replace_leave_request:
        if payload.status != "resolved" or item.reason_code != "LEAVE_CHANGE_REQUIRES_HR":
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Email này không phải yêu cầu đổi ngày đã được phân loại",
            )
        if (
            not payload.employee_code
            or payload.start_date is None
            or payload.end_date is None
            or payload.previous_start_date is None
            or payload.previous_end_date is None
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Cần mã nhân viên, kỳ nghỉ cũ và kỳ nghỉ mới"
            )
        if (
            payload.end_date < payload.start_date
            or payload.start_date.year != payload.end_date.year
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Khoảng nghỉ mới phải hợp lệ và nằm trong cùng năm",
            )
        if payload.start_date == payload.end_date and payload.start_session != payload.end_session:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Nghỉ nửa ngày cần chọn cùng buổi bắt đầu và kết thúc",
            )
        if (payload.start_date, payload.end_date) == (
            payload.previous_start_date,
            payload.previous_end_date,
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Khoảng nghỉ mới phải khác đơn cũ"
            )
        employee = await session.scalar(
            select(Employee)
            .where(
                Employee.employee_code == payload.employee_code.strip().upper(),
                Employee.status == "active",
            )
            .with_for_update()
        )
        if employee is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Không tìm thấy nhân viên đang hoạt động với mã này",
            )
        old_candidates = list(
            (
                await session.scalars(
                    select(LeaveRequest)
                    .where(
                        LeaveRequest.employee_id == employee.id,
                        LeaveRequest.status == "approved",
                        LeaveRequest.start_date == payload.previous_start_date,
                        LeaveRequest.end_date == payload.previous_end_date,
                        LeaveRequest.start_session == payload.previous_start_session,
                        LeaveRequest.end_session == payload.previous_end_session,
                    )
                    .with_for_update()
                )
            ).all()
        )
        if len(old_candidates) != 1:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Không tìm thấy đúng một đơn nghỉ cũ khớp ngày"
            )
        replaced_request = old_candidates[0]
        new_days = _workdays(
            payload.start_date,
            payload.end_date,
            payload.start_session,
            payload.end_session,
            calendar,
        )
        if new_days < 1:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Khoảng ngày mới không có ngày làm việc"
            )
        overlaps = list(
            (
                await session.scalars(
                    select(LeaveRequest).where(
                        LeaveRequest.employee_id == employee.id,
                        LeaveRequest.status == "approved",
                        LeaveRequest.id != replaced_request.id,
                        LeaveRequest.start_date <= payload.end_date,
                        LeaveRequest.end_date >= payload.start_date,
                    )
                )
            ).all()
        )
        if any(
            _periods_overlap(
                existing,
                payload.start_date,
                payload.end_date,
                payload.start_session,
                payload.end_session,
                calendar,
            )
            for existing in overlaps
        ):
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Khoảng nghỉ mới trùng với một đơn đã duyệt khác"
            )
        year_values = sorted({replaced_request.start_date.year, payload.start_date.year})
        balances = list(
            (
                await session.scalars(
                    select(LeaveBalance)
                    .where(
                        LeaveBalance.employee_id == employee.id,
                        LeaveBalance.year.in_(year_values),
                    )
                    .order_by(LeaveBalance.year)
                    .with_for_update()
                )
            ).all()
        )
        balance_by_year = {balance.year: balance for balance in balances}
        old_balance = balance_by_year.get(replaced_request.start_date.year)
        new_balance = balance_by_year.get(payload.start_date.year)
        if (
            old_balance is None
            or new_balance is None
            or old_balance.used_days < replaced_request.days
        ):
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Không đủ dữ liệu số dư để thay thế đơn nghỉ"
            )
        available_for_new = new_balance.remaining_days
        if new_balance is old_balance:
            available_for_new += replaced_request.days
        if available_for_new < new_days:
            raise HTTPException(status.HTTP_409_CONFLICT, "Số dư phép không đủ cho khoảng nghỉ mới")
        old_balance.used_days -= replaced_request.days
        old_balance.remaining_days += replaced_request.days
        new_balance.used_days += new_days
        new_balance.remaining_days -= new_days
        replaced_request.status = "superseded"
        replaced_request.notification_status = "superseded"
        email = await session.scalar(select(EmailMessage).where(EmailMessage.id == item.ref_id))
        if email is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Không tìm thấy email nguồn")
        leave_request = LeaveRequest(
            employee_id=employee.id,
            start_date=payload.start_date,
            end_date=payload.end_date,
            start_session=payload.start_session,
            end_session=payload.end_session,
            days=new_days,
            reason=f"Thay thế đơn {replaced_request.id} theo email: {email.subject}"[:500],
            status="approved",
            source_email_id=email.id,
            supersedes_id=replaced_request.id,
            created_by=str(user.id),
        )
        session.add(leave_request)
        await session.flush()
    if payload.create_leave_request:
        if payload.status != "resolved":
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Chỉ email đã xác minh mới tạo được đơn nghỉ"
            )
        if item.reason_code in {
            "LEAVE_CANCELLATION_REQUIRES_HR",
            "LEAVE_CHANGE_REQUIRES_HR",
        }:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Yêu cầu sửa/hủy phải được xử lý theo đúng nghiệp vụ",
            )
        if not payload.employee_code or payload.start_date is None or payload.end_date is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Cần mã nhân viên và ngày bắt đầu/kết thúc"
            )
        start, end = payload.start_date, payload.end_date
        if end < start or start.year != end.year:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Khoảng nghỉ phải hợp lệ và nằm trong cùng năm",
            )
        if start == end and payload.start_session != payload.end_session:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Nghỉ nửa ngày cần chọn cùng buổi bắt đầu và kết thúc",
            )
        days = _workdays(start, end, payload.start_session, payload.end_session, calendar)
        if days < 1:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Khoảng ngày không có ngày làm việc"
            )
        employee = await session.scalar(
            select(Employee)
            .where(Employee.employee_code == payload.employee_code.strip().upper())
            .with_for_update()
        )
        if employee is None or employee.status != "active":
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Không tìm thấy nhân viên đang hoạt động với mã này",
            )
        balance = await session.scalar(
            select(LeaveBalance)
            .where(LeaveBalance.employee_id == employee.id, LeaveBalance.year == start.year)
            .with_for_update()
        )
        if balance is None or balance.remaining_days < days:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Không có số dư phép phù hợp hoặc số dư không đủ"
            )
        overlaps = list(
            (
                await session.scalars(
                    select(LeaveRequest).where(
                        LeaveRequest.employee_id == employee.id,
                        LeaveRequest.status == "approved",
                        LeaveRequest.start_date <= end,
                        LeaveRequest.end_date >= start,
                    )
                )
            ).all()
        )
        if any(
            _periods_overlap(
                existing, start, end, payload.start_session, payload.end_session, calendar
            )
            for existing in overlaps
        ):
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Nhân viên đã có đơn nghỉ được duyệt trùng ngày"
            )
        if item.source == "chat":
            if str(employee.id) != item.payload.get("employee_id"):
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    "Đơn qua chat chỉ được tạo cho chính nhân viên đã gửi",
                )
            source_email_id = None
            # The employee's free-text reason stays encrypted on the verification item.
            leave_reason = "Xác minh từ yêu cầu qua chat"
        else:
            email = await session.scalar(select(EmailMessage).where(EmailMessage.id == item.ref_id))
            if email is None:
                raise HTTPException(status.HTTP_409_CONFLICT, "Không tìm thấy email nguồn")
            source_email_id = email.id
            leave_reason = f"Xác minh từ email: {email.subject}"[:500]
        leave_request = LeaveRequest(
            employee_id=employee.id,
            start_date=start,
            end_date=end,
            start_session=payload.start_session,
            end_session=payload.end_session,
            days=days,
            reason=leave_reason,
            status="approved",
            source_email_id=source_email_id,
            created_by=str(user.id),
        )
        balance.used_days += days
        balance.remaining_days -= days
        session.add(leave_request)
        await session.flush()
    item.status = payload.status
    item.resolved_by = user.id
    item.resolved_at = datetime.now(UTC)
    if item.source == "chat" and payload.status == "rejected":
        # The employee asked through chat, so they are told the outcome; see gmail_watcher.
        item.payload = {
            **item.payload,
            "decision_note": (payload.note or "").strip()[:300],
            "decision_notification": "pending",
            "decision_notification_attempts": 0,
        }
    await append_audit(
        session,
        actor_user_id=user.id,
        action="verification_item_resolved",
        object_type="verification_item",
        object_id=str(item.id),
        metadata={
            "decision": payload.status,
            "note": (payload.note or "")[:500],
            "leave_request_id": str(leave_request.id) if leave_request else None,
            "cancelled_leave_request_id": str(cancelled_request.id) if cancelled_request else None,
            "superseded_leave_request_id": str(replaced_request.id) if replaced_request else None,
            "employee_code": payload.employee_code if leave_request or cancelled_request else None,
            "leave_days": leave_request.days if leave_request else None,
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "id": str(item.id),
        "status": item.status,
        "leave_request_id": str(leave_request.id) if leave_request else "",
        "cancelled_leave_request_id": str(cancelled_request.id) if cancelled_request else "",
        "superseded_leave_request_id": str(replaced_request.id) if replaced_request else "",
    }


@router.post("/batch-approve")
async def batch_approve_chat_requests(
    payload: BatchApproveRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Approve several chat leave requests exactly as submitted, one transaction each.

    Every item goes through the same checks as a single approval (active employee,
    balance, overlapping leave, submitter matches); a failing item does not stop the rest.
    Email items are excluded: their dates come from free text that HR must read.
    """
    await _require_verification_permission(session, user)
    user_id = user.id
    results: list[dict[str, str]] = []
    for item_id in dict.fromkeys(payload.item_ids):
        item = await session.scalar(select(VerificationItem).where(VerificationItem.id == item_id))
        if (
            item is None
            or item.source != "chat"
            or item.status != "open"
            or item.reason_code != CHAT_REASON_CODE
        ):
            await session.rollback()
            user = await session.get(User, user_id)
            results.append(
                {"id": str(item_id), "status": "skipped", "detail": "Không phải đơn chat đang chờ"}
            )
            continue
        summary = submission_summary(item)
        decision = VerificationDecision(
            status="resolved",
            note="Duyệt hàng loạt đơn nghỉ qua chat",
            create_leave_request=True,
            employee_code=summary["employee_code"],
            start_date=date.fromisoformat(summary["start_date"]),
            end_date=date.fromisoformat(summary["end_date"]),
            start_session=summary["start_session"],
            end_session=summary["end_session"],
        )
        await session.rollback()  # release the read before the locked, audited approval
        # A rollback expires every object in the session, the signed-in user included;
        # reload it so the checks below do not lazy-load outside the async context.
        user = await session.get(User, user_id)
        try:
            outcome = await resolve_verification_item(str(item_id), decision, user, session)
        except HTTPException as exc:
            await session.rollback()
            user = await session.get(User, user_id)
            results.append({"id": str(item_id), "status": "failed", "detail": str(exc.detail)})
            continue
        results.append(
            {
                "id": str(item_id),
                "status": "approved",
                "leave_request_id": str(outcome.get("leave_request_id", "")),
            }
        )
    approved = sum(1 for result in results if result["status"] == "approved")
    await append_audit(
        session,
        actor_user_id=user_id,
        action="verification_batch_approved",
        object_type="verification_item",
        metadata={"requested": len(results), "approved": approved},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"approved": approved, "results": results}
