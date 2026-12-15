from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest
from cryptography.fernet import Fernet

from scripts.import_onboarding import infer_code_type, load_onboarding_rows
from scripts.import_vehicles_xlsx import parse_vehicles_xlsx


def test_parse_vehicles_xlsx_reads_ve_xe_table(tmp_path: Path) -> None:
    xlsx = tmp_path / "hr.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Vé xe"
    ws.append(["THÔNG TIN ĐĂNG KÝ XE"])
    ws.append(["STT", "Chủ xe", "Biển kiểm soát", "Màu xe", "Loại hiệu xe", "Loại xe", "Ghi chú"])
    ws.append([1, "Nguyễn Văn A", "30F - 58613", "Trắng", "Ford", "Xe ô tô", None])
    ws.append([2, "Trần Thị B", "29X2 - 12897", "Đen", "Airblade", "Xe máy", "Vé tháng"])
    ws.append(["Tổng số lượng xe đăng ký: 2 xe"])
    wb.save(xlsx)

    rows = parse_vehicles_xlsx(xlsx)
    assert len(rows) == 2
    assert rows[0].owner_name == "Nguyễn Văn A"
    assert rows[0].license_plate == "30F - 58613"
    assert rows[0].vehicle_type == "car"
    assert rows[1].vehicle_type == "motorbike"
    assert rows[1].notes == "Vé tháng"


def test_onboarding_csv_and_code_type_inference(tmp_path: Path) -> None:
    csv_path = tmp_path / "onboarding.csv"
    csv_path.write_text(
        "Mã nhân viên,Họ và tên,Email làm việc,Số điện thoại,Mã sinh viên\n"
        "INT0042,Lê Minh Anh,anh@a-star.group,0912345678,20221234\n"
        "PT0007,Phạm Quốc Bảo,bao@a-star.group,0987654321,\n",
        encoding="utf-8",
    )
    rows = load_onboarding_rows(csv_path)
    assert len(rows) == 2
    assert rows[0]["employee_code"] == "INT0042"
    assert rows[0]["hust_student_id"] == "20221234"
    assert infer_code_type("B01") == "BOD"
    assert infer_code_type("INT0042") == "TTS"
    assert infer_code_type("PT0007") == "PART_TIME"
    assert infer_code_type("00123") == "FULL_TIME"
    assert infer_code_type("CUSTOM", "OTHER") == "OTHER"


def test_vehicle_upsert_does_not_leak_plaintext_plate_or_owner(tmp_path: Path) -> None:
    from apps.core.app.security.pii import protect_full_name, protect_vehicle_plate

    key = Fernet.generate_key().decode()
    p_plate = protect_vehicle_plate("30F - 58613", key)
    p_owner = protect_full_name("Nguyễn Văn A", key)
    assert "58613" not in p_plate.masked
    assert "Nguyễn" not in p_owner.masked
    assert pytest.approx(64) == len(p_plate.hmac)
