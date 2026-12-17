import json
import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from apps.core.app.config import get_settings
from apps.core.app.services import browser_confirmations as bc

PLAN = {
    "url": "https://forms.example.test/form",
    "steps": [
        {"action": "fill", "selector": "input[name=custname]", "value": "Nguyễn Văn Demo"},
        {"action": "click", "selector": "button[type=submit]"},
    ],
}


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _row():
    return bc.new_confirmation(
        user_id=uuid.uuid4(), platform="telegram", platform_user_id=111, plan=PLAN
    )


def test_plan_is_stored_encrypted_and_read_back_unchanged():
    row, code = _row()
    assert len(code) == 8 and row.code_hash == bc.code_hash(code.lower())
    assert "Nguyễn" not in row.payload_enc and "custname" not in row.payload_enc
    assert row.host == "forms.example.test" and row.step_count == 2 and row.submits is True
    assert row.status == "pending" and row.expires_at > datetime.now(UTC)
    assert bc.stored_plan(row) == PLAN


def test_tampered_payload_or_owner_is_rejected():
    row, _ = _row()
    other, _ = bc.new_confirmation(
        user_id=row.user_id,
        platform="telegram",
        platform_user_id=111,
        plan={**PLAN, "url": "https://forms.example.test/other"},
    )
    row.payload_enc = other.payload_enc  # swapped ciphertext
    with pytest.raises(ValueError):
        bc.stored_plan(row)

    row, _ = _row()
    row.platform_user_id = 222  # someone else tries to claim the plan
    with pytest.raises(ValueError):
        bc.stored_plan(row)


def test_metadata_for_audit_never_contains_typed_values():
    meta = bc.plan_metadata(PLAN)
    assert meta == {
        "host": "forms.example.test",
        "actions": ["fill", "click"],
        "step_count": 2,
        "submits": True,
    }
    assert "Nguyễn" not in json.dumps(meta, ensure_ascii=False)


def test_missing_keys_are_reported(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", "")
    get_settings.cache_clear()
    with pytest.raises(bc.ConfirmationKeyMissing):
        _row()


def test_core_plan_request_accepts_steps_or_one_action():
    from apps.core.app.api.desktop import BrowserPlanRequest

    identity = {"platform": "telegram", "telegram_user_id": 111}
    single = BrowserPlanRequest(**identity, url=PLAN["url"], action="click", selector="button")
    assert single.plan() == {
        "url": PLAN["url"],
        "steps": [{"action": "click", "selector": "button"}],
    }
    assert BrowserPlanRequest(**identity, **PLAN).plan() == PLAN
    with pytest.raises(ValidationError):
        BrowserPlanRequest(**identity, **PLAN, action="click", selector="button")
    with pytest.raises(ValidationError):
        BrowserPlanRequest(**identity, url=PLAN["url"], steps=[{"action": "fill", "selector": "x"}])
    with pytest.raises(ValidationError):
        BrowserPlanRequest(**identity, url=PLAN["url"], steps=[PLAN["steps"][1]] * 21)


async def test_whitelist_scope_is_granted_at_rbac_level():
    # Roles get desktop.web.operate with scope "whitelist"; domains are checked by the agent.
    from types import SimpleNamespace

    from apps.core.app.rbac.authorize import _scope_matches

    user = SimpleNamespace(id=uuid.uuid4(), employee_id=None)
    assert await _scope_matches(None, user, "whitelist", None) is True


# --- PostgreSQL integration ------------------------------------------------------------

DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_browser_plan_survives_restart_and_runs_once_on_postgres(
    monkeypatch: pytest.MonkeyPatch,
):
    import httpx
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.db import get_db
    from apps.core.app.main import app
    from apps.core.app.models.audit import AuditLog
    from apps.core.app.models.hr import Role, User
    from apps.core.app.models.operations import BrowserActionConfirmation
    from apps.core.app.rbac.seed import seed_rbac

    monkeypatch.setenv("INTERNAL_TOKEN", "t" * 40)
    monkeypatch.setenv("DESKTOP_AGENT_TOKEN", "d" * 40)
    monkeypatch.setenv("DESKTOP_AGENT_URL", "http://agent.test")
    get_settings.cache_clear()

    agent_calls: list[tuple[str, dict]] = []

    def agent(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        agent_calls.append((request.url.path, body))
        if request.url.path == "/browser/validate":
            return httpx.Response(200, json={"ok": True, "summary": "fill; click", "submits": True})
        if request.url.path == "/browser/execute":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "url": body["url"],
                    "title": "Đã gửi",
                    "text": "ok",
                    "steps_completed": len(body["steps"]),
                    "submitted": True,
                    "draft_left_open": False,
                },
            )
        return httpx.Response(404)

    real_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        kwargs.setdefault("transport", httpx.MockTransport(agent))
        return real_client(*args, **kwargs)

    from apps.core.app.api import desktop as core_desktop

    monkeypatch.setattr(core_desktop.httpx, "AsyncClient", client_factory)

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tg_id = int(uuid.uuid4().int % 10**9) + 10**9
    other_tg = tg_id + 1
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        operator = User(role_id=roles["ceo"].id, telegram_user_id=tg_id)
        employee = User(role_id=roles["employee"].id, telegram_user_id=other_tg)
        session.add_all([operator, employee])
        await session.commit()

    async def override_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    client = real_client(transport=httpx.ASGITransport(app=app), base_url="http://t")
    headers = {"X-Internal-Token": "t" * 40}
    identity = {"platform": "telegram", "telegram_user_id": tg_id}
    try:
        denied = await client.post(
            "/api/v1/desktop/browser/plan",
            json={"platform": "telegram", "telegram_user_id": other_tg, **PLAN},
            headers=headers,
        )
        assert denied.status_code == 403

        planned = await client.post(
            "/api/v1/desktop/browser/plan", json={**identity, **PLAN}, headers=headers
        )
        assert planned.status_code == 200, planned.text
        code = planned.json()["code"]
        assert planned.json()["submits"] is True
        assert [path for path, _ in agent_calls] == ["/browser/validate"]

        # The plan lives in the database, so a restart of either service loses nothing.
        async with factory() as session:
            row = await session.scalar(
                select(BrowserActionConfirmation).where(
                    BrowserActionConfirmation.user_id == operator.id
                )
            )
            assert row.status == "pending" and "Nguyễn" not in row.payload_enc

        wrong_owner = await client.post(
            "/api/v1/desktop/browser/confirm",
            json={"platform": "telegram", "telegram_user_id": other_tg, "code": code},
            headers=headers,
        )
        assert wrong_owner.status_code == 403  # no web permission for that account

        confirmed = await client.post(
            "/api/v1/desktop/browser/confirm", json={**identity, "code": code}, headers=headers
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["submitted"] is True
        # The agent received exactly the stored plan, not a new payload.
        assert agent_calls[-1] == ("/browser/execute", PLAN)

        again = await client.post(
            "/api/v1/desktop/browser/confirm", json={**identity, "code": code}, headers=headers
        )
        assert again.status_code == 409
        latest = await client.post(
            "/api/v1/desktop/browser/confirm-latest", json=identity, headers=headers
        )
        assert latest.status_code == 404

        # An expired plan cannot be confirmed.
        planned = await client.post(
            "/api/v1/desktop/browser/plan", json={**identity, **PLAN}, headers=headers
        )
        async with factory() as session:
            row = await session.scalar(
                select(BrowserActionConfirmation).where(
                    BrowserActionConfirmation.user_id == operator.id,
                    BrowserActionConfirmation.status == "pending",
                )
            )
            row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            await session.commit()
        expired = await client.post(
            "/api/v1/desktop/browser/confirm",
            json={**identity, "code": planned.json()["code"]},
            headers=headers,
        )
        assert expired.status_code == 410

        async with factory() as session:
            rows = (
                await session.scalars(select(AuditLog).where(AuditLog.actor_user_id == operator.id))
            ).all()
            actions = [r.action for r in rows]
            assert "desktop_browser_plan_requested" in actions
            assert "desktop_browser_confirmation_accepted" in actions
            assert "desktop_browser_action_completed" in actions
            assert all(
                "Nguyễn" not in json.dumps(r.metadata_json or {}, ensure_ascii=False) for r in rows
            )
    finally:
        await client.aclose()
        app.dependency_overrides.clear()
        await engine.dispose()
