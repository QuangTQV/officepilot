from __future__ import annotations

import uuid
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from pydantic import SecretStr, ValidationError
from sqlalchemy.exc import IntegrityError

from apps.core.app.api import employees as employees_api
from apps.core.app.api import rbac as rbac_api
from apps.core.app.config import Settings
from apps.core.app.models.hr import Employee, EmployeeHistory, Role, User
from apps.core.app.schemas.employees import EmployeeCreate, EmployeeUpdate
from apps.core.app.schemas.rbac import UserCreate, UserDiscordUpdate


def test_user_discord_schemas_validate_64bit_snowflakes_and_blank_clears() -> None:
    role_id = uuid.uuid4()
    created = UserCreate(
        dashboard_username="boss_ceo",
        password="VeryStrongPassword!2026",
        role_id=role_id,
        discord_user_id="883359186493268009",
    )
    assert created.discord_user_id == 883359186493268009

    cleared = UserDiscordUpdate(discord_user_id="   ")
    assert cleared.discord_user_id is None

    for bad in ("abc123", "-1", "0", "99999999999999999999999", True):
        with pytest.raises(ValidationError):
            UserDiscordUpdate(discord_user_id=bad)


class _FakeRbacDB:
    def __init__(
        self,
        roles: dict[uuid.UUID, Role],
        users: dict[uuid.UUID, User],
        *,
        conflict_on_flush: bool = False,
    ) -> None:
        self._roles = roles
        self._users = users
        self._conflict = conflict_on_flush
        self.audits: list[dict[str, Any]] = []

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if isinstance(obj, User):
            self._users[obj.id] = obj

    async def get(self, model: Any, key: Any) -> Any:
        if model is Role:
            return self._roles.get(key)
        if model is User:
            return self._users.get(key)
        return None

    async def flush(self) -> None:
        if self._conflict:
            raise IntegrityError("stmt", {}, Exception("uq_users_discord_user_id"))

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


@pytest.mark.asyncio
async def test_admin_can_create_update_and_clear_user_discord_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = User(id=uuid.uuid4(), dashboard_username="admin", is_active=True)
    ceo_role = Role(id=uuid.uuid4(), code="ceo", name="CEO")
    db = _FakeRbacDB({ceo_role.id: ceo_role}, {actor.id: actor})

    async def allow(*_a: Any, **_kw: Any) -> str:
        return "all"

    async def record_audit(*_a: Any, **kwargs: Any) -> None:
        db.audits.append(kwargs)

    monkeypatch.setattr(rbac_api, "require_permission", allow)
    monkeypatch.setattr(rbac_api, "append_audit", record_audit)

    created = await rbac_api.create_user(
        UserCreate(
            dashboard_username="boss",
            password="BossStrongPassword!2026",
            role_id=ceo_role.id,
            discord_user_id="883359186493268009",
        ),
        session=db,  # type: ignore[arg-type]
        actor=actor,
    )
    assert created.discord_user_id == "883359186493268009"
    assert created.role_code == "ceo"

    updated = await rbac_api.set_user_discord(
        created.id,
        UserDiscordUpdate(discord_user_id="1234567890123456789"),
        session=db,  # type: ignore[arg-type]
        actor=actor,
    )
    assert updated.discord_user_id == "1234567890123456789"
    assert db.audits[-1]["action"] == "user_discord_updated"
    assert db.audits[-1]["metadata"] == {
        "before": "883359186493268009",
        "after": "1234567890123456789",
    }

    cleared = await rbac_api.set_user_discord(
        created.id,
        UserDiscordUpdate(discord_user_id=""),
        session=db,  # type: ignore[arg-type]
        actor=actor,
    )
    assert cleared.discord_user_id is None


@pytest.mark.asyncio
async def test_set_user_discord_rejects_duplicate_and_missing_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = User(id=uuid.uuid4(), dashboard_username="admin", is_active=True)
    target = User(id=uuid.uuid4(), dashboard_username="boss", is_active=True)
    db = _FakeRbacDB({}, {actor.id: actor, target.id: target}, conflict_on_flush=True)

    async def allow(*_a: Any, **_kw: Any) -> str:
        return "all"

    monkeypatch.setattr(rbac_api, "require_permission", allow)

    with pytest.raises(HTTPException) as missing:
        await rbac_api.set_user_discord(
            uuid.uuid4(),
            UserDiscordUpdate(discord_user_id="883359186493268009"),
            session=db,  # type: ignore[arg-type]
            actor=actor,
        )
    assert missing.value.status_code == 404

    with pytest.raises(HTTPException) as dup:
        await rbac_api.set_user_discord(
            target.id,
            UserDiscordUpdate(discord_user_id="883359186493268009"),
            session=db,  # type: ignore[arg-type]
            actor=actor,
        )
    assert dup.value.status_code == 409


@pytest.mark.asyncio
async def test_create_user_rejects_employee_role_for_web_accounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = User(id=uuid.uuid4(), dashboard_username="admin", is_active=True)
    emp_role = Role(id=uuid.uuid4(), code="employee", name="Nhân viên")
    db = _FakeRbacDB({emp_role.id: emp_role}, {actor.id: actor})

    async def allow(*_a: Any, **_kw: Any) -> str:
        return "all"

    monkeypatch.setattr(rbac_api, "require_permission", allow)

    with pytest.raises(HTTPException) as exc:
        await rbac_api.create_user(
            UserCreate(
                dashboard_username="nv001",
                password="StrongPassword!2026",
                role_id=emp_role.id,
            ),
            session=db,  # type: ignore[arg-type]
            actor=actor,
        )
    assert exc.value.status_code == 422


class _FakeEmployeeIdentityDB:
    def __init__(
        self,
        roles: dict[uuid.UUID, Role],
        users: dict[uuid.UUID, User],
        employees: dict[uuid.UUID, Employee],
        *,
        conflict_on_sync_flush: bool = False,
    ) -> None:
        self._roles = roles
        self._users = users
        self._employees = employees
        self._conflict_on_sync_flush = conflict_on_sync_flush
        self.history: list[EmployeeHistory] = []
        self.audits: list[dict[str, Any]] = []

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if isinstance(obj, User):
            self._users[obj.id] = obj
        elif isinstance(obj, Employee):
            self._employees[obj.id] = obj
        elif isinstance(obj, EmployeeHistory):
            self.history.append(obj)

    async def get(self, model: Any, key: Any) -> Any:
        if model is Role:
            return self._roles.get(key)
        if model is User:
            return self._users.get(key)
        if model is Employee:
            return self._employees.get(key)
        return None

    async def scalar(self, stmt: Any) -> Any:
        sql = str(stmt)
        params = stmt.compile().params
        if "FROM users" in sql and "users.employee_id" in sql:
            for val in params.values():
                for u in self._users.values():
                    if u.employee_id == val:
                        return u
            return None
        if "FROM roles" in sql and "roles.code" in sql:
            for val in params.values():
                for r in self._roles.values():
                    if r.code == val:
                        return r
            return None
        return None

    async def flush(self) -> None:
        if self._conflict_on_sync_flush:
            raise IntegrityError("stmt", {}, Exception("uq_users_discord_user_id"))

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


@pytest.mark.asyncio
async def test_employee_profile_provisions_chat_only_user_syncs_and_clears_discord(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = Fernet.generate_key().decode()
    fake_settings = Settings(_env_file=None, field_encryption_key=SecretStr(key))
    emp_role = Role(id=uuid.uuid4(), code="employee", name="Nhân viên")
    hr_actor = User(id=uuid.uuid4(), dashboard_username="hr1", is_active=True)
    db = _FakeEmployeeIdentityDB({emp_role.id: emp_role}, {hr_actor.id: hr_actor}, {})

    async def allow_hr(*_a: Any, **_kw: Any) -> str:
        return "all"

    async def record_audit(*_a: Any, **kwargs: Any) -> None:
        db.audits.append(kwargs)

    monkeypatch.setattr(employees_api, "get_settings", lambda: fake_settings)
    monkeypatch.setattr(employees_api, "require_permission", allow_hr)
    monkeypatch.setattr(employees_api, "append_audit", record_audit)

    created = await employees_api.create_employee(
        EmployeeCreate(
            employee_code="NV010",
            full_name="Phạm Minh Đức",
            discord_user_id="828793696396902421",
        ),
        session=db,  # type: ignore[arg-type]
        user=hr_actor,
    )
    assert created.discord_user_id == "828793696396902421"

    chat_users = [u for u in db._users.values() if u.employee_id == created.id]
    assert len(chat_users) == 1
    assert chat_users[0].dashboard_username is None
    assert chat_users[0].password_hash is None
    assert chat_users[0].role_id == emp_role.id
    assert chat_users[0].discord_user_id == 828793696396902421
    assert any(
        h.field_name == "discord_user_id" and h.new_value == "828793696396902421"
        for h in db.history
    )
    assert any(a["action"] == "employee_discord_updated" for a in db.audits)

    updated = await employees_api.update_employee(
        created.id,
        EmployeeUpdate(discord_user_id="1234567890123456789"),
        session=db,  # type: ignore[arg-type]
        user=hr_actor,
    )
    assert updated.discord_user_id == "1234567890123456789"
    assert chat_users[0].discord_user_id == 1234567890123456789

    cleared = await employees_api.set_employee_discord(
        created.id,
        UserDiscordUpdate(discord_user_id=""),
        session=db,  # type: ignore[arg-type]
        user=hr_actor,
    )
    assert cleared.discord_user_id is None
    assert chat_users[0].discord_user_id is None

    db._conflict_on_sync_flush = True
    with pytest.raises(HTTPException) as dup:
        await employees_api.set_employee_discord(
            created.id,
            UserDiscordUpdate(discord_user_id="883359186493268009"),
            session=db,
            user=hr_actor,
        )
    assert dup.value.status_code == 409


@pytest.mark.asyncio
async def test_hr_cannot_hijack_ceo_or_admin_discord_id_from_employee_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = Fernet.generate_key().decode()
    fake_settings = Settings(_env_file=None, field_encryption_key=SecretStr(key))
    ceo_role = Role(id=uuid.uuid4(), code="ceo", name="CEO")
    emp_id = uuid.uuid4()
    emp = Employee(
        id=emp_id,
        employee_code="BOD01",
        full_name="Tr** G*** Đ**",
        status="active",
        row_version=1,
    )
    ceo_user = User(
        id=uuid.uuid4(),
        employee_id=emp_id,
        role_id=ceo_role.id,
        dashboard_username="boss_ceo",
        discord_user_id=111111111111111111,
        is_active=True,
    )
    hr_actor = User(id=uuid.uuid4(), dashboard_username="hr_only", is_active=True)
    db = _FakeEmployeeIdentityDB(
        {ceo_role.id: ceo_role},
        {hr_actor.id: hr_actor, ceo_user.id: ceo_user},
        {emp_id: emp},
    )

    async def hr_without_rbac_manage(
        _session: Any, _user: User, code: str, **_kw: Any
    ) -> str:
        if code == "hr.employee.write":
            return "all"
        raise HTTPException(403, "Bạn không có quyền thực hiện thao tác này")

    monkeypatch.setattr(employees_api, "get_settings", lambda: fake_settings)
    monkeypatch.setattr(employees_api, "require_permission", hr_without_rbac_manage)

    with pytest.raises(HTTPException) as exc:
        await employees_api.set_employee_discord(
            emp_id,
            UserDiscordUpdate(discord_user_id="999999999999999999"),
            session=db,  # type: ignore[arg-type]
            user=hr_actor,
        )
    assert exc.value.status_code == 403
    assert ceo_user.discord_user_id == 111111111111111111
