"""Weekly read-only HR report sent through the Executive Bot.

Once per ISO week, on the configured weekday and hour, each linked user who may read
leave data receives: who is on leave in the next seven days, leave taken last week, and
how many contracts expire soon. Every line is filtered by the recipient's own scope.
The report never changes data.
"""

from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.db import SessionLocal
from apps.core.app.models.hr import Employee, LeaveRequest, Permission, RolePermission, User
from apps.core.app.models.operations import SystemSetting
from apps.core.app.rbac.authorize import ResourceContext, authorize
from apps.core.app.services.audit import append_audit
from apps.core.app.services.direct_messages import any_bot_configured
from apps.core.app.services.leave_submissions import describe_period
from apps.workers.hr_reminders import _int_env, _send, expiring_contracts

logger = logging.getLogger("officepilot.hr_weekly_report")
STATE_KEY = "hr_weekly_report"
LEAVE_PERMISSION = "hr.leave.read"
CONTRACT_PERMISSION = "hr.contract.read"
MAX_LINES = 20
CHANNEL = "hr_weekly_report"


@dataclass(frozen=True, slots=True)
class WeeklyConfig:
    enabled: bool
    weekday: int  # 0 = Monday
    hour: int
    contract_days: int
    timezone: str


@dataclass(frozen=True, slots=True)
class LeaveLine:
    employee_code: str
    employee_name: str
    period: str
    start_date: date
    days: float


def load_config() -> WeeklyConfig:
    return WeeklyConfig(
        enabled=os.getenv("HR_WEEKLY_REPORT_ENABLED", "true").strip().lower()
        in {"1", "true", "yes"},
        weekday=_int_env("HR_WEEKLY_REPORT_WEEKDAY", 0, 0, 6),
        hour=_int_env("HR_WEEKLY_REPORT_HOUR", 8, 0, 23),
        contract_days=_int_env("HR_REMINDER_CONTRACT_DAYS", 30, 1, 180),
        timezone=os.getenv("TZ", "Asia/Ho_Chi_Minh"),
    )


def _days(value: float) -> str:
    return f"{value:g}"


def format_weekly_report(
    today: date,
    upcoming: list[LeaveLine],
    last_week: list[LeaveLine],
    expiring_contracts: int | None,
) -> str:
    end = today + timedelta(days=6)
    name = get_settings().assistant_name
    lines = [f"{name} – báo cáo nhân sự tuần {today:%d/%m} – {end:%d/%m/%Y}", ""]
    if upcoming:
        lines.append(f"Lịch nghỉ 7 ngày tới ({len(upcoming)} đơn):")
        for item in sorted(upcoming, key=lambda line: (line.start_date, line.employee_code))[
            :MAX_LINES
        ]:
            lines.append(
                f"- {item.employee_name} ({item.employee_code}): {item.period}, "
                f"{_days(item.days)} ngày"
            )
        if len(upcoming) > MAX_LINES:
            lines.append(f"- … và {len(upcoming) - MAX_LINES} đơn khác")
    else:
        lines.append("Lịch nghỉ 7 ngày tới: không có ai nghỉ.")
    lines.append("")
    total = sum(item.days for item in last_week)
    people = len({item.employee_code for item in last_week})
    lines.append(
        f"Tuần trước: {len(last_week)} đơn nghỉ đã duyệt, {people} người, tổng {_days(total)} ngày."
    )
    if expiring_contracts is not None:
        lines.append(f"Hợp đồng hết hạn trong 30 ngày tới: {expiring_contracts}.")
    lines.append("")
    lines.append("Báo cáo chỉ đọc; mở Dashboard để xem chi tiết.")
    return "\n".join(lines)


async def _approved_leave(
    session: AsyncSession, start: date, end: date, *, starting_in_range: bool
) -> list[tuple[LeaveRequest, Employee]]:
    query = (
        select(LeaveRequest, Employee)
        .join(Employee, Employee.id == LeaveRequest.employee_id)
        .where(LeaveRequest.status == "approved")
    )
    if starting_in_range:
        query = query.where(LeaveRequest.start_date >= start, LeaveRequest.start_date <= end)
    else:
        query = query.where(LeaveRequest.start_date <= end, LeaveRequest.end_date >= start)
    rows = await session.execute(query.order_by(LeaveRequest.start_date))
    return [(leave, employee) for leave, employee in rows.all()]


async def _candidates(session: AsyncSession) -> list[User]:
    granted = (
        select(RolePermission.role_id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(Permission.code == LEAVE_PERMISSION)
    )
    rows = await session.scalars(
        select(User).where(
            User.is_active.is_(True),
            or_(User.telegram_user_id.is_not(None), User.discord_user_id.is_not(None)),
            User.role_id.in_(granted),
        )
    )
    return list(rows.all())


async def _visible(
    session: AsyncSession, user: User, rows: list[tuple[LeaveRequest, Employee]]
) -> list[LeaveLine]:
    visible: list[LeaveLine] = []
    for leave, employee in rows:
        scope = ResourceContext(employee_id=employee.id, department_id=employee.department_id)
        if (await authorize(session, user, LEAVE_PERMISSION, scope, channel=CHANNEL)).allowed:
            visible.append(
                LeaveLine(
                    employee_code=employee.employee_code,
                    employee_name=employee.full_name,
                    period=describe_period(
                        leave.start_date, leave.end_date, leave.start_session, leave.end_session
                    ),
                    start_date=leave.start_date,
                    days=float(leave.days),
                )
            )
    return visible


async def build_reports(
    session: AsyncSession, now: datetime, config: WeeklyConfig
) -> dict[uuid.UUID, tuple[User, str]]:
    today = now.astimezone(ZoneInfo(config.timezone)).date()
    upcoming_rows = await _approved_leave(
        session, today, today + timedelta(days=6), starting_in_range=False
    )
    last_week_rows = await _approved_leave(
        session, today - timedelta(days=7), today - timedelta(days=1), starting_in_range=True
    )
    contracts = await expiring_contracts(session, today, config.contract_days)
    reports: dict[uuid.UUID, tuple[User, str]] = {}
    for user in await _candidates(session):
        if not (await authorize(session, user, "chat.executive_bot.use", channel=CHANNEL)).allowed:
            continue
        if not (await authorize(session, user, LEAVE_PERMISSION, channel=CHANNEL)).allowed:
            continue
        expiring: int | None = None
        if (await authorize(session, user, CONTRACT_PERMISSION, channel=CHANNEL)).allowed:
            expiring = 0
            for _contract, employee in contracts:
                scope = ResourceContext(
                    employee_id=employee.id, department_id=employee.department_id
                )
                decision = await authorize(
                    session, user, CONTRACT_PERMISSION, scope, channel=CHANNEL
                )
                expiring += int(decision.allowed)
        text = format_weekly_report(
            today,
            await _visible(session, user, upcoming_rows),
            await _visible(session, user, last_week_rows),
            expiring,
        )
        reports[user.id] = (user, text)
    return reports


async def run_once(now: datetime | None = None, config: WeeklyConfig | None = None) -> int:
    config = config or load_config()
    now = now or datetime.now(UTC)
    local = now.astimezone(ZoneInfo(config.timezone))
    if not config.enabled or local.weekday() != config.weekday or local.hour < config.hour:
        return 0
    if not any_bot_configured("executive"):
        logger.warning("Weekly HR report skipped: no executive bot token is configured")
        return 0
    year, week, _ = local.isocalendar()
    week_key = f"{year}-W{week:02d}"
    sent_count = 0
    async with SessionLocal() as session:
        state = await session.get(SystemSetting, STATE_KEY, with_for_update=True)
        value = state.value if state and isinstance(state.value, dict) else {}
        already = set(value.get("sent", [])) if value.get("week") == week_key else set()
        reports = await build_reports(session, now, config)
        async with httpx.AsyncClient(timeout=15) as http:
            for user_id, (user, text) in reports.items():
                if str(user_id) in already:
                    continue
                delivered = await _send(http, user, text)
                if delivered:
                    already.add(str(user_id))
                    sent_count += 1
                await append_audit(
                    session,
                    action="hr_weekly_report_sent" if delivered else "hr_weekly_report_failed",
                    object_type="user",
                    object_id=str(user_id),
                    metadata={"week": week_key},
                    ip_or_channel="executive_bot",
                )
        new_value = {"week": week_key, "sent": sorted(already)}
        if state is None:
            session.add(SystemSetting(key=STATE_KEY, value=new_value))
        else:
            state.value = new_value
        await session.commit()
    return sent_count
