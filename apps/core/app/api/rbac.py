from datetime import UTC, datetime
from uuid import UUID

from argon2 import PasswordHasher
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import (
    DASHBOARD_ALLOWED_ROLES,
    get_current_user,
    require_permission,
)
from apps.core.app.db import get_db
from apps.core.app.models.hr import (
    Department,
    Employee,
    EmployeeHistory,
    Permission,
    Role,
    RolePermission,
    User,
    UserPermissionOverride,
    UserScopeDepartment,
)
from apps.core.app.rbac.authorize import authorize
from apps.core.app.rbac.seed import ROLE_PERMISSION_DEFAULTS
from apps.core.app.schemas.rbac import (
    EffectivePermission,
    PermissionOverrideUpdate,
    PermissionResponse,
    RolePermissionEntry,
    RolePermissionUpdate,
    RoleResponse,
    UserCreate,
    UserDiscordUpdate,
    UserResponse,
    UserRoleUpdate,
    UserScopeDepartmentUpdate,
    UserStatusUpdate,
)
from apps.core.app.services.audit import append_audit
from apps.core.app.services.discord_identity import claim_discord_user_id

router = APIRouter(tags=["rbac"])
hasher = PasswordHasher()


def _serialize_user(
    item: User,
    role_code: str | None,
    *,
    reassigned_from: str | None = None,
) -> UserResponse:
    return UserResponse(
        id=item.id,
        dashboard_username=item.dashboard_username,
        employee_id=item.employee_id,
        discord_user_id=str(item.discord_user_id) if item.discord_user_id is not None else None,
        reassigned_from=reassigned_from,
        role_id=item.role_id,
        role_code=role_code,
        is_active=item.is_active,
    )


@router.get("/roles", response_model=list[RoleResponse])
async def list_roles(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[RoleResponse]:
    await require_permission(session, user, "rbac.manage")
    roles = list((await session.scalars(select(Role).order_by(Role.code))).all())
    await session.commit()
    return [RoleResponse.model_validate(role) for role in roles]


@router.get("/permissions", response_model=list[PermissionResponse])
async def list_permissions(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[PermissionResponse]:
    await require_permission(session, user, "rbac.manage")
    permissions = list((await session.scalars(select(Permission).order_by(Permission.code))).all())
    await session.commit()
    return [PermissionResponse.model_validate(permission) for permission in permissions]


@router.get("/roles/{role_id}/permissions", response_model=list[RolePermissionEntry])
async def get_role_permissions(
    role_id: UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[RolePermissionEntry]:
    await require_permission(session, user, "rbac.manage")
    role = await session.get(Role, role_id)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy vai trò")
    rows = list(
        (
            await session.execute(
                select(Permission.code, RolePermission.scope)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .where(RolePermission.role_id == role.id)
                .order_by(Permission.code)
            )
        ).all()
    )
    await session.commit()
    return [RolePermissionEntry(permission_code=code, scope=scope) for code, scope in rows]


@router.put("/roles/{role_id}/permissions", response_model=list[RolePermissionEntry])
async def replace_role_permissions(
    role_id: UUID,
    payload: RolePermissionUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[RolePermissionEntry]:
    await require_permission(session, user, "rbac.manage")
    role = await session.get(Role, role_id)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy vai trò")
    codes = [item.permission_code for item in payload.permissions]
    if len(codes) != len(set(codes)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Quyền bị lặp")
    requested = {item.permission_code: item.scope for item in payload.permissions}
    permissions = (
        list((await session.scalars(select(Permission).where(Permission.code.in_(codes)))).all())
        if codes
        else []
    )
    by_code = {permission.code: permission for permission in permissions}
    if set(by_code) != set(codes):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Có mã quyền không tồn tại")
    for code, scope in requested.items():
        if not _scope_is_valid(by_code[code], scope):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"Scope không hợp lệ cho quyền {code}",
            )
    if role.code == "superadmin" and "rbac.manage" not in requested:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Vai trò Superadmin phải giữ quyền rbac.manage để tránh khóa quản trị",
        )
    existing = list(
        (
            await session.scalars(select(RolePermission).where(RolePermission.role_id == role.id))
        ).all()
    )
    permission_by_id = {permission.id: permission.code for permission in permissions}
    if not permission_by_id:
        all_permissions = list((await session.scalars(select(Permission))).all())
        permission_by_id = {permission.id: permission.code for permission in all_permissions}
    old_snapshot = sorted(
        f"{permission_by_id.get(row.permission_id, 'unknown')}:{row.scope}" for row in existing
    )
    for row in existing:
        await session.delete(row)
    for permission in permissions:
        session.add(
            RolePermission(
                role_id=role.id,
                permission_id=permission.id,
                scope=requested[permission.code],
            )
        )
    new_snapshot = sorted(f"{code}:{scope}" for code, scope in requested.items())
    await append_audit(
        session,
        actor_user_id=user.id,
        action="role_permissions_replaced",
        object_type="role",
        object_id=str(role.id),
        metadata={"before": old_snapshot, "after": new_snapshot},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return [
        RolePermissionEntry(permission_code=code, scope=scope)
        for code, scope in sorted(requested.items())
    ]


@router.post(
    "/roles/{role_id}/permissions/restore-defaults", response_model=list[RolePermissionEntry]
)
async def restore_role_permission_defaults(
    role_id: UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[RolePermissionEntry]:
    await require_permission(session, user, "rbac.manage")
    role = await session.get(Role, role_id)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy vai trò")
    defaults = ROLE_PERMISSION_DEFAULTS.get(role.code)
    if defaults is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Vai trò chưa có ma trận mặc định")
    permissions = {
        permission.code: permission
        for permission in (await session.scalars(select(Permission))).all()
    }
    existing = list(
        (
            await session.scalars(select(RolePermission).where(RolePermission.role_id == role.id))
        ).all()
    )
    before = sorted(
        f"{code}:{row.scope}"
        for row in existing
        for code, permission in permissions.items()
        if permission.id == row.permission_id
    )
    for row in existing:
        await session.delete(row)
    for code, scope in defaults:
        permission = permissions.get(code)
        if permission is None:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Thiếu permission seed: {code}")
        session.add(RolePermission(role_id=role.id, permission_id=permission.id, scope=scope))
    await append_audit(
        session,
        actor_user_id=user.id,
        action="role_permissions_restored",
        object_type="role",
        object_id=str(role.id),
        metadata={"before": before, "after": sorted(f"{code}:{scope}" for code, scope in defaults)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return [RolePermissionEntry(permission_code=code, scope=scope) for code, scope in defaults]


@router.get("/users", response_model=list[UserResponse])
async def list_users(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[UserResponse]:
    await require_permission(session, user, "rbac.manage")
    rows = list(
        (
            await session.execute(
                select(User, Role.code)
                .outerjoin(Role, Role.id == User.role_id)
                .where(User.dashboard_username.is_not(None), Role.code.in_(DASHBOARD_ALLOWED_ROLES))
                .order_by(User.dashboard_username)
            )
        ).all()
    )
    await session.commit()
    return [_serialize_user(item, role_code) for item, role_code in rows]


@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreate,
    session: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
) -> UserResponse:
    await require_permission(session, actor, "rbac.manage")
    role = await session.get(Role, payload.role_id)
    if role is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Vai trò không tồn tại")
    if role.code not in DASHBOARD_ALLOWED_ROLES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            (
                "Nhân viên không dùng tài khoản web; "
                "hãy gán Discord ID trực tiếp trong hồ sơ Nhân viên."
            ),
        )
    if payload.employee_id is not None and await session.get(Employee, payload.employee_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Nhân viên không tồn tại")

    existing_emp_user: User | None = None
    if payload.employee_id is not None:
        existing_emp_user = await session.scalar(
            select(User).where(User.employee_id == payload.employee_id)
        )
        if existing_emp_user is not None and existing_emp_user.dashboard_username is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Nhân viên này đã có tài khoản đăng nhập Dashboard"
            )

    target_user_id = existing_emp_user.id if existing_emp_user is not None else None
    reassigned = None
    if payload.discord_user_id is not None and (
        existing_emp_user is None or payload.discord_user_id != existing_emp_user.discord_user_id
    ):
        reassigned = await claim_discord_user_id(
            session,
            actor,
            payload.discord_user_id,
            target_user_id=target_user_id,
            overwrite=payload.overwrite_discord,
            enforce_privileged_guard=False,
            require_permission_fn=require_permission,
            append_audit_fn=append_audit,
        )

    upgraded_chat_user = existing_emp_user is not None
    if existing_emp_user is not None:
        previous_emp_discord = (
            str(existing_emp_user.discord_user_id)
            if existing_emp_user.discord_user_id is not None
            else None
        )
        existing_emp_user.dashboard_username = payload.dashboard_username.casefold()
        existing_emp_user.password_hash = hasher.hash(payload.password)
        existing_emp_user.role_id = role.id
        existing_emp_user.is_active = True
        if payload.discord_user_id is not None:
            existing_emp_user.discord_user_id = payload.discord_user_id
            if previous_emp_discord != str(payload.discord_user_id):
                session.add(
                    EmployeeHistory(
                        employee_id=payload.employee_id,
                        field_name="discord_user_id",
                        old_value=previous_emp_discord,
                        new_value=str(payload.discord_user_id),
                        changed_by=actor.id,
                    )
                )
        target = existing_emp_user
    else:
        target = User(
            dashboard_username=payload.dashboard_username.casefold(),
            password_hash=hasher.hash(payload.password),
            role_id=role.id,
            employee_id=payload.employee_id,
            discord_user_id=payload.discord_user_id,
            is_active=True,
        )
        session.add(target)
        if payload.employee_id is not None and payload.discord_user_id is not None:
            session.add(
                EmployeeHistory(
                    employee_id=payload.employee_id,
                    field_name="discord_user_id",
                    old_value=None,
                    new_value=str(payload.discord_user_id),
                    changed_by=actor.id,
                )
            )
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Tên đăng nhập, nhân viên hoặc Discord ID đã được gán"
        ) from exc
    audit_meta: dict[str, object] = {
        "role": role.code,
        "employee_id": str(target.employee_id) if target.employee_id else None,
        "discord_user_id": (
            str(target.discord_user_id) if target.discord_user_id is not None else None
        ),
    }
    if upgraded_chat_user:
        audit_meta["upgraded_chat_user"] = True
    if reassigned is not None:
        audit_meta["reassigned_from"] = reassigned.label
    await append_audit(
        session,
        actor_user_id=actor.id,
        action="user_created",
        object_type="user",
        object_id=str(target.id),
        metadata=audit_meta,
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _serialize_user(
        target,
        role.code,
        reassigned_from=reassigned.label if reassigned is not None else None,
    )


@router.put("/users/{user_id}/discord", response_model=UserResponse)
async def set_user_discord(
    user_id: UUID,
    payload: UserDiscordUpdate,
    session: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
) -> UserResponse:
    await require_permission(session, actor, "rbac.manage")
    target = await session.get(User, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy người dùng")
    role = await session.get(Role, target.role_id) if target.role_id else None
    previous = str(target.discord_user_id) if target.discord_user_id is not None else None
    target_str = str(payload.discord_user_id) if payload.discord_user_id is not None else None
    reassigned = None
    if payload.discord_user_id is not None and payload.discord_user_id != target.discord_user_id:
        reassigned = await claim_discord_user_id(
            session,
            actor,
            payload.discord_user_id,
            target_user_id=target.id,
            overwrite=payload.overwrite_discord,
            enforce_privileged_guard=False,
            require_permission_fn=require_permission,
            append_audit_fn=append_audit,
        )
    target.discord_user_id = payload.discord_user_id
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Discord ID đã được gán cho tài khoản khác"
        ) from exc
    if target.employee_id is not None and previous != target_str:
        session.add(
            EmployeeHistory(
                employee_id=target.employee_id,
                field_name="discord_user_id",
                old_value=previous,
                new_value=target_str,
                changed_by=actor.id,
            )
        )
    audit_meta: dict[str, object] = {
        "before": previous,
        "after": target_str,
    }
    if reassigned is not None:
        audit_meta["reassigned_from"] = reassigned.label
    await append_audit(
        session,
        actor_user_id=actor.id,
        action="user_discord_updated",
        object_type="user",
        object_id=str(target.id),
        metadata=audit_meta,
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _serialize_user(
        target,
        role.code if role else None,
        reassigned_from=reassigned.label if reassigned is not None else None,
    )


@router.put("/users/{user_id}/role", response_model=UserResponse)
async def assign_user_role(
    user_id: UUID,
    payload: UserRoleUpdate,
    session: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
) -> UserResponse:
    await require_permission(session, actor, "rbac.manage")
    target = await session.get(User, user_id)
    role = await session.get(Role, payload.role_id)
    if target is None or role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy người dùng hoặc vai trò")
    if target.dashboard_username is not None and role.code not in DASHBOARD_ALLOWED_ROLES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Tài khoản web chỉ dành cho quản trị viên, HR và quản lý.",
        )
    if target.id == actor.id and target.role_id != role.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Không thể tự đổi vai trò của mình")
    old_role = await session.get(Role, target.role_id) if target.role_id else None
    if old_role and old_role.code == "superadmin" and role.code != "superadmin":
        superadmin_count = await session.scalar(
            select(func.count(User.id))
            .join(Role, Role.id == User.role_id)
            .where(Role.code == "superadmin", User.is_active.is_(True))
        )
        if int(superadmin_count or 0) <= 1:
            raise HTTPException(status.HTTP_409_CONFLICT, "Không thể gỡ Superadmin cuối cùng")
    target.role_id = role.id
    await append_audit(
        session,
        actor_user_id=actor.id,
        action="user_role_changed",
        object_type="user",
        object_id=str(target.id),
        metadata={"before": old_role.code if old_role else None, "after": role.code},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _serialize_user(target, role.code)


@router.put("/users/{user_id}/active", response_model=UserResponse)
async def set_user_active(
    user_id: UUID,
    payload: UserStatusUpdate,
    session: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
) -> UserResponse:
    await require_permission(session, actor, "rbac.manage")
    target = await session.get(User, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy người dùng")
    if target.id == actor.id and not payload.is_active:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Không thể tự vô hiệu hóa tài khoản đang dùng"
        )
    role = await session.get(Role, target.role_id) if target.role_id else None
    if role and role.code == "superadmin" and target.is_active and not payload.is_active:
        count = await session.scalar(
            select(func.count(User.id))
            .join(Role, Role.id == User.role_id)
            .where(Role.code == "superadmin", User.is_active.is_(True))
        )
        if int(count or 0) <= 1:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Không thể vô hiệu hóa Superadmin cuối cùng"
            )
    previous = target.is_active
    target.is_active = payload.is_active
    await append_audit(
        session,
        actor_user_id=actor.id,
        action="user_active_status_changed",
        object_type="user",
        object_id=str(target.id),
        metadata={"before": previous, "after": target.is_active},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _serialize_user(target, role.code if role else None)


@router.get("/users/{user_id}/scope-departments", response_model=list[UUID])
async def get_user_scope_departments(
    user_id: UUID,
    session: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
) -> list[UUID]:
    await require_permission(session, actor, "rbac.manage")
    if await session.get(User, user_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy người dùng")
    ids = list(
        (
            await session.scalars(
                select(UserScopeDepartment.department_id)
                .where(UserScopeDepartment.user_id == user_id)
                .order_by(UserScopeDepartment.department_id)
            )
        ).all()
    )
    await session.commit()
    return ids


@router.put("/users/{user_id}/scope-departments", response_model=list[UUID])
async def set_user_scope_departments(
    user_id: UUID,
    payload: UserScopeDepartmentUpdate,
    session: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
) -> list[UUID]:
    await require_permission(session, actor, "rbac.manage")
    target = await session.get(User, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy người dùng")
    department_ids = list(dict.fromkeys(payload.department_ids))
    existing_departments = (
        set(
            (
                await session.scalars(
                    select(Department.id).where(Department.id.in_(department_ids))
                )
            ).all()
        )
        if department_ids
        else set()
    )
    if existing_departments != set(department_ids):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Có phòng ban không tồn tại")
    old_ids = list(
        (
            await session.scalars(
                select(UserScopeDepartment.department_id).where(
                    UserScopeDepartment.user_id == target.id
                )
            )
        ).all()
    )
    for row in list(
        (
            await session.scalars(
                select(UserScopeDepartment).where(UserScopeDepartment.user_id == target.id)
            )
        ).all()
    ):
        await session.delete(row)
    for department_id in department_ids:
        session.add(UserScopeDepartment(user_id=target.id, department_id=department_id))
    await append_audit(
        session,
        actor_user_id=actor.id,
        action="user_scope_departments_changed",
        object_type="user",
        object_id=str(target.id),
        metadata={"before": sorted(map(str, old_ids)), "after": sorted(map(str, department_ids))},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return department_ids


@router.put("/users/{user_id}/overrides", response_model=UserResponse)
async def set_user_override(
    user_id: UUID,
    payload: PermissionOverrideUpdate,
    session: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
) -> UserResponse:
    await require_permission(session, actor, "rbac.manage")
    target = await session.get(User, user_id)
    permission = await session.scalar(
        select(Permission).where(Permission.code == payload.permission_code)
    )
    if target is None or permission is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy người dùng hoặc quyền")
    if target.id == actor.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Không thể tự cấp override quyền")
    if payload.effect not in {"grant", "deny"} or not _scope_is_valid(permission, payload.scope):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Override không hợp lệ")
    if payload.expires_at is not None and payload.expires_at <= datetime.now(UTC):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Thời hạn override phải ở tương lai"
        )
    override = await session.scalar(
        select(UserPermissionOverride).where(
            UserPermissionOverride.user_id == target.id,
            UserPermissionOverride.permission_id == permission.id,
        )
    )
    old = {"effect": override.effect, "scope": override.scope} if override is not None else None
    if override is None:
        override = UserPermissionOverride(
            user_id=target.id,
            permission_id=permission.id,
            effect=payload.effect,
            scope=payload.scope,
            expires_at=payload.expires_at,
        )
        session.add(override)
    else:
        override.effect = payload.effect
        override.scope = payload.scope
        override.expires_at = payload.expires_at
    await append_audit(
        session,
        actor_user_id=actor.id,
        action="user_permission_override_changed",
        object_type="user",
        object_id=str(target.id),
        metadata={
            "permission": permission.code,
            "before": old,
            "after": {"effect": override.effect, "scope": override.scope},
        },
        ip_or_channel="dashboard",
    )
    role = await session.get(Role, target.role_id) if target.role_id else None
    await session.commit()
    return UserResponse(
        id=target.id,
        dashboard_username=target.dashboard_username,
        employee_id=target.employee_id,
        role_id=target.role_id,
        role_code=role.code if role else None,
        is_active=target.is_active,
    )


@router.get("/users/{user_id}/effective-permissions", response_model=list[EffectivePermission])
async def effective_permissions(
    user_id: UUID,
    session: AsyncSession = Depends(get_db),
    actor: User = Depends(get_current_user),
) -> list[EffectivePermission]:
    await require_permission(session, actor, "rbac.manage")
    target = await session.get(User, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy người dùng")
    permissions = list((await session.scalars(select(Permission).order_by(Permission.code))).all())
    result: list[EffectivePermission] = []
    for permission in permissions:
        decision = await authorize(session, target, permission.code, audit_actor=actor)
        result.append(
            EffectivePermission(
                permission_code=permission.code,
                allowed=decision.allowed,
                reason=decision.reason,
                effective_scope=decision.effective_scope,
            )
        )
    await session.commit()
    return result


def _scope_is_valid(permission: Permission, scope: str) -> bool:
    if "/" in permission.scope_type:
        return scope in permission.scope_type.split("/")
    return scope == permission.scope_type
