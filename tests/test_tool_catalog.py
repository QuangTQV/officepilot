import os
import uuid

import pytest

from apps.agent_runtime.hr_tools import CONFIRMING_TOOLS, TOOL_PERMISSIONS, TOOLS
from apps.core.app.services.tool_catalog import GROUPS, TOOL_INFO


def test_every_tool_has_a_catalog_entry_and_permission():
    names = {tool.name for tool in TOOLS}
    assert set(TOOL_INFO) == names
    assert all(info.group in GROUPS for info in TOOL_INFO.values())
    assert all(TOOL_PERMISSIONS.get(name) for name in names)
    assert CONFIRMING_TOOLS <= names


def test_worker_uses_the_shared_confirming_tools():
    from apps.workers import queue_worker

    assert queue_worker.CONFIRMING_TOOLS is CONFIRMING_TOOLS


DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_catalog_endpoint_on_postgres():
    import httpx
    from fastapi import Depends
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.api import dependencies
    from apps.core.app.db import get_db
    from apps.core.app.main import app
    from apps.core.app.models.hr import Role, User
    from apps.core.app.rbac.seed import seed_rbac
    from apps.core.app.services.audit import append_audit

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6]
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        admin = User(role_id=roles["superadmin"].id, dashboard_username=f"sa-{tag}")
        hr = User(role_id=roles["hr"].id, dashboard_username=f"hr-{tag}")
        session.add_all([admin, hr])
        await session.flush()
        for _ in range(2):
            await append_audit(
                session,
                actor_user_id=hr.id,
                action="agent_tool_call",
                object_type="job_tool",
                metadata={"tool": "report_attendance_exception"},
                ip_or_channel="test",
            )
        await session.commit()

    async def override_db():
        async with factory() as s:
            yield s

    current = {"user": admin.id}

    async def override_user(s=Depends(get_db)):
        return await s.get(User, current["user"])

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[dependencies.get_current_user] = override_user
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    try:
        resp = await client.get("/api/v1/tool-config/catalog")
        assert resp.status_code == 200, resp.text
        tools = {t["name"]: t for t in resp.json()["tools"]}
        assert set(tools) == {tool.name for tool in TOOLS}

        att = tools["report_attendance_exception"]
        assert att["requires_confirmation"] is True
        assert att["permission"] == "attendance.exception.submit"
        assert att["calls_30d"] >= 2
        assert {g["role"] for g in att["granted_roles"]} >= {"employee", "hr"}
        assert any(p["name"] == "exception_type" and p["required"] for p in att["parameters"])

        salary = tools["get_salary_info"]
        assert salary["requires_confirmation"] is False and salary["risk"]
        assert "employee" in {g["role"] for g in salary["granted_roles"]}

        current["user"] = hr.id
        assert (await client.get("/api/v1/tool-config/catalog")).status_code == 403
    finally:
        await client.aclose()
        app.dependency_overrides.clear()
        await engine.dispose()
