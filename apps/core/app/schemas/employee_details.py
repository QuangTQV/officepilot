import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel


class EmployeeContractResponse(BaseModel):
    id: uuid.UUID
    contract_no: str
    contract_type: str
    start_date: date
    end_date: date | None
    position: str | None
    status: str
    has_file: bool


class EmployeeLeaveBalanceResponse(BaseModel):
    year: int
    entitled_days: Decimal
    used_days: Decimal
    remaining_days: Decimal


class EmployeeLeaveRequestResponse(BaseModel):
    id: uuid.UUID
    start_date: date
    end_date: date
    start_session: str
    end_session: str
    days: Decimal
    reason: str | None
    status: str
    created_by: str
    notification_status: str
    notified_at: datetime | None


class EmployeeCompensationResponse(BaseModel):
    id: uuid.UUID
    base_salary: Decimal
    allowances: dict[str, Decimal]
    currency: str
    effective_from: date


class EmployeeTelegramStatusResponse(BaseModel):
    linked: bool
