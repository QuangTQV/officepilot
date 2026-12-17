from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from jinja2 import UndefinedError
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.db import get_db
from apps.core.app.models.hr import (
    Company,
    DocumentTemplate,
    Employee,
    GeneratedDocument,
    User,
)
from apps.core.app.services import hr_documents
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
    audience: Literal["self", "hr"] = "hr"
    description: str | None = Field(default=None, max_length=1000)
    field_labels: dict[str, str] = Field(default_factory=dict, max_length=100)


class DocumentTemplateUpdate(BaseModel):
    is_active: bool | None = None
    name: str | None = Field(default=None, min_length=2, max_length=200)
    audience: Literal["self", "hr"] | None = None
    description: str | None = Field(default=None, max_length=1000)
    field_labels: dict[str, str] | None = Field(default=None, max_length=100)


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
    audience: str
    description: str | None
    field_labels: dict[str, str]
    requester_fields: list[str]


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


TEMPLATE_PERMISSION = "documents.template.manage"
TEMPLATE_FOLDER = "HR_AI/templates/documents"
MAX_TEMPLATE_BYTES = 15 * 1024 * 1024


def _response(row: DocumentTemplate) -> DocumentTemplateResponse:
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
        audience=row.audience,
        description=row.description,
        field_labels=dict(row.field_labels or {}),
        requester_fields=hr_documents.requester_fields(row),
    )


def detect_placeholders(path: Path) -> list[str]:
    """Placeholders used by a docxtpl template; refuses names a requester could not type."""
    from docxtpl import DocxTemplate  # type: ignore[import-untyped]

    try:
        names = sorted(DocxTemplate(str(path)).get_undeclared_template_variables())
    except Exception as exc:  # docx or Jinja syntax problems
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Không đọc được trường {{ ... }} trong mẫu; kiểm tra lại cú pháp.",
        ) from exc
    bad = [name for name in names if not hr_documents.PLACEHOLDER_RE.match(name)]
    if bad:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Tên trường chỉ dùng chữ thường không dấu, số và dấu gạch dưới: " + ", ".join(bad),
        )
    return names


def _clean_labels(labels: dict[str, str], placeholders: list[str]) -> dict[str, str]:
    unknown = [name for name in labels if name not in placeholders]
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Nhãn cho trường không có trong mẫu: " + ", ".join(sorted(unknown)),
        )
    return {name: " ".join(str(text).split())[:120] for name, text in labels.items()}


async def _register(
    session: AsyncSession,
    user: User,
    *,
    code: str,
    name: str,
    company_id: uuid.UUID | None,
    category: str,
    version: int,
    relative_path: str,
    audience: str,
    description: str | None,
    field_labels: dict[str, str],
) -> DocumentTemplate:
    if company_id is not None and await session.get(Company, company_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Công ty không tồn tại")
    template_path = _sandbox_path(relative_path)
    if not template_path.is_file() or template_path.suffix.casefold() != ".docx":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Không tìm thấy tệp mẫu .docx hợp lệ trong thư mục sandbox.",
        )
    placeholders = detect_placeholders(template_path)
    sha256 = file_sha256(template_path)
    row = DocumentTemplate(
        code=code.strip().upper(),
        name=name.strip(),
        company_id=company_id,
        category=category,
        version=version,
        relative_path=relative_path.strip(),
        sha256=sha256,
        required_placeholders=placeholders,
        is_active=True,
        audience=audience,
        description=(description or "").strip() or None,
        field_labels=_clean_labels(field_labels, placeholders),
        created_by=user.id,
    )
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Mã mẫu và phiên bản này đã tồn tại."
        ) from exc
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
    return row


@router.get("", response_model=list[DocumentTemplateResponse])
async def list_doc_templates(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[DocumentTemplateResponse]:
    await require_permission(session, user, TEMPLATE_PERMISSION)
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
    return [_response(row) for row in rows]


@router.post("", response_model=DocumentTemplateResponse, status_code=status.HTTP_201_CREATED)
async def register_doc_template(
    payload: DocumentTemplateCreate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DocumentTemplateResponse:
    await require_permission(session, user, TEMPLATE_PERMISSION)
    row = await _register(
        session,
        user,
        code=payload.code,
        name=payload.name,
        company_id=payload.company_id,
        category=payload.category,
        version=payload.version,
        relative_path=payload.relative_path,
        audience=payload.audience,
        description=payload.description,
        field_labels=payload.field_labels,
    )
    return _response(row)


@router.post(
    "/upload", response_model=DocumentTemplateResponse, status_code=status.HTTP_201_CREATED
)
async def upload_doc_template(
    file: UploadFile = File(...),  # noqa: B008
    code: str = Form(..., min_length=2, max_length=80, pattern=r"^[A-Za-z0-9_-]+$"),
    name: str = Form(..., min_length=2, max_length=200),
    category: Literal["contract", "handover", "decision", "parking", "other"] = Form("other"),
    audience: Literal["self", "hr"] = Form("hr"),
    description: str = Form("", max_length=1000),
    field_labels: str = Form("{}", max_length=20000),
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DocumentTemplateResponse:
    await require_permission(session, user, TEMPLATE_PERMISSION)
    if not (file.filename or "").casefold().endswith(".docx"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Chỉ nhận tệp .docx.")
    data = await file.read(MAX_TEMPLATE_BYTES + 1)
    if len(data) > MAX_TEMPLATE_BYTES or not data.startswith(b"PK"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Tệp không phải .docx hợp lệ hoặc quá 15 MB."
        )
    try:
        labels = json.loads(field_labels or "{}")
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Nhãn trường phải là JSON."
        ) from exc
    if not isinstance(labels, dict):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Nhãn trường phải là JSON.")
    clean_code = code.strip().upper()
    version = (
        await session.scalar(
            select(DocumentTemplate.version)
            .where(DocumentTemplate.code == clean_code)
            .order_by(DocumentTemplate.version.desc())
            .limit(1)
        )
        or 0
    ) + 1
    relative = f"{TEMPLATE_FOLDER}/{clean_code}_v{version}.docx"
    target = _sandbox_path(relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise HTTPException(status.HTTP_409_CONFLICT, "Tệp mẫu phiên bản này đã có trên máy.")
    target.write_bytes(data)
    try:
        row = await _register(
            session,
            user,
            code=clean_code,
            name=name,
            company_id=None,
            category=category,
            version=version,
            relative_path=relative,
            audience=audience,
            description=description,
            field_labels={str(k): str(v) for k, v in labels.items()},
        )
    except HTTPException:
        target.unlink(missing_ok=True)
        raise
    # Older versions stop being offered once a new one is in place.
    for older in (
        await session.scalars(
            select(DocumentTemplate).where(
                DocumentTemplate.code == clean_code, DocumentTemplate.id != row.id
            )
        )
    ).all():
        older.is_active = False
    await session.commit()
    return _response(row)


@router.patch("/{template_id}", response_model=DocumentTemplateResponse)
async def update_doc_template(
    template_id: uuid.UUID,
    payload: DocumentTemplateUpdate,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DocumentTemplateResponse:
    await require_permission(session, user, TEMPLATE_PERMISSION)
    row = await session.get(DocumentTemplate, template_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy mẫu.")
    changes = payload.model_dump(exclude_unset=True)
    if "field_labels" in changes and changes["field_labels"] is not None:
        row.field_labels = _clean_labels(
            changes["field_labels"], list(row.required_placeholders or [])
        )
    for key in ("is_active", "name", "audience"):
        if changes.get(key) is not None:
            setattr(row, key, changes[key])
    if "description" in changes:
        row.description = (changes["description"] or "").strip() or None
    await append_audit(
        session,
        actor_user_id=user.id,
        action="doc_template_updated",
        object_type="document_template",
        object_id=str(row.id),
        metadata={"fields": sorted(changes)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return _response(row)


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
    await require_permission(session, user, TEMPLATE_PERMISSION)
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

    company_id = payload.company_id or template.company_id
    emp = None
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
    context: dict[str, Any] = dict(await hr_documents.employee_context(session, emp, company_id))
    context.update(payload.extra_context)
    template_path = _sandbox_path(template.relative_path)
    output_path = _sandbox_path(f"outbox/{output_name}")

    try:
        rendered = render_docx_template(
            template_path=template_path,
            expected_sha256=template.sha256,
            context=context,
            output_docx_path=output_path,
            libreoffice_path=hr_documents.libreoffice_path(),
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
    await require_permission(session, user, TEMPLATE_PERMISSION)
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
