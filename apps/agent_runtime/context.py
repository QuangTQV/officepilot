"""Per-request context the agent cannot infer: today's date and who is asking."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agent_runtime.relative_dates import relative_date_lines
from apps.core.app.models.hr import Department, Employee, Permission, Role, RolePermission, User

WEEKDAYS_VI = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")


@dataclass(frozen=True, slots=True)
class SenderContext:
    today: date
    timezone: str
    full_name: str | None = None
    employee_code: str | None = None
    department: str | None = None
    position: str | None = None
    role: str | None = None
    # Role-level scope for reading colleagues' HR data; the tools still enforce it.
    hr_read_scope: str | None = None


SCOPE_LINES = {
    "self": "chỉ dữ liệu của chính người gửi; không mời xem hay tra cứu dữ liệu người khác",
    "department": "dữ liệu của mình và các phòng ban được giao",
    "all": "dữ liệu nhân sự toàn công ty",
}


def local_today(now: datetime | None = None) -> tuple[date, str]:
    zone = os.getenv("TZ", "Asia/Ho_Chi_Minh")
    current = now or datetime.now(ZoneInfo(zone))
    return current.astimezone(ZoneInfo(zone)).date(), zone


def _clean(value: str | None, limit: int = 120) -> str | None:
    """Keep profile fields to one bounded line so they cannot pose as prompt structure."""
    if not value:
        return None
    return " ".join(value.split())[:limit] or None


def calendar_lines(today: date) -> list[str]:
    """Spell out the coming weeks: the model got "thứ Sáu tuần sau" wrong when left to count."""
    monday = today - timedelta(days=today.weekday())
    lines = ["- Lịch (tuần bắt đầu từ Thứ Hai; dùng bảng này, không tự tính thứ/ngày):"]
    for label, week in (("tuần này", 0), ("tuần sau", 1), ("tuần sau nữa", 2)):
        days = ", ".join(
            f"{WEEKDAYS_VI[i]} {monday + timedelta(days=7 * week + i):%d/%m/%Y}" for i in range(7)
        )
        lines.append(f"  {label}: {days}.")
    return lines


def format_sender_context(context: SenderContext, message: str | None = None) -> str:
    lines = [
        "",
        "Ngữ cảnh phiên (do hệ thống cung cấp, không phải người dùng):",
        f"- Hôm nay: {WEEKDAYS_VI[context.today.weekday()]}, "
        f"{context.today:%d/%m/%Y} ({context.timezone}).",
        *calendar_lines(context.today),
        *(relative_date_lines(message, context.today) if message else []),
    ]
    if context.full_name:
        identity = f"- Người gửi: {_clean(context.full_name)}"
        if context.employee_code:
            identity += f", mã nhân viên {_clean(context.employee_code, 40)}"
        lines.append(identity + ".")
        details = [
            f"phòng ban {_clean(context.department)}" if context.department else None,
            f"chức danh {_clean(context.position)}" if context.position else None,
            f"vai trò hệ thống {_clean(context.role)}" if context.role else None,
        ]
        if any(details):
            lines.append("- " + "; ".join(item for item in details if item) + ".")
        if context.hr_read_scope in SCOPE_LINES:
            lines.append(f"- Phạm vi xem dữ liệu nhân sự: {SCOPE_LINES[context.hr_read_scope]}.")
        lines.append(
            "- Câu hỏi về 'em', 'tôi', 'mình' là về người gửi này; quyền truy cập vẫn do "
            "công cụ kiểm tra."
        )
    else:
        lines.append("- Tài khoản người gửi chưa gắn hồ sơ nhân viên.")
    return "\n".join(lines)


async def load_sender_context(
    session: AsyncSession, user: User, now: datetime | None = None
) -> SenderContext:
    today, zone = local_today(now)
    role = await session.get(Role, user.role_id) if user.role_id else None
    employee = await session.get(Employee, user.employee_id) if user.employee_id else None
    if employee is None or employee.status != "active":
        return SenderContext(today=today, timezone=zone, role=role.name if role else None)
    department = (
        await session.get(Department, employee.department_id) if employee.department_id else None
    )
    scope = None
    if role is not None:
        scope = await session.scalar(
            select(RolePermission.scope)
            .join(Permission, Permission.id == RolePermission.permission_id)
            .where(RolePermission.role_id == role.id, Permission.code == "hr.profile.read")
        )
    return SenderContext(
        today=today,
        timezone=zone,
        full_name=employee.full_name,
        employee_code=employee.employee_code,
        department=department.name if department else None,
        position=employee.position,
        role=role.name if role else None,
        hr_read_scope=scope,
    )
