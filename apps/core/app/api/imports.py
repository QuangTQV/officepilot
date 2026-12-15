import base64
import csv
import hashlib
import hmac
import io
import json
import os
import re
import uuid
from datetime import date
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import Department, Employee, EmployeeHistory, User
from apps.core.app.models.operations import ImportBatch, ImportMapping
from apps.core.app.security.crypto import encrypt_field
from apps.core.app.security.pii import protect_email, protect_full_name, protect_phone
from apps.core.app.services.audit import append_audit

router = APIRouter(prefix="/imports", tags=["imports"])
MAX_UPLOAD = 10 * 1024 * 1024
MAX_ROWS = 10_000
ALLOWED_COLUMNS = {
    "employee_code",
    "full_name",
    "dob",
    "gender",
    "work_email",
    "personal_email",
    "phone",
    "department_id",
    "manager_id",
    "position",
    "hire_date",
    "termination_date",
    "status",
    "national_id",
    "address",
    "notes",
}
REQUIRED_COLUMNS = {"employee_code", "full_name"}


class ImportCommitPayload(BaseModel):
    confirmation_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    content_b64: str = Field(min_length=1, max_length=14_000_000)


class GoogleSheetsImportRequest(BaseModel):
    spreadsheet_id: str = Field(pattern=r"^[A-Za-z0-9_-]{20,100}$")
    range: str = Field(min_length=1, max_length=150)
    column_mapping: dict[str, str] = Field(default_factory=dict, max_length=32)


class ImportMappingPayload(BaseModel):
    name: str = Field(pattern=r"^[\w -]{2,120}$")
    mapping: dict[str, str] = Field(min_length=2, max_length=32)


def _validate_mapping(mapping: dict[str, str]) -> dict[str, str]:
    normalized = {source.strip(): target.strip() for source, target in mapping.items()}
    if any(not source or len(source) > 100 for source in normalized):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Tên cột nguồn không hợp lệ")
    targets = list(normalized.values())
    if len(set(targets)) != len(targets) or set(targets) - ALLOWED_COLUMNS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Mapping có trường đích trùng hoặc không hỗ trợ"
        )
    if not REQUIRED_COLUMNS.issubset(targets):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Mapping phải có employee_code và full_name"
        )
    return normalized


def _parse_csv(
    raw: bytes, column_mapping: dict[str, str] | None = None
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    try:
        text = raw.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Tệp phải là CSV UTF-8 hợp lệ"
        ) from exc
    if not reader.fieldnames:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "CSV thiếu hàng tiêu đề")
    fields = {name.strip() for name in reader.fieldnames if name}
    if column_mapping:
        column_mapping = _validate_mapping(column_mapping)
        missing_sources = set(column_mapping) - fields
        if missing_sources:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Mapping tham chiếu cột nguồn không có trong tệp",
            )
    else:
        missing = REQUIRED_COLUMNS - fields
        unknown = fields - ALLOWED_COLUMNS
        if missing or unknown:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"Cột không hợp lệ. Thiếu: {', '.join(sorted(missing)) or 'không có'}; "
                f"không hỗ trợ: {', '.join(sorted(unknown)) or 'không có'}",
            )
    rows: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, row in enumerate(reader, start=2):
        if index > MAX_ROWS + 1:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "CSV vượt quá 10.000 dòng"
            )
        source_values = {key.strip(): (value or "").strip() for key, value in row.items() if key}
        normalized = (
            {target: source_values.get(source, "") for source, target in column_mapping.items()}
            if column_mapping
            else source_values
        )
        code = normalized.get("employee_code", "").upper()
        name = normalized.get("full_name", "")
        issue = None
        if not code or len(code) > 40 or not name or len(name) > 240:
            issue = "Thiếu mã nhân viên hoặc họ tên không hợp lệ"
        elif code in seen:
            issue = "Mã nhân viên bị lặp trong tệp"
        elif normalized.get("status") and normalized["status"] not in {
            "active",
            "on_leave",
            "terminated",
        }:
            issue = "Trạng thái không hợp lệ"
        for field_name in ("dob", "hire_date", "termination_date"):
            if normalized.get(field_name):
                try:
                    date.fromisoformat(normalized[field_name])
                except ValueError:
                    issue = f"{field_name} phải theo định dạng YYYY-MM-DD"
        if normalized.get("work_email") and "@" not in normalized["work_email"]:
            issue = "Email công việc không hợp lệ"
        for field_name in ("department_id", "manager_id"):
            if normalized.get(field_name):
                try:
                    uuid.UUID(normalized[field_name])
                except ValueError:
                    issue = f"{field_name} không hợp lệ"
        if issue:
            errors.append({"row": str(index), "message": issue})
        else:
            seen.add(code)
            normalized["employee_code"] = code
            rows.append(normalized)
    return rows, errors


def _confirmation_hash(user_id: uuid.UUID, source_hash: str, valid_count: int) -> str:
    key = get_settings().app_secret_key.get_secret_value().encode()
    if len(key) < 32:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa xác nhận")
    payload = f"{user_id}:{source_hash}:{valid_count}"
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


async def _inspect_source(
    raw: bytes,
    source_name: str,
    session: AsyncSession,
    user: User,
    column_mapping: dict[str, str] | None = None,
) -> dict[str, object]:
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Nguồn dữ liệu vượt quá 10 MB"
        )
    mapping = _validate_mapping(column_mapping) if column_mapping else {}
    rows, errors = _parse_csv(raw, mapping)
    source_hash = hashlib.sha256(raw).hexdigest()
    existing = await session.scalar(
        select(ImportBatch).where(
            ImportBatch.source_hash == source_hash,
            ImportBatch.created_by == user.id,
            ImportBatch.status == "committed",
        )
    )
    if existing:
        return {
            "batch_id": str(existing.id),
            "duplicate": True,
            "valid_rows": 0,
            "errors": [],
            "confirmation_hash": None,
        }
    codes = [row["employee_code"] for row in rows]
    existing_codes = (
        set(
            (
                await session.scalars(
                    select(Employee.employee_code).where(Employee.employee_code.in_(codes))
                )
            ).all()
        )
        if codes
        else set()
    )
    for index, row in enumerate(rows):
        if row["employee_code"] in existing_codes:
            errors.append(
                {"row": str(index + 2), "message": "Mã nhân viên đã tồn tại; không ghi đè hồ sơ"}
            )
    valid_count = len(rows) - sum(1 for error in errors if "đã tồn tại" in error["message"])
    batch = ImportBatch(
        source_name=source_name[:300],
        source_hash=source_hash,
        status="inspected",
        preview=[{"valid_rows": valid_count, "total_rows": len(rows)}],
        errors=errors,
        column_mapping=mapping,
        created_by=user.id,
    )
    session.add(batch)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="hr_import_inspected",
        object_type="import_batch",
        object_id=str(batch.id),
        metadata={
            "valid_rows": valid_count,
            "error_count": len(errors),
            "source_hash": source_hash,
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "batch_id": str(batch.id),
        "duplicate": False,
        "valid_rows": valid_count,
        "total_rows": len(rows),
        "errors": errors[:500],
        "preview": [
            {"employee_code": item["employee_code"], "full_name": item["full_name"]}
            for item in rows[:20]
        ],
        "confirmation_hash": _confirmation_hash(user.id, source_hash, valid_count),
    }


@router.post("/inspect", status_code=status.HTTP_202_ACCEPTED)
async def inspect_import(
    file: UploadFile = File(...),
    mapping_json: str = Form(default="{}"),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await require_permission(session, user, "sheets.import")
    raw = await file.read(MAX_UPLOAD + 1)
    try:
        mapping = json.loads(mapping_json)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Mapping JSON không hợp lệ"
        ) from exc
    if not isinstance(mapping, dict):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Mapping phải là JSON object")
    return await _inspect_source(raw, file.filename or "import.csv", session, user, mapping)


@router.post("/google-sheets/inspect", status_code=status.HTTP_202_ACCEPTED)
async def inspect_google_sheet(
    payload: GoogleSheetsImportRequest,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await require_permission(session, user, "sheets.import")
    if not re.fullmatch(
        r"(?:'?[A-Za-z0-9_ -]{1,100}'?!)?\$?[A-Z]{1,3}\$?[1-9][0-9]{0,5}"
        r":\$?[A-Z]{1,3}\$?[1-9][0-9]{0,5}",
        payload.range,
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Vùng Sheets phải là một phạm vi ô cụ thể, ví dụ Data!A1:O10000",
        )
    client_path = Path(os.getenv("GOOGLE_OAUTH_CLIENT_FILE", ""))
    token_path = Path(os.getenv("GOOGLE_OAUTH_TOKEN_FILE", ""))
    if not client_path.is_file() or not token_path.is_file():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình OAuth Google")
    try:
        client_data = json.loads(client_path.read_text(encoding="utf-8"))
        client = client_data.get("installed") or client_data.get("web") or client_data
        token_data = json.loads(token_path.read_text(encoding="utf-8"))
        async with httpx.AsyncClient(timeout=20) as http:
            token_response = await http.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": client["client_id"],
                    "client_secret": client["client_secret"],
                    "refresh_token": token_data["refresh_token"],
                    "grant_type": "refresh_token",
                },
            )
            token_response.raise_for_status()
            access_token = token_response.json()["access_token"]
            sheet_response = await http.get(
                f"https://sheets.googleapis.com/v4/spreadsheets/{payload.spreadsheet_id}"
                f"/values/{quote(payload.range, safe='')}",
                params={"majorDimension": "ROWS", "valueRenderOption": "UNFORMATTED_VALUE"},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            sheet_response.raise_for_status()
            values = sheet_response.json().get("values", [])
    except (OSError, ValueError, KeyError, httpx.HTTPError) as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            "Không đọc được Google Sheet; kiểm tra quyền OAuth và vùng dữ liệu",
        ) from exc
    if not isinstance(values, list) or len(values) > MAX_ROWS + 1:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Google Sheet vượt quá 10.000 dòng"
        )
    if any(not isinstance(row, list) or len(row) > 32 for row in values):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Google Sheet có hàng không hợp lệ hoặc vượt quá 32 cột",
        )
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    for row in values:
        writer.writerow([str(value) if value is not None else "" for value in row])
    raw = output.getvalue().encode("utf-8")
    result = await _inspect_source(
        raw,
        f"Google Sheets {payload.spreadsheet_id} · {payload.range}",
        session,
        user,
        payload.column_mapping,
    )
    if not result.get("duplicate"):
        result["content_b64"] = base64.b64encode(raw).decode("ascii")
    return result


@router.get("/mappings")
async def list_import_mappings(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict[str, object]]:
    await require_permission(session, user, "sheets.import")
    rows = list(
        (
            await session.scalars(
                select(ImportMapping)
                .where(ImportMapping.created_by == user.id)
                .order_by(ImportMapping.name)
            )
        ).all()
    )
    await session.commit()
    return [
        {"id": str(row.id), "name": row.name, "mapping": row.mapping, "updated_at": row.updated_at}
        for row in rows
    ]


@router.put("/mappings")
async def save_import_mapping(
    payload: ImportMappingPayload,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await require_permission(session, user, "sheets.import")
    mapping = _validate_mapping(payload.mapping)
    row = await session.scalar(
        select(ImportMapping)
        .where(ImportMapping.created_by == user.id, ImportMapping.name == payload.name.strip())
        .with_for_update()
    )
    action = "hr_import_mapping_updated"
    if row is None:
        row = ImportMapping(name=payload.name.strip(), mapping=mapping, created_by=user.id)
        session.add(row)
        action = "hr_import_mapping_created"
    else:
        row.mapping = mapping
    await append_audit(
        session,
        actor_user_id=user.id,
        action=action,
        object_type="import_mapping",
        object_id=str(row.id),
        metadata={"name": row.name, "source_column_count": len(mapping)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"id": str(row.id), "name": row.name, "mapping": row.mapping}


@router.post("/{batch_id}/commit", status_code=status.HTTP_200_OK)
async def commit_import(
    batch_id: uuid.UUID,
    payload: ImportCommitPayload,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await require_permission(session, user, "sheets.import")
    batch = await session.scalar(
        select(ImportBatch).where(ImportBatch.id == batch_id).with_for_update()
    )
    if batch is None or batch.created_by != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy phiên import")
    if batch.status != "inspected":
        raise HTTPException(status.HTTP_409_CONFLICT, "Phiên import đã được xử lý")
    try:
        raw = base64.b64decode(payload.content_b64, validate=True)
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Nội dung import không hợp lệ"
        ) from exc
    if hashlib.sha256(raw).hexdigest() != batch.source_hash:
        raise HTTPException(status.HTTP_409_CONFLICT, "Tệp khác với nội dung đã kiểm tra")
    rows, errors = _parse_csv(raw, batch.column_mapping)
    if errors:
        raise HTTPException(status.HTTP_409_CONFLICT, "CSV có dòng lỗi; hãy kiểm tra lại")
    codes = [row["employee_code"] for row in rows]
    existing_codes = (
        set(
            (
                await session.scalars(
                    select(Employee.employee_code).where(Employee.employee_code.in_(codes))
                )
            ).all()
        )
        if codes
        else set()
    )
    if existing_codes:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Có mã nhân viên đã tồn tại; không ghi đè hồ sơ"
        )
    expected = _confirmation_hash(user.id, batch.source_hash, len(rows))
    if not hmac.compare_digest(expected, payload.confirmation_hash):
        raise HTTPException(status.HTTP_409_CONFLICT, "Xác nhận không khớp với bản xem trước")
    department_ids = {uuid.UUID(row["department_id"]) for row in rows if row.get("department_id")}
    manager_ids = {uuid.UUID(row["manager_id"]) for row in rows if row.get("manager_id")}
    valid_departments = (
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
    valid_managers = (
        set((await session.scalars(select(Employee.id).where(Employee.id.in_(manager_ids)))).all())
        if manager_ids
        else set()
    )
    if valid_departments != department_ids or valid_managers != manager_ids:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Có phòng ban hoặc quản lý không tồn tại"
        )
    created = []
    key = get_settings().field_encryption_key.get_secret_value()
    for row in rows:
        protected_name = protect_full_name(row["full_name"], key)
        protected_email = (
            protect_email(row["personal_email"], key) if row.get("personal_email") else None
        )
        protected_phone = protect_phone(row["phone"], key) if row.get("phone") else None
        raw_address = (row.get("address") or "").strip()
        employee = Employee(
            employee_code=row["employee_code"],
            full_name=protected_name.masked,
            full_name_enc=protected_name.encrypted,
            full_name_hmac=protected_name.hmac,
            dob=date.fromisoformat(row["dob"]) if row.get("dob") else None,
            gender=row.get("gender") or None,
            work_email=row.get("work_email") or None,
            personal_email=protected_email.masked if protected_email else None,
            personal_email_enc=protected_email.encrypted if protected_email else None,
            personal_email_hmac=protected_email.hmac if protected_email else None,
            phone=protected_phone.masked if protected_phone else None,
            phone_enc=protected_phone.encrypted if protected_phone else None,
            department_id=uuid.UUID(row["department_id"]) if row.get("department_id") else None,
            manager_id=uuid.UUID(row["manager_id"]) if row.get("manager_id") else None,
            position=row.get("position") or None,
            hire_date=date.fromisoformat(row["hire_date"]) if row.get("hire_date") else None,
            termination_date=date.fromisoformat(row["termination_date"])
            if row.get("termination_date")
            else None,
            status=row.get("status") or "active",
            national_id_enc=encrypt_field(row["national_id"], key)
            if row.get("national_id")
            else None,
            address="[REDACTED]" if raw_address else None,
            address_enc=encrypt_field(raw_address, key) if raw_address else None,
            notes=row.get("notes") or None,
        )
        session.add(employee)
        try:
            await session.flush()
        except IntegrityError as exc:
            await session.rollback()
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Mã nhân viên hoặc email đã được tạo bởi một thao tác khác; chưa import hồ sơ nào.",
            ) from exc
        created.append(employee)
        session.add(
            EmployeeHistory(
                employee_id=employee.id,
                field_name="initial_import",
                old_value=None,
                new_value="[IMPORTED]",
                changed_by=user.id,
            )
        )
    batch.status = "committed"
    await append_audit(
        session,
        actor_user_id=user.id,
        action="hr_import_committed",
        object_type="import_batch",
        object_id=str(batch.id),
        metadata={"created_count": len(created), "source_hash": batch.source_hash},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"created": len(created), "status": batch.status}
