import os
import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.fernet import Fernet

from apps.agent_runtime.relative_dates import withhold_leave_drafting
from apps.core.app.config import get_settings
from apps.core.app.services import attendance
from apps.telegram_gateway import job_api
from apps.workers import queue_worker

TODAY = date(2026, 12, 17)  # Thursday


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("INTERNAL_TOKEN", "t" * 40)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _draft(**overrides):
    values = {
        "exception_type": "late",
        "exception_date": "2026-12-18",
        "session": None,
        "minutes": 30,
        "reason": "  tắc   đường ",
        "today": TODAY,
    }
    values.update(overrides)
    return attendance.validate_draft(**values)


def test_approved_leave_covers_only_the_reported_part_of_the_day():
    from types import SimpleNamespace

    day = date(2026, 12, 21)
    full = SimpleNamespace(start_date=day, end_date=day, start_session="full", end_session="full")
    morning = SimpleNamespace(start_date=day, end_date=day, start_session="am", end_session="am")
    late = _draft(exception_date="2026-12-21")
    afternoon_off = _draft(exception_type="absent", exception_date="2026-12-21", session="pm")
    assert attendance._leave_covers(full, day, late)
    assert not attendance._leave_covers(morning, day, late)
    assert not attendance._leave_covers(morning, day, afternoon_off)
    assert attendance._leave_covers(full, day, afternoon_off)


def test_drafts_are_validated_and_described_with_the_weekday():
    late = _draft()
    assert late.reason == "tắc đường" and late.session == "full"
    assert attendance.describe(late) == "Đi muộn khoảng 30 phút, Thứ Sáu 18/12/2026"
    absent = _draft(exception_type="absent", session="am", minutes=None)
    assert attendance.describe(absent) == "Vắng mặt buổi sáng, Thứ Sáu 18/12/2026"
    wfh = _draft(exception_type="wfh", minutes=45)  # minutes do not apply to a remote day
    assert wfh.minutes is None and attendance.describe(wfh).startswith("Làm việc từ xa cả ngày")
    assert _draft(minutes=None).minutes is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"exception_type": "nghỉ phép"},
        {"exception_date": "18/12/2026"},
        {"exception_date": (TODAY - timedelta(days=32)).isoformat()},
        {"exception_date": (TODAY + timedelta(days=91)).isoformat()},
        {"minutes": 0},
        {"minutes": 600},
        {"exception_type": "absent", "session": "tối", "minutes": None},
    ],
)
def test_invalid_drafts_are_refused_with_a_message(overrides):
    with pytest.raises(attendance.AttendanceError):
        _draft(**overrides)


def test_attendance_drafting_is_withheld_when_dates_are_offered_as_options():
    tools = {"report_attendance_exception", "submit_leave_request", "get_leave_balance"}
    message = "Mai hoặc thứ Hai tuần sau em xin đi muộn, cứ chọn giúp em"
    assert withhold_leave_drafting(tools, message, TODAY) == {
        "report_attendance_exception",
        "submit_leave_request",
    }
    assert withhold_leave_drafting(tools, "Mai em đi muộn 30 phút", TODAY) == set()


def test_worker_treats_the_attendance_draft_as_a_confirmation():
    result = {"status": "awaiting_sender_confirmation", "confirm_command": "/confirm ABCD2345"}
    assert queue_worker.confirmation_code_from("report_attendance_exception", result) == "ABCD2345"


async def test_confirm_chain_reaches_attendance_before_handoff(monkeypatch):
    def response(code: int, body: dict) -> httpx.Response:
        return httpx.Response(code, json=body, request=httpx.Request("POST", "http://core"))

    monkeypatch.setattr(job_api, "confirm_mcp_tool", AsyncMock(return_value=None))
    monkeypatch.setattr(
        job_api, "confirm_leave_submission", AsyncMock(return_value=response(404, {}))
    )
    handoff = AsyncMock(return_value=response(404, {}))
    monkeypatch.setattr(job_api, "confirm_hr_handoff", handoff)
    monkeypatch.setattr(
        job_api,
        "confirm_attendance",
        AsyncMock(
            return_value=response(200, {"summary": "Đi muộn khoảng 30 phút, Thứ Sáu 18/12/2026"})
        ),
    )
    text = await job_api.confirm_by_code("telegram", 5, "ABCD2345")
    assert text.startswith("Đã ghi nhận: Đi muộn khoảng 30 phút")
    handoff.assert_not_awaited()

    conflict = response(409, {"detail": "Mã xác nhận đã hết hạn. Hãy nhắn lại cho trợ lý."})
    assert "hết hạn" in job_api.format_attendance_confirmation(conflict)


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_report_confirm_review_on_postgres():
    from fastapi import Depends
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.agent_runtime import hr_tools
    from apps.core.app.api import dependencies
    from apps.core.app.db import get_db
    from apps.core.app.main import app
    from apps.core.app.models.audit import AuditLog
    from apps.core.app.models.hr import AttendanceException, Employee, Role, User
    from apps.core.app.rbac.seed import seed_rbac

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6].upper()
    tg_id = int(uuid.uuid4().int % 10**9) + 10**9
    started = datetime.now(UTC)
    today = hr_tools._local_today()
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        emp = Employee(employee_code=f"A-{tag}", full_name="Người báo", status="active")
        emp2 = Employee(employee_code=f"B-{tag}", full_name="Người khác", status="active")
        session.add_all([emp, emp2])
        await session.flush()
        staff = User(role_id=roles["employee"].id, employee_id=emp.id, telegram_user_id=tg_id)
        other = User(role_id=roles["employee"].id, employee_id=emp2.id, telegram_user_id=tg_id + 1)
        hr = User(role_id=roles["hr"].id, dashboard_username=f"hr-{tag.lower()}")
        session.add_all([staff, other, hr])
        await session.commit()

    async def tool(user_id, name, args, platform_user_id):
        async with factory() as session:
            user = await session.get(User, user_id)
            result = await hr_tools.execute_hr_tool(
                session, user, name, args, platform="telegram", platform_user_id=platform_user_id
            )
            await session.commit()
            return result

    workday = today
    while workday.weekday() >= 5:  # the calendar's default working days are Monday-Friday
        workday -= timedelta(days=1)
    day = workday.isoformat()
    saturday = today + timedelta(days=(5 - today.weekday()) % 7 or 7)
    weekend = await tool(
        staff.id,
        "report_attendance_exception",
        {"exception_type": "late", "date": saturday.isoformat(), "minutes": 20},
        tg_id,
    )
    assert "không phải ngày làm việc" in weekend["error"], weekend
    drafted = await tool(
        staff.id,
        "report_attendance_exception",
        {"exception_type": "late", "date": day, "minutes": 20, "reason": "tắc đường"},
        tg_id,
    )
    assert drafted["status"] == "awaiting_sender_confirmation", drafted
    code = drafted["confirm_command"].split()[-1]
    # Someone else's chat account cannot draft for this user.
    spoofed = await tool(
        staff.id, "report_attendance_exception", {"exception_type": "absent", "date": day}, 999
    )
    assert "không khớp" in spoofed["error"]
    # The second, cancelled draft
    cancel_me = await tool(
        staff.id, "report_attendance_exception", {"exception_type": "wfh", "date": day}, tg_id
    )
    cancel_code = cancel_me["confirm_command"].split()[-1]

    async def override_db():
        async with factory() as s:
            yield s

    current = {"user": hr.id}

    async def override_user(s=Depends(get_db)):
        return await s.get(User, current["user"])

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[dependencies.get_current_user] = override_user
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    headers = {"X-Internal-Token": "t" * 40}
    month = workday.strftime("%Y-%m")
    try:

        async def confirm(code_value, tg=tg_id):
            return await client.post(
                "/api/v1/attendance/confirm",
                json={"platform": "telegram", "telegram_user_id": tg, "code": code_value},
                headers=headers,
            )

        assert (await confirm(code, tg_id + 1)).status_code == 404  # not the sender
        listed = (await client.get(f"/api/v1/attendance?month={month}")).json()
        assert not [i for i in listed["items"] if i["employee_code"] == f"A-{tag}"]  # unconfirmed

        confirmed = await confirm(code)
        assert confirmed.status_code == 200 and confirmed.json()["status"] == "logged"
        again = await confirm(code)
        assert again.status_code == 404  # the code is cleared once used

        cancelled = await client.post(
            "/api/v1/confirmations/cancel",
            json={"platform": "telegram", "telegram_user_id": tg_id, "code": cancel_code},
            headers=headers,
        )
        assert cancelled.status_code == 200
        after_cancel = await confirm(cancel_code)
        assert after_cancel.status_code == 409 and "hủy" in after_cancel.json()["detail"]

        duplicate = await tool(
            staff.id, "report_attendance_exception", {"exception_type": "late", "date": day}, tg_id
        )
        assert "không cần báo lại" in duplicate["error"]

        # Re-sending a request replaces the sender's own unconfirmed draft.
        absent = {"exception_type": "absent", "date": day}
        first = await tool(staff.id, "report_attendance_exception", absent, tg_id)
        second = await tool(staff.id, "report_attendance_exception", absent, tg_id)
        assert second["status"] == "awaiting_sender_confirmation", second
        assert (await confirm(first["confirm_command"].split()[-1])).status_code in (404, 409)
        replaced = await confirm(second["confirm_command"].split()[-1])
        assert replaced.status_code == 200

        listed = (await client.get(f"/api/v1/attendance?month={month}")).json()
        mine = [i for i in listed["items"] if i["employee_code"] == f"A-{tag}"]
        assert sorted((i["type"], i["minutes"], i["status"]) for i in mine) == [
            ("absent", None, "logged"),
            ("late", 20, "logged"),
        ]
        assert mine[0]["employee_name"] == "Người báo" and listed["can_acknowledge"] is True
        summary = [s for s in listed["summary"] if s["employee_code"] == f"A-{tag}"]
        assert summary[0]["late"] == 1 and summary[0]["late_minutes"] == 20

        pending = (await client.get(f"/api/v1/attendance?month={month}&state=pending")).json()
        assert mine[0]["id"] in {i["id"] for i in pending["items"]}

        # Employees see only their own records and cannot acknowledge.
        current["user"] = other.id
        theirs = (await client.get(f"/api/v1/attendance?month={month}")).json()
        assert all(i["employee_code"] == f"B-{tag}" for i in theirs["items"])
        assert theirs["can_acknowledge"] is False
        denied = await client.post(f"/api/v1/attendance/{mine[0]['id']}/acknowledge", json={})
        assert denied.status_code == 403

        current["user"] = hr.id
        acked = await client.post(
            f"/api/v1/attendance/{mine[0]['id']}/acknowledge", json={"note": "Đã nhắc"}
        )
        assert acked.status_code == 200 and acked.json()["status"] == "acknowledged"
        twice = await client.post(f"/api/v1/attendance/{mine[0]['id']}/acknowledge", json={})
        assert twice.status_code == 409
    finally:
        await client.aclose()
        app.dependency_overrides.clear()

    own = await tool(staff.id, "list_attendance_exceptions", {}, tg_id)
    assert own["counts"] == {"Đi muộn": 1, "Vắng mặt": 1} and own["late_minutes_total"] == 20
    # Models often pass the sender's own code; that must not read as "not allowed".
    named = await tool(staff.id, "list_attendance_exceptions", {"employee_code": f"A-{tag}"}, tg_id)
    assert named["counts"] == own["counts"]
    peek = await tool(other.id, "list_attendance_exceptions", {"employee_code": f"A-{tag}"}, tg_id)
    assert "chính mình" in peek["error"]

    async with factory() as session:
        statuses = (
            await session.scalars(
                select(AttendanceException.status).where(
                    AttendanceException.employee_id == emp.id
                )
            )
        ).all()
        assert sorted(statuses) == ["acknowledged", "cancelled", "cancelled", "logged"]
        actions = (
            await session.scalars(
                select(AuditLog.action).where(
                    AuditLog.object_type.in_(("attendance_exception", "attendance_confirmation")),
                    AuditLog.occurred_at >= started,
                )
            )
        ).all()
        for expected in (
            "attendance_exception_prepared",
            "attendance_exception_confirmed",
            "attendance_exception_acknowledged",
            "chat_confirmation_cancelled",
        ):
            assert expected in actions
    await engine.dispose()
