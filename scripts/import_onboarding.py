from __future__ import annotations

import argparse
import asyncio
import csv
import re
from datetime import date, datetime
from pathlib import Path

import openpyxl  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.db import SessionLocal
from apps.core.app.models.hr import Company, Department, Employee, EmployeeCode, EmployeeVehicle
from apps.core.app.security.crypto import encrypt_field
from apps.core.app.security.pii import (
    normalize_search_text,
    protect_email,
    protect_full_name,
    protect_phone,
)

HEADER_ALIASES: dict[str, str] = {
    "ma nhan vien": "employee_code",
    "ma nv": "employee_code",
    "employee_code": "employee_code",
    "ho va ten": "full_name",
    "ho ten": "full_name",
    "full_name": "full_name",
    "ngay sinh": "dob",
    "dob": "dob",
    "gioi tinh": "gender",
    "gender": "gender",
    "email lam viec": "work_email",
    "work_email": "work_email",
    "email ca nhan": "personal_email",
    "personal_email": "personal_email",
    "email nguoi tra loi": "form_respondent_email",
    "email address": "form_respondent_email",
    "so dien thoai": "phone",
    "sdt": "phone",
    "phone": "phone",
    "so cccd": "national_id",
    "cccd": "national_id",
    "national_id": "national_id",
    "ngay cap cccd": "cccd_issue_date",
    "ho khau thuong tru": "permanent_address",
    "dia chi tam tru": "temporary_address",
    "cong ty": "company_code",
    "phong ban": "department_name",
    "vi tri": "position",
    "position": "position",
    "ngay bat dau": "hire_date",
    "hire_date": "hire_date",
    "ma sinh vien": "hust_student_id",
    "tai khoan notion": "notion_email",
    "discord": "discord_username",
    "facebook": "facebook_url",
    "loai ma": "code_type",
}


def infer_code_type(code_value: str, explicit: str | None = None) -> str:
    if explicit:
        upper = explicit.strip().upper()
        if upper in {"BOD", "TTS", "PART_TIME", "FULL_TIME", "OTHER"}:
            return upper
    upper = code_value.strip().upper()
    if re.fullmatch(r"B\d+", upper):
        return "BOD"
    if upper.startswith("INT"):
        return "TTS"
    if upper.startswith("PT"):
        return "PART_TIME"
    if re.fullmatch(r"\d{4,6}", upper):
        return "FULL_TIME"
    return "OTHER"


def _parse_date(raw: object) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    text = str(raw).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _normalize_row(raw_row: dict[str, object]) -> dict[str, object]:
    out: dict[str, object] = {}
    for header, val in raw_row.items():
        if not header:
            continue
        norm_header = normalize_search_text(header)
        mapped = HEADER_ALIASES.get(norm_header)
        if mapped is None:
            for alias, target in HEADER_ALIASES.items():
                if alias in norm_header:
                    mapped = target
                    break
        if mapped and val is not None and str(val).strip():
            out[mapped] = val
    return out


def load_onboarding_rows(path: Path, sheet: str | None = None) -> list[dict[str, object]]:
    suffix = path.suffix.casefold()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            return [_normalize_row(dict(row)) for row in reader]
    if suffix in {".xlsx", ".xlsm"}:
        wb = openpyxl.load_workbook(path, data_only=True)
        ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb.active
        if ws is None:
            return []
        headers = [str(ws.cell(1, col).value or "").strip() for col in range(1, ws.max_column + 1)]
        rows: list[dict[str, object]] = []
        for r in range(2, ws.max_row + 1):
            raw_dict = {headers[c - 1]: ws.cell(r, c).value for c in range(1, len(headers) + 1)}
            norm = _normalize_row(raw_dict)
            if norm.get("employee_code") and norm.get("full_name"):
                rows.append(norm)
        return rows
    raise ValueError(f"Unsupported onboarding file format: {path.suffix}")


async def import_onboarding_rows(
    session: AsyncSession, rows: list[dict[str, object]], key: str
) -> dict[str, int]:
    created = 0
    skipped = 0
    codes_added = 0
    vehicles_linked = 0

    for row in rows:
        code = str(row.get("employee_code") or "").strip()
        full_name = str(row.get("full_name") or "").strip()
        if not code or not full_name:
            skipped += 1
            continue

        existing = await session.scalar(select(Employee).where(Employee.employee_code == code))
        protected_name = protect_full_name(full_name, key)

        if existing is None:
            company_id = None
            raw_company = str(row.get("company_code") or "").strip()
            if raw_company:
                company_id = await session.scalar(
                    select(Company.id).where(
                        (Company.code == raw_company.upper()) | (Company.name == raw_company)
                    )
                )
            dept_id = None
            raw_dept = str(row.get("department_name") or "").strip()
            if raw_dept:
                dept = await session.scalar(select(Department).where(Department.name == raw_dept))
                if dept is None:
                    dept = Department(name=raw_dept)
                    session.add(dept)
                    await session.flush()
                dept_id = dept.id

            raw_phone = str(row.get("phone") or "").strip()
            protected_phone = protect_phone(raw_phone, key) if raw_phone else None
            raw_pemail = str(row.get("personal_email") or "").strip().casefold()
            protected_pemail = protect_email(raw_pemail, key) if raw_pemail else None
            raw_cccd = str(row.get("national_id") or "").strip()
            raw_perm = str(row.get("permanent_address") or "").strip()
            raw_temp = str(row.get("temporary_address") or "").strip()

            existing = Employee(
                employee_code=code,
                full_name=protected_name.masked,
                full_name_enc=protected_name.encrypted,
                full_name_hmac=protected_name.hmac,
                dob=_parse_date(row.get("dob")),
                gender=str(row.get("gender")).strip() if row.get("gender") else None,
                work_email=str(row.get("work_email")).strip().casefold()
                if row.get("work_email")
                else None,
                personal_email=protected_pemail.masked if protected_pemail else None,
                personal_email_enc=protected_pemail.encrypted if protected_pemail else None,
                personal_email_hmac=protected_pemail.hmac if protected_pemail else None,
                form_respondent_email=str(row.get("form_respondent_email")).strip().casefold()
                if row.get("form_respondent_email")
                else None,
                phone=protected_phone.masked if protected_phone else None,
                phone_enc=protected_phone.encrypted if protected_phone else None,
                company_id=company_id,
                department_id=dept_id,
                position=str(row.get("position")).strip() if row.get("position") else None,
                hire_date=_parse_date(row.get("hire_date")),
                national_id_enc=encrypt_field(raw_cccd, key) if raw_cccd else None,
                cccd_issue_date=_parse_date(row.get("cccd_issue_date")),
                permanent_address_enc=encrypt_field(raw_perm, key) if raw_perm else None,
                temporary_address_enc=encrypt_field(raw_temp, key) if raw_temp else None,
                hust_student_id=str(row.get("hust_student_id")).strip()
                if row.get("hust_student_id")
                else None,
                notion_email=str(row.get("notion_email")).strip().casefold()
                if row.get("notion_email")
                else None,
                discord_username=str(row.get("discord_username")).strip()
                if row.get("discord_username")
                else None,
                facebook_url=str(row.get("facebook_url")).strip()
                if row.get("facebook_url")
                else None,
                row_version=1,
            )
            session.add(existing)
            await session.flush()
            created += 1
        else:
            skipped += 1

        existing_code = await session.scalar(
            select(EmployeeCode).where(EmployeeCode.code_value == code)
        )
        if existing_code is None:
            session.add(
                EmployeeCode(
                    employee_id=existing.id,
                    code_type=infer_code_type(
                        code, str(row.get("code_type")) if row.get("code_type") else None
                    ),
                    code_value=code,
                    issued_date=_parse_date(row.get("hire_date")),
                    effective_date=_parse_date(row.get("hire_date")),
                    status="active",
                )
            )
            codes_added += 1

        unlinked_vehicles = list(
            (
                await session.scalars(
                    select(EmployeeVehicle).where(
                        EmployeeVehicle.employee_id.is_(None),
                        EmployeeVehicle.owner_name_hmac == protected_name.hmac,
                    )
                )
            ).all()
        )
        for vehicle in unlinked_vehicles:
            vehicle.employee_id = existing.id
            vehicles_linked += 1

    await session.commit()
    return {
        "created": created,
        "skipped": skipped,
        "codes_added": codes_added,
        "vehicles_linked": vehicles_linked,
    }


async def _run(path: Path, sheet: str | None) -> None:
    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise SystemExit("FIELD_ENCRYPTION_KEY is required")
    rows = load_onboarding_rows(path, sheet=sheet)
    async with SessionLocal() as session:
        summary = await import_onboarding_rows(session, rows, key)
    print(
        f"Onboarding ETL: created={summary['created']} skipped={summary['skipped']} "
        f"codes_added={summary['codes_added']} vehicles_linked={summary['vehicles_linked']}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Import onboarding CSV/XLSX into Postgres")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--sheet", default=None)
    args = parser.parse_args()
    asyncio.run(_run(args.input, args.sheet))


if __name__ == "__main__":
    main()
