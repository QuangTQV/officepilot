import os
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

from apps.core.app.config import get_settings
from apps.workers import hr_reminders as hr
from apps.workers.hr_reminders import ContractLine, ReminderConfig, StaleLine, format_digest

TODAY = date(2026, 12, 16)
CONFIG = ReminderConfig(
    enabled=True, hour=8, contract_days=30, stale_hours=24, timezone="Asia/Ho_Chi_Minh"
)


def test_digest_is_none_when_nothing_is_due():
    assert format_digest(TODAY, [], []) is None


def test_digest_lists_contracts_by_end_date_and_summarizes_waiting_requests():
    text = format_digest(
        TODAY,
        [
            ContractLine("NV02", "Trần B", "HD-02", date(2026, 12, 30)),
            ContractLine("NV01", "Nguyễn A", "HD-01", TODAY),
        ],
        [StaleLine("email", 30), StaleLine("chat", 50), StaleLine("email", 26)],
    )
    assert text.splitlines()[0] == f"{get_settings().assistant_name} – nhắc việc HR ngày 16/12/2026"
    first, second = (line for line in text.splitlines() if line.startswith("- "))
    assert "Nguyễn A (NV01), HĐ HD-01: hết hạn 16/12/2026 (hôm nay)" in first
    assert "còn 14 ngày" in second
    assert "chờ xác minh quá hạn: 3 (2 từ email, 1 từ chat); lâu nhất 50 giờ" in text


def test_digest_caps_long_contract_lists():
    contracts = [
        ContractLine(f"NV{i:02}", f"Người {i}", f"HD-{i}", TODAY + timedelta(days=i))
        for i in range(20)
    ]
    text = format_digest(TODAY, contracts, [])
    assert text.count("\n- NV") == 0  # names come first, codes in parentheses
    assert "… và 5 hợp đồng khác" in text


def test_config_clamps_bad_values(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HR_REMINDER_HOUR", "99")
    monkeypatch.setenv("HR_REMINDER_CONTRACT_DAYS", "abc")
    monkeypatch.setenv("HR_REMINDERS_ENABLED", "no")
    config = hr.load_config()
    assert config.hour == 23 and config.contract_days == 30 and not config.enabled


@pytest.mark.parametrize(
    ("config", "now", "token"),
    [
        (CONFIG, datetime(2026, 12, 16, 0, 30, tzinfo=UTC), "t"),  # 07:30 in Vietnam
        (
            ReminderConfig(False, 8, 30, 24, "Asia/Ho_Chi_Minh"),
            datetime(2026, 12, 16, 3, tzinfo=UTC),
            "t",
        ),
        (CONFIG, datetime(2026, 12, 16, 3, tzinfo=UTC), ""),
    ],
)
async def test_run_once_does_not_touch_the_database_before_it_is_due(
    monkeypatch: pytest.MonkeyPatch, config, now, token
):
    monkeypatch.setenv("TELEGRAM_EXEC_BOT_TOKEN", token)

    def fail():
        raise AssertionError("database must not be opened")

    monkeypatch.setattr(hr, "SessionLocal", fail)
    assert await hr.run_once(now=now, config=config) == 0


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_digests_respect_scope_renewals_and_send_once_per_day(
    monkeypatch: pytest.MonkeyPatch,
):
    from sqlalchemy import delete, select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.models.email import VerificationItem
    from apps.core.app.models.hr import (
        Department,
        Employee,
        EmployeeContract,
        Permission,
        Role,
        RolePermission,
        User,
        UserScopeDepartment,
    )
    from apps.core.app.models.operations import SystemSetting
    from apps.core.app.rbac.seed import seed_rbac

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6]
    now = datetime(2026, 12, 16, 3, 0, tzinfo=UTC)  # 10:00 in Vietnam
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        create = await session.scalar(
            select(Permission).where(Permission.code == "contract.create")
        )
        # Give deputy directors contract.create so their department-only contract scope is used.
        if not await session.scalar(
            select(RolePermission).where(
                RolePermission.role_id == roles["deputy_director"].id,
                RolePermission.permission_id == create.id,
            )
        ):
            session.add(
                RolePermission(
                    role_id=roles["deputy_director"].id, permission_id=create.id, scope="all"
                )
            )
        sales = Department(name=f"Sales {tag}")
        ops = Department(name=f"Ops {tag}")
        session.add_all([sales, ops])
        await session.flush()

        def person(code: str, dept: Department) -> Employee:
            return Employee(employee_code=f"{code}-{tag}", full_name=code, department_id=dept.id)

        a, b, c, d = (person("A", sales), person("B", ops), person("C", sales), person("D", ops))
        session.add_all([a, b, c, d])
        await session.flush()

        def contract(no: str, emp: Employee, start: date, end: date | None, status="active"):
            return EmployeeContract(
                employee_id=emp.id,
                contract_no=f"{no}-{tag}",
                contract_type="fixed",
                start_date=start,
                end_date=end,
                status=status,
            )

        session.add_all(
            [
                contract("A1", a, date(2025, 1, 1), date(2026, 12, 31)),  # due, sales
                contract("B1", b, date(2025, 1, 1), date(2027, 1, 5)),  # due, ops
                contract("C1", c, date(2025, 1, 1), date(2026, 12, 20)),  # renewed below
                contract("C2", c, date(2026, 12, 21), date(2027, 12, 20), status="draft"),
                contract("D1", d, date(2025, 1, 1), date(2027, 6, 1)),  # outside 30 days
            ]
        )
        hr_user = User(role_id=roles["hr"].id, telegram_user_id=900000 + int(tag, 16) % 9999)
        deputy = User(
            role_id=roles["deputy_director"].id,
            employee_id=a.id,
            telegram_user_id=800000 + int(tag, 16) % 9999,
        )
        staff = User(role_id=roles["employee"].id, telegram_user_id=700000 + int(tag, 16) % 9999)
        session.add_all([hr_user, deputy, staff])
        await session.flush()
        # Department scope comes from the departments assigned to the user.
        session.add(UserScopeDepartment(user_id=deputy.id, department_id=sales.id))
        session.add(
            VerificationItem(
                item_type="leave_request",
                source="chat",
                reason_code="CHAT_LEAVE_SUBMISSION",
                status="open",
                payload={},
                created_at=now - timedelta(hours=30),
            )
        )
        await session.execute(delete(SystemSetting).where(SystemSetting.key == hr.STATE_KEY))
        await session.commit()

    monkeypatch.setattr(hr, "SessionLocal", factory)
    async with factory() as session:
        digests = await hr.build_digests(session, now, CONFIG)
        await session.rollback()
    hr_text = digests[hr_user.id][1]
    assert f"A1-{tag}" in hr_text and f"B1-{tag}" in hr_text
    assert f"C1-{tag}" not in hr_text, "renewed contract must not be reminded"
    assert f"D1-{tag}" not in hr_text, "contract outside the window"
    assert "chờ xác minh quá hạn" in hr_text
    deputy_text = digests[deputy.id][1]
    assert f"A1-{tag}" in deputy_text and f"B1-{tag}" not in deputy_text, "department scope"
    assert "chờ xác minh" not in deputy_text, "deputy cannot resolve verifications"
    assert staff.id not in digests

    sent: list[int] = []

    async def fake_send(_http, user, _text):
        sent.append(user.telegram_user_id)
        return user.telegram_user_id != deputy.telegram_user_id  # deputy fails first time

    monkeypatch.setenv("TELEGRAM_EXEC_BOT_TOKEN", "test-token")
    monkeypatch.setattr(hr, "_send", fake_send)
    first = await hr.run_once(now=now, config=CONFIG)
    assert hr_user.telegram_user_id in sent and first >= 1
    sent.clear()
    await hr.run_once(now=now + timedelta(minutes=10), config=CONFIG)
    assert hr_user.telegram_user_id not in sent, "no second digest the same day"
    assert deputy.telegram_user_id in sent, "failed delivery is retried"
    await engine.dispose()
