from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import Permission, User
from apps.core.app.models.operations import MCPServer, MCPTool, MCPToolConfirmation
from apps.core.app.rbac.authorize import authorize
from apps.core.app.security.crypto import decrypt_field
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.services.audit import append_audit
from apps.core.app.services.mcp_confirmations import (
    canonical_arguments,
    confirmation_code_hash,
    verify_confirmation_hash,
)
from packages.mcp_bridge.client import _safe_config, call_tool, discover

router = APIRouter(prefix="/mcp", tags=["mcp"])


class MCPServerCreate(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{2,100}$")
    transport: Literal["stdio", "streamable_http", "sse"]
    config: dict[str, Any]
    data_policy: Literal["local_only", "allow_cloud"] = "local_only"


class MCPServerUpdate(BaseModel):
    enabled: bool


class MCPToolApproval(BaseModel):
    enabled: bool
    required_permission: str = Field(pattern=r"^[a-z0-9._-]{3,160}$")
    risk_level: Literal["low", "medium", "high"] = "high"
    sensitivity: Literal["normal", "high"] = "high"
    requires_confirmation: bool = True
    read_only: bool = False

    @model_validator(mode="after")
    def require_safety_for_side_effects(self) -> MCPToolApproval:
        if not self.read_only and (not self.requires_confirmation or self.risk_level != "high"):
            raise ValueError("MCP tool có tác dụng phụ phải rủi ro cao và luôn yêu cầu xác nhận")
        return self


class MCPConfirmationRequest(BaseModel):
    platform: Literal["telegram", "discord"]
    telegram_user_id: int | None = Field(default=None, gt=0)
    discord_user_id: int | None = Field(default=None, gt=0)
    code: str = Field(pattern=r"^[A-HJ-NP-Z2-9]{8}$")

    @model_validator(mode="after")
    def match_platform_identity(self) -> MCPConfirmationRequest:
        if self.platform == "telegram" and (
            self.telegram_user_id is None or self.discord_user_id is not None
        ):
            raise ValueError("Telegram confirmation needs only a Telegram identity")
        if self.platform == "discord" and (
            self.discord_user_id is None or self.telegram_user_id is not None
        ):
            raise ValueError("Discord confirmation needs only a Discord identity")
        return self


def _tool_name(server_name: str, remote_name: str) -> str:
    prefix = re.sub(r"[^a-z0-9]+", "_", server_name.casefold()).strip("_")
    name = re.sub(r"[^a-z0-9]+", "_", remote_name.casefold()).strip("_")
    value = f"mcp__{prefix}__{name}"
    return value[:64].rstrip("_")


def _definition_hash(name: str, description: str, schema: dict[str, Any]) -> str:
    encoded = json.dumps(
        {"name": name, "description": description[:1000], "schema": schema},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


@router.post("/confirm")
async def confirm_mcp_tool(
    payload: MCPConfirmationRequest,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if not internal_token_matches(x_internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Gateway không được xác thực")
    platform_user_id = (
        payload.telegram_user_id if payload.platform == "telegram" else payload.discord_user_id
    )
    field = f"{payload.platform}_user_id"
    user = await session.scalar(select(User).where(getattr(User, field) == platform_user_id))
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản chưa được liên kết")
    try:
        code_hash = confirmation_code_hash(payload.code)
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa xác nhận MCP"
        ) from exc
    row = await session.scalar(
        select(MCPToolConfirmation)
        .where(
            MCPToolConfirmation.code_hash == code_hash,
            MCPToolConfirmation.user_id == user.id,
            MCPToolConfirmation.platform == payload.platform,
            MCPToolConfirmation.platform_user_id == platform_user_id,
        )
        .with_for_update()
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không có yêu cầu MCP phù hợp")
    if row.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Yêu cầu MCP đã được xử lý")
    now = datetime.now(UTC)
    if row.expires_at <= now:
        row.status = "expired"
        await session.commit()
        raise HTTPException(status.HTTP_410_GONE, "Mã xác nhận MCP đã hết hạn")
    if not verify_confirmation_hash(row):
        row.status = "failed"
        await session.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "Payload xác nhận không còn hợp lệ")
    tool = await session.get(MCPTool, row.tool_id)
    server = await session.get(MCPServer, tool.server_id) if tool else None
    if (
        tool is None
        or server is None
        or not server.enabled
        or not tool.enabled
        or tool.read_only
        or not tool.requires_confirmation
        or tool.risk_level != "high"
        or tool.approved_hash != tool.definition_hash
        or tool.definition_hash != row.definition_hash
    ):
        row.status = "revoked"
        await append_audit(
            session,
            actor_user_id=user.id,
            action="mcp_confirmation_revoked",
            object_type="mcp_tool_confirmation",
            object_id=str(row.id),
            metadata={"tool_id": str(row.tool_id)},
            ip_or_channel=f"{payload.platform}_gateway",
        )
        await session.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "MCP tool đã bị tắt hoặc cần duyệt lại")
    decision = await authorize(session, user, tool.required_permission, channel="mcp_confirmation")
    if not decision.allowed:
        row.status = "revoked"
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không còn quyền dùng MCP tool này")
    if get_settings().sensitive_data_local_only and server.data_policy != "local_only":
        row.status = "revoked"
        await session.commit()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Chính sách dữ liệu không cho phép gọi MCP server này"
        )
    try:
        raw_arguments = decrypt_field(
            row.arguments_enc, get_settings().field_encryption_key.get_secret_value()
        )
        arguments = json.loads(raw_arguments)
        encoded, digest = canonical_arguments(arguments)
        if digest != row.arguments_hash or encoded != raw_arguments:
            raise ValueError("Argument hash mismatch")
        from apps.agent_runtime.hr_tools import validate_tool_arguments

        validated = await validate_tool_arguments(tool.local_name, arguments, session)
    except Exception as exc:
        row.status = "failed"
        await session.commit()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Payload MCP không vượt qua xác thực"
        ) from exc
    row.status = "executing"
    row.confirmed_at = now
    await append_audit(
        session,
        actor_user_id=user.id,
        action="mcp_confirmation_accepted",
        object_type="mcp_tool_confirmation",
        object_id=str(row.id),
        metadata={"tool_id": str(tool.id), "definition_hash": tool.definition_hash},
        ip_or_channel=f"{payload.platform}_gateway",
    )
    await session.commit()
    try:
        result = await call_tool(server, tool.remote_name, validated, max_chars=8000)
    except Exception as exc:
        row.status = "failed"
        await append_audit(
            session,
            actor_user_id=user.id,
            action="mcp_tool_call_failed",
            object_type="mcp_tool_confirmation",
            object_id=str(row.id),
            metadata={"tool_id": str(tool.id), "reason": type(exc).__name__},
            ip_or_channel=f"{payload.platform}_gateway",
        )
        await session.commit()
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "MCP server không xác nhận kết quả thao tác"
        ) from exc
    row.status = "succeeded"
    await append_audit(
        session,
        actor_user_id=user.id,
        action="mcp_tool_side_effect_completed",
        object_type="mcp_tool_confirmation",
        object_id=str(row.id),
        metadata={"tool_id": str(tool.id), "result_chars": len(result)},
        ip_or_channel=f"{payload.platform}_gateway",
    )
    await session.commit()
    return {
        "status": row.status,
        "tool": tool.local_name,
        "untrusted_result": (
            f'<untrusted_content source="mcp:{server.name}">\n{result}\n</untrusted_content>'
        ),
    }


@router.get("/servers")
async def list_servers(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict[str, Any]]:
    await require_permission(session, user, "system.mcp.manage")
    servers = list((await session.scalars(select(MCPServer).order_by(MCPServer.name))).all())
    await session.commit()
    return [
        {
            "id": str(item.id),
            "name": item.name,
            "transport": item.transport,
            "data_policy": item.data_policy,
            "enabled": item.enabled,
            "status": item.status,
            "last_seen_at": item.last_seen_at,
        }
        for item in servers
    ]


@router.post("/servers", status_code=status.HTTP_201_CREATED)
async def create_server(
    payload: MCPServerCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, str]:
    await require_permission(session, user, "system.mcp.manage")
    try:
        _safe_config(payload.config)
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Bí mật phải được tham chiếu qua biến môi trường",
        ) from exc
    row = MCPServer(
        name=payload.name,
        transport=payload.transport,
        config=payload.config,
        data_policy=payload.data_policy,
        enabled=False,
        status="disabled",
        created_by=user.id,
    )
    session.add(row)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="mcp_server_created",
        object_type="mcp_server",
        object_id=str(row.id),
        metadata={"name": row.name, "transport": row.transport, "data_policy": row.data_policy},
        ip_or_channel="dashboard",
    )
    try:
        await session.commit()
    except Exception as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Tên MCP server đã tồn tại") from exc
    return {"id": str(row.id), "status": row.status}


@router.post("/servers/{server_id}/discover")
async def discover_server_tools(
    server_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_permission(session, user, "system.mcp.manage")
    server = await session.get(MCPServer, server_id)
    if server is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy MCP server")
    try:
        discovered = await discover(server)
    except Exception as exc:
        server.status = "unavailable"
        await append_audit(
            session,
            actor_user_id=user.id,
            action="mcp_discovery_failed",
            object_type="mcp_server",
            object_id=str(server.id),
            metadata={"reason": type(exc).__name__},
            ip_or_channel="dashboard",
        )
        await session.commit()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Không khám phá được MCP server") from exc

    results = []
    for definition in discovered:
        remote_name = definition["name"]
        schema = definition["input_schema"]
        description = definition["description"][:1000]
        digest = _definition_hash(remote_name, description, schema)
        tool = await session.scalar(
            select(MCPTool).where(
                MCPTool.server_id == server.id, MCPTool.remote_name == remote_name
            )
        )
        local_name = _tool_name(server.name, remote_name)
        if tool is None:
            permission_code = f"mcp.{_tool_name(server.name, remote_name)[5:]}"[:160]
            permission = await session.scalar(
                select(Permission).where(Permission.code == permission_code)
            )
            if permission is None:
                permission = Permission(
                    code=permission_code,
                    description=f"Dùng MCP tool {server.name}/{remote_name}"[:500],
                    scope_type="none",
                    risk_level="high",
                )
                session.add(permission)
            tool = MCPTool(
                server_id=server.id,
                remote_name=remote_name,
                local_name=local_name,
                description=description,
                input_schema=schema,
                definition_hash=digest,
                enabled=False,
                required_permission=permission_code,
                risk_level="high",
                sensitivity="high",
                requires_confirmation=True,
                read_only=False,
            )
            session.add(tool)
        elif tool.definition_hash != digest:
            tool.definition_hash = digest
            tool.description = description
            tool.input_schema = schema
            tool.enabled = False
            tool.approved_hash = None
            tool.read_only = False
        results.append(
            {
                "name": local_name,
                "remote_name": remote_name,
                "description": description,
                "input_schema": schema,
                "enabled": bool(tool.enabled),
                "approved": tool.approved_hash == tool.definition_hash,
            }
        )
    server.status = "healthy"
    from datetime import UTC, datetime

    server.last_seen_at = datetime.now(UTC)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="mcp_tools_discovered",
        object_type="mcp_server",
        object_id=str(server.id),
        metadata={"count": len(results)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"tools": results}


@router.get("/tools")
async def list_tools(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict[str, Any]]:
    await require_permission(session, user, "system.mcp.manage")
    rows = list((await session.scalars(select(MCPTool).order_by(MCPTool.local_name))).all())
    await session.commit()
    return [
        {
            "id": str(item.id),
            "local_name": item.local_name,
            "remote_name": item.remote_name,
            "description": item.description,
            "input_schema": item.input_schema,
            "enabled": item.enabled,
            "approved": item.approved_hash == item.definition_hash,
            "required_permission": item.required_permission,
            "risk_level": item.risk_level,
            "sensitivity": item.sensitivity,
            "requires_confirmation": item.requires_confirmation,
            "read_only": item.read_only,
        }
        for item in rows
    ]


@router.put("/tools/{tool_id}/approval")
async def approve_tool(
    tool_id: uuid.UUID,
    payload: MCPToolApproval,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_permission(session, user, "system.mcp.manage")
    tool = await session.get(MCPTool, tool_id)
    if tool is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy MCP tool")
    permission = await session.scalar(
        select(Permission).where(Permission.code == payload.required_permission)
    )
    if permission is None:
        permission = Permission(
            code=payload.required_permission,
            description=f"Quyền cho MCP tool {tool.local_name}",
            scope_type="none",
            risk_level=payload.risk_level,
        )
        session.add(permission)
    tool.enabled = payload.enabled
    tool.required_permission = payload.required_permission
    tool.risk_level = payload.risk_level
    tool.sensitivity = payload.sensitivity
    tool.requires_confirmation = payload.requires_confirmation
    tool.read_only = payload.read_only
    tool.approved_hash = tool.definition_hash if payload.enabled else None
    await append_audit(
        session,
        actor_user_id=user.id,
        action="mcp_tool_approval_changed",
        object_type="mcp_tool",
        object_id=str(tool.id),
        metadata={
            "enabled": tool.enabled,
            "permission": tool.required_permission,
            "risk_level": tool.risk_level,
            "requires_confirmation": tool.requires_confirmation,
            "read_only": tool.read_only,
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"enabled": tool.enabled, "approved": tool.approved_hash == tool.definition_hash}


@router.patch("/servers/{server_id}")
async def update_server(
    server_id: uuid.UUID,
    payload: MCPServerUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, bool]:
    await require_permission(session, user, "system.mcp.manage")
    server = await session.get(MCPServer, server_id)
    if server is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy MCP server")
    server.enabled = payload.enabled
    server.status = "configured" if payload.enabled else "disabled"
    if not payload.enabled:
        tools = list(
            (await session.scalars(select(MCPTool).where(MCPTool.server_id == server.id))).all()
        )
        for tool in tools:
            tool.enabled = False
    await append_audit(
        session,
        actor_user_id=user.id,
        action="mcp_server_status_changed",
        object_type="mcp_server",
        object_id=str(server.id),
        metadata={"enabled": server.enabled},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"enabled": server.enabled}
