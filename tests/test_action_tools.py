import os
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.fernet import Fernet

from apps.agent_runtime import action_tools, hr_tools
from apps.core.app.config import get_settings
from apps.core.app.services import chat_outbox
from apps.core.app.services.tool_catalog import TOOL_INFO
from apps.telegram_gateway import job_api
from apps.workers import queue_worker


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("INTERNAL_TOKEN", "t" * 40)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_every_action_tool_is_registered_with_permission_and_catalog_entry():
    names = {tool.name for tool in hr_tools.TOOLS}
    for tool in action_tools.ACTION_TOOLS:
        assert tool.name in names
        assert hr_tools.TOOL_PERMISSIONS[tool.name] == action_tools.ACTION_TOOL_PERMISSIONS[
            tool.name
        ]
        assert tool.name in TOOL_INFO
    assert action_tools.ACTION_CONFIRMING_TOOLS <= hr_tools.CONFIRMING_TOOLS


def test_worker_reads_the_code_of_a_cancel_draft():
    result = {"status": "awaiting_sender_confirmation", "confirm_command": "/confirm ABCD2345"}
    assert queue_worker.confirmation_code_from("cancel_my_request", result) == "ABCD2345"


def test_reminder_time_must_be_a_near_future_local_time():
    now = datetime(2026, 12, 17, 3, 0, tzinfo=UTC)  # 10:00 in Hanoi
    moment = chat_outbox.parse_local_time("2026-12-18 09:30", now)
    assert moment.astimezone(UTC) == datetime(2026, 12, 18, 2, 30, tzinfo=UTC)
    assert chat_outbox.parse_local_time("2026-12-18T09:30", now) == moment
    for bad in ("2026-12-17 09:00", "2027-06-01 09:00", "18/12/2026 09:30"):
        with pytest.raises(chat_outbox.OutboxError):
            chat_outbox.parse_local_time(bad, now)


async def test_confirm_chain_runs_actions_before_handoffs(monkeypatch):
    def response(code: int, body: dict) -> httpx.Response:
        return httpx.Response(code, json=body, request=httpx.Request("POST", "http://core"))

    monkeypatch.setattr(job_api, "confirm_mcp_tool", AsyncMock(return_value=None))
    for name in ("confirm_leave_submission", "confirm_attendance"):
        monkeypatch.setattr(job_api, name, AsyncMock(return_value=response(404, {})))
    handoff = AsyncMock(return_value=response(404, {}))
    monkeypatch.setattr(job_api, "confirm_hr_handoff", handoff)
    monkeypatch.setattr(
        job_api,
        "confirm_agent_action",
        AsyncMock(return_value=response(200, {"message": "Đã hủy lời nhắc."})),
    )
    assert await job_api.confirm_by_code("telegram", 5, "ABCD2345") == "Đã hủy lời nhắc."
    handoff.assert_not_awaited()
    conflict = response(409, {"detail": "Mã xác nhận đã hết hạn. Hãy nhắn lại để nhận mã mới."})
    assert "hết hạn" in job_api.format_agent_action_confirmation(conflict)


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_self_service_and_hr_actions_on_postgres(monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.models.actions import AgentAction, ChatOutbox
    from apps.core.app.models.assistant import HrHandoff
    from apps.core.app.models.email import VerificationItem
    from apps.core.app.models.hr import (
        AttendanceException,
        Employee,
        LeaveRequest,
        RecurringTask,
        Role,
        User,
    )
    from apps.core.app.rbac.seed import seed_rbac
    from apps.core.app.services import agent_actions, hr_handoffs

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6].upper()
    base = int(uuid.uuid4().int % 10**9) + 10**9
    today = action_tools._today()
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        emp = Employee(employee_code=f"S-{tag}", full_name="Người dùng", status="active")
        emp2 = Employee(employee_code=f"O-{tag}", full_name="Người khác", status="active")
        session.add_all([emp, emp2])
        await session.flush()
        staff = User(role_id=roles["employee"].id, employee_id=emp.id, telegram_user_id=base)
        other = User(role_id=roles["employee"].id, employee_id=emp2.id, telegram_user_id=base + 1)
        hr = User(
            role_id=roles["hr"].id,
            dashboard_username=f"hr-{tag.lower()}",
            telegram_user_id=base + 2,
        )
        session.add_all([staff, other, hr])
        await session.flush()
        upcoming = LeaveRequest(
            employee_id=emp.id,
            leave_type="annual",
            start_date=today + timedelta(days=20),
            end_date=today + timedelta(days=21),
            start_session="full",
            end_session="full",
            days=2,
            status="approved",
            created_by="test",
        )
        logged = AttendanceException(
            employee_id=emp.id,
            exception_date=today,
            exception_type="late",
            minutes=15,
            session="full",
            status="logged",
            created_by=staff.id,
            platform="telegram",
            platform_user_id=base,
        )
        reviewed = AttendanceException(
            employee_id=emp.id,
            exception_date=today - timedelta(days=1),
            exception_type="late",
            minutes=10,
            session="full",
            status="acknowledged",
            created_by=staff.id,
            platform="telegram",
            platform_user_id=base,
        )
        task = RecurringTask(title=f"Kiểm tra hòm thư {tag}", category="khac", frequency="daily")
        session.add_all([upcoming, logged, reviewed, task])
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

    try:
        # Working days use the configured calendar, not the model's arithmetic.
        monday = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
        counted = await tool(
            staff,
            "count_working_days",
            {"start_date": monday.isoformat(), "end_date": (monday + timedelta(6)).isoformat()},
            base,
        )
        assert counted["working_days"] == 5 and len(counted["not_counted"]) == 2

        # A reminder is scheduled for the sender and can be cancelled with a code.
        when = (datetime.now(UTC) + timedelta(days=2)).astimezone(
            __import__("zoneinfo").ZoneInfo(chat_outbox.local_zone())
        )
        reminder = await tool(
            staff,
            "schedule_reminder",
            {"text": "Nộp giấy khám sức khỏe", "remind_at": f"{when:%Y-%m-%d %H:%M}"},
            base,
        )
        assert reminder["status"] == "scheduled", reminder

        mine = await tool(staff, "get_my_requests", {}, base)
        assert [r["text"] for r in mine["reminders"]] == ["Nộp giấy khám sức khỏe"]
        assert [a["id"] for a in mine["approved_upcoming_leave"]] == [str(upcoming.id)]
        cancellable = {a["id"]: a["can_cancel"] for a in mine["attendance_reports"]}
        assert cancellable == {str(logged.id): True, str(reviewed.id): False}

        # Someone else cannot cancel these, and the code only works for its own sender.
        stolen = await tool(
            other, "cancel_my_request", {"target": "reminder", "id": reminder["id"]}, base + 1
        )
        assert "Không tìm thấy" in stolen["error"]
        draft = await tool(
            staff, "cancel_my_request", {"target": "reminder", "id": reminder["id"]}, base
        )
        assert draft["status"] == "awaiting_sender_confirmation", draft
        assert isinstance(await confirm(staff, draft, base + 9), agent_actions.ActionNotFound)
        assert await confirm(staff, draft, base) == "Đã hủy lời nhắc."
        again = await confirm(staff, draft, base)
        assert isinstance(again, agent_actions.ActionNotFound)  # the code is single-use

        # Attendance: a report HR has not reviewed can be withdrawn, a reviewed one cannot.
        refused = await tool(
            staff, "cancel_my_request", {"target": "attendance", "id": str(reviewed.id)}, base
        )
        assert "HR đã xem" in refused["error"]
        draft = await tool(
            staff, "cancel_my_request", {"target": "attendance", "id": str(logged.id)}, base
        )
        assert "Đã hủy bản báo" in await confirm(staff, draft, base)

        # An approved leave is never cancelled by the assistant: HR receives a request.
        draft = await tool(
            staff, "cancel_my_request", {"target": "approved_leave", "id": str(upcoming.id)}, base
        )
        assert "HR đồng ý" in draft["summary"]
        assert "Đã gửi HR" in await confirm(staff, draft, base)
        twice = await tool(
            staff, "cancel_my_request", {"target": "approved_leave", "id": str(upcoming.id)}, base
        )
        assert "HR đang xem xét" in str(await confirm(staff, twice, base))

        # An expired draft does nothing.
        draft = await tool(
            staff, "request_profile_update", {"field": "phone", "new_value": "0900000000"}, base
        )
        assert draft["status"] == "awaiting_sender_confirmation", draft
        late = await tool(
            staff, "cancel_my_request", {"target": "attendance", "id": str(reviewed.id)}, base
        )
        assert "error" in late

        async with factory() as session:
            leave = await session.get(LeaveRequest, upcoming.id)
            assert leave.status == "approved"  # untouched until HR decides
            asks = (
                await session.scalars(
                    select(VerificationItem).where(
                        VerificationItem.requester_user_id == staff.id,
                        VerificationItem.reason_code == "LEAVE_CANCELLATION_REQUIRES_HR",
                    )
                )
            ).all()
            assert len(asks) == 1 and asks[0].status == "open"
            assert (await session.get(AttendanceException, logged.id)).status == "cancelled"

        # Employees do not get HR tools.
        denied = await tool(staff, "send_announcement", {"text": "Xin chào mọi người"}, base)
        assert "không có quyền" in denied["error"]
        assert "send_announcement" not in {
            t.name for t in await _visible(factory, staff, hr_tools)
        }

        # HR: checklist, pending work, reply to a handoff, announce.
        tasks = await tool(hr, "list_recurring_tasks", {}, base + 2)
        entry = next(t for t in tasks["tasks"] if t["title"].endswith(tag))
        assert entry["done"] is False
        marked = await tool(
            hr,
            "mark_recurring_task_done",
            {"task_id": entry["task_id"], "occurrence": entry["occurrence"]},
            base + 2,
        )
        assert marked["done"] is True
        tasks = await tool(hr, "list_recurring_tasks", {}, base + 2)
        assert next(t for t in tasks["tasks"] if t["title"].endswith(tag))["done"] is True

        async with factory() as session:
            fresh = await session.get(User, staff.id)
            prepared = await hr_handoffs.prepare_handoff(
                session,
                fresh,
                category="policy",
                summary="Hỏi về chế độ công tác phí",
                conversation=[],
                platform="telegram",
                platform_user_id=base,
            )
            await hr_handoffs.confirm_handoff(session, fresh, "telegram", base, prepared["code"])
            await session.commit()
        pending = await tool(hr, "list_pending_work", {}, base + 2)
        handoff_id = next(
            h["handoff_id"]
            for h in pending["hr_handoffs"]["items"]
            if h["summary"] == "Hỏi về chế độ công tác phí"
        )
        assert pending["leave_verification"]["open"] >= 1
        reply = await tool(
            hr,
            "reply_hr_handoff",
            {"handoff_id": handoff_id, "reply": "Công tác phí theo quy chế mục 5."},
            base + 2,
        )
        assert "nhân viên sẽ nhận" in await confirm(hr, reply, base + 2)
        async with factory() as session:
            item = await session.get(HrHandoff, uuid.UUID(handoff_id))
            assert item.status == "resolved" and item.notify_status == "pending"
            # This test uses its own encryption key: keep other tests' notifiers away from it.
            item.notify_status = "manual"
            await session.commit()

        announce = await tool(hr, "send_announcement", {"text": "Thứ Sáu nghỉ lễ"}, base + 2)
        assert "người đã liên kết chat" in announce["summary"], announce
        assert "Đã xếp lịch gửi" in await confirm(hr, announce, base + 2)
        async with factory() as session:
            queued = (
                await session.scalars(
                    select(ChatOutbox.user_id).where(
                        ChatOutbox.source == "announcement",
                        ChatOutbox.user_id.in_((staff.id, other.id)),
                    )
                )
            ).all()
            assert set(queued) == {staff.id, other.id}
            actions = (
                await session.scalars(select(AgentAction).where(AgentAction.user_id == hr.id))
            ).all()
            assert {a.kind for a in actions} == {"handoff_reply", "announcement"}

        # Due announcements are delivered through the employee bot.
        sent = AsyncMock(return_value=True)
        monkeypatch.setattr("apps.core.app.services.direct_messages.send_to_user", sent)
        delivered = await chat_outbox.deliver_due()
        assert delivered >= 2
        texts = [call.args[2] for call in sent.await_args_list]
        assert any(t.startswith("📢 Thông báo từ Phòng HCNS:\nThứ Sáu nghỉ lễ") for t in texts)
    finally:
        await engine.dispose()


async def _visible(factory, user, hr_tools_module):
    from apps.core.app.models.hr import User

    async with factory() as session:
        fresh = await session.get(User, user.id)
        return await hr_tools_module.available_tools(session, fresh)
