import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from cryptography.fernet import Fernet

from apps.core.app.config import get_settings
from apps.telegram_gateway.job_api import parse_feedback_data
from apps.workers import queue_worker


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("INTERNAL_TOKEN", "t" * 40)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_feedback_button_data_is_parsed_strictly():
    job = uuid.uuid4()
    assert parse_feedback_data(f"fb:up:{job.hex}") == ("up", job.hex)
    assert parse_feedback_data(f"fb:down:{job.hex}") == ("down", job.hex)
    for bad in (None, "", f"fb:meh:{job.hex}", "fb:up:123", f"op:confirm:{job.hex}"):
        assert parse_feedback_data(bad) is None


def test_confirmation_buttons_take_priority_over_rating_buttons():
    job = SimpleNamespace(platform="telegram", id=uuid.uuid4())
    confirm = queue_worker._markup(job, "ABCD2345", feedback=True)
    assert "op:confirm:ABCD2345" in str(confirm)
    rating = queue_worker._markup(job, None, feedback=True)
    rows = rating["reply_markup"]["inline_keyboard"][0]
    assert [b["callback_data"] for b in rows] == [f"fb:up:{job.id.hex}", f"fb:down:{job.id.hex}"]
    assert queue_worker._markup(job, None, feedback=False) == {}
    discord = queue_worker._markup(SimpleNamespace(platform="discord", id=job.id), None, True)
    ids = [c["custom_id"] for c in discord["components"][0]["components"]]
    assert ids == [f"fb:up:{job.id.hex}", f"fb:down:{job.id.hex}"]
    assert all(len(i) <= 64 for i in ids)  # Telegram callback_data limit


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_rating_and_quality_numbers_on_postgres():
    from fastapi import Depends
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.api import dependencies
    from apps.core.app.db import get_db
    from apps.core.app.main import app
    from apps.core.app.models.audit import AuditLog
    from apps.core.app.models.hr import Employee, Role, User
    from apps.core.app.models.jobs import Job
    from apps.core.app.rbac.seed import seed_rbac

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6]
    tg_id = int(uuid.uuid4().int % 10**9) + 10**9
    now = datetime.now(UTC)
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        emp = Employee(employee_code=f"Q-{tag}".upper(), full_name="Người hỏi", status="active")
        emp2 = Employee(employee_code=f"R-{tag}".upper(), full_name="Người khác", status="active")
        session.add_all([emp, emp2])
        await session.flush()
        staff = User(role_id=roles["employee"].id, employee_id=emp.id, telegram_user_id=tg_id)
        other = User(role_id=roles["employee"].id, employee_id=emp2.id, telegram_user_id=tg_id + 1)
        hr = User(role_id=roles["hr"].id, dashboard_username=f"hr-{tag}")
        session.add_all([staff, other, hr])
        await session.flush()

        def job(status: str, seconds: int, text: str, message_id: int) -> Job:
            return Job(
                user_id=staff.id,
                platform="telegram",
                chat_id=tg_id,
                message_id=message_id,
                bot="employee",
                request_text=text,
                status=status,
                enqueued_at=now - timedelta(minutes=5),
                started_at=now - timedelta(minutes=5),
                finished_at=now - timedelta(minutes=5) + timedelta(seconds=seconds),
                result={"text": f"Trả lời: {text}"},
            )

        good, bad, broken = (
            job("succeeded", 4, "còn bao nhiêu phép", 1),
            job("succeeded", 10, "quy chế làm thêm giờ", 2),
            job("failed", 1, "lỗi", 3),
        )
        session.add_all([good, bad, broken])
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
    headers = {"X-Internal-Token": "t" * 40}
    ident = {"platform": "telegram", "bot": "employee", "telegram_user_id": tg_id}
    try:

        async def rate(job_id, rating, who=ident):
            return await client.post(
                "/api/v1/jobs/feedback",
                json={**who, "job_id": str(job_id), "rating": rating},
                headers=headers,
            )

        assert (await rate(good.id, "down")).status_code == 200
        assert (await rate(good.id, "up")).status_code == 200  # the last tap counts
        assert (await rate(bad.id, "down")).status_code == 200
        assert (await rate(broken.id, "up")).status_code == 404  # failed answers are not rated
        someone_else = {**ident, "telegram_user_id": tg_id + 1}
        assert (await rate(bad.id, "up", someone_else)).status_code == 404
        no_token = await client.post(
            "/api/v1/jobs/feedback", json={**ident, "job_id": str(good.id), "rating": "up"}
        )
        assert no_token.status_code in (401, 403)

        quality = (await client.get("/api/v1/assistant/quality?days=30")).json()
        assert quality["rated_up"] >= 1 and quality["rated_down"] >= 1
        assert quality["failed"] >= 1 and quality["can_review"] is True
        assert quality["median_seconds"] is not None

        reviewed = await client.get("/api/v1/assistant/feedback?days=30")
        assert reviewed.status_code == 200
        mine = [r for r in reviewed.json() if r["job_id"] in {str(good.id), str(bad.id)}]
        assert [r["job_id"] for r in mine] == [str(bad.id)]
        assert mine[0]["asker"] == "Người hỏi" and "làm thêm giờ" in mine[0]["question"]

        current["user"] = staff.id
        assert (await client.get("/api/v1/assistant/quality")).status_code == 403
        assert (await client.get("/api/v1/assistant/feedback")).status_code == 403
    finally:
        await client.aclose()
        app.dependency_overrides.clear()

    async with factory() as session:
        actions = (
            await session.scalars(
                select(AuditLog.action).where(
                    AuditLog.action.in_(("answer_feedback", "assistant_feedback_reviewed")),
                    AuditLog.occurred_at >= now - timedelta(minutes=1),
                )
            )
        ).all()
        assert actions.count("answer_feedback") >= 3
        assert "assistant_feedback_reviewed" in actions
    await engine.dispose()


@pytest.mark.parametrize("recorded", [True, False])
async def test_discord_rating_uses_the_senders_role_bot(monkeypatch, recorded):
    """The Discord client runs as one "unified" bot; Core only accepts employee/executive."""
    import discord

    from apps.telegram_gateway import discord_gateway

    def core(request: httpx.Request) -> httpx.Response:
        body = request.read().decode()
        authorized = '"bot":"employee"' in body.replace(" ", "")
        return httpx.Response(200, json={"authorized": authorized, "reason": "role"})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        discord_gateway.httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(core), **kw),
    )
    sent = []

    async def fake_record(platform, user_id, bot, data):
        sent.append((platform, bot, data))
        return recorded, "ok" if recorded else "thử lại"

    monkeypatch.setattr(discord_gateway, "record_feedback", fake_record)
    calls = []

    class Response:
        async def defer(self, **kw):
            calls.append("defer")

    class Followup:
        async def send(self, text, **kw):
            calls.append(("followup", text))

    async def edit_original_response(**kw):
        calls.append(("remove_buttons", kw))

    job = uuid.uuid4()
    interaction = SimpleNamespace(
        type=discord.InteractionType.component,
        data={"custom_id": f"fb:up:{job.hex}"},
        guild=None,
        user=SimpleNamespace(id=4242),
        response=Response(),
        followup=Followup(),
        edit_original_response=edit_original_response,
    )
    client = discord_gateway.build_discord_client("unified")
    await client.on_interaction(interaction)

    assert sent == [("discord", "employee", f"fb:up:{job.hex}")]
    assert calls[0] == "defer"
    removed = ("remove_buttons", {"view": None}) in calls
    assert removed is recorded  # a failed rating keeps its buttons for another try
