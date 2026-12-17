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
        employees: dict[uuid.UUID, Employee] | None = None,
        *,
        conflict_on_flush: bool = False,
    ) -> None:
        self._roles = roles
        self._users = users
        self._employees = employees or {}
        self._conflict = conflict_on_flush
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
        if "WHERE users.employee_id =" in sql:
            emp_id = next((v for k, v in params.items() if k.startswith("employee_id")), None)
            if emp_id is None:
                return None
            for u in self._users.values():
                if u.employee_id == emp_id:
                    return u
            return None
        if "WHERE users.discord_user_id =" in sql:
            did = next((v for k, v in params.items() if k.startswith("discord_user_id")), None)
            if did is None:
                return None
            excluded = (
                next((v for k, v in params.items() if k.startswith("id_")), None)
                if "users.id !=" in sql
                else None
            )
            for u in self._users.values():
                if u.discord_user_id == did and (excluded is None or u.id != excluded):
                    return u
            return None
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
        if "WHERE users.employee_id =" in sql:
            emp_id = next((v for k, v in params.items() if k.startswith("employee_id")), None)
            if emp_id is None:
                return None
            for u in self._users.values():
                if u.employee_id == emp_id:
                    return u
            return None
        if "WHERE users.discord_user_id =" in sql:
            did = next((v for k, v in params.items() if k.startswith("discord_user_id")), None)
            if did is None:
                return None
            excluded = (
                next((v for k, v in params.items() if k.startswith("id_")), None)
                if "users.id !=" in sql
                else None
            )
            for u in self._users.values():
                if u.discord_user_id == did and (excluded is None or u.id != excluded):
                    return u
            return None
        if "WHERE roles.code =" in sql:
            code = next((v for k, v in params.items() if k.startswith("code")), None)
            for r in self._roles.values():
                if r.code == code:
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


@pytest.mark.asyncio
async def test_admin_can_reassign_discord_id_from_employee_to_admin_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_role = Role(id=uuid.uuid4(), code="superadmin", name="Superadmin")
    emp_role = Role(id=uuid.uuid4(), code="employee", name="Nhân viên")
    emp_id = uuid.uuid4()
    emp = Employee(
        id=emp_id,
        employee_code="000111",
        full_name="Ng**** V** A",
        status="active",
        row_version=1,
    )
    admin = User(
        id=uuid.uuid4(),
        dashboard_username="admin",
        role_id=admin_role.id,
        discord_user_id=883359186493268009,
        is_active=True,
    )
    nv01 = User(
        id=uuid.uuid4(),
        employee_id=emp_id,
        role_id=emp_role.id,
        dashboard_username=None,
        discord_user_id=828793696396902421,
        is_active=True,
    )
    db = _FakeRbacDB(
        {admin_role.id: admin_role, emp_role.id: emp_role},
        {admin.id: admin, nv01.id: nv01},
        {emp_id: emp},
    )

    async def allow(*_a: Any, **_kw: Any) -> str:
        return "all"

    async def record_audit(*_a: Any, **kwargs: Any) -> None:
        db.audits.append(kwargs)

    monkeypatch.setattr(rbac_api, "require_permission", allow)
    monkeypatch.setattr(rbac_api, "append_audit", record_audit)

    with pytest.raises(HTTPException) as conflict:
        await rbac_api.set_user_discord(
            admin.id,
            UserDiscordUpdate(discord_user_id="828793696396902421"),
            session=db,  # type: ignore[arg-type]
            actor=admin,
        )
    assert conflict.value.status_code == 409
    assert isinstance(conflict.value.detail, dict)
    assert conflict.value.detail["code"] == "discord_id_in_use"
    assert "000111" in conflict.value.detail["owner_label"]
    assert nv01.discord_user_id == 828793696396902421
    assert admin.discord_user_id == 883359186493268009

    reassigned = await rbac_api.set_user_discord(
        admin.id,
        UserDiscordUpdate(
            discord_user_id="828793696396902421",
            overwrite_discord=True,
        ),
        session=db,  # type: ignore[arg-type]
        actor=admin,
    )
    assert reassigned.discord_user_id == "828793696396902421"
    assert reassigned.reassigned_from == "nhân viên 000111"
    assert nv01.discord_user_id is None
    assert admin.discord_user_id == 828793696396902421
    assert any(
        h.employee_id == emp_id
        and h.field_name == "discord_user_id"
        and h.old_value == "828793696396902421"
        and h.new_value is None
        for h in db.history
    )
    actions = [a["action"] for a in db.audits]
    assert "discord_reassigned_from" in actions
    assert "user_discord_updated" in actions


@pytest.mark.asyncio
async def test_create_user_upgrades_chat_only_employee_and_can_overwrite_discord(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hr_role = Role(id=uuid.uuid4(), code="hr", name="HR")
    emp_role = Role(id=uuid.uuid4(), code="employee", name="Nhân viên")
    emp_id = uuid.uuid4()
    emp = Employee(
        id=emp_id,
        employee_code="000111",
        full_name="Ng**** V** A",
        status="active",
        row_version=1,
    )
    other_emp_id = uuid.uuid4()
    other_emp = Employee(
        id=other_emp_id,
        employee_code="000222",
        full_name="Tr** V** B",
        status="active",
        row_version=1,
    )
    actor = User(id=uuid.uuid4(), dashboard_username="admin", is_active=True)
    chat_user = User(
        id=uuid.uuid4(),
        employee_id=emp_id,
        role_id=emp_role.id,
        dashboard_username=None,
        discord_user_id=111111111111111111,
        is_active=True,
    )
    holder_user = User(
        id=uuid.uuid4(),
        employee_id=other_emp_id,
        role_id=emp_role.id,
        dashboard_username=None,
        discord_user_id=222222222222222222,
        is_active=True,
    )
    db = _FakeRbacDB(
        {hr_role.id: hr_role, emp_role.id: emp_role},
        {actor.id: actor, chat_user.id: chat_user, holder_user.id: holder_user},
        {emp_id: emp, other_emp_id: other_emp},
    )

    async def allow(*_a: Any, **_kw: Any) -> str:
        return "all"

    async def record_audit(*_a: Any, **kwargs: Any) -> None:
        db.audits.append(kwargs)

    monkeypatch.setattr(rbac_api, "require_permission", allow)
    monkeypatch.setattr(rbac_api, "append_audit", record_audit)

    upgraded = await rbac_api.create_user(
        UserCreate(
            dashboard_username="hr_nv111",
            password="VeryStrongPassword!2026",
            role_id=hr_role.id,
            employee_id=emp_id,
            discord_user_id="222222222222222222",
            overwrite_discord=True,
        ),
        session=db,  # type: ignore[arg-type]
        actor=actor,
    )
    assert upgraded.id == chat_user.id
    assert upgraded.dashboard_username == "hr_nv111"
    assert upgraded.role_code == "hr"
    assert upgraded.discord_user_id == "222222222222222222"
    assert upgraded.reassigned_from == "nhân viên 000222"
    assert holder_user.discord_user_id is None
    assert db.audits[-1]["metadata"]["upgraded_chat_user"] is True


@pytest.mark.asyncio
async def test_employee_discord_reassign_respects_privilege_boundaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = Fernet.generate_key().decode()
    fake_settings = Settings(_env_file=None, field_encryption_key=SecretStr(key))
    emp_role = Role(id=uuid.uuid4(), code="employee", name="Nhân viên")
    ceo_role = Role(id=uuid.uuid4(), code="ceo", name="CEO")

    emp_a_id, emp_b_id, emp_ceo_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    emp_a = Employee(
        id=emp_a_id, employee_code="NV001", full_name="A", status="active", row_version=1
    )
    emp_b = Employee(
        id=emp_b_id, employee_code="NV002", full_name="B", status="active", row_version=1
    )
    emp_ceo = Employee(
        id=emp_ceo_id, employee_code="BOD01", full_name="CEO", status="active", row_version=1
    )

    user_a = User(
        id=uuid.uuid4(),
        employee_id=emp_a_id,
        role_id=emp_role.id,
        discord_user_id=101010101010101010,
        is_active=True,
    )
    user_ceo = User(
        id=uuid.uuid4(),
        employee_id=emp_ceo_id,
        role_id=ceo_role.id,
        dashboard_username="boss",
        discord_user_id=202020202020202020,
        is_active=True,
    )
    hr_actor = User(id=uuid.uuid4(), dashboard_username="hr1", is_active=True)
    super_actor = User(id=uuid.uuid4(), dashboard_username="admin", is_active=True)

    db = _FakeEmployeeIdentityDB(
        {emp_role.id: emp_role, ceo_role.id: ceo_role},
        {
            hr_actor.id: hr_actor,
            super_actor.id: super_actor,
            user_a.id: user_a,
            user_ceo.id: user_ceo,
        },
        {emp_a_id: emp_a, emp_b_id: emp_b, emp_ceo_id: emp_ceo},
    )

    async def actor_perm(
        _session: Any, actor: User, code: str, **_kw: Any
    ) -> str:
        if actor.id == super_actor.id:
            return "all"
        if code == "hr.employee.write":
            return "all"
        raise HTTPException(403, "Bạn không có quyền thực hiện thao tác này")

    async def record_audit(*_a: Any, **kwargs: Any) -> None:
        db.audits.append(kwargs)

    monkeypatch.setattr(employees_api, "get_settings", lambda: fake_settings)
    monkeypatch.setattr(employees_api, "require_permission", actor_perm)
    monkeypatch.setattr(employees_api, "append_audit", record_audit)

    # 1) HR gets 409 without overwrite_discord
    with pytest.raises(HTTPException) as dup:
        await employees_api.set_employee_discord(
            emp_b_id,
            UserDiscordUpdate(discord_user_id="101010101010101010"),
            session=db,  # type: ignore[arg-type]
            user=hr_actor,
        )
    assert dup.value.status_code == 409
    assert user_a.discord_user_id == 101010101010101010

    # 2) HR can overwrite another regular employee's Discord ID via PATCH /employees/{id}
    reassigned = await employees_api.update_employee(
        emp_b_id,
        EmployeeUpdate(discord_user_id="101010101010101010", overwrite_discord=True),
        session=db,  # type: ignore[arg-type]
        user=hr_actor,
    )
    assert reassigned.discord_user_id == "101010101010101010"
    assert reassigned.reassigned_from == "nhân viên NV001"
    assert user_a.discord_user_id is None
    assert any(
        h.employee_id == emp_a_id and h.old_value == "101010101010101010" and h.new_value is None
        for h in db.history
    )
    assert any(
        h.employee_id == emp_b_id and h.new_value == "101010101010101010"
        for h in db.history
    )

    # 3) Non-superadmin HR cannot steal CEO's Discord ID even with overwrite_discord=True
    for overwrite_flag in (False, True):
        with pytest.raises(HTTPException) as blocked:
            await employees_api.set_employee_discord(
                emp_b_id,
                UserDiscordUpdate(
                    discord_user_id="202020202020202020",
                    overwrite_discord=overwrite_flag,
                ),
                session=db,  # type: ignore[arg-type]
                user=hr_actor,
            )
        assert blocked.value.status_code == 403
        assert user_ceo.discord_user_id == 202020202020202020

    # 4) Superadmin CAN overwrite CEO's Discord ID onto another employee
    admin_moved = await employees_api.set_employee_discord(
        emp_b_id,
        UserDiscordUpdate(discord_user_id="202020202020202020", overwrite_discord=True),
        session=db,  # type: ignore[arg-type]
        user=super_actor,
    )
    assert admin_moved.discord_user_id == "202020202020202020"
    assert admin_moved.reassigned_from == "nhân viên BOD01 (tài khoản boss)"
    assert user_ceo.discord_user_id is None
