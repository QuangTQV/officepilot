from __future__ import annotations

import base64
import hashlib
import re
import struct
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any, Literal
from zipfile import BadZipFile, ZipFile

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.agent_runtime.hr_tools import TOOL_PERMISSIONS, TOOLS
from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import Role, User
from apps.core.app.models.operations import SystemSetting
from apps.core.app.models.tool_config import BrowserDomainGuide, ToolReferenceDocument
from apps.core.app.security.crypto import EncryptionError, decrypt_field, encrypt_field
from apps.core.app.services.audit import append_audit
from apps.core.app.services.tool_catalog import build_catalog
from apps.core.app.services.tool_configuration import (
    GMAIL_WATCHER_CONFIG_KEY,
    LEAVE_AUTO_APPROVAL_KEY,
    LEAVE_CALENDAR_KEY,
    LEAVE_CHAT_KEY,
    MAX_LEAVE_AUTO_APPROVAL_DAYS,
    get_gmail_watcher_config,
    get_leave_auto_approval_config,
    get_leave_calendar_config,
    get_leave_chat_config,
)

router = APIRouter(prefix="/tool-config", tags=["tool configuration"])
MAX_REFERENCE_BYTES = 10_000_000
MAX_REFERENCE_CHARS = 100_000
MAX_BROWSER_GUIDE_IMAGE_BYTES = 4_000_000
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
    # "browser": read and reply through the HR person's signed-in Chrome (owner decision).
    backend: Literal["api", "browser"] = "api"
    browser_account: str = Field(
        default="", max_length=254, pattern=r"^$|^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"
    )
    send_enabled: bool = False


class LeaveChatConfigUpdate(BaseModel):
    mode: Literal["email_guide", "submit"] = "email_guide"
    email_to: str = Field(
        default="", max_length=254, pattern=r"^$|^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"
    )
    extra_note: str = Field(default="", max_length=300)


class LeaveCalendarUpdate(BaseModel):
    working_days: list[int] = Field(min_length=1, max_length=7)
    holidays: list[str] = Field(default_factory=list, max_length=500)


class BrowserDomainGuideCreate(BaseModel):
    domain: str = Field(min_length=1, max_length=253)
    instructions: str = Field(min_length=1, max_length=12_000)


class BrowserDomainGuideUpdate(BaseModel):
    instructions: str = Field(min_length=1, max_length=12_000)


WORKFLOW_REGISTRY_KEY = "admin_workflow_registry"
WORKFLOW_ALLOWED_TOOLS = {
    "search_employees",
    "get_employee_profile",
    "get_contract_info",
    "get_salary_info",
    "list_leave_requests",
    "get_leave_balance",
    "search_knowledge",
    "search_wiki",
    "read_wiki_page",
    "fs_search",
    "fs_read",
    "office_read",
    "browser_read",
}


class WorkflowDefinitionInput(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{1,59}$")
    name: str = Field(min_length=2, max_length=120)
    purpose: str = Field(min_length=10, max_length=1000)
    instructions: str = Field(min_length=10, max_length=5000)
    examples: list[str] = Field(min_length=1, max_length=20)
    required_inputs: list[str] = Field(default_factory=list, max_length=20)
    steps: list[str] = Field(min_length=1, max_length=10)
    business_rules: list[str] = Field(default_factory=list, max_length=20)
    expected_output: str = Field(min_length=5, max_length=1000)
    enabled: bool = False

    @model_validator(mode="after")
    def validate_workflow(self) -> WorkflowDefinitionInput:
        if len(set(self.steps)) != len(self.steps):
            raise ValueError("Các bước workflow không được trùng")
        invalid_steps = set(self.steps) - WORKFLOW_ALLOWED_TOOLS
        if invalid_steps:
            raise ValueError("Workflow chỉ được dùng tool tra cứu đã đăng ký")
        if any(not value.strip() or len(value) > 240 for value in self.examples):
            raise ValueError("Câu ví dụ phải có nội dung và tối đa 240 ký tự")
        if any(not re.fullmatch(r"[a-z][a-z0-9_]{1,59}", value) for value in self.required_inputs):
            raise ValueError("Tên thông tin bắt buộc phải dùng snake_case")
        if any(not value.strip() or len(value) > 500 for value in self.business_rules):
            raise ValueError("Mỗi quy tắc cần có nội dung, tối đa 500 ký tự")
        return self


class WorkflowRegistryUpdate(BaseModel):
    workflows: list[WorkflowDefinitionInput] = Field(max_length=50)

    @model_validator(mode="after")
    def unique_codes(self) -> WorkflowRegistryUpdate:
        codes = [workflow.code for workflow in self.workflows]
        if len(codes) != len(set(codes)):
            raise ValueError("Mã workflow không được trùng")
        return self


def _normalize_browser_domain(value: str) -> str:
    domain = value.strip().rstrip(".").casefold()
    pattern = re.compile(
        r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)"
        r"(?:\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?))*$"
    )
    if not pattern.fullmatch(domain):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Chỉ nhập hostname chính xác, không nhập URL hoặc wildcard",
        )
    return domain


def _validate_browser_guide_image(raw: bytes, content_type: str | None) -> None:
    if len(raw) > MAX_BROWSER_GUIDE_IMAGE_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Ảnh vượt quá 4 MB")
    if (
        content_type != "image/png"
        or len(raw) < 24
        or raw[:8] != b"\x89PNG\r\n\x1a\n"
        or raw[12:16] != b"IHDR"
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Chỉ nhận ảnh PNG hợp lệ")
    width, height = struct.unpack(">II", raw[16:24])
    if not width or not height or width > 10_000 or height > 10_000 or width * height > 25_000_000:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Kích thước ảnh vượt giới hạn")


def _browser_guide_summary(row: BrowserDomainGuide) -> dict[str, Any]:
    return {
        "domain": row.domain,
        "instructions": decrypt_field(
            row.instructions_enc, get_settings().field_encryption_key.get_secret_value()
        ),
        "has_image": row.image_enc is not None,
        "image_sha256": row.image_sha256,
        "image_bytes": row.image_bytes,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


async def _require_superadmin(session: AsyncSession, user: User, permission: str) -> None:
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
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "File cần dùng mã hóa UTF-8"
            ) from exc
    elif extension == ".docx":
        try:
            with ZipFile(BytesIO(raw)) as archive:
                members = archive.infolist()
                if len(members) > 2000 or sum(item.file_size for item in members) > 50_000_000:
                    raise HTTPException(
                        status.HTTP_413_CONTENT_TOO_LARGE, "DOCX giải nén vượt giới hạn"
                    )
        except BadZipFile as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "File DOCX không hợp lệ"
            ) from exc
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
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Không thể đọc DOCX"
            ) from exc
    elif extension == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(BytesIO(raw), strict=True)
            if reader.is_encrypted or len(reader.pages) > 100:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, "PDF mã hóa hoặc vượt 100 trang"
                )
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
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, "Văn bản trích xuất vượt 100.000 ký tự"
        )
    return text


@router.get("/leave-auto-approval")
async def get_leave_auto_approval(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.backup.manage")
    return await get_leave_auto_approval_config(session)


@router.get("/gmail")
async def get_gmail_config(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    return await get_gmail_watcher_config(session)


@router.put("/gmail")
async def set_gmail_config(
    payload: GmailWatcherConfigUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    row = await session.get(SystemSetting, GMAIL_WATCHER_CONFIG_KEY)
    value = payload.model_dump()
    if row is None:
        session.add(SystemSetting(key=GMAIL_WATCHER_CONFIG_KEY, value=value, updated_by=user.id))
    else:
        row.value = value
        row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="gmail_watcher_config_changed",
        object_type="system_setting",
        object_id=GMAIL_WATCHER_CONFIG_KEY,
        metadata=value,
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {**value, "source": "database"}


@router.get("/leave-chat")
async def get_leave_chat(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    return await get_leave_chat_config(session)


@router.put("/leave-chat")
async def set_leave_chat(
    payload: LeaveChatConfigUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    value = payload.model_dump()
    value["extra_note"] = " ".join(value["extra_note"].split())
    row = await session.get(SystemSetting, LEAVE_CHAT_KEY)
    if row is None:
        session.add(SystemSetting(key=LEAVE_CHAT_KEY, value=value, updated_by=user.id))
    else:
        row.value = value
        row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="leave_chat_config_changed",
        object_type="system_setting",
        object_id=LEAVE_CHAT_KEY,
        metadata={"mode": value["mode"], "email_to_set": bool(value["email_to"])},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {**value, "source": "database"}


@router.get("/leave-calendar")
async def get_leave_calendar(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    return await get_leave_calendar_config(session, include_events=False)


@router.put("/leave-calendar")
async def set_leave_calendar(
    payload: LeaveCalendarUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    if any(day < 0 or day > 6 for day in payload.working_days) or len(
        set(payload.working_days)
    ) != len(payload.working_days):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Ngày làm việc phải là lựa chọn duy nhất từ thứ Hai đến Chủ nhật",
        )
    from datetime import date

    try:
        holidays = sorted({date.fromisoformat(value).isoformat() for value in payload.holidays})
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Ngày lễ cần theo định dạng YYYY-MM-DD"
        ) from exc
    value = {"working_days": sorted(payload.working_days), "holidays": holidays}
    row = await session.get(SystemSetting, LEAVE_CALENDAR_KEY)
    if row is None:
        session.add(SystemSetting(key=LEAVE_CALENDAR_KEY, value=value, updated_by=user.id))
    else:
        row.value = value
        row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="leave_calendar_changed",
        object_type="system_setting",
        object_id=LEAVE_CALENDAR_KEY,
        metadata={"working_days": value["working_days"], "holiday_count": len(holidays)},
        ip_or_channel="dashboard",
    )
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
                select(
                    ToolReferenceDocument.tool_name, func.count(ToolReferenceDocument.id)
                ).group_by(ToolReferenceDocument.tool_name)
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


@router.get("/catalog")
async def tool_catalog(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, Any]:
    """Read-only list of every assistant tool with its permission, roles and usage."""
    await _require_superadmin(session, user, "system.llm.manage")
    return await build_catalog(session)


@router.get("/workflows")
async def get_workflow_registry(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    row = await session.get(SystemSetting, WORKFLOW_REGISTRY_KEY)
    registry = row.value if row and isinstance(row.value, dict) else {}
    tool_map = {tool.name: tool for tool in TOOLS}
    return {
        "workflows": registry.get("workflows", []),
        "history": registry.get("history", {}),
        "available_steps": [
            {
                "name": name,
                "description": tool_map[name].description,
                "permission": TOOL_PERMISSIONS.get(name, ""),
            }
            for name in sorted(WORKFLOW_ALLOWED_TOOLS)
            if name in tool_map
        ],
    }


@router.put("/workflows")
async def update_workflow_registry(
    payload: WorkflowRegistryUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    row = await session.get(SystemSetting, WORKFLOW_REGISTRY_KEY)
    existing = row.value if row and isinstance(row.value, dict) else {}
    old_by_code = {
        item.get("code"): item
        for item in existing.get("workflows", [])
        if isinstance(item, dict) and isinstance(item.get("code"), str)
    }
    history = dict(existing.get("history", {}))
    saved: list[dict[str, Any]] = []
    for workflow in payload.workflows:
        definition = workflow.model_dump()
        old = old_by_code.get(workflow.code)
        old_definition = {key: old.get(key) for key in definition} if old else None
        if old and old_definition == definition:
            version = int(old.get("version", 1))
        else:
            version = int(old.get("version", 0)) + 1 if old else 1
            versions = list(history.get(workflow.code, []))
            if old:
                versions.append({"version": old.get("version", 1), "definition": old})
            history[workflow.code] = versions[-20:]
        saved.append({**definition, "version": version})
    value = {"workflows": saved, "history": history}
    if row is None:
        row = SystemSetting(key=WORKFLOW_REGISTRY_KEY, value=value, updated_by=user.id)
        session.add(row)
    else:
        row.value = value
        row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="workflow_registry_changed",
        object_type="system_setting",
        object_id=WORKFLOW_REGISTRY_KEY,
        metadata={
            "workflows": [
                {
                    "code": item["code"],
                    "version": item["version"],
                    "enabled": item["enabled"],
                }
                for item in saved
            ]
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"workflows": saved, "history": history}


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
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa mã hóa tài liệu"
        ) from exc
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
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Không tìm thấy tài liệu tham chiếu"
        ) from exc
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


@router.get("/browser-guides")
async def list_browser_guides(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    await _require_superadmin(session, user, "system.llm.manage")
    rows = list(
        (
            await session.scalars(select(BrowserDomainGuide).order_by(BrowserDomainGuide.domain))
        ).all()
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="browser_domain_guides_listed",
        object_type="browser_domain_guide",
        metadata={"count": len(rows)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return [_browser_guide_summary(row) for row in rows]


@router.post("/browser-guides", status_code=status.HTTP_201_CREATED)
async def create_browser_guide(
    payload: BrowserDomainGuideCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    domain = _normalize_browser_domain(payload.domain)
    if await session.scalar(
        select(BrowserDomainGuide.id).where(BrowserDomainGuide.domain == domain)
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Domain này đã có hướng dẫn")
    key = get_settings().field_encryption_key.get_secret_value()
    try:
        encrypted = encrypt_field(payload.instructions.strip(), key)
    except EncryptionError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa mã hóa hướng dẫn"
        ) from exc
    row = BrowserDomainGuide(
        domain=domain,
        instructions_enc=encrypted,
        created_by=user.id,
        updated_by=user.id,
    )
    session.add(row)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="browser_domain_guide_created",
        object_type="browser_domain_guide",
        object_id=str(row.id),
        metadata={
            "domain": domain,
            "instructions_sha256": hashlib.sha256(
                payload.instructions.strip().encode()
            ).hexdigest(),
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _browser_guide_summary(row)


@router.put("/browser-guides/{domain}")
async def update_browser_guide(
    domain: str,
    payload: BrowserDomainGuideUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    normalized = _normalize_browser_domain(domain)
    row = await session.scalar(
        select(BrowserDomainGuide).where(BrowserDomainGuide.domain == normalized)
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hướng dẫn domain")
    try:
        row.instructions_enc = encrypt_field(
            payload.instructions.strip(), get_settings().field_encryption_key.get_secret_value()
        )
    except EncryptionError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa mã hóa hướng dẫn"
        ) from exc
    row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="browser_domain_guide_updated",
        object_type="browser_domain_guide",
        object_id=str(row.id),
        metadata={
            "domain": normalized,
            "instructions_sha256": hashlib.sha256(
                payload.instructions.strip().encode()
            ).hexdigest(),
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _browser_guide_summary(row)


@router.put("/browser-guides/{domain}/image")
async def upload_browser_guide_image(
    domain: str,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_superadmin(session, user, "system.llm.manage")
    normalized = _normalize_browser_domain(domain)
    row = await session.scalar(
        select(BrowserDomainGuide).where(BrowserDomainGuide.domain == normalized)
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Hãy lưu hướng dẫn domain trước khi tải ảnh")
    raw = await file.read(MAX_BROWSER_GUIDE_IMAGE_BYTES + 1)
    _validate_browser_guide_image(raw, file.content_type)
    digest = hashlib.sha256(raw).hexdigest()
    try:
        row.image_enc = encrypt_field(
            base64.b64encode(raw).decode("ascii"),
            get_settings().field_encryption_key.get_secret_value(),
        )
    except EncryptionError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa mã hóa ảnh"
        ) from exc
    row.image_sha256 = digest
    row.image_bytes = len(raw)
    row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="browser_domain_guide_image_uploaded",
        object_type="browser_domain_guide",
        object_id=str(row.id),
        metadata={
            "domain": normalized,
            "sha256": digest,
            "bytes": len(raw),
            "media_type": "image/png",
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _browser_guide_summary(row)


@router.get("/browser-guides/{domain}/image")
async def get_browser_guide_image(
    domain: str,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    await _require_superadmin(session, user, "system.llm.manage")
    normalized = _normalize_browser_domain(domain)
    row = await session.scalar(
        select(BrowserDomainGuide).where(BrowserDomainGuide.domain == normalized)
    )
    if row is None or row.image_enc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy ảnh hướng dẫn")
    key = get_settings().field_encryption_key.get_secret_value()
    raw = base64.b64decode(decrypt_field(row.image_enc, key), validate=True)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="browser_domain_guide_image_viewed",
        object_type="browser_domain_guide",
        object_id=str(row.id),
        metadata={"domain": normalized, "sha256": row.image_sha256},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return Response(raw, media_type="image/png", headers={"Cache-Control": "private, no-store"})


@router.delete("/browser-guides/{domain}/image", status_code=status.HTTP_204_NO_CONTENT)
async def delete_browser_guide_image(
    domain: str,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    await _require_superadmin(session, user, "system.llm.manage")
    normalized = _normalize_browser_domain(domain)
    row = await session.scalar(
        select(BrowserDomainGuide).where(BrowserDomainGuide.domain == normalized)
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hướng dẫn domain")
    row.image_enc = None
    row.image_sha256 = None
    row.image_bytes = None
    row.updated_by = user.id
    await append_audit(
        session,
        actor_user_id=user.id,
        action="browser_domain_guide_image_deleted",
        object_type="browser_domain_guide",
        object_id=str(row.id),
        metadata={"domain": normalized},
        ip_or_channel="dashboard",
    )
    await session.commit()


@router.delete("/browser-guides/{domain}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_browser_guide(
    domain: str,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    await _require_superadmin(session, user, "system.llm.manage")
    normalized = _normalize_browser_domain(domain)
    row = await session.scalar(
        select(BrowserDomainGuide).where(BrowserDomainGuide.domain == normalized)
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hướng dẫn domain")
    await append_audit(
        session,
        actor_user_id=user.id,
        action="browser_domain_guide_deleted",
        object_type="browser_domain_guide",
        object_id=str(row.id),
        metadata={"domain": normalized},
        ip_or_channel="dashboard",
    )
    await session.delete(row)
    await session.commit()
