"""One-tap confirmations, batch approval of chat leave, weekly report and email prefill."""

import json
import os
import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet

from apps.core.app.config import get_settings
from apps.telegram_gateway import job_api
from apps.workers import queue_worker
from apps.workers.gmail_watcher import proposed_leave
from apps.workers.hr_weekly_report import LeaveLine, WeeklyConfig, format_weekly_report, run_once


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("INTERNAL_TOKEN", "t" * 40)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# --- confirmation buttons -----------------------------------------------------------


def test_worker_only_offers_buttons_for_codes_from_confirming_tools():
    assert queue_worker.confirmation_code_from("browser_operate", {"code": "ABCD2345"}) == (
        "ABCD2345"
    )
    assert (
        queue_worker.confirmation_code_from(
            "crm_update", {"code": "ABCD2345", "confirmation_required": True}
        )
        == "ABCD2345"
    )
    # A lookup result that merely contains a "code" field is not a confirmation.
    assert queue_worker.confirmation_code_from("get_employee", {"code": "ABCD2345"}) is None
    assert queue_worker.confirmation_code_from("browser_operate", {"code": "bad"}) is None
    assert queue_worker.confirmation_code_from("browser_operate", "text") is None
    # Leave and handoff drafts give the command; the buttons must still appear.
    for tool in ("submit_leave_request", "request_hr_handoff"):
        assert (
            queue_worker.confirmation_code_from(tool, {"confirm_command": "/confirm U2FX2SCQ"})
            == "U2FX2SCQ"
        )
    assert (
        queue_worker.confirmation_code_from(
            "get_employee", {"confirm_command": "/confirm U2FX2SCQ"}
        )
        is None
    )


def test_buttons_are_attached_only_for_a_code_the_reply_shows():
    codes = ["AAAA2222", "BBBB3333"]
    assert queue_worker.button_code_for("Gửi /confirm BBBB3333 để xác nhận", codes) == "BBBB3333"
    assert queue_worker.button_code_for("Gửi /confirm AAAA2222", codes) == "AAAA2222"
    assert queue_worker.button_code_for("Tôi không làm được việc này.", codes) is None


async def test_notify_sends_inline_buttons(monkeypatch: pytest.MonkeyPatch):
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        queue_worker.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setenv("TELEGRAM_EMP_BOT_TOKEN", "x")
    monkeypatch.setenv("DISCORD_EMP_BOT_TOKEN", "y")
    for platform in ("telegram", "discord"):
        job = type(
            "J", (), {"platform": platform, "bot": "employee", "chat_id": 5, "message_id": 9}
        )()
        await queue_worker._notify(job, "Gửi /confirm ABCD2345", "ABCD2345")
    telegram, discord = sent
    buttons = telegram["reply_markup"]["inline_keyboard"][0]
    assert [b["callback_data"] for b in buttons] == ["op:confirm:ABCD2345", "op:cancel:ABCD2345"]
    ids = [c["custom_id"] for c in discord["components"][0]["components"]]
    assert ids == ["op:confirm:ABCD2345", "op:cancel:ABCD2345"]


def test_button_data_is_parsed_strictly():
    assert job_api.parse_button_data("op:confirm:ABCD2345") == ("confirm", "ABCD2345")
    assert job_api.parse_button_data("op:cancel:ABCD2345") == ("cancel", "ABCD2345")
    for bad in (None, "", "op:run:ABCD2345", "op:confirm:abcd2345", "op:confirm:ABCD234I"):
        assert job_api.parse_button_data(bad) is None


async def test_button_confirm_uses_the_same_chain_as_the_command(monkeypatch):
    calls: list[str] = []

    def responder(name: str, status: int, body: dict | None = None):
        async def fake(*_args):
            calls.append(name)
            return httpx.Response(status, json=body or {})

        return fake

    monkeypatch.setattr(job_api, "confirm_mcp_tool", responder("mcp", 404))
    monkeypatch.setattr(job_api, "confirm_leave_submission", responder("leave", 404))
    monkeypatch.setattr(job_api, "confirm_attendance", responder("attendance", 404))
    monkeypatch.setattr(job_api, "confirm_agent_action", responder("action", 404))
    monkeypatch.setattr(job_api, "confirm_hr_handoff", responder("handoff", 404))
    monkeypatch.setattr(
        job_api,
        "confirm_browser_action",
        responder("browser", 200, {"title": "Form", "submitted": True}),
    )
    text = await job_api.confirm_by_code("telegram", 1, "ABCD2345")
    assert calls == ["mcp", "leave", "attendance", "action", "handoff", "browser"]
    assert "Đã thực hiện" in text


async def test_unknown_code_is_not_reported_as_a_web_permission_problem(monkeypatch):
    def responder(status: int, body: dict | None = None):
        async def fake(*_args):
            return httpx.Response(status, json=body or {})

        return fake

    for name in (
        "confirm_mcp_tool",
        "confirm_leave_submission",
        "confirm_attendance",
        "confirm_agent_action",
        "confirm_hr_handoff",
    ):
        monkeypatch.setattr(job_api, name, responder(404))
    # An employee without web rights gets 403 from the last link of the chain.
    monkeypatch.setattr(
        job_api,
        "confirm_browser_action",
        responder(403, {"detail": "Bạn chưa được cấp quyền thao tác Desktop Agent"}),
    )
    assert await job_api.confirm_by_code("telegram", 1, "ABCD2345") == (
        job_api.NO_PENDING_CONFIRMATION
    )
    monkeypatch.setattr(
        job_api, "confirm_browser_action", responder(403, {"detail": "Website bị chặn"})
    )
    assert "Website" in await job_api.confirm_by_code("telegram", 1, "ABCD2345")


async def test_telegram_falls_back_to_plain_text(monkeypatch: pytest.MonkeyPatch):
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append(body)
        return httpx.Response(400 if "parse_mode" in body else 200, json={})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        queue_worker.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setenv("TELEGRAM_EMP_BOT_TOKEN", "x")
    job = type(
        "J", (), {"platform": "telegram", "bot": "employee", "chat_id": 5, "message_id": 9}
    )()
    await queue_worker._notify(job, "**Mã** /confirm ABCD2345", "ABCD2345")
    assert sent[0]["parse_mode"] == "HTML" and sent[0]["text"].startswith("<b>Mã</b>")
    assert "parse_mode" not in sent[1] and sent[1]["text"] == "**Mã** /confirm ABCD2345"
    assert sent[1]["reply_markup"] == sent[0]["reply_markup"]


async def test_cancel_messages(monkeypatch: pytest.MonkeyPatch):
    for status, expected in ((200, "Đã hủy"), (409, "đã được xử lý"), (404, "Không có")):

        async def fake(_path, _payload, status=status):
            return httpx.Response(status, json={})

        monkeypatch.setattr(job_api, "post_job_api", fake)
        assert expected in await job_api.cancel_by_code("discord", 1, "ABCD2345")


# --- weekly report and email prefill ------------------------------------------------


def _line(code: str, start: date, days: float) -> LeaveLine:
    return LeaveLine(
        employee_code=code, employee_name=f"NV {code}", period="…", start_date=start, days=days
    )


def test_weekly_report_text():
    today = date(2026, 12, 14)
    text = format_weekly_report(
        today,
        upcoming=[_line("B", date(2026, 12, 16), 1), _line("A", date(2026, 12, 15), 0.5)],
        last_week=[_line("A", date(2026, 12, 8), 2), _line("A", date(2026, 12, 10), 1)],
        expiring_contracts=3,
    )
    assert "14/12 – 20/12/2026" in text
    assert text.index("NV A") < text.index("NV B")  # sorted by start date
    assert "Tuần trước: 2 đơn nghỉ đã duyệt, 1 người, tổng 3 ngày." in text
    assert "Hợp đồng hết hạn trong 30 ngày tới: 3." in text
    empty = format_weekly_report(today, [], [], None)
    assert "không có ai nghỉ" in empty and "Hợp đồng" not in empty


async def test_weekly_report_waits_for_its_weekday_and_hour(monkeypatch):
    config = WeeklyConfig(
        enabled=True, weekday=0, hour=8, contract_days=30, timezone="Asia/Ho_Chi_Minh"
    )
    monkeypatch.setenv("TELEGRAM_EXEC_BOT_TOKEN", "")
    tuesday = datetime(2026, 12, 15, 3, 0, tzinfo=UTC)
    early_monday = datetime(2026, 12, 13, 23, 0, tzinfo=UTC)  # 06:00 Monday local
    assert await run_once(tuesday, config) == 0
    assert await run_once(early_monday, config) == 0


def test_email_prefill_uses_the_strict_parser():
    body = "Mã nhân viên: NV001\nNghỉ từ 2026-12-21 đến 2026-12-22"
    assert proposed_leave(body) == {
        "employee_code": "NV001",
        "start_date": "2026-12-21",
        "end_date": "2026-12-22",
        "start_session": "full",
        "end_session": "full",
    }
    # Without an employee code, or with relative dates, nothing is prefilled.
    assert proposed_leave("Em xin nghỉ từ 2026-12-21 đến 2026-12-22") is None
    assert proposed_leave("Mã nhân viên: NV001, cho em nghỉ thứ Sáu tuần sau nhé") is None


def test_email_proposal_is_validated_before_display():
    from types import SimpleNamespace

    from apps.core.app.api.verification import _email_proposal

    good = {
        "employee_code": "NV-001",
        "start_date": "2026-12-21",
        "end_date": "2026-12-22",
        "start_session": "full",
        "end_session": "full",
    }
    assert _email_proposal(SimpleNamespace(payload={"proposed": good})) == good
    for broken in ({**good, "start_date": "21/12"}, {**good, "end_session": "night"}, "x", None):
        assert _email_proposal(SimpleNamespace(payload={"proposed": broken})) is None


# --- PostgreSQL integration ----------------------------------------------------------

DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_cancel_batch_approve_and_weekly_report_on_postgres(monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.api import dependencies
    from apps.core.app.db import get_db
    from apps.core.app.main import app
    from apps.core.app.models.assistant import HrHandoff
    from apps.core.app.models.email import VerificationItem
    from apps.core.app.models.hr import Employee, LeaveBalance, LeaveRequest, Role, User
    from apps.core.app.models.operations import BrowserActionConfirmation
    from apps.core.app.rbac.seed import seed_rbac
    from apps.core.app.services import browser_confirmations, hr_handoffs
    from apps.workers import hr_weekly_report

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6]
    tg_id = int(uuid.uuid4().int % 10**9) + 10**9
    year = date.today().year
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        a = Employee(employee_code=f"A-{tag}".upper(), full_name="Nhân viên A", status="active")
        b = Employee(employee_code=f"B-{tag}".upper(), full_name="Nhân viên B", status="active")
        session.add_all([a, b])
        await session.flush()
        session.add_all(
            [
                LeaveBalance(employee_id=a.id, year=year, entitled_days=12, remaining_days=12),
                LeaveBalance(employee_id=b.id, year=year, entitled_days=1, remaining_days=1),
            ]
        )
        staff = User(role_id=roles["employee"].id, employee_id=a.id, telegram_user_id=tg_id)
        hr = User(role_id=roles["hr"].id, dashboard_username=f"hr-{tag}")
        session.add_all([staff, hr])
        await session.flush()

        # Pending drafts the employee can cancel from the button.
        browser_row, browser_code = browser_confirmations.new_confirmation(
            user_id=staff.id,
            platform="telegram",
            platform_user_id=tg_id,
            plan={"url": "https://x.test/f", "steps": [{"action": "click", "selector": "b"}]},
        )
        handoff_code = "HAND2345"
        handoff = HrHandoff(
            requester_user_id=staff.id,
            platform="telegram",
            platform_user_id=tg_id,
            category="other",
            summary_enc="x",
            transcript_enc="x",
            payload_hash="0" * 64,
            status="awaiting_confirmation",
            confirmation_code_hash=hr_handoffs.code_hash(handoff_code),
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
        session.add_all([browser_row, handoff])

        def chat_item(emp: Employee, start: date, end: date, days: float) -> VerificationItem:
            return VerificationItem(
                item_type="leave_request",
                source="chat",
                reason_code="CHAT_LEAVE_SUBMISSION",
                status="open",
                requester_user_id=staff.id,
                payload={
                    "employee_id": str(emp.id),
                    "employee_code": emp.employee_code,
                    "employee_name": emp.full_name,
                    "start_date": start.isoformat(),
                    "end_date": end.isoformat(),
                    "start_session": "full",
                    "end_session": "full",
                    "days": days,
                },
            )

        monday = date(year, 12, 1) + timedelta(days=(7 - date(year, 12, 1).weekday()) % 7)
        ok_item = chat_item(a, monday, monday + timedelta(days=1), 2)
        too_long = chat_item(b, monday, monday + timedelta(days=2), 3)  # balance is 1
        session.add_all([ok_item, too_long])
        await session.commit()

    async def override_db():
        async with factory() as s:
            yield s

    from fastapi import Depends

    async def override_user(s=Depends(get_db)):
        # Same request session as the endpoint, like the real dependency: a rollback there
        # expires this user too (that once crashed batch approval with a 500).
        return await s.get(User, hr.id)

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[dependencies.get_current_user] = override_user
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    headers = {"X-Internal-Token": "t" * 40}
    ident = {"platform": "telegram", "telegram_user_id": tg_id}
    try:
        for code in (browser_code, handoff_code):
            cancelled = await client.post(
                "/api/v1/confirmations/cancel", json={**ident, "code": code}, headers=headers
            )
            assert cancelled.status_code == 200, cancelled.text
            again = await client.post(
                "/api/v1/confirmations/cancel", json={**ident, "code": code}, headers=headers
            )
            assert again.status_code == 409
        stranger = await client.post(
            "/api/v1/confirmations/cancel",
            json={"platform": "telegram", "telegram_user_id": tg_id + 7, "code": browser_code},
            headers=headers,
        )
        assert stranger.status_code == 403

        batch = await client.post(
            "/api/v1/verification-items/batch-approve",
            # A failing item first: the items after it must still be processed.
            json={"item_ids": [str(too_long.id), str(ok_item.id), str(uuid.uuid4())]},
        )
        assert batch.status_code == 200, batch.text
        statuses = [entry["status"] for entry in batch.json()["results"]]
        assert statuses == ["failed", "approved", "skipped"], batch.json()
    finally:
        await client.aclose()
        app.dependency_overrides.clear()

    async with factory() as session:
        assert (await session.get(BrowserActionConfirmation, browser_row.id)).status == "cancelled"
        assert (await session.get(HrHandoff, handoff.id)).status == "cancelled"
        assert (await session.get(VerificationItem, ok_item.id)).status == "resolved"
        assert (await session.get(VerificationItem, too_long.id)).status == "open"
        approved = (
            await session.scalars(select(LeaveRequest).where(LeaveRequest.employee_id == a.id))
        ).all()
        assert len(approved) == 1 and approved[0].created_by == str(hr.id)
        balance = await session.scalar(select(LeaveBalance).where(LeaveBalance.employee_id == a.id))
        assert balance.remaining_days == 10

        # HR (all scope) sees the approved leave in next week's report.
        config = WeeklyConfig(
            enabled=True, weekday=0, hour=8, contract_days=30, timezone="Asia/Ho_Chi_Minh"
        )
        report_day = datetime.combine(monday, datetime.min.time(), UTC) + timedelta(hours=3)
        hr_user = await session.get(User, hr.id)
        hr_user.telegram_user_id = tg_id + 1
        await session.commit()
        reports = await hr_weekly_report.build_reports(session, report_day, config)
        assert hr.id in reports and "Nhân viên A" in reports[hr.id][1]
        assert staff.id not in reports  # employees have only their own scope and no exec bot
    await engine.dispose()


def test_verification_decision_treats_blank_dates_as_missing():
    from apps.core.app.api.verification import VerificationDecision

    decision = VerificationDecision(
        status="resolved",
        create_leave_request=True,
        employee_code="NV-1",
        start_date="2026-12-21",
        end_date="2026-12-22",
        previous_start_date="",
        previous_end_date="",
    )
    assert decision.previous_start_date is None and decision.previous_end_date is None
    assert str(decision.start_date) == "2026-12-21"


def test_logs_never_show_a_telegram_bot_token(capsys):
    import logging

    from apps.core.app.logging import configure_logging

    configure_logging("INFO")
    url = "https://api.telegram.org/bot123456789:AAH-secretPart_xyz/sendMessage"
    url_object = type("U", (), {"__str__": lambda self: url})()
    logging.getLogger("httpx").info("HTTP Request: POST %s", url_object)
    try:
        raise RuntimeError(f"failed {url}")
    except RuntimeError:
        logging.getLogger("x").exception("boom")
    err = capsys.readouterr().err
    assert "AAH-secretPart_xyz" not in err and "bot[REDACTED]/sendMessage" in err


@pytest.mark.skipif(
    not os.getenv("OFFICEPILOT_TEST_DATABASE_URL"),
    reason="needs a migrated throwaway PostgreSQL database",
)
async def test_leave_balance_lists_approved_and_waiting_requests():
    # Regression: the bot said an approved request was still waiting and subtracted it twice.
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.agent_runtime.hr_tools import execute_hr_tool
    from apps.core.app.models.email import VerificationItem
    from apps.core.app.models.hr import Employee, LeaveBalance, LeaveRequest, Role, User
    from apps.core.app.rbac.seed import seed_rbac

    engine = create_async_engine(os.environ["OFFICEPILOT_TEST_DATABASE_URL"])
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6].upper()
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        emp = Employee(employee_code=f"B-{tag}", full_name="Nhân viên B", status="active")
        other = Employee(employee_code=f"C-{tag}", full_name="Nhân viên C", status="active")
        session.add_all([emp, other])
        await session.flush()
        user = User(role_id=roles["employee"].id, employee_id=emp.id)
        session.add_all(
            [
                user,
                LeaveBalance(
                    employee_id=emp.id,
                    year=2026,
                    entitled_days=12,
                    used_days=4,
                    remaining_days=8,
                ),
                LeaveRequest(
                    employee_id=emp.id,
                    start_date=date(2026, 12, 21),
                    end_date=date(2026, 12, 22),
                    days=2,
                    status="approved",
                    created_by="test",
                ),
            ]
        )
        for owner, start in ((emp, "2026-12-28"), (other, "2026-12-29")):
            session.add(
                VerificationItem(
                    item_type="leave_request",
                    source="chat",
                    reason_code="chat_leave_submission",
                    status="open",
                    payload={
                        "employee_id": str(owner.id),
                        "start_date": start,
                        "end_date": start,
                        "days": 1,
                    },
                )
            )
        await session.commit()

        result = await execute_hr_tool(session, user, "get_leave_balance", {"year": 2026})
    await engine.dispose()
    assert result["remaining_days"] == 8
    assert result["approved_requests"] == [
        {"start_date": "2026-12-21", "end_date": "2026-12-22", "days": 2}
    ]
    assert result["waiting_for_hr"] == [
        {"start_date": "2026-12-28", "end_date": "2026-12-28", "days": 1}
    ]
    assert "approved_requests" in result["note"]
