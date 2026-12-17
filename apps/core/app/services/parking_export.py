from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import date

import openpyxl  # type: ignore[import-untyped]
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # type: ignore[import-untyped]

MOTORBIKE_MONTHLY_VND = 100_000
CAR_MONTHLY_VND = 1_500_000


@dataclass(frozen=True, slots=True)
class ParkingExportRow:
    owner_name: str
    license_plate: str
    color: str
    brand_model: str
    vehicle_type: str
    notes: str = ""


def build_monthly_parking_xlsx(
    rows: list[ParkingExportRow],
    *,
    month_label: str,
    company_header: str = "Công ty CP A-Star Group - Tầng 6",
    contact_name: str = "Phòng HCNS",
    registration_date: date | None = None,
) -> tuple[bytes, dict[str, int]]:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Vé xe"

    bold = Font(bold=True)
    title_font = Font(bold=True, size=14)
    header_fill = PatternFill(start_color="E8EEF5", end_color="E8EEF5", fill_type="solid")
    thin = Side(style="thin", color="CCCCCC")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    ws.merge_cells("A1:G1")
    ws["A1"] = f"PHIẾU ĐĂNG KÝ GỬI XE THÁNG {month_label}"
    ws["A1"].font = title_font
    ws["A1"].alignment = Alignment(horizontal="center")

    reg_day = (registration_date or date.today()).strftime("%d/%m/%Y")
    ws["A3"] = "THÔNG TIN KHÁCH HÀNG ĐĂNG KÝ"
    ws["A3"].font = bold
    ws["A4"] = f"Khách hàng: {contact_name}"
    ws["E4"] = company_header
    ws["E5"] = f"Ngày đăng ký: {reg_day}"

    ws["A7"] = "THÔNG TIN ĐĂNG KÝ XE"
    ws["A7"].font = bold

    headers = ["STT", "Chủ xe", "Biển kiểm soát", "Màu xe", "Loại hiệu xe", "Loại xe", "Ghi chú"]
    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(8, col_idx, header)
        cell.font = bold
        cell.fill = header_fill
        cell.border = border
        cell.alignment = Alignment(horizontal="center")

    car_count = 0
    motorbike_count = 0
    row_cursor = 9
    for idx, item in enumerate(rows, start=1):
        is_car = item.vehicle_type == "car"
        if is_car:
            car_count += 1
            type_label = "Xe ô tô"
        else:
            motorbike_count += 1
            type_label = "Xe máy" if item.vehicle_type == "motorbike" else item.vehicle_type
        values = [
            idx,
            item.owner_name,
            item.license_plate,
            item.color,
            item.brand_model,
            type_label,
            item.notes,
        ]
        for col_idx, value in enumerate(values, start=1):
            cell = ws.cell(row_cursor, col_idx, value)
            cell.border = border
        row_cursor += 1

    total_vehicles = len(rows)
    total_vnd = motorbike_count * MOTORBIKE_MONTHLY_VND + car_count * CAR_MONTHLY_VND

    ws.cell(
        row_cursor,
        1,
        f"Tổng số lượng xe đăng ký: {total_vehicles} xe (Danh sách chi tiết đính kèm)",
    ).font = bold
    row_cursor += 2
    ws.cell(
        row_cursor,
        1,
        "Thanh toán chuyển khoản: Công ty TNHH Xây dựng Ba Đình - ICT | "
        "STK: 6317889-001 tại Ngân hàng TNHH Indovina - CN Thiên Long | "
        f"Nội dung: Công ty A-Star Group thanh toán tiền xe tháng {month_label}",
    )
    row_cursor += 1
    ws.cell(
        row_cursor,
        1,
        f"Xe máy: {motorbike_count} x 100.000 + Ô tô: {car_count} x 1.500.000 = "
        f"{total_vnd:,} VNĐ".replace(",", "."),
    ).font = bold

    widths = [6, 26, 18, 18, 22, 12, 24]
    for col_idx, width in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width

    buf = io.BytesIO()
    wb.save(buf)
    summary = {
        "total_vehicles": total_vehicles,
        "motorbike_count": motorbike_count,
        "car_count": car_count,
        "total_vnd": total_vnd,
    }
    return buf.getvalue(), summary
