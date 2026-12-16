import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import DashboardSession, Employee, Role, User

SESSION_COOKIE = "hr_ai_session"
SESSION_IDLE_SECONDS = 30 * 60
DASHBOARD_ALLOWED_ROLES = frozenset({"superadmin", "ceo", "deputy_director", "hr", "assistant"})


def digest_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def get_current_user(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_db),
) -> User:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Cần đăng nhập")
    now = datetime.now(UTC)
    dashboard_session = await session.scalar(
        select(DashboardSession).where(
            DashboardSession.token_hash == digest_session_token(token),
            DashboardSession.expires_at > now,
        )
    )
    if dashboard_session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Phiên đăng nhập đã hết hạn")
    user = await session.get(User, dashboard_session.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Tài khoản không hoạt động")
    role = await session.get(Role, user.role_id) if user.role_id else None
    if role is None or role.code not in DASHBOARD_ALLOWED_ROLES:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "HR Dashboard chỉ dành cho quản trị viên, HR và quản lý.",
        )
    if user.employee_id is not None:
        employee_status = await session.scalar(
            select(Employee.status).where(Employee.id == user.employee_id)
        )
        if employee_status == "terminated":
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Tài khoản nhân viên đã chấm dứt")
    dashboard_session.last_seen_at = now
    dashboard_session.expires_at = now + timedelta(seconds=SESSION_IDLE_SECONDS)
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        provided = request.headers.get("x-csrf-token", "")
        if not provided or not hmac.compare_digest(provided, dashboard_session.csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "CSRF token không hợp lệ")
    await session.commit()
    response.set_cookie(SESSION_COOKIE, token, **session_cookie_options())
    request.state.dashboard_session = dashboard_session
    return user


async def require_permission(
    session: AsyncSession,
    user: User,
    code: str,
    *,
    employee_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
) -> str:
    from apps.core.app.rbac.authorize import ResourceContext, authorize

    resource = (
        ResourceContext(employee_id=employee_id, department_id=department_id)
        if employee_id is not None or department_id is not None
        else None
    )
    decision = await authorize(session, user, code, resource)
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không có quyền thực hiện thao tác này")
    return decision.effective_scope or "none"


def session_cookie_options() -> dict[str, object]:
    settings = get_settings()
    return {
        "httponly": True,
        "secure": settings.dashboard_cookie_secure,
        "samesite": "strict",
        "path": "/",
        "max_age": SESSION_IDLE_SECONDS,
    }
