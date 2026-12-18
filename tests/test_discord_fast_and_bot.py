from __future__ import annotations

import uuid
from typing import Any

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from apps.core.app.api import discord_fast
from apps.core.app.config import Settings
from apps.core.app.models.hr import Employee, EmployeeVehicle, User
from apps.core.app.rbac.authorize import Decision
from apps.core.app.security.pii import protect_full_name, protect_vehicle_plate
from apps.telegram_gateway.discord_gateway import (
    build_discord_client,
    format_myinfo_reply,
    format_vehicles_reply,
    resolve_discord_bot_token,
)


def test_single_discord_bot_registers_slash_commands_and_prefers_unified_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = build_discord_client()
    command_names = {cmd.name for cmd in client.tree.get_commands()}
    assert {"link", "myinfo", "xe", "status", "cancel", "ask"}.issubset(command_names)

    monkeypatch.setenv("DISCORD_EMP_BOT_TOKEN", "legacy-emp")
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    assert resolve_discord_bot_token() == "legacy-emp"

    monkeypatch.setenv("DISCORD_BOT_TOKEN", "unified-token")
    assert resolve_discord_bot_token() == "unified-token"


def test_discord_snowflake_string_coercion_preserves_64bit_precision() -> None:
    payload = discord_fast.DiscordFastIdentity(discord_user_id="1234567890123456789")  # type: ignore[arg-type]
    assert payload.discord_user_id == 1234567890123456789


def test_formatters_render_profile_and_vehicles_with_private_notice() -> None:
    text = format_myinfo_reply(
        {
            "employee_code": "NV001",
            "full_name": "Nguyễn Văn A",
            "company": "A-Star Group",
            "department": "Kỹ thuật",
            "position": "Dev",
            "codes": [{"type": "FULL_TIME", "value": "00001", "status": "active"}],
            "leave_balance": {
                "year": 2026,
                "entitled_days": 12,
                "used_days": 3,
                "remaining_days": 9,
            },
            "vehicle_count": 1,
        }
    )
    assert "NV001" in text
    assert "chỉ hiển thị riêng cho anh/chị" in text

    vtext = format_vehicles_reply(
        {
            "items": [
                {
                    "owner_name": "Nguyễn Văn A",
                    "license_plate": "29A-123.45",
                    "brand_model": "Airblade",
                    "color": "Đen",
                    "vehicle_type": "motorbike",
                    "monthly_parking_enrolled": True,
                }
            ]
        }
    )
    assert "29A-123.45" in vtext
    assert "Vé tháng" in vtext


class _FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows


class _FakeVehicleSession:
    def __init__(self, user: User, rows: list[tuple[EmployeeVehicle, Employee | None]]) -> None:
        self._user = user
        self._rows = rows

    async def scalar(self, _stmt: Any) -> Any:
        return self._user

    async def execute(self, stmt: Any) -> _FakeResult:
        sql = str(stmt)
        if "employee_vehicles.employee_id =" in sql:
            return _FakeResult(
                [r for r in self._rows if r[0].employee_id == self._user.employee_id]
            )
        return _FakeResult(self._rows)

    async def commit(self) -> None:
        return None


@pytest.mark.asyncio
async def test_discord_fast_vehicles_blocks_employee_from_other_vehicles_and_allows_boss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = Fernet.generate_key().decode()
    settings = Settings(_env_file=None, field_encryption_key=SecretStr(key))

    emp_self_id = uuid.uuid4()
    emp_other_id = uuid.uuid4()
    p_self = protect_full_name("Nguyễn Văn A", key)
    p_other = protect_full_name("Trần Thị B", key)
    emp_self = Employee(
        id=emp_self_id,
        employee_code="NV01",
        full_name=p_self.masked,
        full_name_enc=p_self.encrypted,
        full_name_hmac=p_self.hmac,
        status="active",
    )
    emp_other = Employee(
        id=emp_other_id,
        employee_code="NV02",
        full_name=p_other.masked,
        full_name_enc=p_other.encrypted,
        full_name_hmac=p_other.hmac,
        status="active",
    )
    pl1 = protect_vehicle_plate("29A-111.11", key)
    pl2 = protect_vehicle_plate("30F-586.13", key)
    v1 = EmployeeVehicle(
        id=uuid.uuid4(),
        employee_id=emp_self_id,
        license_plate_masked=pl1.masked,
        license_plate_enc=pl1.encrypted,
        license_plate_hmac=pl1.hmac,
        vehicle_type="motorbike",
        monthly_parking_enrolled=True,
        is_active=True,
    )
    v2 = EmployeeVehicle(
        id=uuid.uuid4(),
        employee_id=emp_other_id,
        license_plate_masked=pl2.masked,
        license_plate_enc=pl2.encrypted,
        license_plate_hmac=pl2.hmac,
        vehicle_type="car",
        monthly_parking_enrolled=True,
        is_active=True,
    )

    user = User(
        id=uuid.uuid4(), employee_id=emp_self_id, discord_user_id=99999999999999999, is_active=True
    )
    db = _FakeVehicleSession(user, [(v1, emp_self), (v2, emp_other)])

    async def noop_audit(*_a: Any, **_kw: Any) -> None:
        return None

    async def resolve_user(_s: Any, _did: int) -> User:
        return user

    monkeypatch.setattr(discord_fast, "internal_token_matches", lambda t: t == "ok")
    monkeypatch.setattr(discord_fast, "get_settings", lambda: settings)
    monkeypatch.setattr(discord_fast, "append_audit", noop_audit)
    monkeypatch.setattr(discord_fast, "_resolve_active_discord_user", resolve_user)

    async def self_only(*_a: Any, **_kw: Any) -> Decision:
        return Decision(allowed=True, reason="role", effective_scope="self")

    monkeypatch.setattr(discord_fast, "authorize", self_only)
    emp_res = await discord_fast.discord_fast_vehicles(
        discord_fast.DiscordVehicleQuery(discord_user_id="99999999999999999", query="30F-586.13"),  # type: ignore[arg-type]
        x_internal_token="ok",
        session=db,  # type: ignore[arg-type]
    )
    assert len(emp_res["items"]) == 1
    assert emp_res["items"][0]["license_plate"] == "29A-111.11"

    async def boss_all(*_a: Any, **_kw: Any) -> Decision:
        return Decision(allowed=True, reason="role", effective_scope="all")

    monkeypatch.setattr(discord_fast, "authorize", boss_all)
    boss_res = await discord_fast.discord_fast_vehicles(
        discord_fast.DiscordVehicleQuery(discord_user_id="99999999999999999", query="tran thi b"),  # type: ignore[arg-type]
        x_internal_token="ok",
        session=db,  # type: ignore[arg-type]
    )
    assert len(boss_res["items"]) == 1
    assert boss_res["items"][0]["license_plate"] == "30F-586.13"
    assert boss_res["items"][0]["owner_name"] == "Trần Thị B"


def test_worker_notifier_resolves_unified_discord_token(monkeypatch: Any) -> None:
    from apps.workers.queue_worker import _resolve_notifier_token

    monkeypatch.setenv("DISCORD_BOT_TOKEN", "unified-bot-token")
    monkeypatch.setenv("DISCORD_EMP_BOT_TOKEN", "legacy-emp")
    assert _resolve_notifier_token("discord", "employee") == "unified-bot-token"
    assert _resolve_notifier_token("discord", "executive") == "unified-bot-token"

    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    assert _resolve_notifier_token("discord", "employee") == "legacy-emp"


def test_format_myinfo_reply_includes_own_sensitive_fields() -> None:
    reply = format_myinfo_reply(
        {
            "full_name": "Nguyễn Văn A",
            "employee_code": "NV001",
            "national_id": "001200012345",
            "phone": "0912345678",
            "permanent_address": "123 Nguyễn Trãi, Hà Nội",
            "compensation": {
                "base_salary": "25000000",
                "allowances": {"lunch": 1000000},
                "currency": "VND",
                "salary_basis": "GROSS",
                "effective_from": "2026-01-01",
                "bank_account": "190355551234",
                "bank_name": "Techcombank",
            },
            "vehicle_count": 1,
        }
    )
    assert "001200012345" in reply
    assert "0912345678" in reply
    assert "123 Nguyễn Trãi" in reply
    assert "25000000 VND" in reply
    assert "190355551234" in reply
    assert len(reply) <= 1950


@pytest.mark.asyncio
async def test_dashboard_login_blocks_employee_role_and_allows_admin_roles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException, Response

    from apps.core.app.api import auth as auth_api
    from apps.core.app.models.hr import Role
    from apps.core.app.schemas.auth import LoginRequest

    pw_hash = auth_api.password_hasher.hash("StrongPass!123")
    emp_role = Role(id=uuid.uuid4(), code="employee", name="Nhân viên")
    hr_role = Role(id=uuid.uuid4(), code="hr", name="HR")
    emp_user = User(
        id=uuid.uuid4(),
        dashboard_username="emp1",
        password_hash=pw_hash,
        role_id=emp_role.id,
        is_active=True,
        failed_login_count=0,
    )
    hr_user = User(
        id=uuid.uuid4(),
        dashboard_username="hr1",
        password_hash=pw_hash,
        role_id=hr_role.id,
        is_active=True,
        failed_login_count=0,
    )

    class _LoginDB:
        def __init__(self, target_user: User, roles: dict[uuid.UUID, Role]) -> None:
            self._user = target_user
            self._roles = roles
            self.added: list[Any] = []

        async def scalar(self, _stmt: Any) -> Any:
            return self._user

        async def get(self, model: Any, key: Any) -> Any:
            if model is Role:
                return self._roles.get(key)
            return None

        def add(self, obj: Any) -> None:
            self.added.append(obj)

        async def commit(self) -> None:
            return None

    async def noop_audit(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(auth_api, "append_audit", noop_audit)
    roles = {emp_role.id: emp_role, hr_role.id: hr_role}

    with pytest.raises(HTTPException) as exc:
        await auth_api.login(
            LoginRequest(username="emp1", password="StrongPass!123"),
            Response(),
            session=_LoginDB(emp_user, roles),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 403

    hr_resp = await auth_api.login(
        LoginRequest(username="hr1", password="StrongPass!123"),
        Response(),
        session=_LoginDB(hr_user, roles),  # type: ignore[arg-type]
    )
    assert hr_resp.username == "hr1"
