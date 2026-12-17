"""Daily reminders for HR: recurring tasks, birthdays, expiring contracts and requests
waiting too long.

Each recipient gets at most one digest per local day through the Executive Bot. Every
contract line is filtered by the recipient's own scope, so a reminder never shows more
than the recipient could open in the Dashboard.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from apps.core.app.config import get_settings
from apps.core.app.db import SessionLocal
from apps.core.app.logging import configure_logging
from apps.core.app.models.assistant import HrHandoff
from apps.core.app.models.email import VerificationItem
from apps.core.app.models.hr import (
    AttendanceException,
    Employee,
    EmployeeContract,
    Permission,
    RecurringTask,
    RolePermission,
    User,
)
from apps.core.app.models.operations import SystemSetting
from apps.core.app.rbac.authorize import ResourceContext, authorize
from apps.core.app.services.audit import append_audit
from apps.core.app.services.direct_messages import any_bot_configured, send_to_user
from apps.core.app.services.hr_handoffs import MANAGE_PERMISSION, can_manage
from apps.core.app.services.recurring_tasks import (
    MANAGE_PERMISSION as TASKS_MANAGE_PERMISSION,
)
from apps.core.app.services.recurring_tasks import due_line, reminder_for
from apps.workers.heartbeats import heartbeat_loop

logger = logging.getLogger("officepilot.hr_reminders")
STATE_KEY = "hr_reminder_digest"
CHECK_INTERVAL_SECONDS = 600
MAX_LINES_PER_SECTION = 15
CONTRACT_PERMISSION = "contract.create"
VERIFY_PERMISSION = "leave.verify.resolve"
HANDOFF_PERMISSION = MANAGE_PERMISSION
TASKS_PERMISSION = TASKS_MANAGE_PERMISSION
ATTENDANCE_PERMISSION = "attendance.exception.manage"
DIGEST_PERMISSIONS = (
    CONTRACT_PERMISSION,
    VERIFY_PERMISSION,
    HANDOFF_PERMISSION,
    TASKS_PERMISSION,
    ATTENDANCE_PERMISSION,
)


@dataclass(frozen=True, slots=True)
class ReminderConfig:
    enabled: bool
    hour: int
    contract_days: int
    stale_hours: int
    timezone: str
    birthday_days: int = 3


@dataclass(frozen=True, slots=True)
class ContractLine:
    employee_code: str
    employee_name: str
    contract_no: str
    end_date: date


@dataclass(frozen=True, slots=True)
class TaskLines:
    dated: list[str] = field(default_factory=list)
    daily: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class BirthdayLine:
    employee_code: str
    employee_name: str
    birthday: date


@dataclass(frozen=True, slots=True)
class StaleLine:
    source: str
    waiting_hours: int


def _int_env(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        return default
    return min(max(value, low), high)


def load_config() -> ReminderConfig:
    return ReminderConfig(
        enabled=os.getenv("HR_REMINDERS_ENABLED", "true").strip().lower() in {"1", "true", "yes"},
        hour=_int_env("HR_REMINDER_HOUR", 8, 0, 23),
        contract_days=_int_env("HR_REMINDER_CONTRACT_DAYS", 30, 1, 180),
        stale_hours=_int_env("HR_REMINDER_STALE_HOURS", 24, 1, 720),
        timezone=os.getenv("TZ", "Asia/Ho_Chi_Minh"),
        # -1 turns birthday reminders off; 0 means only birthdays today.
        birthday_days=_int_env("HR_REMINDER_BIRTHDAY_DAYS", 3, -1, 30),
    )


def format_digest(
    today: date,
    contracts: list[ContractLine],
    stale: list[StaleLine],
    handoff_hours: list[int] | None = None,
    tasks: TaskLines | None = None,
    attendance_pending: int = 0,
    birthdays: list[BirthdayLine] | None = None,
) -> str | None:
    """Return the reminder text, or None when there is nothing to report."""
    handoff_hours = handoff_hours or []
    tasks = tasks or TaskLines()
    birthdays = birthdays or []
    if (
        not birthdays
        and not contracts
        and not stale
        and not handoff_hours
        and not tasks.dated
        and not tasks.daily
        and not attendance_pending
    ):
        return None
    lines = [f"{get_settings().assistant_name} – nhắc việc HR ngày {today:%d/%m/%Y}"]
    if tasks.dated or tasks.daily:
        lines.append("")
        lines.append(f"Việc định kỳ hôm nay ({len(tasks.dated) + len(tasks.daily)}):")
        lines.extend(tasks.dated[:MAX_LINES_PER_SECTION])
        if len(tasks.dated) > MAX_LINES_PER_SECTION:
            lines.append(f"- … và {len(tasks.dated) - MAX_LINES_PER_SECTION} việc khác")
        if tasks.daily:
            shown = "; ".join(tasks.daily[:8])
            more = f"; … (+{len(tasks.daily) - 8})" if len(tasks.daily) > 8 else ""
            lines.append(f"- Hằng ngày: {shown}{more}")
    if birthdays:
        lines.append("")
        lines.append(f"Sinh nhật sắp tới ({len(birthdays)}):")
        for item in sorted(birthdays, key=lambda b: (b.birthday, b.employee_code))[
            :MAX_LINES_PER_SECTION
        ]:
            days_left = (item.birthday - today).days
            when = "hôm nay" if days_left == 0 else f"còn {days_left} ngày"
            lines.append(
                f"- {item.employee_name} ({item.employee_code}): {item.birthday:%d/%m} ({when})"
            )
    if contracts:
        lines.append("")
        lines.append(f"Hợp đồng sắp hết hạn ({len(contracts)}):")
        for item in sorted(contracts, key=lambda c: (c.end_date, c.employee_code))[
            :MAX_LINES_PER_SECTION
        ]:
            days_left = (item.end_date - today).days
            when = "hôm nay" if days_left == 0 else f"còn {days_left} ngày"
            lines.append(
                f"- {item.employee_name} ({item.employee_code}), HĐ {item.contract_no}: "
                f"hết hạn {item.end_date:%d/%m/%Y} ({when})"
            )
        if len(contracts) > MAX_LINES_PER_SECTION:
            lines.append(f"- … và {len(contracts) - MAX_LINES_PER_SECTION} hợp đồng khác")
    if stale:
        oldest = max(item.waiting_hours for item in stale)
        by_source = {
            "email": sum(item.source == "email" for item in stale),
            "chat": sum(item.source == "chat" for item in stale),
        }
        parts = [
            f"{count} từ {'email' if source == 'email' else 'chat'}"
            for source, count in by_source.items()
            if count
        ]
        lines.append("")
        lines.append(
            f"Yêu cầu nghỉ chờ xác minh quá hạn: {len(stale)} ({', '.join(parts)}); "
            f"lâu nhất {oldest} giờ."
        )
    if handoff_hours:
        lines.append("")
        lines.append(
            f"Yêu cầu nhân viên nhờ trợ lý chuyển HR chưa trả lời: {len(handoff_hours)}; "
            f"lâu nhất {max(handoff_hours)} giờ."
        )
    if attendance_pending:
        lines.append("")
        lines.append(
            "Đi muộn, về sớm, vắng mặt nhân viên đã báo qua chat, chờ HR xem: "
            f"{attendance_pending}."
        )
    lines.append("")
    lines.append("Mở Dashboard để xử lý.")
    return "\n".join(lines)


async def expiring_contracts(
    session: AsyncSession, today: date, days: int
) -> list[tuple[EmployeeContract, Employee]]:
    renewal = aliased(EmployeeContract)
    has_renewal = exists().where(
        and_(
            renewal.employee_id == EmployeeContract.employee_id,
            renewal.id != EmployeeContract.id,
            renewal.status.in_(("active", "draft")),
            or_(renewal.start_date > EmployeeContract.start_date, renewal.end_date.is_(None)),
        )
    )
    rows = await session.execute(
        select(EmployeeContract, Employee)
        .join(Employee, Employee.id == EmployeeContract.employee_id)
        .where(
            EmployeeContract.status == "active",
            EmployeeContract.end_date.is_not(None),
            EmployeeContract.end_date >= today,
            EmployeeContract.end_date <= today + timedelta(days=days),
            Employee.status == "active",
            ~has_renewal,
        )
        .order_by(EmployeeContract.end_date)
    )
    return [(contract, employee) for contract, employee in rows.all()]


async def stale_verifications(session: AsyncSession, now: datetime, hours: int) -> list[StaleLine]:
    rows = await session.scalars(
        select(VerificationItem).where(
            VerificationItem.status == "open",
            VerificationItem.created_at <= now - timedelta(hours=hours),
        )
    )
    return [
        StaleLine(
            source=item.source or "email",
            waiting_hours=int((now - item.created_at).total_seconds() // 3600),
        )
        for item in rows.all()
    ]


async def open_handoffs(session: AsyncSession) -> list[HrHandoff]:
    rows = await session.scalars(
        select(HrHandoff).where(HrHandoff.status.in_(("open", "in_progress")))
    )
    return list(rows.all())


async def due_tasks(session: AsyncSession, today: date) -> TaskLines:
    rows = (
        await session.scalars(
            select(RecurringTask)
            .where(RecurringTask.active.is_(True), RecurringTask.frequency != "on_demand")
            .order_by(RecurringTask.category, RecurringTask.title)
        )
    ).all()
    dated: list[str] = []
    daily: list[str] = []
    for task in rows:
        occurrence = reminder_for(task, today)
        if occurrence is None:
            continue
        if task.frequency == "daily":
            daily.append(task.title)
        else:
            dated.append(due_line(task.title, task, today, occurrence))
    return TaskLines(dated=dated, daily=daily)


def _birthday_in(year: int, dob: date) -> date:
    try:
        return dob.replace(year=year)
    except ValueError:  # 29/02 in a non-leap year
        return date(year, 2, 28)


async def upcoming_birthdays(
    session: AsyncSession, today: date, days: int
) -> list[tuple[Employee, date]]:
    """Active employees whose birthday falls within ``days`` days from today (inclusive)."""
    if days < 0:
        return []
    rows = await session.scalars(
        select(Employee).where(Employee.status == "active", Employee.dob.is_not(None))
    )
    found = []
    for employee in rows.all():
        for year in (today.year, today.year + 1):
            birthday = _birthday_in(year, employee.dob)
            if 0 <= (birthday - today).days <= days:
                found.append((employee, birthday))
                break
    return found


async def pending_attendance(session: AsyncSession) -> list[Employee]:
    """One employee row per record still waiting for HR to look at it."""
    rows = await session.execute(
        select(Employee)
        .join(AttendanceException, AttendanceException.employee_id == Employee.id)
        .where(AttendanceException.status == "logged")
    )
    return [row[0] for row in rows.all()]


async def _candidates(session: AsyncSession) -> list[User]:
    """Linked active users whose role grants one of the reminder permissions."""
    granted = (
        select(RolePermission.role_id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(Permission.code.in_(DIGEST_PERMISSIONS))
    )
    rows = await session.scalars(
        select(User).where(
            User.is_active.is_(True),
            or_(User.telegram_user_id.is_not(None), User.discord_user_id.is_not(None)),
            User.role_id.in_(granted),
        )
    )
    return list(rows.all())


async def build_digests(
    session: AsyncSession, now: datetime, config: ReminderConfig
) -> dict[uuid.UUID, tuple[User, str]]:
    today = now.astimezone(ZoneInfo(config.timezone)).date()
    contracts = await expiring_contracts(session, today, config.contract_days)
    stale = await stale_verifications(session, now, config.stale_hours)
    handoffs = await open_handoffs(session)
    tasks = await due_tasks(session, today)
    attendance_rows = await pending_attendance(session)
    birthday_rows = await upcoming_birthdays(session, today, config.birthday_days)
    if not contracts and not stale and not handoffs and not tasks.dated and not tasks.daily:
        if not attendance_rows and not birthday_rows:
            return {}
    digests: dict[uuid.UUID, tuple[User, str]] = {}
    for user in await _candidates(session):
        channel = "hr_reminders"
        if not (await authorize(session, user, "chat.executive_bot.use", channel=channel)).allowed:
            continue
        visible: list[ContractLine] = []
        if (
            contracts
            and (await authorize(session, user, CONTRACT_PERMISSION, channel=channel)).allowed
        ):
            for contract, employee in contracts:
                scope = ResourceContext(
                    employee_id=employee.id, department_id=employee.department_id
                )
                decision = await authorize(
                    session, user, "hr.contract.read", scope, channel=channel
                )
                if decision.allowed:
                    visible.append(
                        ContractLine(
                            employee_code=employee.employee_code,
                            employee_name=employee.full_name,
                            contract_no=contract.contract_no,
                            end_date=contract.end_date,
                        )
                    )
        waiting = (
            stale
            if stale
            and (await authorize(session, user, VERIFY_PERMISSION, channel=channel)).allowed
            else []
        )
        handoff_hours: list[int] = []
        if handoffs:
            decision = await authorize(session, user, HANDOFF_PERMISSION, channel=channel)
            if decision.allowed:
                for item in handoffs:
                    if decision.effective_scope == "all" or await can_manage(session, user, item):
                        waited = now - (item.confirmed_at or item.created_at)
                        handoff_hours.append(int(waited.total_seconds() // 3600))
        my_tasks = (
            tasks
            if (tasks.dated or tasks.daily)
            and (await authorize(session, user, TASKS_PERMISSION, channel=channel)).allowed
            else TaskLines()
        )
        attendance_count = 0
        if attendance_rows:
            decision = await authorize(session, user, ATTENDANCE_PERMISSION, channel=channel)
            if decision.allowed:
                for employee in attendance_rows:
                    scope = ResourceContext(
                        employee_id=employee.id, department_id=employee.department_id
                    )
                    if decision.effective_scope == "all" or (
                        await authorize(
                            session, user, ATTENDANCE_PERMISSION, scope, channel=channel
                        )
                    ).allowed:
                        attendance_count += 1
        birthdays: list[BirthdayLine] = []
        if (
            birthday_rows
            and (await authorize(session, user, TASKS_PERMISSION, channel=channel)).allowed
        ):
            for employee, birthday in birthday_rows:
                scope = ResourceContext(
                    employee_id=employee.id, department_id=employee.department_id
                )
                if (
                    await authorize(session, user, "hr.profile.read", scope, channel=channel)
                ).allowed:
                    birthdays.append(
                        BirthdayLine(employee.employee_code, employee.full_name, birthday)
                    )
        text = format_digest(
            today,
            visible,
            waiting,
            handoff_hours,
            my_tasks,
            attendance_pending=attendance_count,
            birthdays=birthdays,
        )
        if text:
            digests[user.id] = (user, text)
    return digests


async def _send(http: httpx.AsyncClient, user: User, text: str) -> bool:
    """Deliver through the executive bot on Telegram, or Discord when that is what they use."""
    return bool(await send_to_user(http, user, text, bot="executive"))


async def run_once(now: datetime | None = None, config: ReminderConfig | None = None) -> int:
    config = config or load_config()
    now = now or datetime.now(UTC)
    local = now.astimezone(ZoneInfo(config.timezone))
    if not config.enabled or local.hour < config.hour:
        return 0
    if not any_bot_configured("executive"):
        logger.warning("HR reminders skipped: no executive bot token is configured")
        return 0
    today = local.date().isoformat()
    sent_count = 0
    async with SessionLocal() as session:
        state = await session.get(SystemSetting, STATE_KEY, with_for_update=True)
        value = state.value if state and isinstance(state.value, dict) else {}
        already = set(value.get("sent", [])) if value.get("date") == today else set()
        digests = await build_digests(session, now, config)
        pending = {uid: entry for uid, entry in digests.items() if str(uid) not in already}
        async with httpx.AsyncClient(timeout=15) as http:
            for user_id, (user, text) in pending.items():
                delivered = await _send(http, user, text)
                if delivered:
                    already.add(str(user_id))
                    sent_count += 1
                await append_audit(
                    session,
                    action="hr_reminder_digest_sent" if delivered else "hr_reminder_digest_failed",
                    object_type="user",
                    object_id=str(user_id),
                    metadata={"date": today},
                    ip_or_channel="executive_bot",
                )
        new_value = {"date": today, "sent": sorted(already)}
        if state is None:
            session.add(SystemSetting(key=STATE_KEY, value=new_value))
        else:
            state.value = new_value
        await session.commit()
    return sent_count


async def run() -> None:
    configure_logging()
    config = load_config()
    logger.info(
        "HR reminders started (enabled=%s, hour=%s, contract_days=%s, stale_hours=%s)",
        config.enabled,
        config.hour,
        config.contract_days,
        config.stale_hours,
    )
    heartbeat = asyncio.create_task(heartbeat_loop("hr_reminders"))
    try:
        while True:
            try:
                sent = await run_once()
                if sent:
                    logger.info("Sent %s HR reminder digest(s)", sent)
            except Exception:
                logger.exception("HR reminder run failed")
            try:
                from apps.workers import hr_weekly_report

                weekly = await hr_weekly_report.run_once()
                if weekly:
                    logger.info("Sent %s weekly HR report(s)", weekly)
            except Exception:
                logger.exception("Weekly HR report run failed")
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)
    finally:
        heartbeat.cancel()


if __name__ == "__main__":
    asyncio.run(run())
