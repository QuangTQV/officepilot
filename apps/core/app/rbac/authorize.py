import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.models.audit import AuditLog
from apps.core.app.models.hr import (
    Employee,
    Permission,
    RolePermission,
    User,
    UserPermissionOverride,
    UserScopeDepartment,
)
from apps.core.app.services.audit import append_audit


@dataclass(frozen=True, slots=True)
class ResourceContext:
    employee_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    reason: str
    effective_scope: str | None = None


async def authorize(
    session: AsyncSession,
    user: User,
    permission_code: str,
    resource: ResourceContext | None = None,
    *,
    channel: str = "api",
    audit_actor: User | None = None,
) -> Decision:
    if not user.is_active:
        decision = Decision(False, "user_inactive")
        await _audit_decision(session, audit_actor or user, permission_code, decision, channel)
        return decision

    if user.employee_id is not None:
        status = await session.scalar(
            select(Employee.status).where(Employee.id == user.employee_id)
        )
        if status == "terminated":
            decision = Decision(False, "employee_terminated")
            await _audit_decision(session, audit_actor or user, permission_code, decision, channel)
            return decision

    permission = await session.scalar(select(Permission).where(Permission.code == permission_code))
    if permission is None:
        decision = Decision(False, "permission_unknown")
        await _audit_decision(session, audit_actor or user, permission_code, decision, channel)
        return decision

    now = datetime.now(UTC)
    override = await session.scalar(
        select(UserPermissionOverride).where(
            UserPermissionOverride.user_id == user.id,
            UserPermissionOverride.permission_id == permission.id,
            (UserPermissionOverride.expires_at.is_(None))
            | (UserPermissionOverride.expires_at > now),
        )
    )
    if override is not None and override.effect == "deny":
        decision = Decision(False, "user_override_deny", override.scope)
    else:
        scope: str | None = None
        reason = "not_granted"
        if override is not None and override.effect == "grant":
            scope, reason = override.scope, "user_override_grant"
        elif user.role_id is not None:
            role_permission = await session.scalar(
                select(RolePermission).where(
                    RolePermission.role_id == user.role_id,
                    RolePermission.permission_id == permission.id,
                )
            )
            if role_permission is not None:
                scope, reason = role_permission.scope, "role_permission"

        decision = (
            Decision(True, reason, scope)
            if scope is not None and await _scope_matches(session, user, scope, resource)
            else Decision(False, "scope_mismatch" if scope is not None else reason, scope)
        )

    if not decision.allowed or permission.risk_level == "high":
        await _audit_decision(session, audit_actor or user, permission_code, decision, channel)
    return decision


async def _scope_matches(
    session: AsyncSession,
    user: User,
    scope: str,
    resource: ResourceContext | None,
) -> bool:
    if scope in {"none", "all"}:
        return True
    if scope == "document":
        return True
    if scope == "whitelist":
        # The domain allowlist is enforced by the Desktop Agent on every page and request.
        return True
    if scope == "self":
        return user.employee_id is not None and (
            resource is None or resource.employee_id == user.employee_id
        )
    if scope != "department":
        return False
    if resource is None:
        return bool(
            await session.scalar(
                select(UserScopeDepartment.id)
                .where(UserScopeDepartment.user_id == user.id)
                .limit(1)
            )
        )

    department_id = resource.department_id
    if department_id is None and resource.employee_id is not None:
        department_id = await session.scalar(
            select(Employee.department_id).where(Employee.id == resource.employee_id)
        )
    if department_id is None:
        return False
    return bool(
        await session.scalar(
            select(UserScopeDepartment.id).where(
                UserScopeDepartment.user_id == user.id,
                UserScopeDepartment.department_id == department_id,
            )
        )
    )


async def _audit_decision(
    session: AsyncSession,
    user: User,
    permission_code: str,
    decision: Decision,
    channel: str,
) -> AuditLog:
    return await append_audit(
        session,
        actor_user_id=user.id,
        action="permission_allowed" if decision.allowed else "permission_denied",
        object_type="permission",
        object_id=permission_code,
        metadata={"reason": decision.reason, "scope": decision.effective_scope},
        ip_or_channel=channel,
    )


def resolve_effective_permissions(
    role_grants: dict[str, str],
    overrides: list[tuple[str, str, str]],
) -> dict[str, str]:
    """Combine role grants with user overrides (code, effect, scope); deny wins, as in authorize.

    For interface decisions only: every request is still checked by authorize().
    """
    effective = dict(role_grants)
    for code, effect, scope in overrides:
        if effect == "deny":
            effective.pop(code, None)
        elif effect == "grant":
            effective[code] = scope
    return dict(sorted(effective.items()))


async def effective_permissions(session: AsyncSession, user: User) -> dict[str, str]:
    """Permission code -> scope the user holds right now, without auditing."""
    if not user.is_active:
        return {}
    if user.employee_id is not None:
        status = await session.scalar(
            select(Employee.status).where(Employee.id == user.employee_id)
        )
        if status == "terminated":
            return {}
    role_grants: dict[str, str] = {}
    if user.role_id is not None:
        rows = await session.execute(
            select(Permission.code, RolePermission.scope)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .where(RolePermission.role_id == user.role_id)
        )
        role_grants = {code: scope for code, scope in rows.all()}
    now = datetime.now(UTC)
    override_rows = await session.execute(
        select(Permission.code, UserPermissionOverride.effect, UserPermissionOverride.scope)
        .join(UserPermissionOverride, UserPermissionOverride.permission_id == Permission.id)
        .where(
            UserPermissionOverride.user_id == user.id,
            (UserPermissionOverride.expires_at.is_(None))
            | (UserPermissionOverride.expires_at > now),
        )
    )
    return resolve_effective_permissions(
        role_grants, [(code, effect, scope) for code, effect, scope in override_rows.all()]
    )
