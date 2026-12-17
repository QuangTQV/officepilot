import re
import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from apps.core.app.schemas.rbac import parse_discord_snowflake


class EmployeeCreate(BaseModel):
    employee_code: str = Field(min_length=1, max_length=40)
    full_name: str = Field(min_length=1, max_length=240)
    dob: date | None = None
    gender: str | None = Field(default=None, max_length=40)
    work_email: str | None = Field(default=None, max_length=320)
    personal_email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=40)
    company_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    position: str | None = Field(default=None, max_length=200)
    manager_id: uuid.UUID | None = None
    initial_type: str | None = Field(default=None, max_length=30)
    employment_tier: str | None = Field(default=None, max_length=30)
    labor_relation_type: str | None = Field(default=None, max_length=40)
    hire_date: date | None = None
    current_assignment_effective_date: date | None = None
    confirmation_source_url: str | None = None
    form_respondent_email: str | None = Field(default=None, max_length=320)
    termination_date: date | None = None
    status: str = "active"
    national_id: str | None = Field(default=None, max_length=80)
    cccd_issue_date: date | None = None
    address: str | None = None
    permanent_address: str | None = None
    temporary_address: str | None = None
    emergency_contact_name: str | None = Field(default=None, max_length=200)
    emergency_contact_relation: str | None = Field(default=None, max_length=80)
    emergency_contact_phone: str | None = Field(default=None, max_length=40)
    hust_student_id: str | None = Field(default=None, max_length=40)
    yunatt_employee_id: str | None = Field(default=None, max_length=60)
    notion_email: str | None = Field(default=None, max_length=320)
    discord_username: str | None = Field(default=None, max_length=120)
    discord_user_id: int | None = None
    overwrite_discord: bool = False
    facebook_url: str | None = None
    notes: str | None = None

    @field_validator("discord_user_id", mode="before")
    @classmethod
    def validate_discord_user_id(cls, value: Any) -> int | None:
        return parse_discord_snowflake(value)

    @model_validator(mode="after")
    def validate_employee(self) -> "EmployeeCreate":
        _validate_email(self.work_email)
        _validate_email(self.personal_email)
        _validate_email(self.form_respondent_email)
        _validate_email(self.notion_email)
        _validate_status(self.status, self.termination_date)
        return self


class EmployeeUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=240)
    dob: date | None = None
    gender: str | None = Field(default=None, max_length=40)
    work_email: str | None = Field(default=None, max_length=320)
    personal_email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=40)
    company_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    position: str | None = Field(default=None, max_length=200)
    manager_id: uuid.UUID | None = None
    initial_type: str | None = Field(default=None, max_length=30)
    employment_tier: str | None = Field(default=None, max_length=30)
    labor_relation_type: str | None = Field(default=None, max_length=40)
    hire_date: date | None = None
    current_assignment_effective_date: date | None = None
    confirmation_source_url: str | None = None
    form_respondent_email: str | None = Field(default=None, max_length=320)
    termination_date: date | None = None
    status: str | None = None
    national_id: str | None = Field(default=None, max_length=80)
    cccd_issue_date: date | None = None
    address: str | None = None
    permanent_address: str | None = None
    temporary_address: str | None = None
    emergency_contact_name: str | None = Field(default=None, max_length=200)
    emergency_contact_relation: str | None = Field(default=None, max_length=80)
    emergency_contact_phone: str | None = Field(default=None, max_length=40)
    hust_student_id: str | None = Field(default=None, max_length=40)
    yunatt_employee_id: str | None = Field(default=None, max_length=60)
    notion_email: str | None = Field(default=None, max_length=320)
    discord_username: str | None = Field(default=None, max_length=120)
    discord_user_id: int | None = None
    overwrite_discord: bool = False
    facebook_url: str | None = None
    notes: str | None = None

    @field_validator("discord_user_id", mode="before")
    @classmethod
    def validate_discord_user_id(cls, value: Any) -> int | None:
        return parse_discord_snowflake(value)

    @model_validator(mode="after")
    def validate_employee(self) -> "EmployeeUpdate":
        _validate_email(self.work_email)
        _validate_email(self.personal_email)
        _validate_email(self.form_respondent_email)
        _validate_email(self.notion_email)
        if self.status is not None:
            _validate_status(self.status, self.termination_date)
        return self


class EmployeeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    employee_code: str
    full_name: str
    full_name_masked: str | None = None
    dob: date | None
    gender: str | None
    work_email: str | None
    personal_email: str | None
    phone: str | None
    company_id: uuid.UUID | None = None
    department_id: uuid.UUID | None
    position: str | None
    manager_id: uuid.UUID | None
    initial_type: str | None = None
    employment_tier: str | None = None
    labor_relation_type: str | None = None
    hire_date: date | None
    current_assignment_effective_date: date | None = None
    confirmation_source_url: str | None = None
    form_respondent_email: str | None = None
    termination_date: date | None
    status: str
    national_id: str | None = None
    cccd_issue_date: date | None = None
    address: str | None
    permanent_address: str | None = None
    temporary_address: str | None = None
    emergency_contact_name: str | None = None
    emergency_contact_relation: str | None = None
    emergency_contact_phone: str | None = None
    hust_student_id: str | None = None
    yunatt_employee_id: str | None = None
    notion_email: str | None = None
    discord_username: str | None = None
    discord_user_id: str | None = None
    reassigned_from: str | None = None
    facebook_url: str | None = None
    row_version: int = 1
    notes: str | None


class EmployeeListResponse(BaseModel):
    items: list[EmployeeResponse]
    total: int
    page: int
    page_size: int


class EmployeeHistoryResponse(BaseModel):
    field_name: str
    old_value: str | None
    new_value: str | None
    changed_by: uuid.UUID
    changed_by_username: str | None
    changed_at: datetime


def _validate_email(value: str | None) -> None:
    if value is not None and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
        raise ValueError("Email không đúng định dạng")


def _validate_status(status: str, termination_date: date | None) -> None:
    if status not in {"active", "terminated", "on_leave"}:
        raise ValueError("Trạng thái nhân viên không hợp lệ")
    if status == "terminated" and termination_date is None:
        raise ValueError("Nhân viên đã nghỉ việc cần có ngày nghỉ")
    if status != "terminated" and termination_date is not None:
        raise ValueError("Chỉ nhân viên đã nghỉ việc mới có ngày nghỉ")
