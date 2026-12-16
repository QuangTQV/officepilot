from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user
from apps.core.app.db import get_db
from apps.core.app.models.assistant import HrHandoff
from apps.core.app.models.hr import Employee, User
from apps.core.app.rbac.authorize import authorize
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.services.audit import append_audit
from apps.core.app.services.hr_handoffs import (
    CATEGORY_LABELS,
    MANAGE_PERMISSION,
    HandoffError,
    HandoffNotFound,
    can_manage,
    claim_handoff,
    confirm_handoff,
    read_resolution,
    read_summary,
    read_transcript,
    resolve_handoff,
)

router = APIRouter(prefix="/hr-handoffs", tags=["hr-handoffs"])


class HandoffConfirmation(BaseModel):
    platform: Literal["telegram", "discord"]
    telegram_user_id: int | None = Field(default=None, gt=0)
    discord_user_id: int | None = Field(default=None, gt=0)
    code: str = Field(pattern=r"^[A-HJ-NP-Z2-9]{8}$")

    @model_validator(mode="after")
    def match_platform_identity(self) -> HandoffConfirmation:
        own = self.telegram_user_id if self.platform == "telegram" else self.discord_user_id
        other = self.discord_user_id if self.platform == "telegram" else self.telegram_user_id
        if own is None or other is not None:
            raise ValueError("Confirmation needs exactly the identity of its platform")
        return self


class HandoffReply(BaseModel):
    reply: str = Field(min_length=1, max_length=2000)
    notify: bool = True


@router.post("/confirm")
async def confirm(
    payload: HandoffConfirmation,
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
        item = await confirm_handoff(
            session, user, payload.platform, platform_user_id, payload.code
        )
    except HandoffNotFound as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có yêu cầu phù hợp") from exc
    except HandoffError as exc:
        # Expiry or invalidation is persisted so the code cannot be retried.
        await session.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    return {
        "id": str(item.id),
        "status": item.status,
        "category": item.category,
        "category_label": CATEGORY_LABELS[item.category],
    }


async def _require_manage(session: AsyncSession, user: User) -> str | None:
    decision = await authorize(session, user, MANAGE_PERMISSION, channel="dashboard")
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không có quyền xử lý yêu cầu HR")
    return decision.effective_scope


def _entry(item: HrHandoff, requester: User, employee: Employee | None) -> dict[str, object]:
    return {
        "id": str(item.id),
        "status": item.status,
        "category": item.category,
        "category_label": CATEGORY_LABELS[item.category],
        "requester": (
            employee.full_name
            if employee
            else requester.dashboard_username or "Tài khoản chưa gắn hồ sơ"
        ),
        "employee_code": employee.employee_code if employee else None,
        "platform": item.platform,
        "assigned_to_me": None,
        "created_at": item.created_at.isoformat(),
        "confirmed_at": item.confirmed_at.isoformat() if item.confirmed_at else None,
        "resolved_at": item.resolved_at.isoformat() if item.resolved_at else None,
        "notify_status": item.notify_status,
    }


@router.get("")
async def list_handoffs(
    state: Literal["active", "resolved"] = Query(default="active"),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, object]]:
    scope = await _require_manage(session, user)
    statuses = ("open", "in_progress") if state == "active" else ("resolved",)
    order = HrHandoff.created_at if state == "active" else HrHandoff.resolved_at.desc()
    rows = (
        await session.execute(
            select(HrHandoff, User, Employee)
            .join(User, User.id == HrHandoff.requester_user_id)
            .outerjoin(Employee, Employee.id == HrHandoff.employee_id)
            .where(HrHandoff.status.in_(statuses))
            .order_by(order)
            .limit(200)
        )
    ).all()
    result = []
    for item, requester, employee in rows:
        if scope != "all" and not await can_manage(session, user, item):
            continue
        entry = _entry(item, requester, employee)
        entry["assigned_to_me"] = item.assigned_to == user.id
        result.append(entry)
    await session.commit()
    return result


async def _load(session: AsyncSession, user: User, item_id: str) -> HrHandoff:
    await _require_manage(session, user)
    try:
        item_uuid = uuid.UUID(item_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy yêu cầu") from exc
    item = await session.scalar(
        select(HrHandoff)
        .where(HrHandoff.id == item_uuid, HrHandoff.status.in_(("open", "in_progress", "resolved")))
        .with_for_update()
    )
    if item is None or not await can_manage(session, user, item):
        await session.commit()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy yêu cầu")
    return item


@router.get("/{item_id}")
async def get_handoff(
    item_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    item = await _load(session, user, item_id)
    requester = await session.get(User, item.requester_user_id)
    employee = await session.get(Employee, item.employee_id) if item.employee_id else None
    entry = _entry(item, requester, employee)
    entry["assigned_to_me"] = item.assigned_to == user.id
    entry["summary"] = read_summary(item)
    entry["transcript"] = read_transcript(item)
    entry["resolution"] = read_resolution(item)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="hr_handoff_read",
        object_type="hr_handoff",
        object_id=str(item.id),
        ip_or_channel="dashboard",
    )
    await session.commit()
    return entry


@router.post("/{item_id}/claim")
async def claim(
    item_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    item = await _load(session, user, item_id)
    try:
        await claim_handoff(session, user, item)
    except HandoffError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    return {"id": str(item.id), "status": item.status}


@router.post("/{item_id}/resolve")
async def resolve(
    item_id: str,
    payload: HandoffReply,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    item = await _load(session, user, item_id)
    try:
        await resolve_handoff(session, user, item, payload.reply, notify=payload.notify)
    except HandoffError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    return {"id": str(item.id), "status": item.status, "notify_status": item.notify_status}
