from __future__ import annotations

import os
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from jinja2 import UndefinedError
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.hr import (
    Company,
    Department,
    DocumentTemplate,
    Employee,
    GeneratedDocument,
    User,
)
from apps.core.app.security.pii import reveal_field
from apps.core.app.services.audit import append_audit
from apps.core.app.services.docxtpl_service import (
    TemplateIntegrityError,
    file_sha256,
    render_docx_template,
)
from apps.desktop_agent.config import load_sandbox_root_str

router = APIRouter(prefix="/doc-templates", tags=["doc-templates"])


class DocumentTemplateCreate(BaseModel):
    code: str = Field(min_length=2, max_length=80)
    name: str = Field(min_length=2, max_length=200)
    company_id: uuid.UUID | None = None
    category: Literal["contract", "handover", "decision", "parking", "other"]
    version: int = Field(default=1, ge=1, le=999)
    relative_path: str = Field(min_length=3, max_length=500)
    required_placeholders: list[str] = Field(default_factory=list, max_length=100)


class DocumentTemplateResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    company_id: uuid.UUID | None
    category: str
    version: int
    relative_path: str
    sha256: str
    required_placeholders: list[str]
    is_active: bool


class GenerateDocumentRequest(BaseModel):
    employee_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None
    output_name: str = Field(min_length=5, max_length=120)
    extra_context: dict[str, Any] = Field(default_factory=dict)


class GeneratedDocumentResponse(BaseModel):
    id: uuid.UUID
    template_id: uuid.UUID
    employee_id: uuid.UUID | None
    company_id: uuid.UUID | None
    output_docx_path: str
    output_docx_sha256: str
    preview_pdf_path: str | None
    preview_pdf_sha256: str | None
    printed_at: datetime | None
    printer_name: str | None
    created_at: datetime


def _sandbox_path(relative: str) -> Path:
    root = Path(load_sandbox_root_str()).resolve()
    candidate = (root / relative).resolve(strict=False)
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Đường dẫn mẫu nằm ngoài thư mục sandbox."
        ) from exc
    return candidate


@router.get("", response_model=list[DocumentTemplateResponse])
async def list_doc_templates(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[DocumentTemplateResponse]:
    await require_permission(session, user, "hr.profile.read")
    rows = list(
        (
            await session.scalars(
                select(DocumentTemplate).order_by(
                    DocumentTemplate.code, DocumentTemplate.version.desc()
                )
            )
        ).all()
    )
    await session.commit()
    return [
        DocumentTemplateResponse(
            id=row.id,
            code=row.code,
            name=row.name,
            company_id=row.company_id,
            category=row.category,
            version=row.version,
            relative_path=row.relative_path,
            sha256=row.sha256,
            required_placeholders=list(row.required_placeholders or []),
            is_active=row.is_active,
        )
        for row in rows
    ]


@router.post("", response_model=DocumentTemplateResponse, status_code=status.HTTP_201_CREATED)
async def register_doc_template(
    payload: DocumentTemplateCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DocumentTemplateResponse:
    await require_permission(session, user, "hr.employee.write")
    if payload.company_id is not None and await session.get(Company, payload.company_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Công ty không tồn tại")
    template_path = _sandbox_path(payload.relative_path)
    if not template_path.is_file() or template_path.suffix.casefold() != ".docx":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Không tìm thấy tệp mẫu .docx hợp lệ trong thư mục sandbox.",
        )
    sha256 = file_sha256(template_path)
    row = DocumentTemplate(
        code=payload.code.strip().upper(),
        name=payload.name.strip(),
        company_id=payload.company_id,
        category=payload.category,
        version=payload.version,
        relative_path=payload.relative_path.strip(),
        sha256=sha256,
        required_placeholders=payload.required_placeholders,
        is_active=True,
        created_by=user.id,
    )
    session.add(row)
    try:
        await session.flush()
        await append_audit(
            session,
            actor_user_id=user.id,
            action="doc_template_registered",
            object_type="document_template",
            object_id=str(row.id),
            metadata={"code": row.code, "version": row.version, "sha256": sha256},
            ip_or_channel="dashboard",
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Mã mẫu và phiên bản này đã tồn tại."
        ) from exc
    return DocumentTemplateResponse(
        id=row.id,
        code=row.code,
        name=row.name,
        company_id=row.company_id,
        category=row.category,
        version=row.version,
        relative_path=row.relative_path,
        sha256=row.sha256,
        required_placeholders=list(row.required_placeholders or []),
        is_active=row.is_active,
    )


@router.post(
    "/{template_id}/generate",
    response_model=GeneratedDocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def generate_document(
    template_id: uuid.UUID,
    payload: GenerateDocumentRequest,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> GeneratedDocumentResponse:
    await require_permission(session, user, "hr.employee.write")
    template = await session.get(DocumentTemplate, template_id)
    if template is None or not template.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy mẫu tài liệu hiệu lực.")
    if (
        template.company_id is not None
        and payload.company_id is not None
        and template.company_id != payload.company_id
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Mẫu tài liệu không khớp pháp nhân công ty đã chọn.",
        )

    output_name = Path(payload.output_name).name
    if output_name != payload.output_name or not output_name.casefold().endswith(".docx"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Tên tệp kết quả phải là tên .docx, không chứa đường dẫn.",
        )

    context: dict[str, Any] = {"today": date.today().strftime("%d/%m/%Y")}
    key = get_settings().field_encryption_key.get_secret_value()
    company_id = payload.company_id or template.company_id

    if payload.employee_id is not None:
        emp = await session.get(Employee, payload.employee_id)
        if emp is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Nhân viên không tồn tại.")
        if template.company_id and emp.company_id and template.company_id != emp.company_id:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Nhân viên không thuộc cùng công ty với mẫu tài liệu.",
            )
        company_id = company_id or emp.company_id
        dept_name = (
            await session.scalar(select(Department.name).where(Department.id == emp.department_id))
            if emp.department_id
            else ""
        )
        context.update(
            {
                "employee_code": emp.employee_code,
                "full_name": reveal_field(emp.full_name_enc, emp.full_name, key) or emp.full_name,
                "dob": emp.dob.strftime("%d/%m/%Y") if emp.dob else "",
                "position": emp.position or "",
                "department": dept_name or "",
                "work_email": emp.work_email or "",
                "phone": reveal_field(emp.phone_enc, emp.phone, key) or "",
                "national_id": reveal_field(emp.national_id_enc, None, key) or "",
                "permanent_address": reveal_field(emp.permanent_address_enc, None, key)
                or reveal_field(emp.address_enc, emp.address, key)
                or "",
            }
        )

    if company_id is not None:
        company = await session.get(Company, company_id)
        if company is not None:
            context.update(
                {
                    "company_code": company.code,
                    "company_name": company.name,
                    "company_tax_code": company.tax_code or "",
                    "company_legal_rep": company.legal_rep_name or "",
                    "company_address": company.address or "",
                }
            )

    context.update(payload.extra_context)
    template_path = _sandbox_path(template.relative_path)
    output_path = _sandbox_path(f"outbox/{output_name}")

    try:
        rendered = render_docx_template(
            template_path=template_path,
            expected_sha256=template.sha256,
            context=context,
            output_docx_path=output_path,
            libreoffice_path=os.getenv("LIBREOFFICE_PATH", "").strip() or None,
        )
    except TemplateIntegrityError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Tệp kết quả đã tồn tại trong outbox; hãy chọn tên khác."
        ) from exc
    except UndefinedError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Thiếu giá trị placeholder trong mẫu: {exc}",
        ) from exc

    record = GeneratedDocument(
        template_id=template.id,
        employee_id=payload.employee_id,
        company_id=company_id,
        output_docx_path=str(rendered.output_docx_path),
        output_docx_sha256=rendered.output_docx_sha256,
        preview_pdf_path=str(rendered.preview_pdf_path) if rendered.preview_pdf_path else None,
        preview_pdf_sha256=rendered.preview_pdf_sha256,
        generated_by=user.id,
        created_at=datetime.now(UTC),
    )
    session.add(record)
    await session.flush()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="document_generated",
        object_type="generated_document",
        object_id=str(record.id),
        metadata={
            "template_id": str(template.id),
            "docx_sha256": rendered.output_docx_sha256,
            "pdf_sha256": rendered.preview_pdf_sha256,
        },
        ip_or_channel="dashboard",
    )
    await session.commit()
    return GeneratedDocumentResponse(
        id=record.id,
        template_id=record.template_id,
        employee_id=record.employee_id,
        company_id=record.company_id,
        output_docx_path=record.output_docx_path,
        output_docx_sha256=record.output_docx_sha256,
        preview_pdf_path=record.preview_pdf_path,
        preview_pdf_sha256=record.preview_pdf_sha256,
        printed_at=record.printed_at,
        printer_name=record.printer_name,
        created_at=record.created_at,
    )


@router.get("/generated", response_model=list[GeneratedDocumentResponse])
async def list_generated_documents(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[GeneratedDocumentResponse]:
    await require_permission(session, user, "hr.profile.read")
    rows = list(
        (
            await session.scalars(
                select(GeneratedDocument).order_by(GeneratedDocument.created_at.desc()).limit(200)
            )
        ).all()
    )
    await session.commit()
    return [
        GeneratedDocumentResponse(
            id=row.id,
            template_id=row.template_id,
            employee_id=row.employee_id,
            company_id=row.company_id,
            output_docx_path=row.output_docx_path,
            output_docx_sha256=row.output_docx_sha256,
            preview_pdf_path=row.preview_pdf_path,
            preview_pdf_sha256=row.preview_pdf_sha256,
            printed_at=row.printed_at,
            printer_name=row.printer_name,
            created_at=row.created_at,
        )
        for row in rows
    ]
