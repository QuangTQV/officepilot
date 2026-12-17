from __future__ import annotations

import base64
import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.configured_data_tool import ConfiguredDataTool
from apps.core.app.models.hr import Role, User
from apps.core.app.models.structured_data import StructuredDataset
from apps.core.app.rbac.authorize import authorize
from apps.core.app.schemas.jobs import Platform
from apps.core.app.security.crypto import decrypt_field, encrypt_field
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.services.audit import append_audit
from apps.core.app.services.llm_runtime import create_llm_gateway
from packages.file_reader import FileReadError, inspect_tables, load_table, query_table
from packages.llm_gateway.structured import structured

router = APIRouter(prefix="/structured-data", tags=["structured data"])
MAX_UPLOAD_BYTES = 20_000_000
MAX_REFERENCE_CHARS = 30_000


class SheetConfig(BaseModel):
    sheet: str = Field(min_length=1, max_length=200)
    role: Literal["table", "reference", "ignore"]
    header_row: int | None = Field(default=None, ge=1, le=50)


class InternalIdentity(BaseModel):
    platform: Platform
    telegram_user_id: int | None = Field(default=None, gt=0)
    discord_user_id: int | None = Field(default=None, gt=0)

    @property
    def platform_user_id(self) -> int | None:
        return self.telegram_user_id if self.platform == "telegram" else self.discord_user_id


class StructuredCatalogRequest(InternalIdentity):
    pass


class StructuredQueryRequest(InternalIdentity):
    dataset_id: uuid.UUID
    sheet: str = Field(min_length=1, max_length=200)
    spec: dict[str, Any] = Field(default_factory=dict)


class ToolQueryRequest(InternalIdentity):
    tool_name: str = Field(pattern=r"^data_[a-z][a-z0-9_]{1,58}$")
    spec: dict[str, Any] = Field(default_factory=dict)


class DataToolCreate(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,58}$")
    description: str = Field(min_length=10, max_length=1000)


class AliasPair(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_]{0,79}$")
    source_column: str = Field(min_length=1, max_length=200)


class AliasSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    aliases: list[AliasPair] = Field(max_length=100)


class ToolActivationRequest(BaseModel):
    enabled: bool


class StructuredReviewRequest(BaseModel):
    status: Literal["active", "disputed", "superseded"]


def _inspect(raw: bytes, filename: str) -> list[dict[str, Any]]:
    suffix = filename.rsplit(".", 1)[-1].casefold() if "." in filename else ""
    if suffix not in {"xlsx", "csv"}:
        raise HTTPException(415, "Dữ liệu có cấu trúc hiện nhận XLSX hoặc CSV")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File vượt quá giới hạn 20 MB")
    try:
        return inspect_tables(raw, filename)
    except FileReadError as exc:
        raise HTTPException(422, str(exc)) from exc


def _key() -> str:
    return get_settings().field_encryption_key.get_secret_value()


def _dataset_public(row: StructuredDataset) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "title": row.title,
        "source_name": row.source_name,
        "file_kind": row.file_kind,
        "status": row.status,
        "sheets": row.schema_json.get("sheets", []),
        "created_at": row.created_at.isoformat(),
        "tool_id": str(row.tool_id) if row.tool_id else None,
    }


async def _require_data_tool_admin(session: AsyncSession, user: User) -> None:
    await require_permission(session, user, "system.llm.manage")
    role_code = await session.scalar(select(Role.code).where(Role.id == user.role_id))
    if role_code != "superadmin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Chỉ Superadmin được cấu hình data tool")


def _data_tool_public(row: ConfiguredDataTool, dataset: StructuredDataset | None) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "tool_name": f"data_{row.name}",
        "description": row.description,
        "enabled": row.enabled,
        "aliases": row.aliases_json,
        "dataset": _dataset_public(dataset) if dataset else None,
    }


async def _internal_user(
    payload: InternalIdentity,
    token: str | None,
    session: AsyncSession,
) -> User:
    if not internal_token_matches(token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Gateway không được xác thực")
    platform_user_id = payload.platform_user_id
    if platform_user_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Thiếu định danh nền tảng")
    field = f"{payload.platform}_user_id"
    user = await session.scalar(select(User).where(getattr(User, field) == platform_user_id))
    if user is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản chưa được liên kết")
    decision = await authorize(
        session, user, "structured_data.read", channel=f"{payload.platform}_gateway"
    )
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền đọc dữ liệu bảng")
    return user


@router.post("/preview")
async def preview_structured_dataset(
    file: UploadFile = File(...),  # noqa: B008
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await require_permission(session, user, "docs.upload")
    filename = (file.filename or "").strip()
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    sheets = _inspect(raw, filename)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="structured_dataset_previewed",
        object_type="structured_dataset_upload",
        metadata={"file_kind": filename.rsplit(".", 1)[-1].casefold(), "sheet_count": len(sheets)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"filename": filename, "sheets": sheets}


@router.post("/tools", status_code=201)
async def create_data_tool(
    payload: DataToolCreate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _require_data_tool_admin(session, user)
    existing = await session.scalar(
        select(ConfiguredDataTool).where(ConfiguredDataTool.name == payload.name)
    )
    if existing:
        raise HTTPException(status.HTTP_409_CONFLICT, "Tên tool đã được dùng")
    row = ConfiguredDataTool(
        name=payload.name,
        description=payload.description.strip(),
        aliases_json={},
        enabled=False,
        created_by=user.id,
        updated_by=user.id,
    )
    session.add(row)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="configured_data_tool_created",
        object_type="configured_data_tool",
        object_id=str(row.id),
        metadata={"tool_name": f"data_{row.name}"},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _data_tool_public(row, None)


@router.get("/tools")
async def list_data_tools(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    await _require_data_tool_admin(session, user)
    tools = list(
        (await session.scalars(select(ConfiguredDataTool).order_by(ConfiguredDataTool.name))).all()
    )
    result = []
    for tool in tools:
        dataset = await session.scalar(
            select(StructuredDataset).where(StructuredDataset.tool_id == tool.id)
        )
        result.append(_data_tool_public(tool, dataset))
    return result


@router.post("/tools/{tool_id}/mapping-suggestion")
async def suggest_data_tool_mapping(
    tool_id: uuid.UUID,
    sheet: str = Form(..., min_length=1, max_length=200),
    file: UploadFile = File(...),  # noqa: B008
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _require_data_tool_admin(session, user)
    tool = await session.get(ConfiguredDataTool, tool_id)
    if tool is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tool")
    filename = (file.filename or "").strip()
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    inspected = _inspect(raw, filename)
    info = next((item for item in inspected if item["sheet"] == sheet), None)
    if info is None or not info["columns"]:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Sheet chưa có header để map")

    class Suggestion(AliasSuggestion):
        pass

    prompt = (
        "Đề xuất tên alias snake_case dễ hiểu cho từng cột dựa CHỈ trên tên tool, mô tả và header. "
        "Không tạo cột mới, không suy ra quy tắc nghiệp vụ. source_column phải khớp nguyên văn "
        "một header trong danh sách. Có thể giữ alias gần giống tên header.\n"
        f"Tool: {tool.name}\nMô tả: {tool.description}\nSheet: {sheet}\n"
        f"Headers JSON: {json.dumps(info['columns'], ensure_ascii=False)}"
    )
    await session.commit()
    try:
        suggestion = await structured(
            create_llm_gateway(),
            profile="agent_main",
            prompt=prompt,
            schema=Suggestion,
            sensitivity="high",
            max_repairs=1,
        )
    except Exception as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            f"Không lấy được gợi ý mapping ({type(exc).__name__}); có thể nhập mapping thủ công.",
        ) from exc
    pairs = [
        item.model_dump()
        for item in suggestion.aliases
        if item.source_column in info["columns"]
    ]
    await append_audit(
        session,
        actor_user_id=user.id,
        action="configured_data_tool_mapping_suggested",
        object_type="configured_data_tool",
        object_id=str(tool.id),
        metadata={
            "sheet": sheet,
            "column_count": len(info["columns"]),
            "suggestion_count": len(pairs),
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"sheet": sheet, "columns": info["columns"], "suggestions": pairs}


@router.post("", status_code=202)
async def upload_structured_dataset(
    title: str = Form(..., min_length=1, max_length=300),
    sheet_config_json: str = Form(..., max_length=20_000),
    tool_id: uuid.UUID | None = Form(default=None),
    alias_mapping_json: str | None = Form(default=None, max_length=20_000),
    file: UploadFile = File(...),  # noqa: B008
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await require_permission(session, user, "docs.upload")
    data_tool = None
    if tool_id is not None:
        await _require_data_tool_admin(session, user)
        data_tool = await session.get(ConfiguredDataTool, tool_id, with_for_update=True)
        if data_tool is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tool")
    filename = (file.filename or "").strip()
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    inspected = _inspect(raw, filename)
    try:
        requested = [SheetConfig.model_validate(item) for item in json.loads(sheet_config_json)]
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise HTTPException(422, "Cấu hình sheet không hợp lệ") from exc
    requested_by_name = {item.sheet: item for item in requested}
    if len(requested_by_name) != len(requested) or set(requested_by_name) != {
        item["sheet"] for item in inspected
    }:
        raise HTTPException(422, "Cần xác nhận vai trò cho từng sheet đúng như bản xem trước")

    configured_sheets = []
    table_count = 0
    for info in inspected:
        choice = requested_by_name[info["sheet"]]
        header_row = choice.header_row if choice.header_row is not None else info["header_row"]
        columns: list[str] = []
        row_count = info["row_count"]
        if choice.role == "table":
            if header_row is None:
                raise HTTPException(
                    422,
                    f"Sheet “{choice.sheet}” chưa có dòng tiêu đề chắc chắn; hãy chọn lại hoặc "
                    "đánh dấu là tài liệu tham chiếu.",
                )
            try:
                _, columns, rows = load_table(raw, filename, choice.sheet, header_row)
            except FileReadError as exc:
                raise HTTPException(422, str(exc)) from exc
            row_count = len(rows)
            table_count += 1
        configured_sheets.append(
            {
                "sheet": choice.sheet,
                "role": choice.role,
                "header_row": header_row if choice.role == "table" else None,
                "columns": columns,
                "row_count": row_count,
            }
        )
    if not table_count:
        raise HTTPException(422, "Hãy chọn ít nhất một sheet dữ liệu dạng bảng")
    if data_tool is not None:
        tables = [item for item in configured_sheets if item["role"] == "table"]
        if len(tables) != 1:
            raise HTTPException(
                422, "Data tool cần đúng một sheet bảng; sheet khác có thể làm tham chiếu"
            )
        try:
            aliases = json.loads(alias_mapping_json or "{}")
        except json.JSONDecodeError as exc:
            raise HTTPException(422, "Mapping alias không phải JSON hợp lệ") from exc
        if not isinstance(aliases, dict) or not aliases:
            raise HTTPException(422, "Cần xác nhận ít nhất một mapping alias cho tool")
        headers = set(tables[0]["columns"])
        if any(
            not isinstance(alias, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,79}", alias)
            or not isinstance(column, str)
            or column not in headers
            for alias, column in aliases.items()
        ) or len(set(aliases.values())) != len(aliases):
            raise HTTPException(422, "Mapping phải trỏ duy nhất tới header có thật trong sheet")

    digest = hashlib.sha256(raw).hexdigest()
    content_key = (
        hashlib.sha256(f"tool:{data_tool.id}:{digest}".encode()).hexdigest()
        if data_tool is not None
        else digest
    )
    duplicate = await session.scalar(
        select(StructuredDataset).where(StructuredDataset.content_hash == content_key)
    )
    if duplicate is not None:
        if data_tool is not None and duplicate.tool_id != data_tool.id:
            raise HTTPException(409, "File trùng nguồn khác; không thể gắn chéo giữa các tool")
        if data_tool is not None:
            data_tool.aliases_json = aliases
            data_tool.enabled = False
            data_tool.updated_by = user.id
            await append_audit(
                session,
                actor_user_id=user.id,
                action="configured_data_tool_mapping_changed",
                object_type="configured_data_tool",
                object_id=str(data_tool.id),
                metadata={"tool_name": f"data_{data_tool.name}", "source_sha256": digest},
                ip_or_channel="dashboard",
            )
            await session.commit()
        return {"id": str(duplicate.id), "duplicate": True, "status": duplicate.status}
    if data_tool is not None:
        previous = await session.scalar(
            select(StructuredDataset)
            .where(StructuredDataset.tool_id == data_tool.id)
            .with_for_update()
        )
        if previous is not None:
            previous.status = "superseded"
            previous.tool_id = None
            data_tool.enabled = False
            await session.flush()
        data_tool.aliases_json = aliases
        data_tool.updated_by = user.id
    row = StructuredDataset(
        title=title.strip(),
        source_name=filename,
        file_kind=filename.rsplit(".", 1)[-1].casefold(),
        content_hash=content_key,
        content_enc=encrypt_field(base64.b64encode(raw).decode("ascii"), _key()),
        schema_json={"sheets": configured_sheets},
        status="pending",
        uploaded_by=user.id,
        tool_id=data_tool.id if data_tool is not None else None,
    )
    session.add(row)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="structured_dataset_uploaded",
        object_type="structured_dataset",
        object_id=str(row.id),
        metadata={
            "file_kind": row.file_kind,
            "sheet_count": len(configured_sheets),
            "table_count": table_count,
            "tool_name": f"data_{data_tool.name}" if data_tool is not None else None,
            "source_name": filename,
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"id": str(row.id), "duplicate": False, "status": row.status}


@router.get("")
async def list_structured_datasets(
    status_filter: str | None = None,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    await require_permission(session, user, "structured_data.manage")
    query = (
        select(StructuredDataset)
        .where(StructuredDataset.tool_id.is_(None))
        .order_by(StructuredDataset.created_at.desc())
        .limit(100)
    )
    if status_filter:
        query = query.where(StructuredDataset.status == status_filter)
    rows = (await session.scalars(query)).all()
    return [_dataset_public(row) for row in rows]


@router.put("/{dataset_id}/review")
async def review_structured_dataset(
    dataset_id: uuid.UUID,
    payload: StructuredReviewRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await require_permission(session, user, "structured_data.manage")
    row = await session.get(StructuredDataset, dataset_id, with_for_update=True)
    if row is None:
        raise HTTPException(404, "Không tìm thấy dữ liệu bảng")
    if row.tool_id is not None:
        raise HTTPException(409, "Nguồn riêng phải được duyệt thông qua tool đang sở hữu nó")
    row.status = payload.status
    row.reviewed_by = user.id
    row.reviewed_at = datetime.now(UTC)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="structured_dataset_reviewed",
        object_type="structured_dataset",
        object_id=str(row.id),
        metadata={"status": row.status},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"id": str(row.id), "status": row.status}


@router.put("/tools/{tool_id}/enabled")
async def set_data_tool_enabled(
    tool_id: uuid.UUID,
    payload: ToolActivationRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _require_data_tool_admin(session, user)
    row = await session.get(ConfiguredDataTool, tool_id, with_for_update=True)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tool")
    dataset = await session.scalar(
        select(StructuredDataset).where(StructuredDataset.tool_id == row.id)
    )
    if payload.enabled and (dataset is None or not row.aliases_json):
        raise HTTPException(422, "Tool cần mapping admin xác nhận và file nguồn đã gắn")
    row.enabled = payload.enabled
    row.updated_by = user.id
    if payload.enabled and dataset is not None:
        dataset.status = "active"
        dataset.reviewed_by = user.id
        dataset.reviewed_at = datetime.now(UTC)
        await append_audit(
            session,
            actor_user_id=user.id,
            action="structured_dataset_reviewed",
            object_type="structured_dataset",
            object_id=str(dataset.id),
            metadata={"status": "active", "tool_name": f"data_{row.name}"},
            ip_or_channel="dashboard",
        )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="configured_data_tool_enabled" if row.enabled else "configured_data_tool_disabled",
        object_type="configured_data_tool",
        object_id=str(row.id),
        metadata={"tool_name": f"data_{row.name}", "enabled": row.enabled},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _data_tool_public(row, dataset)


@router.post("/catalog")
async def structured_dataset_catalog(
    payload: StructuredCatalogRequest,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    user = await _internal_user(payload, x_internal_token, session)
    rows = (
        await session.scalars(
            select(StructuredDataset)
            .where(StructuredDataset.status == "active", StructuredDataset.tool_id.is_(None))
            .order_by(StructuredDataset.created_at.desc())
            .limit(100)
        )
    ).all()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="structured_dataset_catalog_read",
        object_type="structured_dataset",
        metadata={"count": len(rows)},
        ip_or_channel=f"{payload.platform}_gateway",
    )
    await session.commit()
    return [_dataset_public(row) for row in rows]


@router.post("/query")
async def query_structured_dataset(
    payload: StructuredQueryRequest,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    user = await _internal_user(payload, x_internal_token, session)
    row = await session.scalar(
        select(StructuredDataset).where(
            StructuredDataset.id == payload.dataset_id,
            StructuredDataset.status == "active",
            StructuredDataset.tool_id.is_(None),
        )
    )
    if row is None:
        raise HTTPException(404, "Không tìm thấy dữ liệu bảng đang hoạt động")
    config = next(
        (
            sheet
            for sheet in row.schema_json.get("sheets", [])
            if sheet.get("sheet") == payload.sheet and sheet.get("role") == "table"
        ),
        None,
    )
    if config is None:
        raise HTTPException(422, "Sheet không được cấu hình làm bảng dữ liệu")
    raw = base64.b64decode(decrypt_field(row.content_enc, _key()), validate=True)
    try:
        _, headers, rows = load_table(
            raw, row.source_name, sheet=payload.sheet, header_row=config["header_row"]
        )
        result = query_table(headers, rows, payload.spec)
    except FileReadError as exc:
        raise HTTPException(422, str(exc)) from exc

    references = []
    remaining_reference_chars = MAX_REFERENCE_CHARS
    for sheet in row.schema_json.get("sheets", []):
        if sheet.get("role") != "reference":
            continue
        try:
            from packages.file_reader import load_sheet_rows

            ref_rows = load_sheet_rows(raw, row.source_name, sheet["sheet"])
        except FileReadError:
            continue
        serialized = "\n".join(" | ".join(cells) for cells in ref_rows if cells)
        if serialized and remaining_reference_chars > 0:
            content = serialized[:remaining_reference_chars]
            references.append(
                {"sheet": sheet["sheet"], "content": content}
            )
            remaining_reference_chars -= len(content)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="structured_dataset_queried",
        object_type="structured_dataset",
        object_id=str(row.id),
        metadata={"sheet": payload.sheet, "matched_rows": result.get("matched_rows")},
        ip_or_channel=f"{payload.platform}_gateway",
    )
    await session.commit()
    return {
        "dataset": row.title,
        "source": row.source_name,
        "sheet": payload.sheet,
        "columns": headers,
        "result": result,
        "reference_sheets": references,
    }


@router.post("/tool-query")
async def query_configured_data_tool(
    payload: ToolQueryRequest,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    user = await _internal_user(payload, x_internal_token, session)
    tool_name = payload.tool_name.removeprefix("data_")
    tool = await session.scalar(
        select(ConfiguredDataTool).where(
            ConfiguredDataTool.name == tool_name, ConfiguredDataTool.enabled.is_(True)
        )
    )
    if tool is None:
        raise HTTPException(404, "Không tìm thấy tool đang hoạt động")
    dataset = await session.scalar(
        select(StructuredDataset).where(
            StructuredDataset.tool_id == tool.id, StructuredDataset.status == "active"
        )
    )
    if dataset is None:
        raise HTTPException(404, "Tool chưa có nguồn dữ liệu đang hoạt động")
    table_config = next(
        (item for item in dataset.schema_json.get("sheets", []) if item.get("role") == "table"),
        None,
    )
    if table_config is None:
        raise HTTPException(422, "Nguồn của tool không còn sheet bảng")
    aliases: dict[str, str] = tool.aliases_json
    spec = dict(payload.spec)
    try:
        for condition in spec.get("filters", []):
            condition["column"] = aliases[condition["column"]]
        for field in ("group_by", "columns"):
            if field in spec:
                spec[field] = [aliases[column] for column in spec[field]]
        for field in ("aggregates", "sort"):
            for operation in spec.get(field, []):
                if "column" in operation:
                    operation["column"] = aliases[operation["column"]]
        referenced = set()
        referenced.update(item.get("column") for item in spec.get("filters", []))
        referenced.update(spec.get("group_by", []))
        referenced.update(spec.get("columns", []))
        referenced.update(item.get("column") for item in spec.get("aggregates", []))
        referenced.update(item.get("column") for item in spec.get("sort", []))
        if not referenced <= set(aliases.values()):
            raise KeyError
        raw = base64.b64decode(decrypt_field(dataset.content_enc, _key()), validate=True)
        _, headers, rows = load_table(
            raw,
            dataset.source_name,
            sheet=table_config["sheet"],
            header_row=table_config["header_row"],
        )
        if not set(aliases.values()) <= set(headers):
            raise FileReadError("Header nguồn đã thay đổi so với mapping admin duyệt.")
        result = query_table(headers, rows, spec)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(422, "Truy vấn dùng cột ngoài mapping đã duyệt") from exc
    except FileReadError as exc:
        raise HTTPException(422, str(exc)) from exc
    alias_for_header = {header: alias for alias, header in aliases.items()}
    result["columns"] = [alias_for_header.get(column, column) for column in result["columns"]]
    references = []
    remaining_reference_chars = MAX_REFERENCE_CHARS
    from packages.file_reader import load_sheet_rows

    for sheet in dataset.schema_json.get("sheets", []):
        if sheet.get("role") != "reference":
            continue
        try:
            ref_rows = load_sheet_rows(raw, dataset.source_name, sheet["sheet"])
        except FileReadError:
            continue
        content = "\n".join(" | ".join(cells) for cells in ref_rows if cells)
        if content and remaining_reference_chars:
            content = content[:remaining_reference_chars]
            references.append({"sheet": sheet["sheet"], "content": content})
            remaining_reference_chars -= len(content)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="configured_data_tool_queried",
        object_type="configured_data_tool",
        object_id=str(tool.id),
        metadata={"tool_name": payload.tool_name, "matched_rows": result.get("matched_rows")},
        ip_or_channel=f"{payload.platform}_gateway",
    )
    await session.commit()
    return {
        "tool": payload.tool_name,
        "dataset": dataset.title,
        "result": result,
        "reference_sheets": references,
    }
