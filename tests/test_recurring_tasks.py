import os
import uuid
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from apps.core.app.services.lunar import to_lunar
from apps.core.app.services.recurring_tasks import (
    ASSUMED_NOTE,
    describe_rule,
    parse_rule,
    reminder_for,
    rows_from_sheet,
)
from apps.workers.hr_reminders import TaskLines, format_digest


@pytest.mark.parametrize(
    ("solar", "lunar"),
    [
        (date(2026, 2, 17), (1, 1, False)),  # Tết Bính Ngọ
        (date(2026, 3, 3), (15, 1, False)),  # rằm tháng Giêng
        (date(2026, 9, 25), (15, 8, False)),  # Trung thu
        (date(2027, 2, 6), (1, 1, False)),
        (date(2026, 2, 10), (23, 12, False)),  # ông Công ông Táo
        (date(2023, 3, 22), (1, 2, True)),  # tháng 2 nhuận
        (date(2025, 7, 25), (1, 6, True)),  # tháng 6 nhuận
        (date(2025, 8, 23), (1, 7, False)),
    ],
)
def test_lunar_dates_match_the_vietnamese_calendar(solar, lunar):
    result = to_lunar(solar)
    assert (result.day, result.month, result.leap) == lunar


def _task(frequency, **rule):
    values = {"weekday": None, "month_day": None, "lunar_days": None, "lead_days": 0}
    values.update(rule)
    return SimpleNamespace(frequency=frequency, **values)


def test_when_tasks_fall_due():
    monday = _task("weekly", weekday=0)
    assert reminder_for(monday, date(2026, 12, 21)) == date(2026, 12, 21)
    assert reminder_for(monday, date(2026, 12, 22)) is None
    on_27th = _task("monthly", month_day=27)
    assert reminder_for(on_27th, date(2026, 12, 27)) == date(2026, 12, 27)
    on_31st = _task("monthly", month_day=31)
    assert reminder_for(on_31st, date(2027, 2, 28)) == date(2027, 2, 28)  # short month
    last = _task("monthly", month_day=-1)
    assert reminder_for(last, date(2026, 12, 31)) and not reminder_for(last, date(2026, 12, 30))
    altar = _task("lunar_monthly", lunar_days=[1, 15], lead_days=1)
    assert reminder_for(altar, date(2026, 3, 2)) == date(2026, 3, 3)  # the day before rằm
    assert reminder_for(altar, date(2026, 3, 3)) is None
    assert reminder_for(_task("on_demand"), date(2026, 12, 21)) is None
    assert reminder_for(_task("daily", lead_days=3), date(2026, 12, 21)) == date(2026, 12, 21)
    assert describe_rule(altar) == "Âm lịch: mùng 1, ngày rằm (nhắc trước 1 ngày)"
    assert describe_rule(last) == "Ngày cuối mỗi tháng"


@pytest.mark.parametrize(
    ("frequency", "note", "expected"),
    [
        ("Hàng ngày", "", ("daily", None, None, None)),
        ("Hàng tuần", "Mở form vào thứ 2, đóng thứ 3", ("weekly", 0, None, None)),
        ("Hàng tháng", "Ngày 27 hàng tháng", ("monthly", None, 27, None)),
        ("Hàng tháng", "Xuất báo cáo vào ngày đầu tháng", ("monthly", None, 1, None)),
        ("Hàng tháng", "Tuần cuối/Khi thấy gần hết", ("monthly", None, -1, None)),
        ("Mùng 1, ngày rằm, ngày lễ", "", ("lunar_monthly", None, None, (1, 15))),
        ("Thỉnh thoảng (1 tuần 2-3 lần)", "", ("on_demand", None, None, None)),
        ("Khi có phát sinh", "", ("on_demand", None, None, None)),
    ],
)
def test_sheet_frequencies_become_rules(frequency, note, expected):
    rule = parse_rule(frequency, note)
    assert (rule.frequency, rule.weekday, rule.month_day, rule.lunar_days) == expected


def test_a_checklist_sheet_is_read_with_its_notes():
    rows = [
        ("Danh sách công việc (mẫu)", None, None, None),
        ("STT", "Công việc", "Tần suất", "Ghi chú"),
        (1, "Tưới cây", "Hàng ngày", None),
        (2, "Gửi bảng kê cho bộ phận A", "Hàng tháng", "Ngày 25 hàng tháng"),
        (3, "Kiểm tra kho", "Hàng tháng", None),
        (4, None, "Hàng tuần", None),
    ]
    tasks = rows_from_sheet(rows, "hanh_chinh")
    assert [t["title"] for t in tasks] == ["Tưới cây", "Gửi bảng kê cho bộ phận A", "Kiểm tra kho"]
    assert tasks[1]["month_day"] == 25 and "Ngày 25" in tasks[1]["note"]
    assert tasks[2]["month_day"] == 1 and ASSUMED_NOTE in tasks[2]["note"]


def test_digest_lists_due_tasks_and_pending_attendance():
    text = format_digest(
        date(2026, 12, 27),
        [],
        [],
        tasks=TaskLines(dated=["- Gửi bảng kê cho bộ phận A"], daily=["Tưới cây", "Mở cửa sổ"]),
        attendance_pending=2,
    )
    assert "Việc định kỳ hôm nay (3):" in text
    assert "- Gửi bảng kê cho bộ phận A" in text and "- Hằng ngày: Tưới cây; Mở cửa sổ" in text
    assert "chờ HR xem: 2." in text
    assert format_digest(date(2026, 12, 27), [], [], tasks=TaskLines()) is None


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_checklist_api_and_digest_on_postgres():
    import httpx
    from fastapi import Depends
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.api import dependencies
    from apps.core.app.db import get_db
    from apps.core.app.main import app
    from apps.core.app.models.hr import Employee, RecurringTask, Role, User
    from apps.core.app.rbac.seed import seed_rbac
    from apps.workers import hr_reminders

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6]
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        emp = Employee(employee_code=f"T-{tag}".upper(), full_name="Nhân viên", status="active")
        session.add(emp)
        await session.flush()
        hr = User(
            role_id=roles["hr"].id,
            dashboard_username=f"hr-{tag}",
            telegram_user_id=int(uuid.uuid4().int % 10**9) + 10**9,
        )
        staff = User(role_id=roles["employee"].id, employee_id=emp.id)
        session.add_all([hr, staff])
        await session.commit()

    async def override_db():
        async with factory() as s:
            yield s

    current = {"user": hr.id}

    async def override_user(s=Depends(get_db)):
        return await s.get(User, current["user"])

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[dependencies.get_current_user] = override_user
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    title = f"Gửi bảng kê {tag}"
    try:
        created = await client.post(
            "/api/v1/recurring-tasks",
            json={"title": title, "frequency": "monthly", "month_day": 27, "weekday": 3},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["weekday"] is None and body["rule"] == "Ngày 27 hằng tháng"
        bad = await client.post(
            "/api/v1/recurring-tasks", json={"title": "Thiếu thứ", "frequency": "weekly"}
        )
        assert bad.status_code == 422
        listed = (await client.get("/api/v1/recurring-tasks?on=2026-12-27")).json()
        mine = [i for i in listed["items"] if i["title"] == title]
        assert mine[0]["due_today"] is True and listed["lunar"]["month"] == 11

        current["user"] = staff.id
        assert (await client.get("/api/v1/recurring-tasks")).status_code == 403
        current["user"] = hr.id

        paused = await client.put(
            f"/api/v1/recurring-tasks/{body['id']}",
            json={"title": title, "frequency": "monthly", "month_day": 27, "active": False},
        )
        assert paused.status_code == 200 and paused.json()["due_today"] is False
    finally:
        await client.aclose()
        app.dependency_overrides.clear()

    now = datetime(2026, 12, 27, 2, 0, tzinfo=UTC)  # 09:00 in Hà Nội
    async with factory() as session:
        task = await session.get(RecurringTask, uuid.UUID(body["id"]))
        task.active = True
        await session.commit()
        digests = await hr_reminders.build_digests(session, now, hr_reminders.load_config())
        assert hr.id in digests
        assert f"- {title}" in digests[hr.id][1]
        assert staff.id not in digests
        task.active = False
        await session.commit()
    await engine.dispose()
