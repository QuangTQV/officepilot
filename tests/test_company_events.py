import os
import uuid
from datetime import date, timedelta

import pytest
from cryptography.fernet import Fernet

from apps.agent_runtime import action_tools, hr_tools
from apps.core.app.config import get_settings
from apps.core.app.services import company_events
from apps.core.app.services.tool_catalog import TOOL_INFO
from apps.workers.hr_reminders import BirthdayLine, _birthday_in, format_digest

TODAY = date(2026, 12, 17)


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("INTERNAL_TOKEN", "t" * 40)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_event_tools_are_registered():
    assert {"announce_company_event", "list_company_events"} <= set(hr_tools.TOOL_PERMISSIONS)
    assert "announce_company_event" in hr_tools.CONFIRMING_TOOLS
    assert "list_company_events" not in hr_tools.CONFIRMING_TOOLS
    assert {"announce_company_event", "list_company_events"} <= set(TOOL_INFO)


def test_clean_event_checks_dates_and_marks_holidays_as_days_off():
    data = company_events.clean_event(
        {
            "title": "  Nghỉ   Tết ",
            "kind": "holiday",
            "start_date": "2027-02-05",
            "end_date": "2027-02-11",
        },
        TODAY,
    )
    assert data["title"] == "Nghỉ Tết" and data["is_day_off"] and data["notify"]
    single = company_events.clean_event(
        {"title": "Họp toàn công ty", "kind": "event", "start_date": "2027-01-04"}, TODAY
    )
    assert single["end_date"] == "2027-01-04" and not single["is_day_off"]
    for bad in (
        {"title": "x", "kind": "event", "start_date": "2027-01-04"},
        {"title": "Sự kiện", "kind": "party", "start_date": "2027-01-04"},
        {"title": "Sự kiện", "kind": "event", "start_date": "04/01/2027"},
        {"title": "Sự kiện", "kind": "event", "start_date": "2027-01-05", "end_date": "2027-01-04"},
        {"title": "Sự kiện", "kind": "event", "start_date": "2027-01-01", "end_date": "2027-03-01"},
        {"title": "Sự kiện", "kind": "event", "start_date": "2030-01-01"},
    ):
        with pytest.raises(company_events.EventError):
            company_events.clean_event(bad, TODAY)


def test_digest_lists_birthdays_and_handles_29_february():
    text = format_digest(
        TODAY,
        [],
        [],
        birthdays=[
            BirthdayLine("NV2", "Trần B", TODAY + timedelta(days=2)),
            BirthdayLine("NV1", "Nguyễn A", TODAY),
        ],
    )
    first, second = (line for line in text.splitlines() if line.startswith("- "))
    assert first == "- Nguyễn A (NV1): 17/12 (hôm nay)"
    assert second.endswith("(còn 2 ngày)")
    assert _birthday_in(2027, date(2000, 2, 29)) == date(2027, 2, 28)


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_events_announcements_and_birthdays_on_postgres():
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.models.actions import ChatOutbox, CompanyEvent
    from apps.core.app.models.audit import AuditLog
    from apps.core.app.models.hr import Department, Employee, Role, User
    from apps.core.app.rbac.seed import seed_rbac
    from apps.core.app.services import agent_actions
    from apps.workers.hr_reminders import upcoming_birthdays

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6].upper()
    base = int(uuid.uuid4().int % 10**9) + 3 * 10**9
    today = action_tools._today()
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        sales = Department(name=f"Kinh doanh {tag}")
        tech = Department(name=f"Kỹ thuật {tag}")
        session.add_all([sales, tech])
        await session.flush()
        intern = Employee(
            employee_code=f"I-{tag}",
            full_name="Thực Tập",
            status="active",
            department_id=tech.id,
            labor_relation_type="Thực tập sinh",
            dob=today.replace(year=2001)
            if not (today.month == 2 and today.day == 29)
            else date(2001, 2, 28),
        )
        staff = Employee(
            employee_code=f"F-{tag}",
            full_name="Chính Thức",
            status="active",
            department_id=sales.id,
            labor_relation_type="Chính thức",
        )
        session.add_all([intern, staff])
        await session.flush()
        u_intern = User(role_id=roles["employee"].id, employee_id=intern.id, telegram_user_id=base)
        u_staff = User(
            role_id=roles["employee"].id, employee_id=staff.id, telegram_user_id=base + 1
        )
        hr = User(
            role_id=roles["hr"].id,
            dashboard_username=f"hre-{tag.lower()}",
            telegram_user_id=base + 2,
        )
        session.add_all([u_intern, u_staff, hr])
        await session.commit()

    async def tool(user, name, args, platform_user_id):
        async with factory() as session:
            fresh = await session.get(User, user.id)
            result = await hr_tools.execute_hr_tool(
                session, fresh, name, args, platform="telegram", platform_user_id=platform_user_id
            )
            await session.commit()
            return result

    async def confirm(user, result, platform_user_id):
        code = result["confirm_command"].split()[-1]
        async with factory() as session:
            fresh = await session.get(User, user.id)
            try:
                _item, message = await agent_actions.confirm_action(
                    session, fresh, "telegram", platform_user_id, code
                )
            except (agent_actions.ActionError, agent_actions.ActionNotFound) as exc:
                await session.commit()
                return exc
            await session.commit()
            return message

    # A Monday–Friday week ahead with a company holiday on its Wednesday.
    monday = today + timedelta(days=(7 - today.weekday()) % 7 or 7) + timedelta(days=14)
    wednesday = monday + timedelta(days=2)
    week = {"start_date": monday.isoformat(), "end_date": (monday + timedelta(4)).isoformat()}
    before = await tool(u_staff, "count_working_days", week, base + 1)

    # Employees cannot publish; HR drafts, nothing is stored until HR confirms.
    denied = await tool(
        u_staff,
        "announce_company_event",
        {"title": "Nghỉ", "kind": "holiday", "start_date": wednesday.isoformat()},
        base + 1,
    )
    assert "quyền" in denied["error"]
    draft = await tool(
        hr,
        "announce_company_event",
        {
            "title": f"Nghỉ lễ {tag}",
            "kind": "holiday",
            "start_date": wednesday.isoformat(),
            "details": "Cả công ty nghỉ.",
        },
        base + 2,
    )
    assert draft["status"] == "awaiting_sender_confirmation", draft
    async with factory() as session:
        assert not await session.scalar(
            select(func.count())
            .select_from(CompanyEvent)
            .where(CompanyEvent.title == f"Nghỉ lễ {tag}")
        )
    message = await confirm(hr, draft, base + 2)
    assert "Đã lưu" in message and "ngày công" in message, message
    after = await tool(u_staff, "count_working_days", week, base + 1)
    assert after["working_days"] == before["working_days"] - 1

    async with factory() as session:
        event = await session.scalar(
            select(CompanyEvent).where(CompanyEvent.title == f"Nghỉ lễ {tag}")
        )
        queued = await session.scalar(
            select(func.count())
            .select_from(ChatOutbox)
            .where(
                ChatOutbox.user_id.in_([u_intern.id, u_staff.id]),
                ChatOutbox.source == "announcement",
            )
        )
        # Keep the shared test database's outbox from sending these.
        for row in (
            await session.scalars(select(ChatOutbox).where(ChatOutbox.created_by == hr.id))
        ).all():
            row.status = "cancelled"
        await session.commit()
    assert event.is_day_off and event.announced_count >= 2 and queued == 2

    # Everyone can look it up; a department event stays within that department.
    seen = await tool(u_intern, "list_company_events", {"keyword": tag}, base)
    assert [e["title"] for e in seen["events"]] == [f"Nghỉ lễ {tag}"]
    async with factory() as session:
        fresh_hr = await session.get(User, hr.id)
        await company_events.publish(
            session,
            fresh_hr,
            company_events.clean_event(
                {
                    "title": f"Họp kỹ thuật {tag}",
                    "kind": "event",
                    "start_date": monday.isoformat(),
                    "notify": False,
                    "department_id": str(tech.id),
                },
                today,
            ),
            channel="test",
        )
        await session.commit()
    async with factory() as session:
        denials_before = await session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "permission_denied")
        )
    tech_view = await tool(u_intern, "list_company_events", {"keyword": tag}, base)
    sales_view = await tool(u_staff, "list_company_events", {"keyword": tag}, base + 1)
    assert len(tech_view["events"]) == 2 and len(sales_view["events"]) == 1
    # Reading the calendar is not an access attempt: no denial lands in the audit log.
    async with factory() as session:
        denials_after = await session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "permission_denied")
        )
    assert denials_after == denials_before

    # An announcement can target a group such as interns only.
    group = await tool(
        hr,
        "send_announcement",
        {
            "text": "Link đăng ký project cho TTS",
            "employee_group": "thực tập",
            "department_name": f"Kỹ thuật {tag}",
        },
        base + 2,
    )
    assert "(1 người" in group["summary"], group
    nobody = await tool(
        hr,
        "send_announcement",
        {"text": "Thông báo thử nghiệm", "employee_group": "không ai thuộc nhóm này"},
        base + 2,
    )
    assert "không có nhân viên" in nobody["error"].lower()

    # Cancelling a holiday makes the day a working day again.
    async with factory() as session:
        fresh_hr = await session.get(User, hr.id)
        stored = await session.get(CompanyEvent, event.id)
        await company_events.cancel(session, fresh_hr, stored, channel="test")
        await session.commit()
    restored = await tool(u_staff, "count_working_days", week, base + 1)
    assert restored["working_days"] == before["working_days"]

    async with factory() as session:
        found = await upcoming_birthdays(session, today, 0)
    assert any(employee.employee_code == f"I-{tag}" for employee, _ in found)
    await engine.dispose()
