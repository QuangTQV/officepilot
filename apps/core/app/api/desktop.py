import hashlib
import hmac
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import Employee, Role, User
from apps.core.app.models.operations import (
    BrowserActionConfirmation,
    DesktopOperationConfirmation,
    SystemSetting,
)
from apps.core.app.rbac.authorize import authorize
from apps.core.app.security.crypto import EncryptionError, decrypt_field, encrypt_field
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.services import browser_confirmations
from apps.core.app.services.audit import append_audit

logger = logging.getLogger("officepilot.desktop_proxy")
router = APIRouter(prefix="/desktop", tags=["desktop-agent"])
Platform = Literal["telegram", "discord"]


class DesktopIdentity(BaseModel):
    platform: Platform
    telegram_user_id: int | None = Field(default=None, gt=0)
    discord_user_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def require_platform_identity(self):
        if self.platform == "telegram" and self.telegram_user_id is None:
            raise ValueError("telegram_user_id is required")
        if self.platform == "discord" and self.discord_user_id is None:
            raise ValueError("discord_user_id is required")
        if self.platform == "telegram" and self.discord_user_id is not None:
            raise ValueError("discord_user_id must be omitted for Telegram calls")
        if self.platform == "discord" and self.telegram_user_id is not None:
            raise ValueError("telegram_user_id must be omitted for Discord calls")
        return self

    @property
    def platform_user_id(self) -> int:
        value = self.telegram_user_id if self.platform == "telegram" else self.discord_user_id
        assert value is not None
        return value


class FileSearchRequest(DesktopIdentity):
    query: str = Field(min_length=1, max_length=200)
    root: str | None = Field(default=None, max_length=1000)
    extensions: list[str] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=20, ge=1, le=50)
    content: bool = False
    max_files_to_scan: int = Field(default=500, ge=1, le=2000)


class FileReadRequest(DesktopIdentity):
    path: str = Field(min_length=1, max_length=1000)
    max_chars: int = Field(default=20000, ge=1, le=20000)


class BrowserReadRequest(DesktopIdentity):
    url: str = Field(min_length=9, max_length=2048)
    max_chars: int = Field(default=12000, ge=1, le=12000)
    offset: int = Field(default=0, ge=0, le=400000)


BrowserAction = Literal["fill", "click", "press", "select", "submit"]


class BrowserStepInput(BaseModel):
    action: BrowserAction
    selector: str = Field(min_length=1, max_length=500)
    value: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def require_value(self):
        if self.action in {"fill", "press", "select"} and self.value is None:
            raise ValueError("value is required for this action")
        return self


class BrowserPlanRequest(DesktopIdentity):
    url: str = Field(min_length=9, max_length=2048)
    steps: list[BrowserStepInput] | None = Field(default=None, min_length=1, max_length=20)
    # A single action is still accepted and becomes a one-step plan.
    action: BrowserAction | None = None
    selector: str | None = Field(default=None, min_length=1, max_length=500)
    value: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def build_steps(self):
        single = self.action is not None or self.selector is not None
        if self.steps and single:
            raise ValueError("send either steps or a single action, not both")
        if not self.steps:
            if self.action is None or self.selector is None:
                raise ValueError("steps or action with selector are required")
            self.steps = [
                BrowserStepInput(action=self.action, selector=self.selector, value=self.value)
            ]
        return self

    def plan(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "steps": [step.model_dump(exclude_none=True) for step in self.steps or []],
        }


class BrowserConfirmRequest(DesktopIdentity):
    code: str = Field(pattern=r"^[A-Z0-9]{8}$")


class OcrConfig(BaseModel):
    # The Desktop Agent validates these again; it owns the list of installed model sets.
    enabled: bool = True
    languages: list[str] = Field(default_factory=lambda: ["vie", "eng"], min_length=1, max_length=5)
    model: str = Field(default="system", min_length=1, max_length=40)
    dpi: int = Field(default=150, ge=100, le=400)
    max_pages: int = Field(default=20, ge=1, le=50)
    page_mode: Literal[3, 4, 6, 11] = 3


class BrowserPolicyConfig(BaseModel):
    domains: list[str] = Field(default_factory=list, max_length=100)
    actions: list[Literal["read", "fill", "select", "click", "press", "submit"]] = Field(
        default_factory=lambda: ["read"], max_length=6
    )


class DesktopEnabledConfig(BaseModel):
    enabled: bool


class DocxFillAuthorizedRequest(BaseModel):
    template_path: str = Field(min_length=1, max_length=1000)
    output_name: str = Field(min_length=1, max_length=120)
    replacements: dict[str, str] = Field(min_length=1, max_length=100)
    confirmed: bool


class PDFTransformRequest(BaseModel):
    operation: Literal["merge", "rotate", "extract_pages"]
    input_paths: list[str] = Field(min_length=1, max_length=10)
    output_name: str = Field(min_length=1, max_length=120)
    pages: list[int] = Field(default_factory=list, max_length=200)
    rotation: Literal[90, 180, 270] | None = None


class PDFTransformConfirmation(BaseModel):
    confirmation_id: uuid.UUID
    confirmation_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class XLSXCellEdit(BaseModel):
    sheet: str = Field(min_length=1, max_length=100)
    cell: str = Field(pattern=r"^[A-Za-z]{1,3}[1-9][0-9]{0,6}$")
    value: str | int | float | bool | None


class XLSXEditRequest(BaseModel):
    source_path: str = Field(min_length=1, max_length=1000)
    output_name: str = Field(min_length=1, max_length=120)
    edits: list[XLSXCellEdit] = Field(min_length=1, max_length=500)


class XLSXEditConfirmation(BaseModel):
    confirmation_id: uuid.UUID
    confirmation_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


async def _user_for_request(
    session: AsyncSession, payload: DesktopIdentity, permission_code: str
) -> User:
    field = f"{payload.platform}_user_id"
    user = await session.scalar(
        select(User).where(getattr(User, field) == payload.platform_user_id)
    )
    if user is None or not user.is_active:
        await append_audit(
            session,
            action="desktop_unlinked_or_inactive_access",
            object_type=f"{payload.platform}_identity",
            metadata={"permission": permission_code, "platform": payload.platform},
            ip_or_channel=f"{payload.platform}_gateway",
        )
        await session.commit()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Tài khoản chưa được liên kết hoặc không hoạt động"
        )
    if user.employee_id is not None:
        employee_status = await session.scalar(
            select(Employee.status).where(Employee.id == user.employee_id)
        )
        if employee_status == "terminated":
            await append_audit(
                session,
                actor_user_id=user.id,
                action="desktop_access_denied",
                object_type="user",
                object_id=str(user.id),
                metadata={"permission": permission_code, "reason": "employee_terminated"},
                ip_or_channel=f"{payload.platform}_desktop_proxy",
            )
            await session.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản nhân viên không hoạt động")
    decision = await authorize(
        session, user, permission_code, channel=f"{payload.platform}_desktop_proxy"
    )
    if not decision.allowed:
        await session.commit()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền thao tác Desktop Agent"
        )
    return user


async def _call_desktop(
    session: AsyncSession,
    user: User,
    endpoint: str,
    body: dict[str, Any],
    *,
    action: str,
    object_type: str,
    object_id: str | None = None,
    commit: bool = True,
    timeout: float = 45,
    pass_detail: bool = False,
) -> dict[str, Any]:
    """Call the Desktop Agent. With pass_detail, its 422 explanation (written by our own
    agent code, never page content) is returned to the caller instead of a generic text."""
    settings = get_settings()
    token = settings.desktop_agent_token.get_secret_value()
    if not token:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa được cấu hình")
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{settings.desktop_agent_url.rstrip('/')}{endpoint}",
                headers={"X-Internal-Token": token},
                json=body,
            )
        response.raise_for_status()
        result = response.json()
    except httpx.HTTPStatusError as exc:
        await append_audit(
            session,
            actor_user_id=user.id,
            action=f"{action}_denied",
            object_type=object_type,
            object_id=object_id,
            metadata={"status_code": exc.response.status_code},
            ip_or_channel="core_desktop_proxy",
        )
        await session.commit()
        mapped_status = (
            exc.response.status_code
            if exc.response.status_code in {400, 403, 404, 409, 410, 413, 415, 422}
            else status.HTTP_502_BAD_GATEWAY
        )
        detail: Any = "Desktop Agent từ chối hoặc không thực hiện được thao tác."
        if pass_detail and exc.response.status_code == 422:
            try:
                agent_detail = exc.response.json().get("detail")
            except ValueError:
                agent_detail = None
            if isinstance(agent_detail, (str, dict)):
                detail = agent_detail
        raise HTTPException(mapped_status, detail) from exc
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Desktop Agent request failed: endpoint=%s", endpoint)
        await append_audit(
            session,
            actor_user_id=user.id,
            action=f"{action}_failed",
            object_type=object_type,
            object_id=object_id,
            metadata={"reason": "unavailable_or_invalid_response"},
            ip_or_channel="core_desktop_proxy",
        )
        await session.commit()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent hiện không khả dụng"
        ) from exc
    await append_audit(
        session,
        actor_user_id=user.id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        metadata={"endpoint": endpoint},
        ip_or_channel="core_desktop_proxy",
    )
    if commit:
        await session.commit()
    return result


async def _require_system_admin(session: AsyncSession, user: User) -> None:
    await require_permission(session, user, "system.llm.manage")
    role = await session.scalar(select(Role.code).where(Role.id == user.role_id))
    if role != "superadmin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Chỉ Superadmin được cấu hình Desktop Agent")


@router.get("/config/enabled")
async def get_desktop_enabled(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await _require_system_admin(session, user)
    settings = get_settings()
    token = settings.desktop_agent_token.get_secret_value()
    if not token:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa được cấu hình")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                f"{settings.desktop_agent_url.rstrip('/')}/config/enabled",
                headers={"X-Internal-Token": token},
            )
        response.raise_for_status()
        result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa khả dụng"
        ) from exc
    await session.commit()
    return result


@router.put("/config/enabled")
async def set_desktop_enabled(
    payload: DesktopEnabledConfig,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _require_system_admin(session, user)
    settings = get_settings()
    token = settings.desktop_agent_token.get_secret_value()
    if not token:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa được cấu hình")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.put(
                f"{settings.desktop_agent_url.rstrip('/')}/config/enabled",
                headers={"X-Internal-Token": token},
                json=payload.model_dump(),
            )
        response.raise_for_status()
        result = response.json()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            exc.response.status_code if exc.response.status_code < 500 else 502,
            "Desktop Agent từ chối cấu hình",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa khả dụng"
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Desktop Agent trả về trạng thái không hợp lệ"
        ) from exc
    row = await session.get(SystemSetting, "desktop_enabled")
    value = {"value": payload.enabled}
    if row is None:
        session.add(SystemSetting(key="desktop_enabled", value=value, updated_by=user.id))
    else:
        row.value = value
        row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="desktop_agent_enabled_changed",
        object_type="system_setting",
        object_id="desktop_enabled",
        metadata={"enabled": payload.enabled},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return result


@router.get("/config/browser-policy")
async def get_browser_policy(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await _require_system_admin(session, user)
    settings = get_settings()
    token = settings.desktop_agent_token.get_secret_value()
    if not token:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa được cấu hình")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                f"{settings.desktop_agent_url.rstrip('/')}/config/browser-policy",
                headers={"X-Internal-Token": token},
            )
        response.raise_for_status()
        result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa khả dụng"
        ) from exc
    await session.commit()
    return result


@router.put("/config/browser-policy")
async def set_browser_policy(
    payload: BrowserPolicyConfig,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _require_system_admin(session, user)
    if "read" not in payload.actions:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Danh sách hành động phải gồm read"
        )
    settings = get_settings()
    token = settings.desktop_agent_token.get_secret_value()
    if not token:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa được cấu hình")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.put(
                f"{settings.desktop_agent_url.rstrip('/')}/config/browser-policy",
                headers={"X-Internal-Token": token},
                json=payload.model_dump(),
            )
        response.raise_for_status()
        result = response.json()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            exc.response.status_code if exc.response.status_code < 500 else 502,
            "Desktop Agent từ chối cấu hình whitelist",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa khả dụng"
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Desktop Agent trả về cấu hình không hợp lệ"
        ) from exc
    await append_audit(
        session,
        actor_user_id=user.id,
        action="desktop_browser_policy_changed",
        object_type="desktop_policy",
        metadata={
            "domain_count": len(result.get("domains", [])),
            "actions": result.get("actions", []),
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return result


async def _desktop_config_request(method: str, path: str, body: dict | None = None) -> dict:
    settings = get_settings()
    token = settings.desktop_agent_token.get_secret_value()
    if not token:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa được cấu hình")
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.request(
                method,
                f"{settings.desktop_agent_url.rstrip('/')}{path}",
                headers={"X-Internal-Token": token},
                json=body,
            )
        if response.status_code == 422:
            detail = response.json().get("detail")
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail if isinstance(detail, str) else "Cấu hình OCR không hợp lệ",
            )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Desktop Agent từ chối cấu hình") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa khả dụng"
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Desktop Agent trả về cấu hình không hợp lệ"
        ) from exc


@router.get("/config/ocr")
async def get_ocr_config(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await _require_system_admin(session, user)
    result = await _desktop_config_request("GET", "/config/ocr")
    await session.commit()
    return result


@router.put("/config/ocr")
async def set_ocr_config(
    payload: OcrConfig,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _require_system_admin(session, user)
    result = await _desktop_config_request("PUT", "/config/ocr", payload.model_dump())
    await append_audit(
        session,
        actor_user_id=user.id,
        action="desktop_ocr_settings_changed",
        object_type="desktop_policy",
        metadata={key: result.get(key) for key in OcrConfig.model_fields},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return result


def _safe_host(url: str) -> str:
    return urlsplit(url).hostname or "unknown"


def _payload_body(payload: BaseModel, *, omit_identity: bool = True) -> dict[str, Any]:
    values = payload.model_dump(exclude_none=True)
    if omit_identity:
        values.pop("platform", None)
        values.pop("telegram_user_id", None)
        values.pop("discord_user_id", None)
    return values


def _require_internal(token: str | None) -> None:
    if not internal_token_matches(token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Không xác thực được Gateway")


@router.post("/fs/search")
async def search_files(
    payload: FileSearchRequest,
    token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
):
    _require_internal(token)
    user = await _user_for_request(session, payload, "desktop.files.read")
    return await _call_desktop(
        session,
        user,
        "/fs/search",
        _payload_body(payload),
        action="desktop_file_search",
        object_type="desktop_file_query",
    )


@router.post("/fs/read")
async def read_file(
    payload: FileReadRequest,
    token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
):
    _require_internal(token)
    user = await _user_for_request(session, payload, "desktop.files.read")
    return await _call_desktop(
        session,
        user,
        "/fs/read",
        _payload_body(payload),
        action="desktop_file_read",
        object_type="desktop_file",
        object_id=payload.path,
    )


@router.post("/office/read")
async def read_office_file(
    payload: FileReadRequest,
    token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
):
    _require_internal(token)
    user = await _user_for_request(session, payload, "desktop.office.process")
    return await _call_desktop(
        session,
        user,
        "/office/read",
        _payload_body(payload),
        action="desktop_office_read",
        object_type="desktop_file",
        object_id=payload.path,
    )


@router.post("/browser/read")
async def read_browser_page(
    payload: BrowserReadRequest,
    token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
):
    _require_internal(token)
    user = await _user_for_request(session, payload, "desktop.web.operate")
    return await _call_desktop(
        session,
        user,
        "/browser/read",
        _payload_body(payload),
        action="desktop_browser_read",
        object_type="web_page",
        object_id=_safe_host(payload.url),
    )


@router.post("/browser/plan")
async def plan_browser_action(
    payload: BrowserPlanRequest,
    token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
):
    _require_internal(token)
    user = await _user_for_request(session, payload, "desktop.web.operate")
    plan = payload.plan()
    meta = browser_confirmations.plan_metadata(plan)
    checked = await _call_desktop(
        session,
        user,
        "/browser/validate",
        plan,
        action="desktop_browser_plan_checked",
        object_type="browser_action_plan",
        object_id=meta["host"],
        commit=False,
        timeout=60,
        pass_detail=True,
    )
    try:
        row, code = browser_confirmations.new_confirmation(
            user_id=user.id,
            platform=payload.platform,
            platform_user_id=payload.platform_user_id,
            plan=plan,
        )
    except browser_confirmations.ConfirmationKeyMissing as exc:
        await session.commit()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa xác nhận thao tác web"
        ) from exc
    session.add(row)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="desktop_browser_plan_requested",
        object_type="browser_action_confirmation",
        object_id=str(row.id),
        metadata={
            **meta,
            "payload_hash": row.payload_hash,
            "expires_at": row.expires_at.isoformat(),
        },
        ip_or_channel=f"{payload.platform}_gateway",
    )
    await session.commit()
    return {
        "code": code,
        "summary": str(checked.get("summary", ""))[:1000],
        "submits": meta["submits"],
        "expires_in_seconds": int(browser_confirmations.CONFIRMATION_TTL.total_seconds()),
    }


async def _run_browser_confirmation(
    session: AsyncSession,
    user: User,
    row: BrowserActionConfirmation | None,
    channel: str,
) -> dict[str, Any]:
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mã xác nhận không hợp lệ hoặc đã dùng")
    if row.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Thao tác web này đã được xử lý")
    now = datetime.now(UTC)
    if row.expires_at <= now:
        row.status = "expired"
        await session.commit()
        raise HTTPException(status.HTTP_410_GONE, "Mã xác nhận đã hết hạn")
    try:
        plan = browser_confirmations.stored_plan(row)
        BrowserPlanRequest.model_validate(
            {"platform": row.platform, f"{row.platform}_user_id": row.platform_user_id, **plan}
        )
    except Exception as exc:
        row.status = "failed"
        row.finished_at = now
        await append_audit(
            session,
            actor_user_id=user.id,
            action="desktop_browser_confirmation_rejected",
            object_type="browser_action_confirmation",
            object_id=str(row.id),
            metadata={"reason": "payload_integrity"},
            ip_or_channel=channel,
        )
        await session.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "Kế hoạch đã lưu không còn hợp lệ") from exc
    row.status = "executing"
    row.confirmed_at = now
    await append_audit(
        session,
        actor_user_id=user.id,
        action="desktop_browser_confirmation_accepted",
        object_type="browser_action_confirmation",
        object_id=str(row.id),
        metadata={"host": row.host, "payload_hash": row.payload_hash, "submits": row.submits},
        ip_or_channel=channel,
    )
    await session.commit()
    try:
        result = await _call_desktop(
            session,
            user,
            "/browser/execute",
            plan,
            action="desktop_browser_execute",
            object_type="browser_action_confirmation",
            object_id=str(row.id),
            commit=False,
            timeout=150,
            pass_detail=True,
        )
    except HTTPException as exc:
        row.status = "failed"
        row.finished_at = datetime.now(UTC)
        await append_audit(
            session,
            actor_user_id=user.id,
            action="desktop_browser_action_failed",
            object_type="browser_action_confirmation",
            object_id=str(row.id),
            metadata={"host": row.host, "status_code": exc.status_code},
            ip_or_channel=channel,
        )
        await session.commit()
        raise
    row.status = "succeeded"
    row.finished_at = datetime.now(UTC)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="desktop_browser_action_completed",
        object_type="browser_action_confirmation",
        object_id=str(row.id),
        metadata={
            "host": row.host,
            "final_host": _safe_host(str(result.get("url", ""))),
            "steps_completed": result.get("steps_completed"),
            "submitted": bool(result.get("submitted")),
            "draft_left_open": bool(result.get("draft_left_open")),
            "payload_hash": row.payload_hash,
        },
        ip_or_channel=channel,
    )
    await session.commit()
    return result


@router.post("/browser/confirm")
async def confirm_browser_action(
    payload: BrowserConfirmRequest,
    token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
):
    _require_internal(token)
    user = await _user_for_request(session, payload, "desktop.web.operate")
    try:
        code_hash = browser_confirmations.code_hash(payload.code)
    except browser_confirmations.ConfirmationKeyMissing as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa xác nhận thao tác web"
        ) from exc
    row = await session.scalar(
        select(BrowserActionConfirmation)
        .where(
            BrowserActionConfirmation.code_hash == code_hash,
            BrowserActionConfirmation.user_id == user.id,
            BrowserActionConfirmation.platform == payload.platform,
            BrowserActionConfirmation.platform_user_id == payload.platform_user_id,
        )
        .with_for_update()
    )
    return await _run_browser_confirmation(session, user, row, f"{payload.platform}_gateway")


@router.post("/browser/confirm-latest")
async def confirm_latest_browser_action(
    payload: DesktopIdentity,
    token: str | None = Header(default=None, alias="X-Internal-Token"),
    session: AsyncSession = Depends(get_db),
):
    _require_internal(token)
    user = await _user_for_request(session, payload, "desktop.web.operate")
    row = await session.scalar(
        select(BrowserActionConfirmation)
        .where(
            BrowserActionConfirmation.user_id == user.id,
            BrowserActionConfirmation.platform == payload.platform,
            BrowserActionConfirmation.platform_user_id == payload.platform_user_id,
            BrowserActionConfirmation.status == "pending",
            BrowserActionConfirmation.expires_at > datetime.now(UTC),
        )
        .order_by(BrowserActionConfirmation.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    if row is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Không có thao tác web nào đang chờ xác nhận"
        )
    return await _run_browser_confirmation(session, user, row, f"{payload.platform}_gateway")


@router.post("/office/docx/fill")
async def fill_docx_template(
    payload: DocxFillAuthorizedRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    if not payload.confirmed:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Cần xác nhận trước khi tạo tệp")
    for permission_code in ("desktop.office.process", "desktop.files.write"):
        decision = await authorize(session, user, permission_code, channel="dashboard")
        if not decision.allowed:
            await session.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền tạo tệp Office")
    return await _call_desktop(
        session,
        user,
        "/office/docx/fill",
        payload.model_dump(exclude={"confirmed"}),
        action="desktop_docx_template_filled",
        object_type="desktop_file",
        object_id=payload.output_name,
    )


def _desktop_confirmation_hash(
    confirmation_id: uuid.UUID, user_id: uuid.UUID, payload_hash: str, *, kind: str = "pdf"
) -> str:
    key = get_settings().app_secret_key.get_secret_value().encode()
    if len(key) < 32:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa xác nhận")
    value = f"desktop-{kind}:{confirmation_id}:{user_id}:{payload_hash}"
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


@router.post("/office/pdf/prepare")
async def prepare_pdf_transform(
    payload: PDFTransformRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    for permission_code in ("desktop.office.process", "desktop.files.write"):
        decision = await authorize(session, user, permission_code, channel="dashboard")
        if not decision.allowed:
            await session.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền xử lý PDF")
    if payload.operation == "rotate" and payload.rotation is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Cần chọn góc xoay PDF")
    if payload.operation == "extract_pages" and not payload.pages:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Cần chọn trang PDF cần trích xuất"
        )
    if payload.operation != "rotate" and payload.rotation is not None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Góc xoay chỉ áp dụng cho thao tác rotate"
        )
    if payload.operation != "extract_pages" and payload.pages:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Danh sách trang chỉ áp dụng cho extract_pages"
        )
    encoded = json.dumps(
        payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    payload_hash = hashlib.sha256(encoded.encode()).hexdigest()
    confirmation_id = uuid.uuid4()
    encryption_key = get_settings().field_encryption_key.get_secret_value()
    if not encryption_key:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình mã hóa xác nhận")
    row = DesktopOperationConfirmation(
        id=confirmation_id,
        user_id=user.id,
        payload_enc=encrypt_field(encoded, encryption_key),
        payload_hash=payload_hash,
        status="pending",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    session.add(row)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="desktop_pdf_transform_prepared",
        object_type="desktop_operation_confirmation",
        object_id=str(row.id),
        metadata={
            "operation": payload.operation,
            "input_count": len(payload.input_paths),
            "output_name": payload.output_name,
            "payload_hash": payload_hash,
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "confirmation_id": str(row.id),
        "confirmation_hash": _desktop_confirmation_hash(row.id, user.id, payload_hash),
        "operation": payload.operation,
        "input_count": len(payload.input_paths),
        "output_name": payload.output_name,
        "expires_at": row.expires_at,
    }


@router.post("/office/pdf/confirm")
async def confirm_pdf_transform(
    payload: PDFTransformConfirmation,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    row = await session.scalar(
        select(DesktopOperationConfirmation)
        .where(DesktopOperationConfirmation.id == payload.confirmation_id)
        .with_for_update()
    )
    if row is None or row.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy xác nhận PDF")
    for permission_code in ("desktop.office.process", "desktop.files.write"):
        decision = await authorize(session, user, permission_code, channel="dashboard")
        if not decision.allowed:
            row.status = "revoked"
            await session.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không còn quyền xử lý PDF")
    if row.status != "pending" or row.expires_at <= datetime.now(UTC):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Xác nhận PDF đã hết hạn hoặc đã được sử dụng"
        )
    if not hmac.compare_digest(
        _desktop_confirmation_hash(row.id, user.id, row.payload_hash), payload.confirmation_hash
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Mã xác nhận không khớp với thao tác đã lưu")
    key = get_settings().field_encryption_key.get_secret_value()
    try:
        encoded = decrypt_field(row.payload_enc, key)
        if not hmac.compare_digest(hashlib.sha256(encoded.encode()).hexdigest(), row.payload_hash):
            raise ValueError("payload_hash_mismatch")
        body = json.loads(encoded)
        PDFTransformRequest.model_validate(body)
    except (ValueError, TypeError) as exc:
        row.status = "failed"
        await session.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "Payload xác nhận không còn hợp lệ") from exc
    row.status = "executing"
    row.confirmed_at = datetime.now(UTC)
    await session.commit()
    try:
        result = await _call_desktop(
            session,
            user,
            "/office/pdf/transform",
            body,
            action="desktop_pdf_transform",
            object_type="desktop_pdf",
            object_id=body["output_name"],
        )
    except HTTPException:
        row.status = "failed"
        await session.commit()
        raise
    row.status = "succeeded"
    await session.commit()
    return result


@router.post("/office/xlsx/prepare")
async def prepare_xlsx_edit(
    payload: XLSXEditRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    for permission_code in ("desktop.office.process", "desktop.files.write"):
        decision = await authorize(session, user, permission_code, channel="dashboard")
        if not decision.allowed:
            await session.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền sửa XLSX")
    targets = [(item.sheet, item.cell.upper()) for item in payload.edits]
    if len(set(targets)) != len(targets):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Một ô bị chọn nhiều lần")
    if any(
        isinstance(item.value, str) and item.value.lstrip().startswith("=")
        for item in payload.edits
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Không cho phép nhập công thức mới vào XLSX"
        )
    encoded = json.dumps(
        payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    payload_hash = hashlib.sha256(encoded.encode()).hexdigest()
    confirmation_id = uuid.uuid4()
    encryption_key = get_settings().field_encryption_key.get_secret_value()
    try:
        encrypted_payload = encrypt_field(encoded, encryption_key)
    except EncryptionError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa mã hóa xác nhận"
        ) from exc
    row = DesktopOperationConfirmation(
        id=confirmation_id,
        user_id=user.id,
        payload_enc=encrypted_payload,
        payload_hash=payload_hash,
        status="pending",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    session.add(row)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="desktop_xlsx_edit_prepared",
        object_type="desktop_operation_confirmation",
        object_id=str(row.id),
        metadata={
            "source_path": payload.source_path,
            "output_name": payload.output_name,
            "edit_count": len(payload.edits),
            "payload_hash": payload_hash,
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "confirmation_id": str(row.id),
        "confirmation_hash": _desktop_confirmation_hash(row.id, user.id, payload_hash, kind="xlsx"),
        "source_path": payload.source_path,
        "output_name": payload.output_name,
        "edit_count": len(payload.edits),
        "expires_at": row.expires_at,
    }


@router.post("/office/xlsx/confirm")
async def confirm_xlsx_edit(
    payload: XLSXEditConfirmation,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    row = await session.scalar(
        select(DesktopOperationConfirmation)
        .where(DesktopOperationConfirmation.id == payload.confirmation_id)
        .with_for_update()
    )
    if row is None or row.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy xác nhận XLSX")
    for permission_code in ("desktop.office.process", "desktop.files.write"):
        decision = await authorize(session, user, permission_code, channel="dashboard")
        if not decision.allowed:
            row.status = "revoked"
            await session.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không còn quyền sửa XLSX")
    if row.status != "pending" or row.expires_at <= datetime.now(UTC):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Xác nhận XLSX đã hết hạn hoặc đã được sử dụng"
        )
    expected_hash = _desktop_confirmation_hash(row.id, user.id, row.payload_hash, kind="xlsx")
    if not hmac.compare_digest(expected_hash, payload.confirmation_hash):
        raise HTTPException(status.HTTP_409_CONFLICT, "Mã xác nhận không khớp với thao tác đã lưu")
    key = get_settings().field_encryption_key.get_secret_value()
    try:
        encoded = decrypt_field(row.payload_enc, key)
        if not hmac.compare_digest(hashlib.sha256(encoded.encode()).hexdigest(), row.payload_hash):
            raise ValueError("payload_hash_mismatch")
        body = json.loads(encoded)
        XLSXEditRequest.model_validate(body)
    except (ValueError, TypeError) as exc:
        row.status = "failed"
        await session.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "Payload xác nhận không còn hợp lệ") from exc
    row.status = "executing"
    row.confirmed_at = datetime.now(UTC)
    await session.commit()
    try:
        result = await _call_desktop(
            session,
            user,
            "/office/xlsx/edit",
            body,
            action="desktop_xlsx_edit",
            object_type="desktop_file",
            object_id=body["output_name"],
        )
    except HTTPException:
        row.status = "failed"
        await session.commit()
        raise
    row.status = "succeeded"
    await session.commit()
    return result
