import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.audit import AuditLog
from apps.core.app.models.hr import User
from apps.core.app.models.operations import BackupRun, ComponentHeartbeat, Incident, SystemSetting
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.services.audit import append_audit
from apps.core.app.services.incident_alerts import notify_incident
from apps.desktop_agent.config import load_sandbox_root_str, validate_sandbox_root

router = APIRouter(tags=["operations"])
HEARTBEAT_STALE_AFTER = timedelta(minutes=2)
SETTING_KEYS = {
    "max_concurrent_jobs",
    "backup_schedule",
    "backup_retention",
    "desktop_agent_root",
}


class HeartbeatPayload(BaseModel):
    component: str = Field(min_length=2, max_length=100)
    status: str = Field(pattern="^(healthy|degraded|unavailable)$")
    details: dict[str, Any] = Field(default_factory=dict)


class IncidentStatusPayload(BaseModel):
    status: str = Field(pattern="^(acknowledged|resolved)$")


class SettingPayload(BaseModel):
    value: dict[str, Any]


@router.post("/internal/heartbeats", status_code=204)
async def heartbeat(
    payload: HeartbeatPayload,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> None:
    if not internal_token_matches(x_internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Gateway không được xác thực")
    row = await session.get(ComponentHeartbeat, payload.component)
    if row is None:
        row = ComponentHeartbeat(component=payload.component, status=payload.status, details={})
        session.add(row)
    row.status = payload.status
    row.details = payload.details
    row.last_seen_at = datetime.now(UTC)
    incident = await session.scalar(
        select(Incident)
        .where(Incident.dedupe_key == f"heartbeat:{payload.component}")
        .with_for_update()
    )
    should_alert = False
    if payload.status == "healthy" and incident is not None and incident.status != "resolved":
        incident.status = "resolved"
        incident.resolved_at = datetime.now(UTC)
    elif payload.status in {"degraded", "unavailable"}:
        if incident is None:
            incident = Incident(
                dedupe_key=f"heartbeat:{payload.component}",
                component=payload.component,
                severity="high" if payload.status == "unavailable" else "medium",
                title=f"Thành phần {payload.component} báo trạng thái {payload.status}",
                details="Heartbeat báo dịch vụ cần kiểm tra.",
                status="open",
                occurrence_count=1,
            )
            session.add(incident)
            should_alert = True
        else:
            should_alert = incident.status == "resolved"
            incident.status = "open"
            if should_alert:
                incident.occurrence_count += 1
            incident.last_seen_at = datetime.now(UTC)
            incident.resolved_at = None
    if should_alert and incident is not None:
        await session.flush()
        await notify_incident(session, incident)
    await session.commit()


@router.get("/system/components")
async def system_components(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict[str, Any]]:
    await require_permission(session, user, "system.monitor")
    rows = list((await session.scalars(select(ComponentHeartbeat))).all())
    now = datetime.now(UTC)
    components = []
    seen = set()
    for row in rows:
        seen.add(row.component)
        stale = now - row.last_seen_at > HEARTBEAT_STALE_AFTER
        components.append(
            {
                "component": row.component,
                "status": "unavailable" if stale else row.status,
                "last_seen_at": row.last_seen_at,
                "details": row.details,
            }
        )
    for required in (
        "core_api",
        "postgresql",
        "telegram_gateway",
        "queue_worker",
        "gmail_watcher",
        "desktop_agent",
        "backup_worker",
    ):
        if required not in seen:
            components.append(
                {"component": required, "status": "unknown", "last_seen_at": None, "details": {}}
            )
    await session.commit()
    return components


@router.get("/incidents")
async def list_incidents(
    state: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    await require_permission(session, user, "system.monitor")
    query = select(Incident).order_by(Incident.last_seen_at.desc()).limit(limit)
    if state:
        query = query.where(Incident.status == state)
    rows = list((await session.scalars(query)).all())
    await session.commit()
    return [
        {
            "id": str(row.id),
            "component": row.component,
            "severity": row.severity,
            "title": row.title,
            "details": row.details,
            "status": row.status,
            "occurrence_count": row.occurrence_count,
            "first_seen_at": row.first_seen_at,
            "last_seen_at": row.last_seen_at,
            "resolved_at": row.resolved_at,
        }
        for row in rows
    ]


@router.patch("/incidents/{incident_id}")
async def update_incident(
    incident_id: uuid.UUID,
    payload: IncidentStatusPayload,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, str]:
    await require_permission(session, user, "system.monitor")
    row = await session.get(Incident, incident_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy sự cố")
    row.status = payload.status
    if payload.status == "acknowledged":
        row.acknowledged_by = user.id
    else:
        row.resolved_at = datetime.now(UTC)
    await append_audit(
        session,
        actor_user_id=user.id,
        action=f"incident_{payload.status}",
        object_type="incident",
        object_id=str(row.id),
        metadata={"component": row.component},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"status": row.status}


@router.get("/audit-logs")
async def list_audit_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    actor_user_id: uuid.UUID | None = None,
    action: str | None = Query(default=None, max_length=120),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    await require_permission(session, user, "audit.read")
    query = select(AuditLog).order_by(AuditLog.occurred_at.desc())
    if actor_user_id:
        query = query.where(AuditLog.actor_user_id == actor_user_id)
    if action:
        query = query.where(AuditLog.action == action)
    rows = list(
        (await session.scalars(query.offset((page - 1) * page_size).limit(page_size))).all()
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="audit_logs_read",
        object_type="audit_log",
        metadata={"page": page, "page_size": page_size, "action_filter": action},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return [
        {
            "id": str(row.id),
            "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
            "action": row.action,
            "object_type": row.object_type,
            "object_id": row.object_id,
            "metadata": row.metadata_json,
            "ip_or_channel": row.ip_or_channel,
            "occurred_at": row.occurred_at,
        }
        for row in rows
    ]


async def _push_desktop_sandbox_root(path: str) -> bool:
    settings = get_settings()
    token = settings.desktop_agent_token.get_secret_value()
    if not token:
        return False
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.put(
                f"{settings.desktop_agent_url.rstrip('/')}/config/sandbox-root",
                headers={"X-Internal-Token": token},
                json={"path": path, "persist": True},
            )
        return response.is_success
    except httpx.HTTPError:
        return False


@router.get("/internal/desktop-config")
async def get_internal_desktop_config(
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    if not internal_token_matches(x_internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Gateway không được xác thực")
    row = await session.get(SystemSetting, "desktop_agent_root")
    if row is not None and isinstance(row.value, dict) and isinstance(row.value.get("path"), str):
        return {"desktop_agent_root": row.value["path"], "source": "database"}
    return {"desktop_agent_root": load_sandbox_root_str(), "source": "default"}


@router.get("/settings")
async def get_system_settings(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, Any]:
    await require_permission(session, user, "system.monitor")
    rows = list(
        (
            await session.scalars(select(SystemSetting).where(SystemSetting.key.in_(SETTING_KEYS)))
        ).all()
    )
    values = {row.key: row.value for row in rows}
    if "max_concurrent_jobs" not in values:
        values["max_concurrent_jobs"] = {
            "value": get_settings().max_concurrent_jobs,
            "source": "environment",
        }
    elif isinstance(values["max_concurrent_jobs"], dict):
        values["max_concurrent_jobs"] = {**values["max_concurrent_jobs"], "source": "database"}
    if "backup_schedule" not in values:
        try:
            parts = os.getenv("BACKUP_CRON", "0 2 * * *").split()
            cron_minute, cron_hour = int(parts[0]), int(parts[1])
            values["backup_schedule"] = {
                # -1 means every day.
                "weekday": -1 if parts[4] == "*" else (int(parts[4]) - 1) % 7,
                "hour": cron_hour,
                "minute": cron_minute,
                "source": "environment",
            }
        except (ValueError, IndexError):
            values["backup_schedule"] = {"weekday": -1, "hour": 2, "minute": 0, "source": "default"}
    else:
        values["backup_schedule"] = (
            {**values["backup_schedule"], "source": "database"}
            if isinstance(values["backup_schedule"], dict)
            else {"weekday": -1, "hour": 2, "minute": 0, "source": "default"}
        )
    if "backup_retention" not in values:
        values["backup_retention"] = {
            "value": int(os.getenv("BACKUP_RETENTION", "14") or 14),
            "source": "environment" if os.getenv("BACKUP_RETENTION") else "default",
        }
    else:
        values["backup_retention"] = (
            {**values["backup_retention"], "source": "database"}
            if isinstance(values["backup_retention"], dict)
            else {"value": 8, "source": "default"}
        )
    stored_root = values.get("desktop_agent_root")
    if isinstance(stored_root, dict) and isinstance(stored_root.get("path"), str):
        values["desktop_agent_root"] = {"path": stored_root["path"], "source": "database"}
    else:
        values["desktop_agent_root"] = {"path": load_sandbox_root_str(), "source": "default"}
    await session.commit()
    return values


@router.put("/settings/{key}")
async def update_system_setting(
    key: str,
    payload: SettingPayload,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await require_permission(session, user, "system.backup.manage")
    if key not in SETTING_KEYS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy cài đặt")
    effective_value = dict(payload.value)
    if key == "max_concurrent_jobs":
        value = effective_value.get("value")
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 20:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Giới hạn phải từ 1 đến 20")
    if key == "backup_retention":
        value = effective_value.get("value")
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 100:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Lưu giữ từ 1 đến 100 bản")
    if key == "backup_schedule":
        weekday, hour, minute = (
            effective_value.get(name) for name in ("weekday", "hour", "minute")
        )
        if any(
            not isinstance(v, int) or isinstance(v, bool) for v in (weekday, hour, minute)
        ) or not (-1 <= weekday <= 6 and 0 <= hour <= 23 and 0 <= minute <= 59):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Lịch sao lưu không hợp lệ")
        effective_value = {"weekday": weekday, "hour": hour, "minute": minute}
    if key == "desktop_agent_root":
        raw_path = effective_value.get("path")
        if not isinstance(raw_path, str):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Thiếu đường dẫn 'path' cho thư mục sandbox."
            )
        try:
            normalized = validate_sandbox_root(raw_path)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        effective_value = {"path": normalized}
    row = await session.get(SystemSetting, key)
    before = row.value if row else None
    if row is None:
        row = SystemSetting(key=key, value=effective_value, updated_by=user.id)
        session.add(row)
    else:
        row.value = effective_value
        row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="system_setting_changed",
        object_type="system_setting",
        object_id=key,
        metadata={"before": before, "after": effective_value},
        ip_or_channel="dashboard",
    )
    await session.commit()
    response: dict[str, Any] = {"key": key, "value": row.value}
    if key == "desktop_agent_root":
        response["applied_to_desktop_agent"] = await _push_desktop_sandbox_root(
            effective_value["path"]
        )
    return response


@router.get("/backups/restore-drill")
async def restore_drill_status(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Result of the latest automatic restore test of a backup."""
    await require_permission(session, user, "system.backup.manage")
    setting = await session.get(SystemSetting, "backup_restore_drill")
    await session.commit()
    value = setting.value if setting and isinstance(setting.value, dict) else {}
    keys = ("last_at", "ok", "ok_at", "error_code", "backup_file", "employees", "audit_rows")
    return {key: value.get(key) for key in keys}


@router.get("/backups")
async def list_backups(
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    await require_permission(session, user, "system.backup.manage")
    rows = list(
        (
            await session.scalars(
                select(BackupRun).order_by(BackupRun.started_at.desc()).limit(limit)
            )
        ).all()
    )
    await session.commit()
    return [
        {
            "id": str(row.id),
            "status": row.status,
            "size_bytes": row.size_bytes,
            "checksum": row.checksum,
            "error_code": row.error_code,
            "started_at": row.started_at,
            "finished_at": row.finished_at,
        }
        for row in rows
    ]


@router.post("/backups/run", status_code=status.HTTP_202_ACCEPTED)
async def request_backup(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, str]:
    await require_permission(session, user, "system.backup.manage")
    run = BackupRun(status="queued")
    session.add(run)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="backup_requested",
        object_type="backup_run",
        object_id=str(run.id),
        metadata={},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"id": str(run.id), "status": run.status}
