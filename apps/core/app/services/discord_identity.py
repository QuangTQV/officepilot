from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import require_permission
from apps.core.app.models.hr import Employee, EmployeeHistory, Role, User
from apps.core.app.services.audit import append_audit


@dataclass(frozen=True)
class ReassignedDiscordOwner:
    user_id: uuid.UUID
    employee_id: uuid.UUID | None
    label: str


async def describe_discord_owner(session: AsyncSession, holder: User) -> str:
    emp = (
        await session.get(Employee, holder.employee_id)
        if holder.employee_id is not None
        else None
    )
    if emp is not None and holder.dashboard_username:
        return f"nhân viên {emp.employee_code} (tài khoản {holder.dashboard_username})"
    if emp is not None:
        return f"nhân viên {emp.employee_code}"
    if holder.dashboard_username:
        return f"tài khoản {holder.dashboard_username}"
    return "tài khoản khác"


async def claim_discord_user_id(
    session: AsyncSession,
    actor: User,
    discord_user_id: int,
    *,
    target_user_id: uuid.UUID | None,
    overwrite: bool,
    enforce_privileged_guard: bool,
    require_permission_fn: Callable[..., Awaitable[Any]] = require_permission,
    append_audit_fn: Callable[..., Awaitable[Any]] = append_audit,
) -> ReassignedDiscordOwner | None:
    query = select(User).where(User.discord_user_id == discord_user_id)
    if target_user_id is not None:
        query = query.where(User.id != target_user_id)
    existing_holder = await session.scalar(query)
    if existing_holder is None:
        return None

    if enforce_privileged_guard:
        holder_role = (
            await session.get(Role, existing_holder.role_id)
            if existing_holder.role_id is not None
            else None
        )
        if (holder_role is not None and holder_role.code != "employee") or (
            existing_holder.dashboard_username is not None and holder_role is None
        ):
            await require_permission_fn(session, actor, "rbac.manage")

    owner_label = await describe_discord_owner(session, existing_holder)
    if not overwrite:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "discord_id_in_use",
                "message": f"Discord ID {discord_user_id} đang được gán cho {owner_label}.",
                "owner_label": owner_label,
            },
        )

    existing_holder.discord_user_id = None
    await session.flush()
    if existing_holder.employee_id is not None:
        session.add(
            EmployeeHistory(
                employee_id=existing_holder.employee_id,
                field_name="discord_user_id",
                old_value=str(discord_user_id),
                new_value=None,
                changed_by=actor.id,
            )
        )
    await append_audit_fn(
        session,
        actor_user_id=actor.id,
        action="discord_reassigned_from",
        object_type="employee" if existing_holder.employee_id else "user",
        object_id=str(existing_holder.employee_id or existing_holder.id),
        metadata={
            "discord_user_id": str(discord_user_id),
            "previous_user_id": str(existing_holder.id),
            "previous_owner": owner_label,
            "new_user_id": str(target_user_id) if target_user_id else None,
        },
        ip_or_channel="dashboard",
    )
    return ReassignedDiscordOwner(
        user_id=existing_holder.id,
        employee_id=existing_holder.employee_id,
        label=owner_label,
    )
