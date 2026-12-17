"""Company holidays and events on the Dashboard: list, publish (optionally notify), cancel."""

from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.db import get_db
from apps.core.app.models.actions import CompanyEvent
from apps.core.app.models.hr import User
from apps.core.app.services import company_events

router = APIRouter(prefix="/company-events", tags=["company-events"])


class EventCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    kind: Literal["holiday", "event", "notice"] = "event"
    start_date: date
    end_date: date | None = None
    details: str | None = Field(default=None, max_length=2000)
    is_day_off: bool = False
    notify: bool = True
    department_id: uuid.UUID | None = None


class EventResponse(BaseModel):
    id: uuid.UUID
    title: str
    kind: str
    kind_label: str
    start_date: date
    end_date: date
    details: str | None
    is_day_off: bool
    department_id: uuid.UUID | None
    department_name: str | None
    announced_count: int
    cancelled_at: datetime | None
    created_at: datetime


def _today() -> date:
    return datetime.now(ZoneInfo(os.getenv("TZ", "Asia/Ho_Chi_Minh"))).date()


def _response(event: CompanyEvent, names: dict[uuid.UUID, str]) -> EventResponse:
    return EventResponse(
        id=event.id,
        title=event.title,
        kind=event.kind,
        kind_label=company_events.KIND_LABELS.get(event.kind, event.kind),
        start_date=event.start_date,
        end_date=event.end_date,
        details=event.details,
        is_day_off=event.is_day_off,
        department_id=event.department_id,
        department_name=names.get(event.department_id) if event.department_id else None,
        announced_count=event.announced_count,
        cancelled_at=event.cancelled_at,
        created_at=event.created_at,
    )


@router.get("", response_model=list[EventResponse])
async def list_events(
    from_date: date | None = None,
    to_date: date | None = None,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[EventResponse]:
    await require_permission(session, user, company_events.MANAGE_PERMISSION)
    today = _today()
    start = from_date or today - timedelta(days=365)
    end = to_date or today + timedelta(days=400)
    events = await company_events.visible_events(
        session, user, start, end, include_cancelled=True, limit=500
    )
    names = await company_events.department_names(
        session, {e.department_id for e in events if e.department_id}
    )
    await session.commit()
    return [_response(e, names) for e in events]


@router.post("", response_model=EventResponse, status_code=status.HTTP_201_CREATED)
async def create_event(
    payload: EventCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EventResponse:
    await require_permission(session, user, company_events.MANAGE_PERMISSION)
    try:
        data = company_events.clean_event(
            {
                **payload.model_dump(mode="json"),
                "department_id": str(payload.department_id) if payload.department_id else None,
            },
            _today(),
        )
        event, _count = await company_events.publish(session, user, data, channel="dashboard")
    except company_events.EventError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    await session.commit()
    await session.refresh(event)
    names = await company_events.department_names(
        session, {event.department_id} if event.department_id else set()
    )
    return _response(event, names)


@router.post("/{event_id}/cancel", response_model=EventResponse)
async def cancel_event(
    event_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EventResponse:
    await require_permission(session, user, company_events.MANAGE_PERMISSION)
    event = await session.get(CompanyEvent, event_id)
    if event is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy sự kiện.")
    try:
        await company_events.cancel(session, user, event, channel="dashboard")
    except company_events.EventError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    names = await company_events.department_names(
        session, {event.department_id} if event.department_id else set()
    )
    return _response(event, names)
