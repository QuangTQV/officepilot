from __future__ import annotations

import hashlib
import re
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agent_runtime.hr_tools import TOOL_PERMISSIONS, TOOLS
from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import Role, User
from apps.core.app.models.operations import SystemSetting
from apps.core.app.models.tool_config import ToolReferenceDocument
from apps.core.app.security.crypto import EncryptionError, encrypt_field
from apps.core.app.services.audit import append_audit
from apps.core.app.services.tool_configuration import (
    LEAVE_AUTO_APPROVAL_KEY,
    MAX_LEAVE_AUTO_APPROVAL_DAYS,
    GMAIL_WATCHER_CONFIG_KEY,
    get_gmail_watcher_config,
    LEAVE_CALENDAR_KEY,
    get_leave_calendar_config,
    get_leave_auto_approval_config,
)

router = APIRouter(prefix="/tool-config", tags=["tool configuration"])
MAX_REFERENCE_BYTES = 10_000_000
MAX_REFERENCE_CHARS = 100_000
REFERENCE_TOOL_NAMES = {tool.name for tool in TOOLS if tool.name != "search_tool_references"}


class LeaveAutoApprovalUpdate(BaseModel):
    enabled: bool
    max_days: int = Field(ge=0, le=MAX_LEAVE_AUTO_APPROVAL_DAYS)

    @model_validator(mode="after")
    def validate_enabled_days(self) -> LeaveAutoApprovalUpdate:
        if self.enabled and self.max_days < 1:
            raise ValueError("Khi bật tự động xử lý, số ngày tối đa phải từ 1 trở lên")
        return self


class GmailWatcherConfigUpdate(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    mailbox: str = Field(min_length=1, max_length=320)
    poll_seconds: int = Field(ge=30, le=3600)


class LeaveCalendarUpdate(BaseModel):
    working_days: list[int] = Field(min_length=1, max_length=7)
    holidays: list[str] = Field(default_factory=list, max_length=500)


async def _require_superadmin(
    session: AsyncSession, user: User, permission: str
) -> None:
    await require_permission(session, user, permission)
    role_code = await session.scalar(select(Role.code).where(Role.id == user.role_id))
    if role_code != "superadmin":
        await append_audit(
            session,
            actor_user_id=user.id,
            action="authorization_denied",
            object_type="tool_configuration",
            metadata={"required_role": "superadmin", "permission": permission},
            ip_or_channel="dashboard",
        )
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Chỉ Superadmin được cấu hình AI và tool")


def _safe_source_name(filename: str | None) -> str:
    raw = (filename or "").replace("\\", "/")
    name = Path(raw).name.strip()
    if not name or len(name) > 240 or name in {".", ".."}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Tên file không hợp lệ")
    return name


def _extract_reference_text(raw: bytes, filename: str) -> str:
    extension = Path(filename).suffix.casefold()
    if extension in {".txt", ".md"}:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "File cần dùng mã hóa UTF-8") from exc
    elif extension == ".docx":
        try:
            with ZipFile(BytesIO(raw)) as archive:
                members = archive.infolist()
                if len(members) > 2000 or sum(item.file_size for item in members) > 50_000_000:
                    raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "DOCX giải nén vượt giới hạn")
        except BadZipFile as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "File DOCX không hợp lệ") from exc
        try:
            from docx import Document as WordDocument

            document = WordDocument(BytesIO(raw))
            pieces = [paragraph.text for paragraph in document.paragraphs]
            for table in document.tables:
                pieces.extend(" | ".join(cell.text for cell in row.cells) for row in table.rows)
            for section in document.sections:
                pieces.extend(p.text for p in section.header.paragraphs)
                pieces.extend(p.text for p in section.footer.paragraphs)
            text = "\n".join(pieces)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Không thể đọc DOCX") from exc
    elif extension == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(BytesIO(raw), strict=True)
            if reader.is_encrypted or len(reader.pages) > 100:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "PDF mã hóa hoặc vượt 100 trang")
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Không thể đọc PDF") from exc
    else:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "Chỉ nhận file TXT, Markdown, DOCX hoặc PDF",
        )
    text = re.sub(r"\x00", "", text).strip()
    if not text:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Không trích xuất được văn bản")
    if len(text) > MAX_REFERENCE_CHARS:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Văn bản trích xuất vượt 100.000 ký tự")
    return text


@router.get("/leave-auto-approval")
async def get_leave_auto_approval(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.backup.manage")
    return await get_leave_auto_approval_config(session)


@router.get("/gmail")
async def get_gmail_config(session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    return await get_gmail_watcher_config(session)


@router.put("/gmail")
async def set_gmail_config(payload: GmailWatcherConfigUpdate, session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    row = await session.get(SystemSetting, GMAIL_WATCHER_CONFIG_KEY)
    value = payload.model_dump()
    if row is None:
        session.add(SystemSetting(key=GMAIL_WATCHER_CONFIG_KEY, value=value, updated_by=user.id))
    else:
        row.value = value
        row.updated_by = user.id
    await append_audit(session, actor_user_id=user.id, action="gmail_watcher_config_changed", object_type="system_setting", object_id=GMAIL_WATCHER_CONFIG_KEY, metadata=value, ip_or_channel="dashboard")
    await session.commit()
    return {**value, "source": "database"}


@router.get("/leave-calendar")
async def get_leave_calendar(session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    return await get_leave_calendar_config(session)


@router.put("/leave-calendar")
async def set_leave_calendar(payload: LeaveCalendarUpdate, session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    if any(day < 0 or day > 6 for day in payload.working_days) or len(set(payload.working_days)) != len(payload.working_days):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Ngày làm việc phải là lựa chọn duy nhất từ thứ Hai đến Chủ nhật")
    from datetime import date
    try:
        holidays = sorted({date.fromisoformat(value).isoformat() for value in payload.holidays})
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Ngày lễ cần theo định dạng YYYY-MM-DD") from exc
    value = {"working_days": sorted(payload.working_days), "holidays": holidays}
    row = await session.get(SystemSetting, LEAVE_CALENDAR_KEY)
    if row is None:
        session.add(SystemSetting(key=LEAVE_CALENDAR_KEY, value=value, updated_by=user.id))
    else:
        row.value = value
        row.updated_by = user.id
    await append_audit(session, actor_user_id=user.id, action="leave_calendar_changed", object_type="system_setting", object_id=LEAVE_CALENDAR_KEY, metadata={"working_days": value["working_days"], "holiday_count": len(holidays)}, ip_or_channel="dashboard")
    await session.commit()
    return {**value, "source": "database"}


@router.put("/leave-auto-approval")
async def set_leave_auto_approval(
    payload: LeaveAutoApprovalUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.backup.manage")
    row = await session.get(SystemSetting, LEAVE_AUTO_APPROVAL_KEY)
    before = row.value if row else None
    value = {"enabled": payload.enabled, "max_days": payload.max_days}
    if row is None:
        row = SystemSetting(key=LEAVE_AUTO_APPROVAL_KEY, value=value, updated_by=user.id)
        session.add(row)
    else:
        row.value = value
        row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="leave_auto_approval_config_changed",
        object_type="system_setting",
        object_id=LEAVE_AUTO_APPROVAL_KEY,
        metadata={"before": before, "after": value},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {**value, "source": "database"}


@router.get("/tools")
async def list_configurable_tools(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict[str, Any]]:
    await _require_superadmin(session, user, "system.llm.manage")
    counts = dict(
        (
            await session.execute(
                select(ToolReferenceDocument.tool_name, func.count(ToolReferenceDocument.id))
                .group_by(ToolReferenceDocument.tool_name)
            )
        ).all()
    )
    return [
        {
            "name": tool.name,
            "description": tool.description,
            "permission": TOOL_PERMISSIONS.get(tool.name, ""),
            "reference_count": int(counts.get(tool.name, 0)),
        }
        for tool in TOOLS
        if tool.name in REFERENCE_TOOL_NAMES
    ]


@router.get("/references")
async def list_tool_references(
    tool_name: str | None = Query(default=None, max_length=100),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    await _require_superadmin(session, user, "system.llm.manage")
    query = select(ToolReferenceDocument).order_by(
        ToolReferenceDocument.tool_name, ToolReferenceDocument.created_at.desc()
    )
    if tool_name:
        if tool_name not in REFERENCE_TOOL_NAMES:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tool")
        query = query.where(ToolReferenceDocument.tool_name == tool_name)
    rows = list((await session.scalars(query.limit(500))).all())
    await append_audit(
        session,
        actor_user_id=user.id,
        action="tool_references_listed",
        object_type="tool_reference_document",
        metadata={"tool_name": tool_name, "count": len(rows)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return [
        {
            "id": str(row.id),
            "tool_name": row.tool_name,
            "title": row.title,
            "source_name": row.source_name,
            "sha256": row.content_sha256,
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.post("/references", status_code=status.HTTP_201_CREATED)
async def upload_tool_reference(
    tool_name: str = Form(..., min_length=1, max_length=100),
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    if tool_name not in REFERENCE_TOOL_NAMES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tool")
    source_name = _safe_source_name(file.filename)
    raw = await file.read(MAX_REFERENCE_BYTES + 1)
    if len(raw) > MAX_REFERENCE_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "File vượt quá 10 MB")
    text = _extract_reference_text(raw, source_name)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    duplicate = await session.scalar(
        select(ToolReferenceDocument.id).where(
            ToolReferenceDocument.tool_name == tool_name,
            ToolReferenceDocument.content_sha256 == digest,
        )
    )
    if duplicate is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Tool này đã có tài liệu cùng nội dung")
    encryption_key = get_settings().field_encryption_key.get_secret_value()
    try:
        content_enc = encrypt_field(text, encryption_key)
    except EncryptionError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa mã hóa tài liệu") from exc
    row = ToolReferenceDocument(
        tool_name=tool_name,
        title=source_name,
        source_name=source_name,
        content_sha256=digest,
        content_enc=content_enc,
        created_by=user.id,
    )
    session.add(row)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="tool_reference_uploaded",
        object_type="tool_reference_document",
        object_id=str(row.id),
        metadata={"tool_name": tool_name, "sha256": digest, "characters": len(text)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "id": str(row.id),
        "tool_name": row.tool_name,
        "title": row.title,
        "source_name": row.source_name,
        "sha256": row.content_sha256,
        "created_at": row.created_at,
    }


@router.delete("/references/{reference_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tool_reference(
    reference_id: str,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    await _require_superadmin(session, user, "system.llm.manage")
    try:
        row_id = uuid.UUID(reference_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài liệu tham chiếu") from exc
    row = await session.get(ToolReferenceDocument, row_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài liệu tham chiếu")
    await append_audit(
        session,
        actor_user_id=user.id,
        action="tool_reference_deleted",
        object_type="tool_reference_document",
        object_id=str(row.id),
        metadata={"tool_name": row.tool_name, "sha256": row.content_sha256},
        ip_or_channel="dashboard",
    )
    await session.delete(row)
    await session.commit()
