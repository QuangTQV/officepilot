import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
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

router = APIRouter(prefix="/verification-items", tags=["verification"])


class VerificationDecision(BaseModel):
    status: Literal["resolved", "rejected"]
    note: str | None = None
    create_leave_request: bool = False
    cancel_leave_request: bool = False
    employee_code: str | None = None
    start_date: date | None = None
    end_date: date | None = None


def _workdays(start: date, end: date) -> float:
    count = 0
    current = start
    while current <= end:
        count += current.weekday() < 5
        current += timedelta(days=1)
    return float(count)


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
    rows = (await session.execute(
        select(VerificationItem, EmailMessage)
        .join(EmailMessage, EmailMessage.id == VerificationItem.ref_id)
        .where(VerificationItem.status == "open")
        .order_by(VerificationItem.created_at)
        .limit(200)
    )).all()
    await session.commit()
    return [
        {"id": str(item.id), "reason_code": item.reason_code, "subject": email.subject,
         "from_address": email.from_address, "received_at": email.received_at.isoformat(),
         "created_at": item.created_at.isoformat()}
        for item, email in rows
    ]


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
        .join(EmailMessage, EmailMessage.id == VerificationItem.ref_id)
        .where(VerificationItem.id == item_uuid)
    )
    result = row.first()
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy mục xác minh")
    item, email = result
    key = get_settings().field_encryption_key.get_secret_value()
    body = decrypt_field(email.body_text, key)
    await append_audit(
        session, actor_user_id=user.id, action="verification_email_read",
        object_type="verification_item", object_id=str(item.id),
        metadata={"email_message_id": str(email.id)}, ip_or_channel="dashboard",
    )
    await session.commit()
    return {"id": str(item.id), "status": item.status, "reason_code": item.reason_code,
            "subject": email.subject, "from_address": email.from_address,
            "received_at": email.received_at.isoformat(), "body_text": body}


@router.patch("/{item_id}")
async def resolve_verification_item(
    item_id: str,
    payload: VerificationDecision,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await _require_verification_permission(session, user)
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
    leave_request = None
    cancelled_request = None
    if payload.cancel_leave_request and payload.create_leave_request:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Không thể tạo và hủy đơn trong cùng quyết định")
    if payload.cancel_leave_request:
        if payload.status != "resolved" or item.reason_code != "LEAVE_CANCELLATION_REQUIRES_HR":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Email này không phải yêu cầu hủy nghỉ đã được phân loại")
        if not payload.employee_code or payload.start_date is None or payload.end_date is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Cần mã nhân viên và khoảng nghỉ cần hủy")
        employee = await session.scalar(
            select(Employee).where(
                Employee.employee_code == payload.employee_code.strip().upper(),
                Employee.status == "active",
            ).with_for_update()
        )
        if employee is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Không tìm thấy nhân viên đang hoạt động với mã này")
        candidates = list((await session.scalars(
            select(LeaveRequest).where(
                LeaveRequest.employee_id == employee.id,
                LeaveRequest.status == "approved",
                LeaveRequest.start_date == payload.start_date,
                LeaveRequest.end_date == payload.end_date,
            ).with_for_update()
        )).all())
        if len(candidates) != 1:
            raise HTTPException(status.HTTP_409_CONFLICT, "Không tìm thấy đúng một đơn nghỉ khớp nhân viên và khoảng ngày")
        cancelled_request = candidates[0]
        balance = await session.scalar(
            select(LeaveBalance).where(
                LeaveBalance.employee_id == employee.id,
                LeaveBalance.year == cancelled_request.start_date.year,
            ).with_for_update()
        )
        if balance is None or balance.used_days < cancelled_request.days:
            raise HTTPException(status.HTTP_409_CONFLICT, "Không thể hoàn số dư phép cho đơn nghỉ này")
        cancelled_request.status = "cancelled"
        balance.used_days -= cancelled_request.days
        balance.remaining_days += cancelled_request.days
    if payload.create_leave_request:
        if payload.status != "resolved":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Chỉ email đã xác minh mới tạo được đơn nghỉ")
        if item.reason_code in {
            "LEAVE_CANCELLATION_REQUIRES_HR",
            "LEAVE_CHANGE_REQUIRES_HR",
        }:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Yêu cầu sửa/hủy phải được xử lý theo đúng nghiệp vụ")
        if not payload.employee_code or payload.start_date is None or payload.end_date is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Cần mã nhân viên và ngày bắt đầu/kết thúc")
        start, end = payload.start_date, payload.end_date
        if end < start or start.year != end.year:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Khoảng nghỉ phải hợp lệ và nằm trong cùng năm")
        days = _workdays(start, end)
        if days < 1:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Khoảng ngày không có ngày làm việc")
        employee = await session.scalar(
            select(Employee).where(
                Employee.employee_code == payload.employee_code.strip().upper()
            ).with_for_update()
        )
        if employee is None or employee.status != "active":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Không tìm thấy nhân viên đang hoạt động với mã này")
        balance = await session.scalar(
            select(LeaveBalance).where(
                LeaveBalance.employee_id == employee.id, LeaveBalance.year == start.year
            ).with_for_update()
        )
        if balance is None or balance.remaining_days < days:
            raise HTTPException(status.HTTP_409_CONFLICT, "Không có số dư phép phù hợp hoặc số dư không đủ")
        overlap = await session.scalar(
            select(LeaveRequest.id).where(
                LeaveRequest.employee_id == employee.id,
                LeaveRequest.status == "approved",
                LeaveRequest.start_date <= end,
                LeaveRequest.end_date >= start,
            ).limit(1)
        )
        if overlap:
            raise HTTPException(status.HTTP_409_CONFLICT, "Nhân viên đã có đơn nghỉ được duyệt trùng ngày")
        email = await session.scalar(select(EmailMessage).where(EmailMessage.id == item.ref_id))
        if email is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Không tìm thấy email nguồn")
        leave_request = LeaveRequest(
            employee_id=employee.id, start_date=start, end_date=end,
            start_session="full", end_session="full", days=days,
            reason=f"Xác minh từ email: {email.subject}"[:500], status="approved",
            source_email_id=email.id, created_by=str(user.id),
        )
        balance.used_days += days
        balance.remaining_days -= days
        session.add(leave_request)
        await session.flush()
    item.status = payload.status
    item.resolved_by = user.id
    item.resolved_at = datetime.now(UTC)
    await append_audit(
        session, actor_user_id=user.id, action="verification_item_resolved",
        object_type="verification_item", object_id=str(item.id),
        metadata={"decision": payload.status, "note": (payload.note or "")[:500],
                  "leave_request_id": str(leave_request.id) if leave_request else None,
                  "cancelled_leave_request_id": str(cancelled_request.id) if cancelled_request else None,
                  "employee_code": payload.employee_code if leave_request or cancelled_request else None,
                  "leave_days": leave_request.days if leave_request else None},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"id": str(item.id), "status": item.status,
            "leave_request_id": str(leave_request.id) if leave_request else "",
            "cancelled_leave_request_id": str(cancelled_request.id) if cancelled_request else ""}
