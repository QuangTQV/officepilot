import hashlib
import json
import re
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.db import get_db
from apps.core.app.models.hr import Permission, User
from apps.core.app.models.operations import MCPServer, MCPTool
from apps.core.app.services.audit import append_audit
from packages.mcp_bridge.client import _safe_config, discover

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


def _tool_name(server_name: str, remote_name: str) -> str:
    prefix = re.sub(r"[^a-z0-9]+", "_", server_name.casefold()).strip("_")
    name = re.sub(r"[^a-z0-9]+", "_", remote_name.casefold()).strip("_")
    value = f"mcp__{prefix}__{name}"
    return value[:64].rstrip("_")


def _definition_hash(name: str, description: str, schema: dict[str, Any]) -> str:
    encoded = json.dumps(
        {"name": name, "description": description[:1000], "schema": schema},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


@router.get("/servers")
async def list_servers(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict[str, Any]]:
    await require_permission(session, user, "system.mcp.manage")
    servers = list((await session.scalars(select(MCPServer).order_by(MCPServer.name))).all())
    await session.commit()
    return [
        {"id": str(item.id), "name": item.name, "transport": item.transport,
         "data_policy": item.data_policy, "enabled": item.enabled, "status": item.status,
         "last_seen_at": item.last_seen_at}
        for item in servers
    ]


@router.post("/servers", status_code=status.HTTP_201_CREATED)
async def create_server(
    payload: MCPServerCreate,
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, str]:
    await require_permission(session, user, "system.mcp.manage")
    try:
        _safe_config(payload.config)
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Bí mật phải được tham chiếu qua biến môi trường")
    row = MCPServer(
        name=payload.name, transport=payload.transport, config=payload.config,
        data_policy=payload.data_policy, enabled=False, status="disabled", created_by=user.id,
    )
    session.add(row)
    await append_audit(
        session, actor_user_id=user.id, action="mcp_server_created", object_type="mcp_server",
        object_id=str(row.id), metadata={"name": row.name, "transport": row.transport,
                                         "data_policy": row.data_policy}, ip_or_channel="dashboard",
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
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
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
            session, actor_user_id=user.id, action="mcp_discovery_failed", object_type="mcp_server",
            object_id=str(server.id), metadata={"reason": type(exc).__name__}, ip_or_channel="dashboard",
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
            select(MCPTool).where(MCPTool.server_id == server.id, MCPTool.remote_name == remote_name)
        )
        local_name = _tool_name(server.name, remote_name)
        if tool is None:
            permission_code = f"mcp.{_tool_name(server.name, remote_name)[5:]}"[:160]
            permission = await session.scalar(select(Permission).where(Permission.code == permission_code))
            if permission is None:
                permission = Permission(
                    code=permission_code, description=f"Dùng MCP tool {server.name}/{remote_name}"[:500],
                    scope_type="none", risk_level="high",
                )
                session.add(permission)
            tool = MCPTool(
                server_id=server.id, remote_name=remote_name, local_name=local_name,
                description=description, input_schema=schema, definition_hash=digest,
                enabled=False, required_permission=permission_code, risk_level="high",
                sensitivity="high", requires_confirmation=True, read_only=False,
            )
            session.add(tool)
        elif tool.definition_hash != digest:
            tool.definition_hash = digest
            tool.description = description
            tool.input_schema = schema
            tool.enabled = False
            tool.approved_hash = None
            tool.read_only = False
        results.append({"name": local_name, "remote_name": remote_name, "description": description,
                        "input_schema": schema, "enabled": bool(tool.enabled),
                        "approved": tool.approved_hash == tool.definition_hash})
    server.status = "healthy"
    from datetime import UTC, datetime
    server.last_seen_at = datetime.now(UTC)
    await append_audit(
        session, actor_user_id=user.id, action="mcp_tools_discovered", object_type="mcp_server",
        object_id=str(server.id), metadata={"count": len(results)}, ip_or_channel="dashboard",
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
        {"id": str(item.id), "local_name": item.local_name, "remote_name": item.remote_name,
         "description": item.description, "input_schema": item.input_schema, "enabled": item.enabled,
         "approved": item.approved_hash == item.definition_hash,
         "required_permission": item.required_permission, "risk_level": item.risk_level,
         "sensitivity": item.sensitivity, "requires_confirmation": item.requires_confirmation,
         "read_only": item.read_only}
        for item in rows
    ]


@router.put("/tools/{tool_id}/approval")
async def approve_tool(
    tool_id: uuid.UUID, payload: MCPToolApproval,
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, Any]:
    await require_permission(session, user, "system.mcp.manage")
    tool = await session.get(MCPTool, tool_id)
    if tool is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy MCP tool")
    permission = await session.scalar(select(Permission).where(Permission.code == payload.required_permission))
    if permission is None:
        permission = Permission(
            code=payload.required_permission, description=f"Quyền cho MCP tool {tool.local_name}",
            scope_type="none", risk_level=payload.risk_level,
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
        session, actor_user_id=user.id, action="mcp_tool_approval_changed", object_type="mcp_tool",
        object_id=str(tool.id), metadata={"enabled": tool.enabled, "permission": tool.required_permission,
                                         "risk_level": tool.risk_level,
                                         "requires_confirmation": tool.requires_confirmation,
                                         "read_only": tool.read_only}, ip_or_channel="dashboard",
    )
    await session.commit()
    return {"enabled": tool.enabled, "approved": tool.approved_hash == tool.definition_hash}


@router.patch("/servers/{server_id}")
async def update_server(
    server_id: uuid.UUID, payload: MCPServerUpdate,
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, bool]:
    await require_permission(session, user, "system.mcp.manage")
    server = await session.get(MCPServer, server_id)
    if server is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy MCP server")
    server.enabled = payload.enabled
    server.status = "configured" if payload.enabled else "disabled"
    if not payload.enabled:
        tools = list((await session.scalars(select(MCPTool).where(MCPTool.server_id == server.id))).all())
        for tool in tools:
            tool.enabled = False
    await append_audit(
        session, actor_user_id=user.id, action="mcp_server_status_changed", object_type="mcp_server",
        object_id=str(server.id), metadata={"enabled": server.enabled}, ip_or_channel="dashboard",
    )
    await session.commit()
    return {"enabled": server.enabled}
