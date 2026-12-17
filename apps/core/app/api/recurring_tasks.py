"""HR's recurring task checklist (Dashboard)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user
from apps.core.app.db import get_db
from apps.core.app.models.hr import RecurringTask, User
from apps.core.app.rbac.authorize import authorize
from apps.core.app.services.audit import append_audit
from apps.core.app.services.lunar import to_lunar
from apps.core.app.services.recurring_tasks import (
    CATEGORIES,
    MANAGE_PERMISSION,
    describe_rule,
    reminder_for,
)

router = APIRouter(prefix="/recurring-tasks", tags=["recurring-tasks"])


class TaskInput(BaseModel):
    title: str = Field(min_length=2, max_length=300)
    category: Literal["hanh_chinh", "nhan_su", "khac"] = "hanh_chinh"
    frequency: Literal["daily", "weekly", "monthly", "lunar_monthly", "on_demand"]
    weekday: int | None = Field(default=None, ge=0, le=6)
    month_day: int | None = Field(default=None, ge=-1, le=31)
    lunar_days: list[int] | None = None
    lead_days: int = Field(default=0, ge=0, le=14)
    note: str | None = Field(default=None, max_length=1000)
    active: bool = True

    @model_validator(mode="after")
    def rule_is_complete(self) -> TaskInput:
        if self.frequency == "weekly" and self.weekday is None:
            raise ValueError("Việc hằng tuần cần chọn thứ trong tuần")
        if self.frequency == "monthly" and self.month_day in (None, 0):
            raise ValueError("Việc hằng tháng cần chọn ngày trong tháng")
        if self.frequency == "lunar_monthly":
            days = sorted(set(self.lunar_days or []))
            if not days or any(not 1 <= d <= 30 for d in days):
                raise ValueError("Việc theo âm lịch cần chọn ngày âm từ 1 đến 30")
            self.lunar_days = days
        if self.frequency != "weekly":
            self.weekday = None
        if self.frequency != "monthly":
            self.month_day = None
        if self.frequency != "lunar_monthly":
            self.lunar_days = None
        if self.frequency in {"daily", "on_demand"}:
            self.lead_days = 0
        self.title = " ".join(self.title.split())
        return self


async def _require(session: AsyncSession, user: User) -> None:
    decision = await authorize(session, user, MANAGE_PERMISSION, channel="dashboard")
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không có quyền quản lý việc định kỳ")


def _entry(task: RecurringTask, today: date) -> dict[str, object]:
    occurrence = reminder_for(task, today) if task.active else None
    return {
        "id": str(task.id),
        "title": task.title,
        "category": task.category,
        "category_label": CATEGORIES.get(task.category, task.category),
        "frequency": task.frequency,
        "weekday": task.weekday,
        "month_day": task.month_day,
        "lunar_days": task.lunar_days,
        "lead_days": task.lead_days,
        "note": task.note,
        "active": task.active,
        "rule": describe_rule(task),
        "due_today": occurrence is not None,
        "due_for": occurrence.isoformat() if occurrence else None,
    }


def _today() -> date:
    return datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()


@router.get("")
async def list_tasks(
    on: date | None = None,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    await _require(session, user)
    today = on or _today()
    tasks = (
        await session.scalars(
            select(RecurringTask).order_by(
                RecurringTask.active.desc(), RecurringTask.category, RecurringTask.title
            )
        )
    ).all()
    lunar = to_lunar(today)
    await session.commit()
    return {
        "date": today.isoformat(),
        "lunar": {"day": lunar.day, "month": lunar.month, "leap": lunar.leap},
        "items": [_entry(task, today) for task in tasks],
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_task(
    payload: TaskInput,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    await _require(session, user)
    task = RecurringTask(id=uuid.uuid4(), created_by=user.id, **payload.model_dump())
    session.add(task)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="recurring_task_created",
        object_type="recurring_task",
        object_id=str(task.id),
        metadata={"frequency": task.frequency},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _entry(task, _today())


async def _load(session: AsyncSession, item_id: str) -> RecurringTask:
    try:
        task = await session.get(RecurringTask, uuid.UUID(item_id), with_for_update=True)
    except ValueError:
        task = None
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy việc định kỳ")
    return task


@router.put("/{item_id}")
async def update_task(
    item_id: str,
    payload: TaskInput,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    await _require(session, user)
    task = await _load(session, item_id)
    for field, value in payload.model_dump().items():
        setattr(task, field, value)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="recurring_task_updated",
        object_type="recurring_task",
        object_id=str(task.id),
        metadata={"frequency": task.frequency, "active": task.active},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _entry(task, _today())
