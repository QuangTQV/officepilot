import hashlib
import hmac
import json
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import (
    Department,
    Employee,
    EmployeeCompensation,
    EmployeeContract,
    User,
)
from apps.core.app.models.operations import ContractGenerationDraft, ContractTemplate, PrintJob
from apps.core.app.rbac.authorize import ResourceContext, authorize
from apps.core.app.security.crypto import decrypt_field, encrypt_field
from apps.core.app.security.pii import reveal_field
from apps.core.app.services.audit import append_audit

router = APIRouter(tags=["contracts"])


class TemplateCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    contract_type: Literal["probation", "fixed_term", "indefinite"]
    version: int = Field(default=1, ge=1)
    file_name: str = Field(pattern=r"^[A-Za-z0-9._-]{1,120}\.docx$")
    placeholders: list[str] = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def trim_template_name(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Tên mẫu phải có ít nhất hai ký tự")
        return value


class ContractPrepare(BaseModel):
    employee_id: uuid.UUID
    template_id: uuid.UUID
    start_date: date
    end_date: date | None = None


class TemplateActiveUpdate(BaseModel):
    is_active: bool


class ContractConfirm(BaseModel):
    confirmation_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class MarkSignedPayload(BaseModel):
    confirmed: bool


class PrintPrepare(BaseModel):
    contract_id: uuid.UUID
    printer_name: str = Field(min_length=1, max_length=250)
    copies: int = Field(default=1, ge=1, le=5)


class PrintConfirm(BaseModel):
    confirmation_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


def _draft_hmac(payload_enc: str, user_id: uuid.UUID, draft_id: uuid.UUID) -> str:
    key = get_settings().app_secret_key.get_secret_value().encode()
    if len(key) < 32:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa xác nhận")
    return hmac.new(key, f"{user_id}:{draft_id}:{payload_enc}".encode(), hashlib.sha256).hexdigest()


async def _employee_access(session: AsyncSession, user: User, employee: Employee) -> None:
    context = ResourceContext(employee_id=employee.id, department_id=employee.department_id)
    decision = await authorize(session, user, "contract.create", context, channel="contracts")
    if not decision.allowed:
        await session.commit()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Bạn không có quyền tạo hợp đồng cho nhân viên này"
        )


@router.get("/contract-templates")
async def list_templates(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict[str, object]]:
    await require_permission(session, user, "contract.create")
    rows = list(
        (
            await session.scalars(
                select(ContractTemplate).order_by(
                    ContractTemplate.name, ContractTemplate.version.desc()
                )
            )
        ).all()
    )
    await session.commit()
    return [
        {
            "id": str(row.id),
            "name": row.name,
            "contract_type": row.contract_type,
            "version": row.version,
            "placeholders": row.placeholders,
            "is_active": row.is_active,
        }
        for row in rows
    ]


@router.post("/contract-templates", status_code=status.HTTP_201_CREATED)
async def create_template(
    payload: TemplateCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, str]:
    await require_permission(session, user, "contract.create")
    placeholders = list(dict.fromkeys(payload.placeholders))
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", value) for value in placeholders):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Tên placeholder không hợp lệ")
    from apps.core.app.api.desktop import _call_desktop

    inspected = await _call_desktop(
        session,
        user,
        "/contracts/templates/inspect",
        {"file_name": payload.file_name},
        action="contract_template_inspected",
        object_type="contract_template_file",
        object_id=payload.file_name,
    )
    actual_placeholders = sorted(str(item) for item in inspected.get("placeholders", []))
    if sorted(placeholders) != actual_placeholders:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Danh sách placeholder không khớp nội dung mẫu DOCX trên máy HR",
        )
    template = ContractTemplate(
        name=payload.name.strip(),
        contract_type=payload.contract_type,
        version=payload.version,
        file_path=str(inspected["path"]),
        file_sha256=str(inspected["sha256"]),
        placeholders=placeholders,
        created_by=user.id,
    )
    session.add(template)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="contract_template_registered",
        object_type="contract_template",
        object_id=str(template.id),
        metadata={
            "name": template.name,
            "version": template.version,
            "placeholder_count": len(placeholders),
        },
        ip_or_channel="dashboard",
    )
    try:
        await session.commit()
    except Exception as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Tên và phiên bản mẫu đã tồn tại") from exc
    return {"id": str(template.id), "status": "registered"}


@router.post("/contract-templates/upload", status_code=status.HTTP_201_CREATED)
async def upload_contract_template(
    name: str = Form(min_length=2, max_length=200),
    contract_type: Literal["probation", "fixed_term", "indefinite"] = Form(...),
    version: int = Form(default=1, ge=1),
    confirmed: bool = Form(default=False),
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await require_permission(session, user, "contract.create")
    if not confirmed:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Cần xác nhận tải lên và đăng ký mẫu"
        )
    name = name.strip()
    if len(name) < 2:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Tên mẫu phải có ít nhất hai ký tự"
        )
    file_name = (file.filename or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}\.docx", file_name) or file_name.startswith("."):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Tên file DOCX không hợp lệ")
    duplicate = await session.scalar(
        select(ContractTemplate.id).where(
            ContractTemplate.name == name, ContractTemplate.version == version
        )
    )
    if duplicate:
        raise HTTPException(status.HTTP_409_CONFLICT, "Tên và phiên bản mẫu đã tồn tại")
    raw = await file.read(20_000_001)
    if len(raw) > 20_000_000:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Mẫu DOCX vượt quá 20 MB")
    settings = get_settings()
    token = settings.desktop_agent_token.get_secret_value()
    if not token:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent chưa được cấu hình")
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                settings.desktop_agent_url.rstrip("/") + "/contracts/templates/upload",
                headers={"X-Internal-Token": token},
                files={
                    "file": (
                        file_name,
                        raw,
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    )
                },
            )
        response.raise_for_status()
        result = response.json()
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        await append_audit(
            session,
            actor_user_id=user.id,
            action="contract_template_upload_denied",
            object_type="contract_template",
            metadata={"status_code": code, "file_name": file_name},
            ip_or_channel="dashboard",
        )
        await session.commit()
        mapped = (
            code if code in {400, 403, 404, 409, 413, 415, 422} else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(mapped, "Desktop Agent từ chối tệp mẫu DOCX") from exc
    except (httpx.HTTPError, ValueError) as exc:
        await append_audit(
            session,
            actor_user_id=user.id,
            action="contract_template_upload_failed",
            object_type="contract_template",
            metadata={"file_name": file_name, "reason": type(exc).__name__},
            ip_or_channel="dashboard",
        )
        await session.commit()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Desktop Agent hiện không khả dụng"
        ) from exc
    placeholders = sorted(str(item) for item in result.get("placeholders", []))
    template = ContractTemplate(
        name=name,
        contract_type=contract_type,
        version=version,
        file_path=str(result["path"]),
        file_sha256=str(result["sha256"]),
        placeholders=placeholders,
        created_by=user.id,
    )
    session.add(template)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="contract_template_uploaded",
        object_type="contract_template",
        metadata={
            "name": template.name,
            "version": template.version,
            "file_name": file_name,
            "sha256": result["sha256"],
            "placeholder_count": len(placeholders),
        },
        ip_or_channel="dashboard",
    )
    try:
        await session.commit()
    except Exception as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Tên và phiên bản mẫu đã tồn tại") from exc
    return {
        "id": str(template.id),
        "name": template.name,
        "contract_type": template.contract_type,
        "version": template.version,
        "placeholders": placeholders,
        "status": "registered",
    }


@router.patch("/contract-templates/{template_id}/active")
async def set_contract_template_active(
    template_id: uuid.UUID,
    payload: TemplateActiveUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await require_permission(session, user, "contract.create")
    template = await session.scalar(
        select(ContractTemplate).where(ContractTemplate.id == template_id).with_for_update()
    )
    if template is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy mẫu hợp đồng")
    old_value = template.is_active
    template.is_active = payload.is_active
    await append_audit(
        session,
        actor_user_id=user.id,
        action="contract_template_status_changed",
        object_type="contract_template",
        object_id=str(template.id),
        metadata={"old_status": old_value, "new_status": template.is_active},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"id": str(template.id), "is_active": template.is_active}


@router.post("/contracts/prepare", status_code=status.HTTP_202_ACCEPTED)
async def prepare_contract(
    payload: ContractPrepare,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    employee = await session.get(Employee, payload.employee_id)
    template = await session.get(ContractTemplate, payload.template_id)
    if employee is None or template is None or not template.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy nhân viên hoặc mẫu hợp đồng")
    if employee.status != "active":
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Chỉ tạo hợp đồng cho nhân viên đang làm việc"
        )
    if payload.end_date is not None and payload.end_date < payload.start_date:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Ngày kết thúc trước ngày bắt đầu"
        )
    await _employee_access(session, user, employee)
    active_overlap = await session.scalar(
        select(EmployeeContract.id)
        .where(
            EmployeeContract.employee_id == employee.id,
            EmployeeContract.contract_type == template.contract_type,
            EmployeeContract.status == "active",
            EmployeeContract.start_date <= (payload.end_date or date.max),
            (EmployeeContract.end_date.is_(None))
            | (EmployeeContract.end_date >= payload.start_date),
        )
        .limit(1)
    )
    if active_overlap:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Có hợp đồng cùng loại đang hiệu lực chồng thời gian"
        )

    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"contract-seq-{payload.start_date.year}"},
    )
    seq_prefix = f"HDLD-{payload.start_date.year}-"
    previous = list(
        (
            await session.scalars(
                select(EmployeeContract.contract_no).where(
                    EmployeeContract.contract_no.like(f"{seq_prefix}%")
                )
            )
        ).all()
    )
    seq_values = [
        int(match.group(1))
        for value in previous
        if (match := re.fullmatch(rf"HDLD-{payload.start_date.year}-(\d{{4,}})", value))
    ]
    contract_no = f"HDLD-{payload.start_date.year}-{max(seq_values, default=0) + 1:04d}"
    department_name = ""
    if employee.department_id:
        department_name = (
            await session.scalar(
                select(Department.name).where(Department.id == employee.department_id)
            )
            or ""
        )
    key = get_settings().field_encryption_key.get_secret_value()
    employee_name = (
        reveal_field(employee.full_name_enc, employee.full_name, key) or employee.full_name
    )
    employee_address = reveal_field(employee.address_enc, employee.address, key) or ""
    values = {
        "full_name": employee_name,
        "employee_code": employee.employee_code,
        "dob": employee.dob.isoformat() if employee.dob else "",
        "address": employee_address,
        "position": employee.position or "",
        "department": department_name,
        "start_date": payload.start_date.strftime("%d/%m/%Y"),
        "end_date": payload.end_date.strftime("%d/%m/%Y") if payload.end_date else "",
        "contract_no": contract_no,
        "contract_type": template.contract_type,
    }
    if "national_id" in template.placeholders:
        if not employee.national_id_enc:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Thiếu CCCD trong hồ sơ; chưa thể tạo hợp đồng"
            )
        values["national_id"] = decrypt_field(
            employee.national_id_enc, get_settings().field_encryption_key.get_secret_value()
        )
    if "base_salary" in template.placeholders:
        context = ResourceContext(employee_id=employee.id, department_id=employee.department_id)
        salary_permission = await authorize(
            session, user, "hr.salary.read", context, channel="contracts"
        )
        if not salary_permission.allowed:
            await session.commit()
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền dùng dữ liệu lương"
            )
        compensation = await session.scalar(
            select(EmployeeCompensation)
            .where(EmployeeCompensation.employee_id == employee.id)
            .order_by(EmployeeCompensation.effective_from.desc())
            .limit(1)
        )
        if compensation is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Chưa có dữ liệu lương để điền mẫu")
        values["base_salary"] = decrypt_field(
            compensation.base_salary_enc, get_settings().field_encryption_key.get_secret_value()
        )
    missing = [name for name in template.placeholders if not values.get(name)]
    if missing:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Thiếu trường bắt buộc trong hồ sơ: {', '.join(missing)}"
        )
    from apps.core.app.api.desktop import _call_desktop

    if not template.file_sha256:
        file_name = template.file_path.replace("\\", "/").rsplit("/", 1)[-1]
        inspected = await _call_desktop(
            session,
            user,
            "/contracts/templates/inspect",
            {"file_name": file_name},
            action="contract_template_revalidated",
            object_type="contract_template",
            object_id=str(template.id),
        )
        if sorted(str(item) for item in inspected.get("placeholders", [])) != sorted(
            template.placeholders
        ):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Mẫu cũ không khớp danh sách trường; hãy đăng ký lại mẫu",
            )
        template.file_path = str(inspected["path"])
        template.file_sha256 = str(inspected["sha256"])
        await session.commit()
    preview_result = await _call_desktop(
        session,
        user,
        "/office/docx/preview",
        {
            "template_path": template.file_path,
            "replacements": values,
            "expected_template_sha256": template.file_sha256,
        },
        action="contract_preview_generated",
        object_type="contract_template",
        object_id=str(template.id),
        commit=False,
    )
    overlap = await session.scalar(
        select(EmployeeContract.id)
        .where(
            EmployeeContract.employee_id == employee.id,
            EmployeeContract.contract_type == template.contract_type,
            EmployeeContract.status == "active",
        )
        .limit(1)
    )
    raw = json.dumps(
        {"replacements": values, "template_sha256": template.file_sha256},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    encrypted = encrypt_field(raw, get_settings().field_encryption_key.get_secret_value())
    draft_id = uuid.uuid4()
    draft = ContractGenerationDraft(
        id=draft_id,
        employee_id=employee.id,
        template_id=template.id,
        contract_no=contract_no,
        start_date=payload.start_date,
        end_date=payload.end_date,
        replacements_enc=encrypted,
        payload_hash=_draft_hmac(encrypted, user.id, draft_id),
        status="pending",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
        created_by=user.id,
    )
    session.add(draft)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="contract_generation_prepared",
        object_type="contract_generation_draft",
        object_id=str(draft.id),
        metadata={
            "employee_id": str(employee.id),
            "template_id": str(template.id),
            "contract_no": contract_no,
            "placeholder_count": len(template.placeholders),
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "draft_id": str(draft.id),
        "confirmation_hash": draft.payload_hash,
        "employee": employee_name,
        "contract_no": contract_no,
        "contract_type": template.contract_type,
        "start_date": payload.start_date,
        "end_date": payload.end_date,
        "expires_at": draft.expires_at,
        "overlap_warning": bool(overlap),
        "confirmation_required": True,
        "preview_text": str(preview_result.get("preview_text", ""))[:20_000],
    }


@router.post("/contracts/{draft_id}/confirm", status_code=status.HTTP_201_CREATED)
async def confirm_contract(
    draft_id: uuid.UUID,
    payload: ContractConfirm,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    draft = await session.scalar(
        select(ContractGenerationDraft)
        .where(ContractGenerationDraft.id == draft_id)
        .with_for_update()
    )
    if draft is None or draft.created_by != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy yêu cầu tạo hợp đồng")
    if draft.status != "pending" or draft.expires_at <= datetime.now(UTC):
        raise HTTPException(status.HTTP_409_CONFLICT, "Yêu cầu đã hết hạn hoặc đã được xử lý")
    expected = _draft_hmac(draft.replacements_enc, user.id, draft.id)
    if not hmac.compare_digest(expected, payload.confirmation_hash) or not hmac.compare_digest(
        expected, draft.payload_hash
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Nội dung xác nhận không khớp")
    employee = await session.get(Employee, draft.employee_id)
    template = await session.get(ContractTemplate, draft.template_id)
    if employee is None or template is None or not template.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Hồ sơ hoặc mẫu hợp đồng không còn khả dụng")
    await _employee_access(session, user, employee)
    from apps.core.app.api.desktop import _call_desktop

    raw = decrypt_field(
        draft.replacements_enc, get_settings().field_encryption_key.get_secret_value()
    )
    stored_payload = json.loads(raw)
    replacements = stored_payload.get("replacements", stored_payload)
    template_sha256 = stored_payload.get("template_sha256", template.file_sha256)
    if not template_sha256:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Mẫu hợp đồng chưa được kiểm định; hãy đăng ký lại mẫu"
        )
    safe_type = re.sub(r"[^A-Za-z0-9_-]", "_", template.contract_type)
    safe_code = re.sub(r"[^A-Za-z0-9_-]", "_", employee.employee_code)
    output_name = f"{safe_code}_{safe_type}_{draft.contract_no}.docx"
    result = await _call_desktop(
        session,
        user,
        "/office/docx/fill",
        {
            "template_path": template.file_path,
            "output_name": output_name,
            "replacements": replacements,
            "expected_template_sha256": template_sha256,
        },
        action="contract_document_generated",
        object_type="contract",
        object_id=draft.contract_no,
    )
    contract = EmployeeContract(
        employee_id=employee.id,
        contract_no=draft.contract_no,
        contract_type=template.contract_type,
        contract_type_label=template.name,
        start_date=draft.start_date,
        end_date=draft.end_date,
        position=employee.position,
        status="draft",
        template_id=template.id,
        file_path=result.get("path"),
        pdf_path=result.get("pdf_path"),
        created_by=user.id,
    )
    session.add(contract)
    draft.status = "completed"
    await append_audit(
        session,
        actor_user_id=user.id,
        action="contract_record_created",
        object_type="contract",
        object_id=draft.contract_no,
        metadata={
            "employee_id": str(employee.id),
            "template_id": str(template.id),
            "status": "draft",
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "id": str(contract.id),
        "contract_no": contract.contract_no,
        "status": contract.status,
        "file_created": True,
    }


@router.get("/contracts")
async def list_contracts(
    employee_id: uuid.UUID | None = None,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict[str, object]]:
    await require_permission(session, user, "hr.contract.read")
    query = select(EmployeeContract, Employee).join(
        Employee, Employee.id == EmployeeContract.employee_id
    )
    if employee_id:
        query = query.where(EmployeeContract.employee_id == employee_id)
    rows = list(
        (await session.execute(query.order_by(EmployeeContract.start_date.desc()).limit(500))).all()
    )
    visible = []
    key = get_settings().field_encryption_key.get_secret_value()
    for contract, employee in rows:
        context = ResourceContext(employee_id=employee.id, department_id=employee.department_id)
        decision = await authorize(session, user, "hr.contract.read", context, channel="contracts")
        if decision.allowed:
            employee_name = (
                reveal_field(employee.full_name_enc, employee.full_name, key) or employee.full_name
            )
            visible.append(
                {
                    "id": str(contract.id),
                    "employee_id": str(employee.id),
                    "employee_name": employee_name,
                    "contract_no": contract.contract_no,
                    "contract_type": contract.contract_type,
                    "start_date": contract.start_date,
                    "end_date": contract.end_date,
                    "status": contract.status,
                    "has_file": bool(contract.file_path),
                }
            )
    await session.commit()
    return visible


@router.post("/contracts/{contract_id}/mark-signed")
async def mark_contract_signed(
    contract_id: uuid.UUID,
    payload: MarkSignedPayload,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, str]:
    if not payload.confirmed:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Cần xác nhận đã ký bên ngoài hệ thống"
        )
    await require_permission(session, user, "contract.create")
    contract = await session.get(EmployeeContract, contract_id)
    if contract is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy hợp đồng")
    # Lock the employee row so two drafts cannot be signed at the same time.
    employee = await session.scalar(
        select(Employee).where(Employee.id == contract.employee_id).with_for_update()
    )
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy nhân viên")
    await _employee_access(session, user, employee)
    await session.refresh(contract)
    if contract.status != "draft":
        raise HTTPException(status.HTTP_409_CONFLICT, "Chỉ hợp đồng nháp mới có thể đánh dấu đã ký")
    overlapping = await session.scalar(
        select(EmployeeContract.contract_no)
        .where(
            EmployeeContract.employee_id == employee.id,
            EmployeeContract.id != contract.id,
            EmployeeContract.contract_type == contract.contract_type,
            EmployeeContract.status == "active",
            EmployeeContract.start_date <= (contract.end_date or date.max),
            (EmployeeContract.end_date.is_(None))
            | (EmployeeContract.end_date >= contract.start_date),
        )
        .limit(1)
    )
    if overlapping:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Hợp đồng cùng loại {overlapping} đã có hiệu lực chồng thời gian; "
            "không thể đánh dấu thêm bản này là đã ký",
        )
    contract.status = "active"
    await append_audit(
        session,
        actor_user_id=user.id,
        action="contract_marked_signed",
        object_type="contract",
        object_id=str(contract.id),
        metadata={"contract_no": contract.contract_no},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"status": "active"}


def _print_hash(
    user_id: uuid.UUID,
    job_id: uuid.UUID,
    contract_id: uuid.UUID,
    file_hash: str,
    printer: str,
    copies: int,
) -> str:
    key = get_settings().app_secret_key.get_secret_value().encode()
    if len(key) < 32:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Chưa cấu hình khóa xác nhận")
    payload = f"{user_id}:{job_id}:{contract_id}:{file_hash}:{printer}:{copies}"
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


@router.get("/print/printers")
async def available_printers(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> list[str]:
    await require_permission(session, user, "contract.print")
    from apps.core.app.api.desktop import _call_desktop

    result = await _call_desktop(
        session,
        user,
        "/print/printers",
        {},
        action="printer_list_read",
        object_type="printer_list",
    )
    return [str(name) for name in result.get("printers", [])]


@router.post("/print/prepare", status_code=status.HTTP_202_ACCEPTED)
async def prepare_print(
    payload: PrintPrepare,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await require_permission(session, user, "contract.print")
    contract = await session.get(EmployeeContract, payload.contract_id)
    if contract is None or not (contract.pdf_path or contract.file_path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tệp hợp đồng")
    printable_path = contract.pdf_path or contract.file_path
    try:
        from apps.core.app.api.desktop import _call_desktop

        inspected = await _call_desktop(
            session,
            user,
            "/print/inspect",
            {"path": printable_path},
            action="print_file_inspected",
            object_type="contract",
            object_id=str(contract.id),
        )
    except HTTPException as exc:
        raise HTTPException(exc.status_code, "Tệp hợp đồng không sẵn sàng để in") from exc
    digest = str(inspected.get("sha256", ""))
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Desktop Agent trả checksum không hợp lệ")
    job_id = uuid.uuid4()
    confirmation = _print_hash(
        user.id, job_id, contract.id, digest, payload.printer_name, payload.copies
    )
    job = PrintJob(
        id=job_id,
        contract_id=contract.id,
        file_path=printable_path,
        printer_name=payload.printer_name,
        copies=payload.copies,
        status="awaiting_confirmation",
        requested_by=user.id,
        confirmation_hash=confirmation,
        file_hash=digest,
    )
    session.add(job)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="print_confirmation_requested",
        object_type="print_job",
        object_id=str(job.id),
        metadata={
            "contract_no": contract.contract_no,
            "printer": payload.printer_name,
            "copies": payload.copies,
            "file_hash": digest,
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "print_job_id": str(job.id),
        "confirmation_hash": confirmation,
        "contract_no": contract.contract_no,
        "employee_id": str(contract.employee_id),
        "printer_name": payload.printer_name,
        "copies": payload.copies,
        "message": "Xác nhận gửi lệnh in. Hệ thống chỉ báo đã gửi lệnh, không xác nhận giấy đã in.",
    }


@router.post("/print/{job_id}/confirm")
async def confirm_print(
    job_id: uuid.UUID,
    payload: PrintConfirm,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, str]:
    await require_permission(session, user, "contract.print")
    job = await session.scalar(select(PrintJob).where(PrintJob.id == job_id).with_for_update())
    if job is None or job.requested_by != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy yêu cầu in")
    expected = _print_hash(
        user.id, job.id, job.contract_id, job.file_hash, job.printer_name, job.copies
    )
    if (
        job.status != "awaiting_confirmation"
        or not hmac.compare_digest(expected, payload.confirmation_hash)
        or not hmac.compare_digest(expected, job.confirmation_hash)
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Yêu cầu in đã xử lý hoặc xác nhận không khớp"
        )
    job.status = "sending"
    await session.commit()
    from apps.core.app.api.desktop import _call_desktop

    try:
        await _call_desktop(
            session,
            user,
            "/print/send",
            {
                "path": job.file_path,
                "printer_name": job.printer_name,
                "copies": job.copies,
                "expected_sha256": job.file_hash,
            },
            action="print_command_sent",
            object_type="print_job",
            object_id=str(job.id),
        )
        job.status = "sent"
        job.sent_at = datetime.now(UTC)
        await append_audit(
            session,
            actor_user_id=user.id,
            action="print_job_sent",
            object_type="print_job",
            object_id=str(job.id),
            metadata={
                "contract_id": str(job.contract_id),
                "printer": job.printer_name,
                "copies": job.copies,
            },
            ip_or_channel="dashboard",
        )
        await session.commit()
    except HTTPException:
        job.status = "failed"
        await session.commit()
        raise
    return {"status": "sent", "message": "Đã gửi lệnh in; chưa xác nhận giấy đã được in."}
