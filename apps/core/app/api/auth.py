import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import (
    DASHBOARD_ALLOWED_ROLES,
    SESSION_COOKIE,
    SESSION_IDLE_SECONDS,
    digest_session_token,
    get_current_user,
    session_cookie_options,
)
from apps.core.app.db import get_db
from apps.core.app.models.hr import DashboardSession, Role, User
from apps.core.app.rbac.authorize import effective_permissions
from apps.core.app.schemas.auth import (
    CurrentUserResponse,
    LoginRequest,
    LoginResponse,
    MessageResponse,
)
from apps.core.app.services.audit import append_audit

router = APIRouter(prefix="/auth", tags=["auth"])
password_hasher = PasswordHasher()
MAX_FAILED_LOGINS = 5
LOCK_SECONDS = 15 * 60


@router.post("/login", response_model=LoginResponse)
async def login(
    payload: LoginRequest,
    response: Response,
    session: AsyncSession = Depends(get_db),
) -> LoginResponse:
    user = await session.scalar(
        select(User).where(User.dashboard_username == payload.username.casefold())
    )
    now = datetime.now(UTC)
    if user is None:
        username_hash = hashlib.sha256(payload.username.casefold().encode()).hexdigest()
        await append_audit(
            session,
            action="dashboard_login_failed",
            object_type="dashboard_user",
            object_id=username_hash,
            metadata={"reason": "unknown_username"},
            ip_or_channel="dashboard",
        )
        await session.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Tên đăng nhập hoặc mật khẩu không đúng")

    if user.locked_until is not None and user.locked_until > now:
        raise HTTPException(status.HTTP_423_LOCKED, "Tài khoản tạm khóa, vui lòng thử lại sau")

    verified = False
    if user.password_hash:
        try:
            verified = password_hasher.verify(user.password_hash, payload.password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            verified = False
    if not verified or not user.is_active:
        user.failed_login_count += 1
        if user.failed_login_count >= MAX_FAILED_LOGINS:
            user.locked_until = now + timedelta(seconds=LOCK_SECONDS)
            user.failed_login_count = 0
        await append_audit(
            session,
            actor_user_id=user.id,
            action="dashboard_login_failed",
            object_type="user",
            object_id=str(user.id),
            metadata={"reason": "invalid_credentials_or_inactive"},
            ip_or_channel="dashboard",
        )
        await session.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Tên đăng nhập hoặc mật khẩu không đúng")

    role = await session.get(Role, user.role_id) if user.role_id else None
    if role is None or role.code not in DASHBOARD_ALLOWED_ROLES:
        await append_audit(
            session,
            actor_user_id=user.id,
            action="dashboard_login_denied",
            object_type="user",
            object_id=str(user.id),
            metadata={"reason": "role_not_allowed", "role_code": role.code if role else None},
            ip_or_channel="dashboard",
        )
        await session.commit()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "HR Dashboard chỉ dành cho quản trị viên, HR và quản lý.",
        )

    user.failed_login_count = 0
    user.locked_until = None
    raw_token = secrets.token_urlsafe(48)
    csrf_token = secrets.token_urlsafe(32)
    dashboard_session = DashboardSession(
        user_id=user.id,
        token_hash=digest_session_token(raw_token),
        csrf_token=csrf_token,
        expires_at=now + timedelta(seconds=SESSION_IDLE_SECONDS),
    )
    session.add(dashboard_session)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="dashboard_login_succeeded",
        object_type="user",
        object_id=str(user.id),
        ip_or_channel="dashboard",
    )
    await session.commit()
    response.set_cookie(SESSION_COOKIE, raw_token, **session_cookie_options())
    return LoginResponse(
        user_id=str(user.id),
        username=user.dashboard_username or "",
        csrf_token=csrf_token,
        expires_in=SESSION_IDLE_SECONDS,
    )


@router.get("/me", response_model=CurrentUserResponse)
async def current_user(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> CurrentUserResponse:
    role = await session.get(Role, user.role_id) if user.role_id else None
    dashboard_session: DashboardSession = request.state.dashboard_session
    return CurrentUserResponse(
        id=str(user.id),
        username=user.dashboard_username or "",
        role=role.code if role else None,
        csrf_token=dashboard_session.csrf_token,
        permissions=await effective_permissions(session, user),
    )


@router.post("/logout", response_model=MessageResponse)
async def logout(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> MessageResponse:
    dashboard_session: DashboardSession = request.state.dashboard_session
    await session.delete(dashboard_session)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="dashboard_logout",
        object_type="user",
        object_id=str(user.id),
        ip_or_channel="dashboard",
    )
    await session.commit()
    response.delete_cookie(SESSION_COOKIE, path="/", samesite="strict")
    return MessageResponse(message="Đã đăng xuất")
