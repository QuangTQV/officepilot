from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from apps.agent_runtime import hr_tools
from apps.core.app.api import employees as employees_api
from apps.core.app.api import hr_records
from apps.core.app.config import Settings
from apps.core.app.logging import redact
from apps.core.app.models.hr import (
    Employee,
    EmployeeCompensation,
    EmployeeHistory,
    EmployeeVehicle,
)
from apps.core.app.rbac.authorize import Decision
from apps.core.app.schemas.employees import EmployeeCreate
from apps.core.app.schemas.rbac import UserResponse
from apps.core.app.security.crypto import encrypt_field
from apps.core.app.security.pii import (
    mask_bank_account,
    mask_email,
    mask_full_name,
    mask_phone,
    mask_vehicle_plate,
    normalize_plate,
    normalize_search_text,
    protect_full_name,
    protect_vehicle_plate,
    reveal_field,
    strip_chat_tier1_fields,
)


def test_pii_maskers_hide_names_plates_phones_emails_and_banks() -> None:
    assert mask_full_name("Nguyễn Văn Anh") == "Ng**** V** A**"
    assert "Nguyễn" not in mask_full_name("Nguyễn Văn Anh")
    assert "Anh" not in mask_full_name("Nguyễn Văn Anh")

    assert mask_vehicle_plate("29A-123.45") == "29*-***.45"
    assert "123" not in mask_vehicle_plate("29A-123.45")
    assert mask_vehicle_plate("30K-98765") == "30*-***65"

    assert mask_phone("0912345678") == "091*****78"
    assert mask_email("alice.nguyen@gmail.com") == "a***@gmail.com"
    assert mask_bank_account("190355551234") == "********1234"
    assert normalize_search_text("Đỗ Thị Hương") == "do thi huong"
    assert normalize_plate("29a-123.45") == "29A12345"


def test_protect_full_name_and_vehicle_plate_roundtrip_and_blind_index() -> None:
    key = Fernet.generate_key().decode()
    name = protect_full_name("Nguyễn Thị Lan", key)
    assert name.masked == "Ng**** T** L**"
    assert name.encrypted != "Nguyễn Thị Lan"
    assert reveal_field(name.encrypted, name.masked, key) == "Nguyễn Thị Lan"
    assert name.hmac == protect_full_name("nguyen thi lan", key).hmac

    plate = protect_vehicle_plate("29E1-456.78", key)
    assert plate.masked == "29**-***.78"
    assert plate.encrypted != "29E1-456.78"
    assert reveal_field(plate.encrypted, plate.masked, key) == "29E1-456.78"
    assert plate.hmac == protect_vehicle_plate("29e145678", key).hmac
    assert plate.hmac != protect_full_name("29e145678", key).hmac


def test_logging_redacts_name_vehicle_plate_and_contact_pii() -> None:
    cleaned = redact(
        {
            "full_name": "Nguyễn Văn Anh",
            "license_plate": "29A-123.45",
            "phone": "0912345678",
            "personal_email": "anh@gmail.com",
            "bank_account": "190355551234",
            "employee_code": "INT0001",
        }
    )
    assert cleaned == {
        "full_name": "[REDACTED]",
        "license_plate": "[REDACTED]",
        "phone": "[REDACTED]",
        "personal_email": "[REDACTED]",
        "bank_account": "[REDACTED]",
        "employee_code": "INT0001",
    }


def test_user_response_serializes_discord_snowflake_as_string() -> None:
    snowflake = "1234567890123456789"
    payload = UserResponse(
        id=uuid.uuid4(),
        dashboard_username="admin",
        employee_id=None,
        discord_user_id=snowflake,
        role_id=None,
        role_code="superadmin",
        is_active=True,
    ).model_dump(mode="json")
    assert payload["discord_user_id"] == snowflake
    assert isinstance(payload["discord_user_id"], str)


class _FakeUser:
    def __init__(self) -> None:
        self.id = uuid.uuid4()
        self.employee_id = None


class _FakeDB:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.employees: dict[uuid.UUID, Employee] = {}
        self.vehicles: dict[uuid.UUID, EmployeeVehicle] = {}

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        self.added.append(obj)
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

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


@pytest.mark.asyncio
async def test_employee_and_vehicle_writes_store_only_masked_and_encrypted_pii(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = Fernet.generate_key().decode()
    fake_settings = Settings(_env_file=None, field_encryption_key=SecretStr(key))
    db = _FakeDB()
    user = _FakeUser()

    async def allow(*_a: Any, **_kw: Any) -> str:
        return "all"

    async def noop_audit(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(employees_api, "get_settings", lambda: fake_settings)
    monkeypatch.setattr(employees_api, "require_permission", allow)
    monkeypatch.setattr(employees_api, "append_audit", noop_audit)
    monkeypatch.setattr(hr_records, "get_settings", lambda: fake_settings)
    monkeypatch.setattr(hr_records, "require_permission", allow)
    monkeypatch.setattr(hr_records, "append_audit", noop_audit)

    emp_resp = await employees_api.create_employee(
        EmployeeCreate(
            employee_code="NV0001",
            full_name="Nguyễn Văn Anh",
            phone="0912345678",
            personal_email="anh.nguyen@gmail.com",
            address="123 Nguyễn Trãi, Hà Nội",
            national_id="001200012345",
        ),
        session=db,  # type: ignore[arg-type]
        user=user,  # type: ignore[arg-type]
    )

    stored_emp = next(obj for obj in db.added if isinstance(obj, Employee))
    assert stored_emp.full_name == "Ng**** V** A**"
    assert stored_emp.full_name_enc is not None and "Nguyễn" not in stored_emp.full_name_enc
    assert stored_emp.phone == "091*****78"
    assert stored_emp.personal_email == "a***@gmail.com"
    assert stored_emp.address == "[REDACTED]"

    history_values = [
        obj.new_value for obj in db.added if isinstance(obj, EmployeeHistory) and obj.new_value
    ]
    assert all("Nguyễn Văn Anh" not in val for val in history_values)
    assert all("0912345678" not in val for val in history_values)
    assert all("001200012345" not in val for val in history_values)
    assert all("123 Nguyễn Trãi" not in val for val in history_values)

    assert emp_resp.full_name == "Nguyễn Văn Anh"
    assert emp_resp.full_name_masked == "Ng**** V** A**"
    assert emp_resp.phone == "0912345678"
    assert emp_resp.personal_email == "anh.nguyen@gmail.com"
    assert emp_resp.address == "123 Nguyễn Trãi, Hà Nội"
    assert emp_resp.national_id == "001200012345"

    veh_resp = await hr_records.create_vehicle(
        hr_records.EmployeeVehicleCreate(
            employee_id=stored_emp.id,
            license_plate="29A-123.45",
            color="Đen",
            brand_model="Honda Airblade",
            vehicle_type="motorbike",
        ),
        session=db,  # type: ignore[arg-type]
        user=user,  # type: ignore[arg-type]
    )

    stored_veh = next(obj for obj in db.added if isinstance(obj, EmployeeVehicle))
    assert stored_veh.license_plate_masked == "29*-***.45"
    assert "123" not in stored_veh.license_plate_masked
    assert "29A-123.45" not in stored_veh.license_plate_enc
    assert veh_resp.license_plate == "29A-123.45"
    assert veh_resp.license_plate_masked == "29*-***.45"
    assert veh_resp.employee_name == "Nguyễn Văn Anh"


class _FakeAgentDB:
    def __init__(
        self,
        employees: dict[uuid.UUID, Employee],
        compensations: list[EmployeeCompensation],
    ) -> None:
        self._employees = employees
        self._by_code = {emp.employee_code: emp for emp in employees.values()}
        self._compensations = compensations
        self.added: list[Any] = []

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def get(self, model: Any, key: Any) -> Any:
        if model is Employee:
            return self._employees.get(key)
        return None

    async def scalar(self, stmt: Any) -> Any:
        text_sql = str(stmt)
        if "employees.employee_code" in text_sql:
            params = stmt.compile().params
            for val in params.values():
                if isinstance(val, str) and val in self._by_code:
                    return self._by_code[val]
        return None

    async def scalars(self, _stmt: Any) -> Any:
        class _List:
            def __init__(self, rows: list[Any]) -> None:
                self._rows = rows

            def all(self) -> list[Any]:
                return self._rows

        return _List(self._compensations)


@pytest.mark.asyncio
async def test_hr_tools_allow_self_sensitive_info_and_block_other_employees(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool_names = {tool.name for tool in hr_tools.TOOLS}
    assert "get_salary_info" in tool_names
    assert hr_tools.TOOL_PERMISSIONS["get_salary_info"] == "hr.salary.read"

    key = Fernet.generate_key().decode()
    fake_settings = Settings(_env_file=None, field_encryption_key=SecretStr(key))
    monkeypatch.setattr(hr_tools, "get_settings", lambda: fake_settings)

    self_id = uuid.uuid4()
    other_id = uuid.uuid4()
    self_name = protect_full_name("Nguyễn Văn Anh", key)
    other_name = protect_full_name("Trần Thị Bình", key)
    emp_self = Employee(
        id=self_id,
        employee_code="NV0001",
        full_name=self_name.masked,
        full_name_enc=self_name.encrypted,
        full_name_hmac=self_name.hmac,
        national_id_enc=encrypt_field("001200012345", key),
        phone="091*****78",
        phone_enc=encrypt_field("0912345678", key),
        permanent_address_enc=encrypt_field("123 Nguyễn Trãi, Hà Nội", key),
        status="active",
    )
    emp_other = Employee(
        id=other_id,
        employee_code="NV0002",
        full_name=other_name.masked,
        full_name_enc=other_name.encrypted,
        full_name_hmac=other_name.hmac,
        national_id_enc=encrypt_field("001200099999", key),
        status="active",
    )
    comp = EmployeeCompensation(
        id=uuid.uuid4(),
        employee_id=self_id,
        base_salary_enc=encrypt_field("25000000", key),
        allowances_enc=encrypt_field('{"lunch": 1000000}', key),
        currency="VND",
        salary_basis="GROSS",
        effective_from=date(2026, 1, 1),
        bank_account_enc=encrypt_field("190355551234", key),
        bank_account_masked="********1234",
        bank_name="Techcombank",
        bhxh_book_status="COMPANY_HELD",
        is_current=True,
    )
    user = _FakeUser()
    user.employee_id = self_id
    db = _FakeAgentDB({self_id: emp_self, other_id: emp_other}, [comp])

    async def self_only_authorize(
        _session: Any,
        actor: Any,
        _perm: str,
        resource: Any = None,
        **_kw: Any,
    ) -> Decision:
        allowed = resource is not None and resource.employee_id == actor.employee_id
        return Decision(allowed=allowed, reason="self_only", effective_scope="self")

    monkeypatch.setattr(hr_tools, "authorize", self_only_authorize)

    own_profile = await hr_tools.execute_hr_tool(
        db,  # type: ignore[arg-type]
        user,  # type: ignore[arg-type]
        "get_employee_profile",
        {},
    )
    assert own_profile["full_name"] == "Nguyễn Văn Anh"
    assert own_profile["national_id"] == "001200012345"
    assert own_profile["phone"] == "0912345678"
    assert own_profile["permanent_address"] == "123 Nguyễn Trãi, Hà Nội"

    own_salary = await hr_tools.execute_hr_tool(
        db,  # type: ignore[arg-type]
        user,  # type: ignore[arg-type]
        "get_salary_info",
        {},
    )
    assert own_salary["employee_code"] == "NV0001"
    assert own_salary["compensations"][0]["base_salary"] == "25000000"
    assert own_salary["compensations"][0]["allowances"] == {"lunch": 1000000}
    assert own_salary["compensations"][0]["bank_account"] == "190355551234"

    other_salary = await hr_tools.execute_hr_tool(
        db,  # type: ignore[arg-type]
        user,  # type: ignore[arg-type]
        "get_salary_info",
        {"employee_code": "NV0002"},
    )
    assert "error" in other_salary
    assert "compensations" not in other_salary

    other_profile = await hr_tools.execute_hr_tool(
        db,  # type: ignore[arg-type]
        user,  # type: ignore[arg-type]
        "get_employee_profile",
        {"employee_code": "NV0002"},
    )
    assert "error" in other_profile
    assert "national_id" not in other_profile

    sanitized = strip_chat_tier1_fields(
        {
            "employee_code": "NV0001",
            "remaining_days": 8.5,
            "base_salary": "35000000",
            "national_id": "001200012345",
        }
    )
    assert sanitized == {"employee_code": "NV0001", "remaining_days": 8.5}
