import os
import uuid
from collections import deque
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet

from apps.agent_runtime import hr_tools
from apps.agent_runtime.session_store import (
    IMAGE_PLACEHOLDER,
    conversation_excerpt,
    deserialize_messages,
    serialize_messages,
)
from apps.core.app.config import get_settings
from apps.core.app.services import hr_handoffs as hh
from apps.workers import handoff_notifier
from apps.workers.hr_reminders import format_digest
from packages.llm_gateway import Block, Message


@pytest.fixture(autouse=True)
def secrets_and_stubs(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    monkeypatch.setattr(hh, "append_audit", AsyncMock())
    monkeypatch.setattr(hh, "authorize", AsyncMock(return_value=SimpleNamespace(allowed=True)))
    yield
    get_settings.cache_clear()


def _user(**overrides: Any) -> SimpleNamespace:
    values = {
        "id": uuid.uuid4(),
        "employee_id": None,
        "telegram_user_id": 111,
        "discord_user_id": None,
        "is_active": True,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class _Session:
    def __init__(self, scalar: list[Any] = (), objects: dict[str, Any] | None = None) -> None:
        self._scalar = deque(scalar)
        self.objects = objects or {}
        self.added: list[Any] = []

    async def scalar(self, _statement: Any) -> Any:
        return self._scalar.popleft()

    async def get(self, _model: Any, key: Any) -> Any:
        return self.objects.get(str(key))

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None


CONVERSATION = [
    {"role": "user", "text": "Lương tháng 11 của tôi bị trừ sai 500.000đ"},
    {"role": "assistant", "text": "Trợ lý không tính lại lương được. Bạn muốn chuyển HR không?"},
    {"role": "user", "text": "Có, chuyển giúp tôi"},
]


async def _prepare(session: _Session, user: Any, **overrides: Any) -> dict[str, Any]:
    values = {
        "category": "payroll",
        "summary": "Nhân viên báo lương tháng 11 bị trừ sai 500.000đ, cần HR kiểm tra.",
        "conversation": CONVERSATION,
        "platform": "telegram",
        "platform_user_id": 111,
    }
    values.update(overrides)
    return await hh.prepare_handoff(session, user, **values)


# --- conversation storage -------------------------------------------------------------


def test_history_round_trips_without_images_or_system_messages():
    messages = [
        Message(role="system", content=[Block(type="text", text="system prompt")]),
        Message(
            role="user",
            content=[Block(type="text", text="Xem ảnh này"), Block(type="image", data=b"\x89PNG")],
        ),
        Message(
            role="assistant",
            content=[
                Block(type="tool_use", tool_use_id="t1", name="get_leave_balance", input={}),
            ],
        ),
        Message(
            role="user",
            content=[Block(type="tool_result", tool_use_id="t1", text="{}", is_error=True)],
        ),
    ]
    raw = serialize_messages(messages)
    assert "PNG" not in raw and "system prompt" not in raw
    restored = deserialize_messages(raw)
    assert [m.role for m in restored] == ["user", "assistant", "user"]
    assert restored[0].content[1].text == IMAGE_PLACEHOLDER
    assert restored[1].content[0].name == "get_leave_balance"
    assert restored[1].content[0].input == {}
    assert restored[2].content[0].is_error is True


def test_conversation_excerpt_keeps_text_only_and_newest_turns():
    history = [
        Message(role="user", content=[Block(type="text", text="cũ " * 2000)]),
        Message(role="assistant", content=[Block(type="tool_use", tool_use_id="t", name="x")]),
        Message(
            role="user",
            content=[Block(type="tool_result", tool_use_id="t", text="LƯƠNG NGƯỜI KHÁC")],
        ),
        Message(role="assistant", content=[Block(type="text", text="Bạn muốn chuyển HR không?")]),
    ]
    excerpt = conversation_excerpt(history, "Có", max_chars=200)
    assert excerpt == [
        {"role": "assistant", "text": "Bạn muốn chuyển HR không?"},
        {"role": "user", "text": "Có"},
    ]
    assert all("NGƯỜI KHÁC" not in turn["text"] for turn in excerpt)


# --- preparing and confirming ----------------------------------------------------------


async def test_prepare_encrypts_context_and_binds_it_to_a_hash():
    user = _user()
    session = _Session(scalar=[0])
    draft = await _prepare(session, user)
    item = session.added[0]
    assert item.status == "awaiting_confirmation"
    assert "500.000" not in item.summary_enc and "500.000" not in item.transcript_enc
    assert hh.read_transcript(item) == CONVERSATION
    assert item.payload_hash == hh.payload_hash(item)
    assert item.confirmation_code_hash == hh.code_hash(draft["code"])
    assert draft["category_label"] == "Lương, thuế, bảo hiểm"


async def test_prepare_refuses_wrong_identity_vague_summary_and_too_many_open():
    user = _user()
    with pytest.raises(hh.HandoffError):
        await _prepare(_Session(scalar=[0]), user, platform_user_id=999)
    with pytest.raises(hh.HandoffError):
        await _prepare(_Session(scalar=[0]), user, summary="giúp")
    with pytest.raises(hh.HandoffError, match="đang có 3"):
        await _prepare(_Session(scalar=[3]), user)


async def test_prepare_requires_permission(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(hh, "authorize", AsyncMock(return_value=SimpleNamespace(allowed=False)))
    with pytest.raises(hh.HandoffError, match="không có quyền"):
        await _prepare(_Session(scalar=[0]), _user())


async def _drafted(user: Any) -> tuple[Any, str]:
    session = _Session(scalar=[0])
    draft = await _prepare(session, user)
    return session.added[0], draft["code"]


async def test_confirm_opens_the_handoff_once():
    user = _user()
    item, code = await _drafted(user)
    opened = await hh.confirm_handoff(_Session(scalar=[item]), user, "telegram", 111, code)
    assert opened.status == "open" and opened.confirmation_code_hash is None
    with pytest.raises(hh.HandoffError, match="đã được xác nhận"):
        await hh.confirm_handoff(_Session(scalar=[item]), user, "telegram", 111, code)


async def test_confirm_expires_old_codes_and_rejects_tampering():
    user = _user()
    item, code = await _drafted(user)
    item.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(hh.HandoffError, match="hết hạn"):
        await hh.confirm_handoff(_Session(scalar=[item]), user, "telegram", 111, code)
    assert item.status == "expired"

    item, code = await _drafted(user)
    item.transcript_enc = item.summary_enc  # stored context swapped after drafting
    with pytest.raises(hh.HandoffError, match="không còn hợp lệ"):
        await hh.confirm_handoff(_Session(scalar=[item]), user, "telegram", 111, code)


async def test_confirm_from_another_platform_is_not_found():
    user = _user(discord_user_id=111)
    item, code = await _drafted(user)
    with pytest.raises(hh.HandoffNotFound):
        await hh.confirm_handoff(_Session(scalar=[item]), user, "discord", 111, code)


async def test_resolve_needs_a_reply_and_an_open_item():
    user = _user()
    item, code = await _drafted(user)
    with pytest.raises(hh.HandoffError, match="không còn mở"):
        await hh.resolve_handoff(_Session(), user, item, "Đã kiểm tra")
    item.status = "open"
    with pytest.raises(hh.HandoffError, match="nội dung trả lời"):
        await hh.resolve_handoff(_Session(), user, item, "   ")
    await hh.resolve_handoff(_Session(), user, item, "Đã hoàn 500.000đ vào kỳ lương sau.")
    assert item.status == "resolved" and item.notify_status == "pending"
    assert hh.read_resolution(item) == "Đã hoàn 500.000đ vào kỳ lương sau."


# --- the agent tool --------------------------------------------------------------------


async def test_tool_attaches_the_recorded_conversation_and_asks_for_confirmation(
    monkeypatch: pytest.MonkeyPatch,
):
    prepare = AsyncMock(
        return_value={
            "code": "ABCD2345",
            "category": "payroll",
            "category_label": "Lương, thuế, bảo hiểm",
            "expires_in_minutes": 15,
        }
    )
    monkeypatch.setattr(hr_tools, "prepare_handoff", prepare)
    result = await hr_tools.execute_hr_tool(
        object(),
        _user(),
        "request_hr_handoff",
        {"category": "payroll", "summary": "Lương tháng 11 bị trừ sai, cần HR kiểm tra."},
        platform="telegram",
        platform_user_id=111,
        conversation=CONVERSATION,
    )
    assert result["confirm_command"] == "/confirm ABCD2345"
    assert "Chưa chuyển HR" in result["note"]
    assert prepare.await_args.kwargs["conversation"] == CONVERSATION


async def test_tool_needs_a_linked_chat_identity():
    result = await hr_tools.execute_hr_tool(
        object(),
        _user(),
        "request_hr_handoff",
        {"category": "other", "summary": "Cần HR hỗ trợ một việc khác."},
    )
    assert "error" in result


def test_tool_is_registered_with_its_permission():
    assert hr_tools.TOOL_PERMISSIONS["request_hr_handoff"] == "hr.handoff.request"
    assert hr_tools.REQUEST_HR_HANDOFF in hr_tools.TOOLS


# --- notifications and digest ----------------------------------------------------------


def test_digest_reports_unanswered_handoffs():
    text = format_digest(date(2026, 12, 16), [], [], [3, 30])
    assert text is not None and "chưa trả lời: 2" in text and "30 giờ" in text
    assert format_digest(date(2026, 12, 16), [], [], []) is None


async def test_delivery_tries_the_second_bot_and_reports_missing_configuration(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.delenv("TELEGRAM_EMP_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_EXEC_BOT_TOKEN", raising=False)
    assert await handoff_notifier.deliver("telegram", 111, "x") is None

    monkeypatch.setenv("TELEGRAM_EMP_BOT_TOKEN", "emp")
    monkeypatch.setenv("TELEGRAM_EXEC_BOT_TOKEN", "exec")
    tried: list[str] = []

    async def fake_send(_http: Any, token: str, _chat: int, _text: str) -> bool:
        tried.append(token)
        return token == "exec"

    monkeypatch.setattr(handoff_notifier, "_send_telegram", fake_send)
    assert await handoff_notifier.deliver("telegram", 111, "x") is True
    assert tried == ["emp", "exec"]


# --- PostgreSQL integration ------------------------------------------------------------

DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_session_store_and_handoff_flow_on_postgres(monkeypatch: pytest.MonkeyPatch):
    import httpx
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.agent_runtime.session_store import PersistentSessionStore
    from apps.core.app.api import dependencies
    from apps.core.app.db import get_db
    from apps.core.app.main import app
    from apps.core.app.models.assistant import AgentSession, HrHandoff
    from apps.core.app.models.hr import Employee, Role, User
    from apps.core.app.rbac import authorize as rbac
    from apps.core.app.rbac.seed import seed_rbac
    from apps.core.app.services import audit

    # Real authorization and audit for this test.
    monkeypatch.setattr(hh, "authorize", rbac.authorize)
    monkeypatch.setattr(hh, "append_audit", audit.append_audit)
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6]
    tg_id = int(uuid.uuid4().int % 10**9) + 10**9

    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        employee = Employee(employee_code=f"H-{tag}", full_name="Người Thử")
        session.add(employee)
        await session.flush()
        staff = User(role_id=roles["employee"].id, employee_id=employee.id, telegram_user_id=tg_id)
        hr = User(role_id=roles["hr"].id, dashboard_username=f"hr-{tag}")
        session.add_all([staff, hr])
        await session.commit()

    # Conversation history survives a new store instance and expires.
    store = PersistentSessionStore()
    key = ("telegram", str(tg_id), str(staff.id))
    history = [
        Message(role="user", content=[Block(type="text", text="Phép của tôi còn bao nhiêu?")]),
        Message(role="assistant", content=[Block(type="text", text="Bạn còn 5 ngày.")]),
    ]
    async with factory() as session:
        await store.save(session, key, history)
        await store.save(session, key, history)  # upsert, no duplicate key error
        await session.commit()
    async with factory() as session:
        restored = await PersistentSessionStore().get(session, key)
        row = await session.scalar(select(AgentSession).where(AgentSession.user_id == staff.id))
        assert [m.content[0].text for m in restored] == [
            "Phép của tôi còn bao nhiêu?",
            "Bạn còn 5 ngày.",
        ]
        assert "Phép" not in row.messages_enc
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()
    async with factory() as session:
        assert await store.get(session, key) == []
        await session.commit()

    # Draft, confirm through the gateway endpoint, then handle in the Dashboard API.
    async with factory() as session:
        draft = await _prepare(session, await session.get(User, staff.id), platform_user_id=tg_id)
        await session.commit()

    async def override_db():
        async with factory() as session:
            yield session

    current = {"user": None}

    async def override_user():
        async with factory() as session:
            return await session.get(User, current["user"])

    monkeypatch.setenv("INTERNAL_TOKEN", "t" * 40)
    get_settings.cache_clear()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[dependencies.get_current_user] = override_user
    try:
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        headers = {"X-Internal-Token": get_settings().internal_token.get_secret_value()}
        body = {"platform": "telegram", "telegram_user_id": tg_id, "code": draft["code"]}
        confirmed = await client.post("/api/v1/hr-handoffs/confirm", json=body, headers=headers)
        assert confirmed.status_code == 200, confirmed.text
        again = await client.post("/api/v1/hr-handoffs/confirm", json=body, headers=headers)
        assert again.status_code == 404  # the code is single use

        current["user"] = staff.id
        assert (await client.get("/api/v1/hr-handoffs")).status_code == 403

        current["user"] = hr.id
        listed = (await client.get("/api/v1/hr-handoffs")).json()
        mine = [entry for entry in listed if entry["employee_code"] == f"H-{tag}"]
        assert len(mine) == 1 and mine[0]["status"] == "open"
        item_id = mine[0]["id"]
        detail = (await client.get(f"/api/v1/hr-handoffs/{item_id}")).json()
        assert detail["transcript"] == CONVERSATION
        assert (await client.post(f"/api/v1/hr-handoffs/{item_id}/claim")).json()["status"] == (
            "in_progress"
        )
        resolved = await client.post(
            f"/api/v1/hr-handoffs/{item_id}/resolve", json={"reply": "Đã hoàn tiền kỳ sau."}
        )
        assert resolved.json()["notify_status"] == "pending"
    finally:
        await client.aclose()
        app.dependency_overrides.clear()

    sent: list[tuple[str, int, str]] = []

    async def fake_deliver(platform: str, chat: int, text: str) -> bool:
        sent.append((platform, chat, text))
        return True

    monkeypatch.setattr(handoff_notifier, "SessionLocal", factory)
    monkeypatch.setattr(handoff_notifier, "deliver", fake_deliver)
    assert await handoff_notifier.notify_resolved_handoffs() >= 1
    assert any(chat == tg_id and "Đã hoàn tiền kỳ sau." in text for _, chat, text in sent)
    async with factory() as session:
        item = await session.get(HrHandoff, uuid.UUID(item_id))
        assert item.notify_status == "sent" and item.notify_attempts == 1
        assert "500.000" in hh.read_summary(item)
    await engine.dispose()


def test_used_cancelled_and_expired_codes_say_what_happened():
    from apps.core.app.services.confirmation_messages import processed_message

    assert "bị hủy" in processed_message("cancelled")
    assert "hết hạn" in processed_message("expired")
    assert "đã được xác nhận" in processed_message("open")
