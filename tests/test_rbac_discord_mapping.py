from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from apps.core.app.api import rbac as rbac_api
from apps.core.app.models.hr import Role, User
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
