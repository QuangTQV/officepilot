import json
import os
import uuid
from datetime import date
from types import SimpleNamespace

import httpx
import pytest

from apps.core.app.services import direct_messages as dm


def _user(telegram=None, discord=None):
    return SimpleNamespace(telegram_user_id=telegram, discord_user_id=discord, is_active=True)


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _tokens(monkeypatch: pytest.MonkeyPatch):
    for name in dm.BOT_ENV.values():
        monkeypatch.setenv(name, "")


async def test_discord_only_user_gets_a_direct_message(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DISCORD_EMP_BOT_TOKEN", "d-token")
    calls: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, json.loads(request.content)))
        assert request.headers["Authorization"] == "Bot d-token"
        if request.url.path.endswith("/users/@me/channels"):
            return httpx.Response(200, json={"id": "777"})
        return httpx.Response(200, json={"id": "1"})

    async with _client(handler) as http:
        assert await dm.send_to_user(http, _user(discord=42), "Đơn đã duyệt") is True
    assert calls[0] == ("/api/v10/users/@me/channels", {"recipient_id": "42"})
    assert calls[1] == ("/api/v10/channels/777/messages", {"content": "Đơn đã duyệt"})


async def test_falls_back_to_discord_when_telegram_refuses(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TELEGRAM_EMP_BOT_TOKEN", "t")
    monkeypatch.setenv("DISCORD_EMP_BOT_TOKEN", "d")
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "api.telegram.org":
            return httpx.Response(403, json={"ok": False})
        return httpx.Response(200, json={"id": "9"})

    async with _client(handler) as http:
        assert await dm.send_to_user(http, _user(telegram=1, discord=2), "x") is True
    assert hosts[0] == "api.telegram.org" and "discord.com" in hosts


async def test_unreachable_and_failed_are_not_reported_as_sent(monkeypatch: pytest.MonkeyPatch):
    def refuse(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    async with _client(refuse) as http:
        # Linked to Discord but no Discord bot configured: nobody to send through.
        assert await dm.send_to_user(http, _user(discord=2), "x") is None
        monkeypatch.setenv("DISCORD_EXEC_BOT_TOKEN", "d")
        assert await dm.send_to_user(http, _user(discord=2), "x") is None  # employee bot only
        assert await dm.send_to_user(http, _user(discord=2), "x", bot="executive") is False


def test_an_empty_variable_turns_a_bot_off_even_if_env_file_has_one(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        dm,
        "get_settings",
        lambda: SimpleNamespace(
            telegram_emp_bot_token=SimpleNamespace(get_secret_value=lambda: "f")
        ),
    )
    assert dm.bot_token("telegram", "employee") == ""
    monkeypatch.delenv("TELEGRAM_EMP_BOT_TOKEN")
    assert dm.bot_token("telegram", "employee") == "f"


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_leave_outcome_reaches_an_employee_who_only_uses_discord(
    monkeypatch: pytest.MonkeyPatch,
):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.models.hr import Employee, LeaveRequest, User
    from apps.workers import gmail_watcher

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6]
    async with factory() as session:
        employee = Employee(employee_code=f"DC-{tag}", full_name=f"Discord {tag}")
        session.add(employee)
        await session.flush()
        session.add(User(employee_id=employee.id, discord_user_id=int(uuid.uuid4().int % 10**15)))
        request = LeaveRequest(
            employee_id=employee.id,
            start_date=date(2026, 12, 21),
            end_date=date(2026, 12, 22),
            days=2,
            status="approved",
            created_by="test",
        )
        session.add(request)
        await session.commit()
        request_id = request.id

    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/@me/channels"):
            return httpx.Response(200, json={"id": "55"})
        sent.append(json.loads(request.content)["content"])
        return httpx.Response(200, json={"id": "1"})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        gmail_watcher.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setattr(gmail_watcher, "SessionLocal", factory)
    monkeypatch.setenv("DISCORD_EMP_BOT_TOKEN", "d")
    await gmail_watcher.notify_pending_leave_requests()
    async with factory() as session:
        stored = await session.get(LeaveRequest, request_id)
        assert stored.notification_status == "sent"
    assert any("21/12/2026" in text and "22/12/2026" in text for text in sent)
    await engine.dispose()


def test_unified_discord_token_serves_both_bots(monkeypatch) -> None:
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "unified")
    monkeypatch.setenv("DISCORD_EMP_BOT_TOKEN", "")
    monkeypatch.setenv("DISCORD_EXEC_BOT_TOKEN", "")
    assert dm.bot_token("discord", "employee") == "unified"
    assert dm.bot_token("discord", "executive") == "unified"
