import os
import uuid
from datetime import date

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import Depends

from apps.core.app.api import dependencies
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.main import app

DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", "k" * 48)
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.skipif(not DATABASE_URL, reason="needs a migrated throwaway PostgreSQL database")
async def test_two_overlapping_drafts_cannot_both_be_signed():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from apps.core.app.models.hr import Employee, EmployeeContract, Role, User
    from apps.core.app.rbac.seed import seed_rbac

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid.uuid4().hex[:6].upper()
    async with factory() as session:
        await seed_rbac(session)
        roles = {r.code: r for r in (await session.scalars(select(Role))).all()}
        emp = Employee(employee_code=f"C-{tag}", full_name="Người thử", status="active")
        session.add(emp)
        await session.flush()
        hr = User(role_id=roles["hr"].id, dashboard_username=f"hr-{tag.lower()}")

        def draft(number: str, start: date, end: date, kind: str = "probation"):
            return EmployeeContract(
                employee_id=emp.id,
                contract_no=f"HDLD-{tag}-{number}",
                contract_type=kind,
                start_date=start,
                end_date=end,
                status="draft",
            )

        first = draft("1", date(2027, 1, 4), date(2027, 3, 3))
        second = draft("2", date(2027, 2, 1), date(2027, 3, 31))  # overlaps the first
        later = draft("3", date(2027, 3, 4), date(2027, 5, 3))  # starts after the first ends
        other_kind = draft("4", date(2027, 1, 4), None, kind="indefinite")
        session.add_all([hr, first, second, later, other_kind])
        await session.commit()

    async def override_db():
        async with factory() as s:
            yield s

    async def override_user(s=Depends(get_db)):
        return await s.get(User, hr.id)

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[dependencies.get_current_user] = override_user
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    try:

        async def sign(contract):
            return await client.post(
                f"/api/v1/contracts/{contract.id}/mark-signed", json={"confirmed": True}
            )

        assert (await sign(first)).status_code == 200
        refused = await sign(second)
        assert refused.status_code == 409
        assert f"HDLD-{tag}-1" in refused.json()["detail"]
        assert (await sign(later)).status_code == 200
        assert (await sign(other_kind)).status_code == 200
        assert (await sign(first)).status_code == 409  # already signed
        async with factory() as session:
            statuses = {
                c.contract_no: c.status
                for c in (
                    await session.scalars(
                        select(EmployeeContract).where(EmployeeContract.employee_id == emp.id)
                    )
                ).all()
            }
        assert statuses == {
            f"HDLD-{tag}-1": "active",
            f"HDLD-{tag}-2": "draft",
            f"HDLD-{tag}-3": "active",
            f"HDLD-{tag}-4": "active",
        }
    finally:
        await client.aclose()
        app.dependency_overrides.clear()
        await engine.dispose()
