"""Draft HR papers from Word templates for a chat request, after the sender confirms.

Templates are ``.docx`` files with ``{{ placeholder }}`` fields kept in the Desktop
Agent sandbox and registered with their SHA-256. The assistant may only:

* pick an active template the sender is allowed to use,
* fill fields from the employee profile (never typed by the model), and
* pass the few free-text fields the template asks the requester for.

Nothing is written until the sender confirms the one-time code; the stored payload is
then rendered against the template whose hash was recorded when drafting, saved to
``HR_AI/documents`` and sent back to the same chat. The paper is a draft for HR to
check and sign: the assistant never signs or issues anything.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jinja2 import UndefinedError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.models.hr import (
    Company,
    Department,
    DocumentTemplate,
    Employee,
    GeneratedDocument,
    User,
)
from apps.core.app.rbac.authorize import ResourceContext, authorize
from apps.core.app.security.pii import reveal_field
from apps.core.app.services.docxtpl_service import (
    TemplateIntegrityError,
    render_docx_template,
)
from apps.desktop_agent.config import load_sandbox_root_str

PERMISSION = "documents.generate"
OUTPUT_FOLDER = "HR_AI/documents"
MAX_FIELDS = 30
MAX_FIELD_CHARS = 500
PLACEHOLDER_RE = re.compile(r"^[a-z][a-z0-9_]{0,59}$")

# Filled from the profile and the clock; a requester can never set these.
AUTO_FIELD_LABELS = {
    "today": "ngày lập (dd/mm/yyyy)",
    "today_day": "ngày lập",
    "today_month": "tháng lập",
    "today_year": "năm lập",
    "employee_code": "mã nhân viên",
    "full_name": "họ tên",
    "dob": "ngày sinh",
    "position": "chức vụ",
    "department": "phòng ban",
    "work_email": "email công việc",
    "phone": "số điện thoại",
    "national_id": "số CCCD",
    "permanent_address": "địa chỉ thường trú",
    "company_code": "mã công ty",
    "company_name": "tên công ty",
    "company_tax_code": "mã số thuế",
    "company_legal_rep": "người đại diện pháp luật",
    "company_address": "địa chỉ công ty",
}


class DocumentError(ValueError):
    """A problem the requester can act on; safe to show them."""


def _today() -> date:
    return datetime.now(ZoneInfo(os.getenv("TZ", "Asia/Ho_Chi_Minh"))).date()


def sandbox_path(relative: str) -> Path:
    root = Path(load_sandbox_root_str()).resolve()
    candidate = (root / relative).resolve(strict=False)
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise DocumentError("Đường dẫn mẫu nằm ngoài thư mục sandbox.") from exc
    return candidate


def libreoffice_path() -> str | None:
    configured = os.getenv("LIBREOFFICE_PATH", "").strip()
    if configured:
        return configured
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    mac = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    return str(mac) if mac.is_file() else None


async def employee_context(
    session: AsyncSession, employee: Employee | None, company_id: uuid.UUID | None
) -> dict[str, str]:
    """Profile and date fields; decrypts sensitive fields only for an authorised caller."""
    today = _today()
    context = {
        "today": f"{today:%d/%m/%Y}",
        "today_day": f"{today:%d}",
        "today_month": f"{today:%m}",
        "today_year": f"{today:%Y}",
    }
    key = get_settings().field_encryption_key.get_secret_value()
    if employee is not None:
        company_id = company_id or employee.company_id
        department = (
            await session.scalar(
                select(Department.name).where(Department.id == employee.department_id)
            )
            if employee.department_id
            else None
        )
        context.update(
            {
                "employee_code": employee.employee_code,
                "full_name": reveal_field(employee.full_name_enc, employee.full_name, key)
                or employee.full_name,
                "dob": employee.dob.strftime("%d/%m/%Y") if employee.dob else "",
                "position": employee.position or "",
                "department": department or "",
                "work_email": employee.work_email or "",
                "phone": reveal_field(employee.phone_enc, employee.phone, key) or "",
                "national_id": reveal_field(employee.national_id_enc, None, key) or "",
                "permanent_address": reveal_field(employee.permanent_address_enc, None, key)
                or reveal_field(employee.address_enc, employee.address, key)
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
    return context


def requester_fields(template: DocumentTemplate) -> list[str]:
    """Placeholders the requester supplies (everything not filled automatically)."""
    return [
        name for name in (template.required_placeholders or []) if name not in AUTO_FIELD_LABELS
    ]


def field_label(template: DocumentTemplate, name: str) -> str:
    labels = template.field_labels or {}
    return str(labels.get(name) or AUTO_FIELD_LABELS.get(name) or name.replace("_", " "))


async def _scope(session: AsyncSession, user: User, employee: Employee) -> str | None:
    decision = await authorize(
        session,
        user,
        PERMISSION,
        ResourceContext(employee_id=employee.id, department_id=employee.department_id),
        channel="agent_tool",
    )
    return decision.effective_scope if decision.allowed else None


async def usable_templates(session: AsyncSession, user: User) -> list[DocumentTemplate]:
    """Active templates the user may request: everyone gets 'self' ones, HR-scope all."""
    rows = list(
        (
            await session.scalars(
                select(DocumentTemplate)
                .where(DocumentTemplate.is_active.is_(True))
                .order_by(DocumentTemplate.code, DocumentTemplate.version.desc())
            )
        ).all()
    )
    latest: dict[str, DocumentTemplate] = {}
    for row in rows:
        latest.setdefault(row.code, row)
    decision = await authorize(session, user, PERMISSION, channel="agent_tool")
    if not decision.allowed:
        return []
    beyond_self = decision.effective_scope in {"department", "all"}
    return [row for row in latest.values() if row.audience == "self" or beyond_self]


async def resolve_template(session: AsyncSession, code: str) -> DocumentTemplate:
    template = await session.scalar(
        select(DocumentTemplate)
        .where(
            DocumentTemplate.code == code.strip().upper(),
            DocumentTemplate.is_active.is_(True),
        )
        .order_by(DocumentTemplate.version.desc())
        .limit(1)
    )
    if template is None:
        raise DocumentError("Không có mẫu giấy tờ này; hãy xem danh sách mẫu.")
    return template


async def check_request(
    session: AsyncSession,
    user: User,
    template: DocumentTemplate,
    employee: Employee,
    fields: dict[str, Any],
) -> dict[str, str]:
    """Check permission and fields; return the cleaned requester fields."""
    scope = await _scope(session, user, employee)
    if scope is None:
        raise DocumentError("Bạn không có quyền soạn giấy tờ cho nhân viên này.")
    if template.audience != "self" and scope not in {"department", "all"}:
        raise DocumentError("Mẫu này do HR soạn; bạn có thể nhờ HR qua yêu cầu cấp giấy tờ.")
    if employee.status == "terminated" and template.audience == "self":
        raise DocumentError("Hồ sơ nhân viên này đã nghỉ việc.")
    allowed = requester_fields(template)
    if len(fields) > MAX_FIELDS:
        raise DocumentError("Quá nhiều trường thông tin.")
    unknown = [name for name in fields if name not in allowed]
    if unknown:
        raise DocumentError(
            "Mẫu này không có các trường: "
            + ", ".join(sorted(unknown))
            + ". Họ tên, mã nhân viên, chức vụ… được lấy từ hồ sơ."
        )
    cleaned = {
        name: " ".join(str(value).split())[:MAX_FIELD_CHARS]
        for name, value in fields.items()
        if str(value).strip()
    }
    missing = [name for name in allowed if name not in cleaned]
    if missing:
        raise DocumentError(
            "Cần thêm: " + "; ".join(f"{field_label(template, n)} ({n})" for n in missing)
        )
    return cleaned


def output_name(employee: Employee, template: DocumentTemplate) -> str:
    stamp = datetime.now(ZoneInfo(os.getenv("TZ", "Asia/Ho_Chi_Minh"))).strftime("%Y%m%d-%H%M%S")
    safe_code = re.sub(r"[^A-Za-z0-9-]", "-", employee.employee_code)[:30]
    return f"{safe_code}_{template.code}_v{template.version}_{stamp}.docx"


async def render(
    session: AsyncSession,
    user: User,
    template: DocumentTemplate,
    employee: Employee,
    fields: dict[str, str],
    *,
    channel: str,
) -> GeneratedDocument:
    """Render the template; the caller has already checked permission and fields."""
    from apps.core.app.services.audit import append_audit

    context = await employee_context(session, employee, template.company_id)
    context.update(fields)
    template_path = sandbox_path(template.relative_path)
    target = sandbox_path(f"{OUTPUT_FOLDER}/{output_name(employee, template)}")
    try:
        rendered = await asyncio.to_thread(
            render_docx_template,
            template_path=template_path,
            expected_sha256=template.sha256,
            context=context,
            output_docx_path=target,
            libreoffice_path=libreoffice_path(),
        )
    except TemplateIntegrityError as exc:
        raise DocumentError("Tệp mẫu đã bị thay đổi sau khi đăng ký; HR cần đăng ký lại.") from exc
    except FileNotFoundError as exc:
        raise DocumentError("Không tìm thấy tệp mẫu trên máy HR.") from exc
    except FileExistsError as exc:
        raise DocumentError("Trùng tên tệp kết quả; hãy thử lại sau ít giây.") from exc
    except UndefinedError as exc:
        raise DocumentError("Mẫu cần một trường chưa được khai báo; HR cần kiểm tra mẫu.") from exc
    record = GeneratedDocument(
        template_id=template.id,
        employee_id=employee.id,
        company_id=template.company_id or employee.company_id,
        output_docx_path=str(rendered.output_docx_path),
        output_docx_sha256=rendered.output_docx_sha256,
        preview_pdf_path=str(rendered.preview_pdf_path) if rendered.preview_pdf_path else None,
        preview_pdf_sha256=rendered.preview_pdf_sha256,
        generated_by=user.id,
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
            "template_code": template.code,
            "template_version": template.version,
            "employee_id": str(employee.id),
            "docx_sha256": rendered.output_docx_sha256,
            "pdf_sha256": rendered.preview_pdf_sha256,
        },
        ip_or_channel=channel,
    )
    return record


__all__ = [
    "AUTO_FIELD_LABELS",
    "DocumentError",
    "PERMISSION",
    "check_request",
    "employee_context",
    "field_label",
    "render",
    "requester_fields",
    "resolve_template",
    "usable_templates",
]
