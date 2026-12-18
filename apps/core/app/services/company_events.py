"""Company holidays, events and notices that HR publishes and employees can look up.

HR publishes an event from chat (after confirming a code) or from the Dashboard. It is
kept as company history, optionally sent to every linked employee in HR's scope through
the chat outbox, and a company-wide day off is left out of the working-day count.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.models.actions import ChatOutbox, CompanyEvent
from apps.core.app.models.hr import Department, Employee, User
from apps.core.app.rbac.authorize import authorize, effective_permissions
from apps.core.app.security.crypto import encrypt_field
from apps.core.app.services.audit import append_audit

KIND_LABELS = {"holiday": "Nghỉ lễ", "event": "Sự kiện", "notice": "Thông báo"}
MAX_TITLE = 200
MAX_DETAILS = 2000
MAX_SPAN_DAYS = 31
MAX_DAYS_AHEAD = 400
MANAGE_PERMISSION = "announcement.send"


class EventError(ValueError):
    """A problem the publisher can act on; safe to show them."""


def describe_dates(start: date, end: date) -> str:
    if start == end:
        return f"{start:%d/%m/%Y}"
    return f"{start:%d/%m/%Y} – {end:%d/%m/%Y} ({(end - start).days + 1} ngày)"


def event_text(event: CompanyEvent) -> str:
    from apps.core.app.config import get_settings

    lines = [
        f"{get_settings().assistant_name} – {KIND_LABELS.get(event.kind, 'Thông báo').lower()}"
        f" từ Phòng HCNS",
        "",
        event.title,
        f"Thời gian: {describe_dates(event.start_date, event.end_date)}",
    ]
    if event.is_day_off:
        lines.append("Công ty nghỉ trong những ngày này.")
    if event.details:
        lines.extend(["", event.details])
    return "\n".join(lines)


def clean_event(args: dict[str, Any], today: date) -> dict[str, Any]:
    """Validate what a publisher typed; dates are YYYY-MM-DD."""
    title = " ".join(str(args.get("title") or "").split())[:MAX_TITLE]
    if len(title) < 3:
        raise EventError("Cần tiêu đề sự kiện.")
    kind = args.get("kind") or "event"
    if kind not in KIND_LABELS:
        raise EventError("Loại phải là nghỉ lễ, sự kiện hoặc thông báo.")
    try:
        start = date.fromisoformat(str(args.get("start_date")))
        end = date.fromisoformat(str(args.get("end_date") or args.get("start_date")))
    except ValueError as exc:
        raise EventError("Ngày phải có dạng YYYY-MM-DD.") from exc
    if end < start:
        raise EventError("Ngày kết thúc phải sau ngày bắt đầu.")
    if (end - start).days + 1 > MAX_SPAN_DAYS:
        raise EventError(f"Một sự kiện dài tối đa {MAX_SPAN_DAYS} ngày.")
    if start < today - timedelta(days=366) or start > today + timedelta(days=MAX_DAYS_AHEAD):
        raise EventError("Ngày nằm quá xa so với hôm nay.")
    details = str(args.get("details") or "").strip()[:MAX_DETAILS] or None
    return {
        "title": title,
        "kind": kind,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "details": details,
        "is_day_off": bool(args.get("is_day_off")) or kind == "holiday",
        "notify": bool(args.get("notify", True)),
        "department_id": args.get("department_id"),
    }


async def day_off_dates(session: AsyncSession) -> list[str]:
    """ISO dates of company-wide day-off events that were not cancelled."""
    rows = await session.execute(
        select(CompanyEvent.start_date, CompanyEvent.end_date).where(
            CompanyEvent.is_day_off.is_(True),
            CompanyEvent.cancelled_at.is_(None),
            CompanyEvent.department_id.is_(None),
        )
    )
    found: set[str] = set()
    for start, end in rows.all():
        current = start
        while current <= end:
            found.add(current.isoformat())
            current += timedelta(days=1)
    return sorted(found)


async def publish(
    session: AsyncSession,
    user: User,
    data: dict[str, Any],
    *,
    channel: str,
) -> tuple[CompanyEvent, int]:
    """Store the event and queue it for linked employees; returns (event, recipients)."""
    from apps.core.app.services.agent_actions import ActionError, announcement_recipients

    department_id = uuid.UUID(data["department_id"]) if data.get("department_id") else None
    if department_id is not None and data.get("is_day_off"):
        raise EventError("Ngày nghỉ của cả công ty không gắn với một phòng ban.")
    recipients: list[User] = []
    if data.get("notify"):
        try:
            recipients = await announcement_recipients(
                session, user, str(department_id) if department_id else None
            )
        except ActionError as exc:
            raise EventError(str(exc)) from exc
    else:
        decision = await authorize(session, user, MANAGE_PERMISSION, channel=channel)
        if not decision.allowed:
            raise EventError("Bạn không có quyền đăng sự kiện công ty.")
    event = CompanyEvent(
        title=data["title"],
        kind=data["kind"],
        start_date=date.fromisoformat(data["start_date"]),
        end_date=date.fromisoformat(data["end_date"]),
        details=data.get("details"),
        is_day_off=bool(data.get("is_day_off")),
        department_id=department_id,
        announced_count=len(recipients),
        created_by=user.id,
    )
    session.add(event)
    await session.flush()
    if recipients:
        from apps.core.app.config import get_settings

        key = get_settings().field_encryption_key.get_secret_value()
        text = event_text(event)
        now = datetime.now(UTC)
        for recipient in recipients:
            session.add(
                ChatOutbox(
                    user_id=recipient.id,
                    source="announcement",
                    text_enc=encrypt_field(text, key),
                    deliver_at=now,
                    status="scheduled",
                    attempts=0,
                    created_by=user.id,
                )
            )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="company_event_published",
        object_type="company_event",
        object_id=str(event.id),
        metadata={
            "kind": event.kind,
            "day_off": event.is_day_off,
            "recipients": len(recipients),
        },
        ip_or_channel=channel,
    )
    return event, len(recipients)


async def cancel(session: AsyncSession, user: User, event: CompanyEvent, *, channel: str) -> None:
    decision = await authorize(session, user, MANAGE_PERMISSION, channel=channel)
    if not decision.allowed:
        raise EventError("Bạn không có quyền hủy sự kiện công ty.")
    if event.cancelled_at is not None:
        raise EventError("Sự kiện này đã hủy.")
    event.cancelled_at = datetime.now(UTC)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="company_event_cancelled",
        object_type="company_event",
        object_id=str(event.id),
        metadata={"kind": event.kind},
        ip_or_channel=channel,
    )


async def visible_events(
    session: AsyncSession,
    user: User,
    start: date,
    end: date,
    keyword: str | None = None,
    *,
    include_cancelled: bool = False,
    limit: int = 50,
) -> list[CompanyEvent]:
    """Company-wide events plus those for the user's own department."""
    query = select(CompanyEvent).where(
        CompanyEvent.end_date >= start, CompanyEvent.start_date <= end
    )
    if not include_cancelled:
        query = query.where(CompanyEvent.cancelled_at.is_(None))
    own_department = (
        await session.scalar(select(Employee.department_id).where(Employee.id == user.employee_id))
        if user.employee_id
        else None
    )
    # A visibility filter, not an access decision: checked without writing a denial to audit.
    manager = MANAGE_PERMISSION in await effective_permissions(session, user)
    if not manager:
        query = query.where(
            or_(
                CompanyEvent.department_id.is_(None),
                CompanyEvent.department_id == own_department,
            )
        )
    words = " ".join((keyword or "").split())
    if words:
        pattern = f"%{words.lower()}%"
        query = query.where(
            or_(
                func.lower(CompanyEvent.title).like(pattern),
                func.lower(func.coalesce(CompanyEvent.details, "")).like(pattern),
            )
        )
    rows = await session.scalars(query.order_by(CompanyEvent.start_date).limit(limit))
    return list(rows.all())


async def department_names(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = await session.execute(
        select(Department.id, Department.name).where(Department.id.in_(ids))
    )
    return {row[0]: row[1] for row in rows.all()}


__all__ = [
    "EventError",
    "KIND_LABELS",
    "cancel",
    "clean_event",
    "day_off_dates",
    "describe_dates",
    "event_text",
    "publish",
    "visible_events",
]
