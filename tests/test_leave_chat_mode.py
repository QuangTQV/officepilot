import os
import uuid
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from apps.core.app.services import leave_submissions, tool_configuration
from apps.workers import gmail_watcher, queue_worker


async def test_default_mode_drafts_an_email(monkeypatch):
    for name in ("LEAVE_CHAT_MODE", "LEAVE_EMAIL_TO", "LEAVE_EMAIL_NOTE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GMAIL_MAILBOX", "hcns@congty.vn")
    session = SimpleNamespace(get=AsyncMock(return_value=None))
    config = await tool_configuration.get_leave_chat_config(session)
    assert config["mode"] == "email_guide"
    assert config["email_to"] == "hcns@congty.vn"
    monkeypatch.setenv("LEAVE_CHAT_MODE", "submit")
    assert (await tool_configuration.get_leave_chat_config(session))["mode"] == "submit"
    monkeypatch.setenv("LEAVE_CHAT_MODE", "nonsense")
    assert (await tool_configuration.get_leave_chat_config(session))["mode"] == "email_guide"
    stored = SimpleNamespace(value={"mode": "submit", "email_to": "not-an-email"})
    session.get = AsyncMock(return_value=stored)
    config = await tool_configuration.get_leave_chat_config(session)
    assert config == {"mode": "submit", "email_to": "", "extra_note": "", "source": "database"}


async def test_drafted_email_is_readable_by_the_gmail_watcher(monkeypatch):
    monkeypatch.setattr(leave_submissions, "_check_period", AsyncMock(return_value=1.5))
    monkeypatch.setattr(leave_submissions, "_remaining", AsyncMock(return_value=10))
    employee = SimpleNamespace(full_name="Nguyễn Văn Thử", employee_code="NV001")
    draft = await leave_submissions.prepare_leave_email(
        None,
        employee,
        start=date(2026, 12, 21),
        end=date(2026, 12, 22),
        start_session="full",
        end_session="am",
        reason="đưa con đi khám ngày 21/12, tái khám 2026-12-22",
        today=date(2026, 12, 18),
        email_to="hcns@congty.vn",
    )
    body = draft["body"]
    assert gmail_watcher._parse_request(body) == (
        "NV001",
        date(2026, 12, 21),
        date(2026, 12, 22),
    )
    assert "ngày cuối nghỉ buổi sáng" in body and "1,5 ngày công" in body
    assert "21/12," not in body.split("Lý do:")[1]
    assert gmail_watcher._is_probable_leave(draft["subject"], body, {})
    assert draft["insufficient_balance"] is False

    single = await leave_submissions.prepare_leave_email(
        None,
        employee,
        start=date(2026, 12, 25),
        end=date(2026, 12, 25),
        start_session="pm",
        end_session="pm",
        reason=None,
        today=date(2026, 12, 18),
        email_to="",
    )
    assert "Lý do" not in single["body"] and "(buổi chiều)" in single["body"]
    assert gmail_watcher._parse_request(single["body"])[1:] == (
        date(2026, 12, 25),
        date(2026, 12, 25),
    )


def test_email_is_attached_verbatim_and_rendered_as_a_block():
    result = {
        "status": "email_draft_ready",
        "email_to": "hcns@congty.vn",
        "email_subject": "Xin nghỉ phép – A (NV001) – 25/12/2026",
        "email_body": "Kính gửi <HCNS>,\nMã nhân viên: NV001",
        "extra_note": "CC quản lý trực tiếp",
    }
    block = queue_worker.leave_email_block(result)
    assert "hcns@congty.vn" in block and "CC quản lý" in block
    assert "```\nKính gửi <HCNS>,\nMã nhân viên: NV001\n```" in block
    rendered = queue_worker.telegram_html(block)
    assert "<pre>Kính gửi &lt;HCNS&gt;,\nMã nhân viên: NV001</pre>" in rendered
    assert "<b>Gửi tới:</b>" in rendered
    assert queue_worker.leave_email_block({"status": "awaiting_sender_confirmation"}) is None


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_email_mode_creates_nothing_for_hr(monkeypatch):
    from cryptography.fernet import Fernet
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.agent_runtime import hr_tools
    from apps.core.app.config import get_settings
    from apps.core.app.models.email import VerificationItem
    from apps.core.app.models.hr import Employee, Role, User
    from apps.core.app.rbac.seed import seed_rbac

    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("LEAVE_CHAT_MODE", "email_guide")
    monkeypatch.setenv("LEAVE_EMAIL_TO", "hcns@congty.vn")
    get_settings.cache_clear()
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6].upper()
    async with factory() as session:
        await seed_rbac(session)
        role = await session.scalar(select(Role).where(Role.code == "employee"))
        emp = Employee(employee_code=f"E{tag}", full_name="Người thử", status="active")
        session.add(emp)
        await session.flush()
        uid = int(uuid.uuid4().int % 10**9) + 3 * 10**9
        user = User(role_id=role.id, employee_id=emp.id, telegram_user_id=uid)
        session.add(user)
        await session.commit()
        before = await session.scalar(select(func.count()).select_from(VerificationItem))
        today = hr_tools.datetime.now().date()
        start = today.replace(year=today.year + 1, month=3, day=2)
        result = await hr_tools.execute_hr_tool(
            session,
            user,
            "submit_leave_request",
            {"start_date": start.isoformat(), "end_date": start.isoformat()},
            platform="telegram",
            platform_user_id=uid,
        )
        assert result["status"] == "email_draft_ready", result
        assert result["email_to"] == "hcns@congty.vn"
        assert result["period"].endswith(start.strftime("%d/%m/%Y"))
        assert "Thứ" in result["period"] or "Chủ Nhật" in result["period"]
        assert "confirm_command" not in result
        assert f"Mã nhân viên: E{tag}" in result["email_body"]
        after = await session.scalar(select(func.count()).select_from(VerificationItem))
        assert after == before
    await engine.dispose()
    get_settings.cache_clear()


def test_reply_guards():
    today = date(2026, 12, 18)
    claims = "Em đã soạn sẵn đơn xin nghỉ phép như sau: ..."
    asks = "Anh/chị có muốn em soạn và gửi đơn này không ạ?"
    dated = "Cho em nghỉ ngày 21/1/2027 vì việc gia đình"
    assert queue_worker.claims_unbacked_leave_draft(claims, dated, ["get_leave_balance"], today)
    assert queue_worker.claims_unbacked_leave_draft(asks, dated, [], today)
    assert not queue_worker.claims_unbacked_leave_draft(
        claims, dated, ["submit_leave_request"], today
    )
    assert not queue_worker.claims_unbacked_leave_draft(asks, "em muốn xin nghỉ phép", [], today)
    assert not queue_worker.claims_unbacked_leave_draft(claims, "quy chế đi muộn?", [], today)
    assert queue_worker.is_degenerate_reply("`" * 200)
    assert not queue_worker.is_degenerate_reply("OK")
    assert not queue_worker.is_degenerate_reply("")
    own = "Em đã soạn xong.\n\n---\n**Kính gửi:** Phòng HCNS\nMã nhân viên: X"
    assert queue_worker.without_model_email(own) == "Em đã soạn xong."
    assert queue_worker.without_model_email("Chỉ một câu.") == "Chỉ một câu."


async def test_single_day_with_one_half_uses_that_half(monkeypatch):
    from apps.agent_runtime import hr_tools

    captured = {}

    async def fake_email(session, employee, args, start, end, today, config):
        captured.update(args)
        return {"status": "email_draft_ready"}

    monkeypatch.setattr(hr_tools, "_lookup_employee", AsyncMock(return_value=object()))
    monkeypatch.setattr(hr_tools, "_allowed_employee", AsyncMock(return_value=True))
    monkeypatch.setattr(
        hr_tools,
        "get_leave_chat_config",
        AsyncMock(return_value={"mode": "email_guide", "email_to": "", "extra_note": ""}),
    )
    monkeypatch.setattr(hr_tools, "_leave_email_guide", fake_email)
    await hr_tools._submit_leave_request(
        None,
        None,
        {"start_date": "2026-12-25", "end_date": "2026-12-25", "start_session": "pm"},
        platform="telegram",
        platform_user_id=1,
    )
    assert captured["start_session"] == captured["end_session"] == "pm"
