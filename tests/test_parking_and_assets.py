from __future__ import annotations

import io
import uuid
from datetime import date
from typing import Any

import openpyxl  # type: ignore[import-untyped]
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from pydantic import SecretStr

from apps.core.app.api import assets as assets_api
from apps.core.app.api import hr_records
from apps.core.app.config import Settings
from apps.core.app.models.hr import AssetHandover, Employee, EmployeeAsset, EmployeeVehicle
from apps.core.app.security.pii import protect_full_name
from apps.core.app.services.parking_export import ParkingExportRow, build_monthly_parking_xlsx


def test_build_monthly_parking_xlsx_computes_exact_totals_and_vendor_info() -> None:
    rows = [
        ParkingExportRow("Đỗ Hoàng Nam", "30F - 58613", "Trắng", "Ford", "car"),
        *[
            ParkingExportRow(f"Nhân viên {i}", f"29A - {10000 + i}", "Đen", "Airblade", "motorbike")
            for i in range(1, 19)
        ],
    ]
    raw_bytes, summary = build_monthly_parking_xlsx(
        rows, month_label="12/2026", registration_date=date(2026, 12, 15)
    )
    assert summary == {
        "total_vehicles": 19,
        "motorbike_count": 18,
        "car_count": 1,
        "total_vnd": 3_300_000,
    }

    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
    ws = wb["Vé xe"]
    all_text = "\n".join(
        str(ws.cell(r, c).value)
        for r in range(1, ws.max_row + 1)
        for c in range(1, ws.max_column + 1)
        if ws.cell(r, c).value is not None
    )
    assert "6317889-001" in all_text
    assert "Ba Đình - ICT" in all_text
    assert "3.300.000 VNĐ" in all_text
    assert "30F - 58613" in all_text


class _FakeUser:
    def __init__(self) -> None:
        self.id = uuid.uuid4()


class _FakeAssetDB:
    def __init__(self, employee: Employee) -> None:
        self.employee = employee
        self.assets: dict[uuid.UUID, EmployeeAsset] = {}
        self.handovers: list[AssetHandover] = []

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if isinstance(obj, EmployeeAsset):
            self.assets[obj.id] = obj
        elif isinstance(obj, AssetHandover):
            self.handovers.append(obj)

    async def get(self, model: Any, key: Any) -> Any:
        if model is EmployeeAsset:
            return self.assets.get(key)
        if model is Employee and key == self.employee.id:
            return self.employee
        return None

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


@pytest.mark.asyncio
async def test_asset_assign_and_return_lifecycle_enforces_state_machine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = Fernet.generate_key().decode()
    settings = Settings(_env_file=None, field_encryption_key=SecretStr(key))
    pname = protect_full_name("Nguyễn Văn A", key)
    emp = Employee(
        id=uuid.uuid4(),
        employee_code="NV001",
        full_name=pname.masked,
        full_name_enc=pname.encrypted,
        full_name_hmac=pname.hmac,
        status="active",
    )
    db = _FakeAssetDB(emp)
    user = _FakeUser()

    async def allow(*_a: Any, **_kw: Any) -> str:
        return "all"

    async def noop_audit(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(assets_api, "get_settings", lambda: settings)
    monkeypatch.setattr(assets_api, "require_permission", allow)
    monkeypatch.setattr(assets_api, "append_audit", noop_audit)

    created = await assets_api.create_asset(
        assets_api.AssetCreate(asset_code="LAP-01", name="ThinkPad X1", category="laptop"),
        session=db,  # type: ignore[arg-type]
        user=user,  # type: ignore[arg-type]
    )
    assert created.status == "in_stock"

    assigned = await assets_api.handover_asset(
        created.id,
        assets_api.AssetHandoverPayload(employee_id=emp.id, condition_notes="Mới 100%"),
        session=db,  # type: ignore[arg-type]
        user=user,  # type: ignore[arg-type]
    )
    assert assigned.status == "assigned"
    assert assigned.assigned_employee_name == "Nguyễn Văn A"

    with pytest.raises(HTTPException) as exc_info:
        await assets_api.handover_asset(
            created.id,
            assets_api.AssetHandoverPayload(employee_id=emp.id),
            session=db,  # type: ignore[arg-type]
            user=user,  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 409

    returned = await assets_api.return_asset(
        created.id,
        assets_api.AssetReturnPayload(next_status="in_stock", condition_notes="Nguyên vẹn"),
        session=db,  # type: ignore[arg-type]
        user=user,  # type: ignore[arg-type]
    )
    assert returned.status == "in_stock"
    assert returned.assigned_employee_id is None
    assert [h.action for h in db.handovers] == ["assign", "return"]


class _FakeVehicleDB:
    def __init__(self) -> None:
        self.employees: dict[uuid.UUID, Employee] = {}
        self.vehicles: dict[uuid.UUID, EmployeeVehicle] = {}

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if isinstance(obj, Employee):
            self.employees[obj.id] = obj
        elif isinstance(obj, EmployeeVehicle):
            self.vehicles[obj.id] = obj

    async def get(self, model: Any, key: Any) -> Any:
        if model is Employee:
            return self.employees.get(key)
        if model is EmployeeVehicle:
            return self.vehicles.get(key)
        return None

    async def delete(self, obj: Any) -> None:
        if isinstance(obj, EmployeeVehicle):
            self.vehicles.pop(obj.id, None)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


@pytest.mark.asyncio
async def test_delete_vehicle_removes_record_and_logs_masked_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = Fernet.generate_key().decode()
    settings = Settings(_env_file=None, field_encryption_key=SecretStr(key))
    db = _FakeVehicleDB()
    user = _FakeUser()
    audits: list[dict[str, Any]] = []

    async def allow(*_a: Any, **_kw: Any) -> str:
        return "all"

    async def record_audit(_session: Any, **kwargs: Any) -> None:
        audits.append(kwargs)

    monkeypatch.setattr(hr_records, "get_settings", lambda: settings)
    monkeypatch.setattr(hr_records, "require_permission", allow)
    monkeypatch.setattr(hr_records, "append_audit", record_audit)

    created = await hr_records.create_vehicle(
        hr_records.EmployeeVehicleCreate(
            owner_name="Nguyễn Văn A",
            license_plate="29A-123.45",
            color="Đen",
            brand_model="Airblade",
            vehicle_type="motorbike",
        ),
        session=db,  # type: ignore[arg-type]
        user=user,  # type: ignore[arg-type]
    )
    assert created.id in db.vehicles

    await hr_records.delete_vehicle(
        created.id,
        session=db,  # type: ignore[arg-type]
        user=user,  # type: ignore[arg-type]
    )
    assert created.id not in db.vehicles

    delete_audit = next(entry for entry in audits if entry["action"] == "employee_vehicle_deleted")
    assert delete_audit["object_type"] == "employee_vehicle"
    assert delete_audit["object_id"] == str(created.id)
    assert delete_audit["metadata"]["license_plate_masked"] == "29*-***.45"
    assert "29A-123.45" not in str(delete_audit)
    assert "Nguyễn Văn A" not in str(delete_audit)

    with pytest.raises(HTTPException) as exc_info:
        await hr_records.delete_vehicle(
            created.id,
            session=db,  # type: ignore[arg-type]
            user=user,  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_delete_vehicle_enforces_write_permission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _FakeVehicleDB()
    user = _FakeUser()
    veh = EmployeeVehicle(
        id=uuid.uuid4(),
        license_plate_masked="29*-***.45",
        license_plate_enc="enc",
        license_plate_hmac="hmac",
        vehicle_type="motorbike",
    )
    db.vehicles[veh.id] = veh

    async def deny(*_a: Any, **_kw: Any) -> str:
        raise HTTPException(403, "Bạn không có quyền thực hiện thao tác này")

    monkeypatch.setattr(hr_records, "require_permission", deny)

    with pytest.raises(HTTPException) as exc_info:
        await hr_records.delete_vehicle(
            veh.id,
            session=db,  # type: ignore[arg-type]
            user=user,  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 403
    assert veh.id in db.vehicles
