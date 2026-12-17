"""Attendance exceptions: chat confirmation for the gateway, review for HR."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import AttendanceException, Employee, User
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.security.pii import reveal_field
from apps.core.app.services.attendance import (
    ACTIVE_STATUSES,
    MANAGE_PERMISSION,
    READ_PERMISSION,
    SESSION_LABELS,
    STATUS_LABELS,
    TYPE_LABELS,
    AttendanceError,
    AttendanceNotFound,
    acknowledge,
    confirm_exception,
    describe,
    month_bounds,
    scoped_query,
)

router = APIRouter(prefix="/attendance", tags=["attendance"])


class AttendanceConfirmation(BaseModel):
    platform: Literal["telegram", "discord"]
    telegram_user_id: int | None = Field(default=None, gt=0)
    discord_user_id: int | None = Field(default=None, gt=0)
    code: str = Field(pattern=r"^[A-HJ-NP-Z2-9]{8}$")

    @model_validator(mode="after")
    def match_platform_identity(self) -> AttendanceConfirmation:
        own = self.telegram_user_id if self.platform == "telegram" else self.discord_user_id
        other = self.discord_user_id if self.platform == "telegram" else self.telegram_user_id
        if own is None or other is not None:
            raise ValueError("Confirmation needs exactly the identity of its platform")
        return self


class Acknowledgement(BaseModel):
    note: str | None = Field(default=None, max_length=500)


@router.post("/confirm")
async def confirm(
    payload: AttendanceConfirmation,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    if not internal_token_matches(x_internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Gateway không được xác thực")
    platform_user_id = (
        payload.telegram_user_id if payload.platform == "telegram" else payload.discord_user_id
    )
    field = getattr(User, f"{payload.platform}_user_id")
    user = await session.scalar(select(User).where(field == platform_user_id))
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản chưa được liên kết")
    try:
        item = await confirm_exception(
            session, user, payload.platform, platform_user_id, payload.code
        )
    except AttendanceNotFound as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có yêu cầu phù hợp") from exc
    except AttendanceError as exc:
        # Expiry or invalidation is persisted so the code cannot be retried.
        await session.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    return {"id": str(item.id), "status": item.status, "summary": describe(item)}


def _name(employee: Employee) -> str:
    key = get_settings().field_encryption_key.get_secret_value()
    if employee.full_name_enc and key:
        return reveal_field(employee.full_name_enc, employee.full_name, key) or employee.full_name
    return employee.full_name


def _entry(item: AttendanceException, employee: Employee) -> dict[str, object]:
    return {
        "id": str(item.id),
        "employee_code": employee.employee_code,
        "employee_name": _name(employee),
        "date": item.exception_date.isoformat(),
        "type": item.exception_type,
        "type_label": TYPE_LABELS[item.exception_type],
        "session": item.session,
        "session_label": SESSION_LABELS.get(item.session, ""),
        "minutes": item.minutes,
        "reason": item.reason,
        "summary": describe(item),
        "status": item.status,
        "status_label": STATUS_LABELS.get(item.status, item.status),
        "source_channel": item.source_channel,
        "confirmed_at": item.confirmed_at.isoformat() if item.confirmed_at else None,
        "acknowledged_at": item.acknowledged_at.isoformat() if item.acknowledged_at else None,
        "hr_note": item.hr_note,
    }


async def _query(session: AsyncSession, user: User):
    try:
        query, scope = await scoped_query(session, user, READ_PERMISSION, channel="dashboard")
    except PermissionError as exc:
        await session.commit()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Bạn không có quyền xem đi muộn, về sớm, vắng mặt"
        ) from exc
    return query, scope


@router.get("")
async def list_exceptions(
    month: str = Query(pattern=r"^\d{4}-\d{2}$"),
    state: Literal["pending", "all"] = Query(default="all"),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    try:
        first, following = month_bounds(month)
    except AttendanceError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    query, _scope = await _query(session, user)
    statuses = ("logged",) if state == "pending" else ACTIVE_STATUSES
    rows = (
        await session.execute(
            query.where(
                AttendanceException.exception_date >= first,
                AttendanceException.exception_date < following,
                AttendanceException.status.in_(statuses),
            )
            .order_by(AttendanceException.exception_date.desc(), Employee.employee_code)
            .limit(500)
        )
    ).all()
    items = [_entry(item, employee) for item, employee in rows]

    summary: dict[str, dict[str, object]] = defaultdict(
        lambda: {"late": 0, "early_leave": 0, "absent": 0, "wfh": 0, "late_minutes": 0}
    )
    if state == "all":
        for item, employee in rows:
            entry = summary[employee.employee_code]
            entry["employee_code"] = employee.employee_code
            entry["employee_name"] = _name(employee)
            entry[item.exception_type] = int(entry[item.exception_type]) + 1
            if item.exception_type == "late" and item.minutes:
                entry["late_minutes"] = int(entry["late_minutes"]) + item.minutes
    await session.commit()
    return {
        "month": month,
        "items": items,
        "summary": sorted(summary.values(), key=lambda e: str(e["employee_code"])),
        "can_acknowledge": await _can_manage(session, user),
    }


async def _can_manage(session: AsyncSession, user: User) -> bool:
    try:
        await scoped_query(session, user, MANAGE_PERMISSION, channel="dashboard")
    except PermissionError:
        return False
    return True


@router.post("/{item_id}/acknowledge")
async def acknowledge_exception(
    item_id: str,
    payload: Acknowledgement,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    try:
        query, _scope = await scoped_query(session, user, MANAGE_PERMISSION, channel="dashboard")
    except PermissionError as exc:
        await session.commit()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Bạn không có quyền xác nhận đi muộn, về sớm, vắng mặt"
        ) from exc
    try:
        item_uuid = uuid.UUID(item_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy bản ghi") from exc
    row = (
        await session.execute(
            query.where(AttendanceException.id == item_uuid).with_for_update(
                of=AttendanceException
            )
        )
    ).first()
    if row is None:
        await session.commit()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy bản ghi")
    item, employee = row
    try:
        await acknowledge(session, user, item, payload.note)
    except AttendanceError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    return _entry(item, employee)
