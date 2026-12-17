from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from pathlib import Path

import openpyxl  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.config import get_settings
from apps.core.app.db import SessionLocal
from apps.core.app.models.hr import Employee, EmployeeVehicle
from apps.core.app.security.pii import (
    normalize_search_text,
    protect_full_name,
    protect_vehicle_plate,
)


@dataclass(frozen=True, slots=True)
class ParsedVehicleRow:
    owner_name: str
    license_plate: str
    color: str | None
    brand_model: str | None
    vehicle_type: str
    notes: str | None


def _normalize_vehicle_type(raw: str | None) -> str:
    folded = normalize_search_text(raw or "")
    if "o to" in folded or "oto" in folded or "car" in folded:
        return "car"
    if "xe dap" in folded or "bicycle" in folded:
        return "bicycle"
    if "xe may" in folded or "motorbike" in folded or not folded:
        return "motorbike"
    return "other"


def parse_vehicles_xlsx(xlsx_path: Path, sheet_name: str = "Vé xe") -> list[ParsedVehicleRow]:
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    if sheet_name not in wb.sheetnames:
        raise ValueError(f"Không tìm thấy sheet '{sheet_name}' trong {xlsx_path}")
    ws = wb[sheet_name]

    header_row_idx: int | None = None
    col_map: dict[str, int] = {}
    for row_idx in range(1, ws.max_row + 1):
        cells = [
            normalize_search_text(str(ws.cell(row_idx, col).value or ""))
            for col in range(1, min(ws.max_column + 1, 15))
        ]
        if any("bien kiem soat" in cell for cell in cells):
            header_row_idx = row_idx
            for col_offset, label in enumerate(cells, start=1):
                if "chu xe" in label or "ho ten" in label:
                    col_map["owner_name"] = col_offset
                elif "bien kiem soat" in label or "bien so" in label:
                    col_map["license_plate"] = col_offset
                elif "mau xe" in label:
                    col_map["color"] = col_offset
                elif "hieu xe" in label or "hang xe" in label:
                    col_map["brand_model"] = col_offset
                elif "loai xe" in label:
                    col_map["vehicle_type"] = col_offset
                elif "ghi chu" in label:
                    col_map["notes"] = col_offset
            break

    if header_row_idx is None or "license_plate" not in col_map:
        raise ValueError("Không tìm thấy tiêu đề cột 'Biển kiểm soát'")

    parsed: list[ParsedVehicleRow] = []
    for row_idx in range(header_row_idx + 1, ws.max_row + 1):
        raw_plate = ws.cell(row_idx, col_map["license_plate"]).value
        raw_owner = (
            ws.cell(row_idx, col_map["owner_name"]).value if "owner_name" in col_map else None
        )
        if raw_plate is None:
            first_col = str(ws.cell(row_idx, 1).value or "")
            if "tổng số" in first_col.casefold():
                break
            continue
        plate = " ".join(str(raw_plate).strip().split())
        owner = " ".join(str(raw_owner or "").strip().split())
        if not plate:
            continue
        color_val = ws.cell(row_idx, col_map["color"]).value if "color" in col_map else None
        brand_val = (
            ws.cell(row_idx, col_map["brand_model"]).value if "brand_model" in col_map else None
        )
        vtype_val = (
            ws.cell(row_idx, col_map["vehicle_type"]).value if "vehicle_type" in col_map else None
        )
        notes_val = ws.cell(row_idx, col_map["notes"]).value if "notes" in col_map else None
        parsed.append(
            ParsedVehicleRow(
                owner_name=owner,
                license_plate=plate,
                color=str(color_val).strip() if color_val else None,
                brand_model=str(brand_val).strip() if brand_val else None,
                vehicle_type=_normalize_vehicle_type(str(vtype_val) if vtype_val else None),
                notes=str(notes_val).strip() if notes_val else None,
            )
        )
    return parsed


async def upsert_vehicles(
    session: AsyncSession, rows: list[ParsedVehicleRow], key: str
) -> dict[str, int]:
    created = 0
    updated = 0
    linked = 0
    for row in rows:
        protected_plate = protect_vehicle_plate(row.license_plate, key)
        protected_owner = protect_full_name(row.owner_name, key) if row.owner_name else None
        matched_employee_id = None
        if protected_owner is not None:
            matched_employee_id = await session.scalar(
                select(Employee.id).where(Employee.full_name_hmac == protected_owner.hmac)
            )
            if matched_employee_id is not None:
                linked += 1

        existing = await session.scalar(
            select(EmployeeVehicle).where(
                EmployeeVehicle.license_plate_hmac == protected_plate.hmac
            )
        )
        if existing is None:
            session.add(
                EmployeeVehicle(
                    employee_id=matched_employee_id,
                    owner_name_masked=protected_owner.masked if protected_owner else None,
                    owner_name_enc=protected_owner.encrypted if protected_owner else None,
                    owner_name_hmac=protected_owner.hmac if protected_owner else None,
                    license_plate_masked=protected_plate.masked,
                    license_plate_enc=protected_plate.encrypted,
                    license_plate_hmac=protected_plate.hmac,
                    color=row.color,
                    brand_model=row.brand_model,
                    vehicle_type=row.vehicle_type,
                    monthly_parking_enrolled=True,
                    is_active=True,
                    notes=row.notes,
                )
            )
            created += 1
        else:
            if matched_employee_id is not None and existing.employee_id is None:
                existing.employee_id = matched_employee_id
            if protected_owner is not None:
                existing.owner_name_masked = protected_owner.masked
                existing.owner_name_enc = protected_owner.encrypted
                existing.owner_name_hmac = protected_owner.hmac
            existing.color = row.color
            existing.brand_model = row.brand_model
            existing.vehicle_type = row.vehicle_type
            existing.notes = row.notes
            updated += 1
    await session.commit()
    return {"created": created, "updated": updated, "linked": linked, "total": len(rows)}


async def _run(xlsx: Path, sheet: str) -> None:
    key = get_settings().field_encryption_key.get_secret_value()
    if not key:
        raise SystemExit("FIELD_ENCRYPTION_KEY is required")
    rows = parse_vehicles_xlsx(xlsx, sheet_name=sheet)
    async with SessionLocal() as session:
        summary = await upsert_vehicles(session, rows, key)
    print(
        f"Imported vehicles: total={summary['total']} created={summary['created']} "
        f"updated={summary['updated']} linked={summary['linked']}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Import monthly vehicles from HR Excel workbook")
    parser.add_argument("--xlsx", required=True, type=Path)
    parser.add_argument("--sheet", default="Vé xe")
    args = parser.parse_args()
    asyncio.run(_run(args.xlsx, args.sheet))


if __name__ == "__main__":
    main()
