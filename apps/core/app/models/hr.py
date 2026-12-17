import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from apps.core.app.models.base import Base


class Timestamped:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Company(Timestamped, Base):
    __tablename__ = "companies"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    tax_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    legal_rep_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    logo_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )


class Department(Timestamped, Base):
    __tablename__ = "departments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id", ondelete="RESTRICT"), nullable=True
    )


class Employee(Timestamped, Base):
    __tablename__ = "employees"
    __table_args__ = (
        UniqueConstraint("employee_code", name="uq_employees_employee_code"),
        Index("ix_employees_full_name", "full_name"),
        Index("ix_employees_full_name_hmac", "full_name_hmac"),
        Index("ix_employees_personal_email_hmac", "personal_email_hmac"),
        Index("ix_employees_department_status", "department_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_code: Mapped[str] = mapped_column(String(40), nullable=False)
    full_name: Mapped[str] = mapped_column(String(240), nullable=False)
    full_name_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    full_name_hmac: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dob: Mapped[date | None] = mapped_column(Date, nullable=True)
    gender: Mapped[str | None] = mapped_column(String(40), nullable=True)
    work_email: Mapped[str | None] = mapped_column(String(320), unique=True, nullable=True)
    personal_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    personal_email_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    personal_email_hmac: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    phone_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    company_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=True
    )
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id", ondelete="RESTRICT"), nullable=True
    )
    position: Mapped[str | None] = mapped_column(String(200), nullable=True)
    manager_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="RESTRICT"), nullable=True
    )
    initial_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    employment_tier: Mapped[str | None] = mapped_column(String(30), nullable=True)
    labor_relation_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    hire_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    current_assignment_effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    confirmation_source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    form_respondent_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    termination_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    national_id_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    cccd_issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    address_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    permanent_address_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    temporary_address_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    emergency_contact_name_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    emergency_contact_relation: Mapped[str | None] = mapped_column(String(80), nullable=True)
    emergency_contact_phone_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    hust_student_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    yunatt_employee_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    notion_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    discord_username: Mapped[str | None] = mapped_column(String(120), nullable=True)
    facebook_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    row_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class EmployeeCompensation(Timestamped, Base):
    __tablename__ = "employee_compensation"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    contract_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employee_contracts.id", ondelete="SET NULL"), nullable=True
    )
    base_salary_enc: Mapped[str] = mapped_column(Text, nullable=False)
    allowances_enc: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="VND")
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    last_salary_raise_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    salary_basis: Mapped[str] = mapped_column(
        String(10), nullable=False, default="GROSS", server_default="GROSS"
    )
    bank_account_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    bank_account_masked: Mapped[str | None] = mapped_column(String(40), nullable=True)
    bank_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    bhxh_book_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="UNKNOWN", server_default="UNKNOWN"
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )


class EmployeeContract(Timestamped, Base):
    __tablename__ = "employee_contracts"
    __table_args__ = (UniqueConstraint("contract_no", name="uq_employee_contracts_contract_no"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    company_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=True
    )
    record_kind: Mapped[str] = mapped_column(
        String(30), nullable=False, default="LABOR_CONTRACT", server_default="LABOR_CONTRACT"
    )
    contract_no: Mapped[str] = mapped_column(String(80), nullable=False)
    contract_type: Mapped[str] = mapped_column(String(30), nullable=False)
    signed_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    term_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    position: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    contract_type_label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    template_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    pdf_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class LeaveBalance(Timestamped, Base):
    __tablename__ = "leave_balances"
    __table_args__ = (
        UniqueConstraint("employee_id", "year", name="uq_leave_balances_employee_year"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    entitled_days: Mapped[float] = mapped_column(nullable=False, default=0)
    used_days: Mapped[float] = mapped_column(nullable=False, default=0)
    remaining_days: Mapped[float] = mapped_column(nullable=False, default=0)


class LeaveRequest(Base):
    __tablename__ = "leave_requests"
    __table_args__ = (
        CheckConstraint("start_session IN ('full', 'am', 'pm')", name="valid_start_session"),
        CheckConstraint("end_session IN ('full', 'am', 'pm')", name="valid_end_session"),
        CheckConstraint(
            "status IN ('approved', 'cancelled', 'superseded', 'disputed')",
            name="valid_status",
        ),
        CheckConstraint("end_date >= start_date", name="valid_date_range"),
        Index("ix_leave_requests_employee_dates", "employee_id", "start_date", "end_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    leave_type: Mapped[str] = mapped_column(
        String(30), nullable=False, default="annual_paid", server_default="annual_paid"
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_session: Mapped[str] = mapped_column(String(10), nullable=False, default="full")
    end_session: Mapped[str] = mapped_column(String(10), nullable=False, default="full")
    days: Mapped[float] = mapped_column(nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    disputed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_email_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    gmail_thread_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    auth_checks_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("leave_requests.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notification_status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    notification_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notification_next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Role(Timestamped, Base):
    __tablename__ = "roles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class Permission(Base):
    __tablename__ = "permissions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    scope_type: Mapped[str] = mapped_column(String(30), nullable=False, default="none")
    risk_level: Mapped[str] = mapped_column(String(20), nullable=False, default="low")


class RolePermission(Base):
    __tablename__ = "role_permissions"
    __table_args__ = (UniqueConstraint("role_id", "permission_id", name="uq_role_permission"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), nullable=False
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("permissions.id", ondelete="CASCADE"), nullable=False
    )
    scope: Mapped[str] = mapped_column(String(30), nullable=False, default="none")


class User(Timestamped, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=True,
        unique=True,
    )
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, unique=True)
    discord_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, unique=True)
    dashboard_username: Mapped[str | None] = mapped_column(String(120), nullable=True, unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    role_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("roles.id", ondelete="RESTRICT"), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserPermissionOverride(Timestamped, Base):
    __tablename__ = "user_permission_overrides"
    __table_args__ = (
        UniqueConstraint("user_id", "permission_id", name="uq_user_permission_override"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("permissions.id", ondelete="CASCADE"), nullable=False
    )
    effect: Mapped[str] = mapped_column(String(10), nullable=False)
    scope: Mapped[str] = mapped_column(String(30), nullable=False, default="none")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserScopeDepartment(Base):
    __tablename__ = "user_scope_departments"
    __table_args__ = (
        UniqueConstraint("user_id", "department_id", name="uq_user_scope_department"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    department_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=False
    )


class EmployeeHistory(Base):
    __tablename__ = "employee_history"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False
    )
    field_name: Mapped[str] = mapped_column(String(120), nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    event_type: Mapped[str | None] = mapped_column(String(60), nullable=True)
    related_code_value: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    changed_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class EmployeeCode(Timestamped, Base):
    __tablename__ = "employee_codes"
    __table_args__ = (
        UniqueConstraint("code_value", name="uq_employee_codes_code_value"),
        CheckConstraint(
            "code_type IN ('BOD', 'TTS', 'PART_TIME', 'FULL_TIME', 'OTHER')",
            name="ck_employee_codes_code_type",
        ),
        CheckConstraint(
            "status IN ('active', 'historical', 'revoked')",
            name="ck_employee_codes_status",
        ),
        Index(
            "uq_employee_codes_employee_type_non_other",
            "employee_id",
            "code_type",
            unique=True,
            postgresql_where=text("code_type <> 'OTHER'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    code_type: Mapped[str] = mapped_column(String(20), nullable=False)
    code_value: Mapped[str] = mapped_column(String(40), nullable=False)
    issued_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="active", server_default="active"
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class EmployeeDocument(Timestamped, Base):
    __tablename__ = "employee_documents"
    __table_args__ = (Index("ix_employee_documents_employee_type", "employee_id", "doc_type"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    doc_type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    storage_url: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class EmployeeVehicle(Timestamped, Base):
    __tablename__ = "employee_vehicles"
    __table_args__ = (
        UniqueConstraint("license_plate_hmac", name="uq_employee_vehicles_plate_hmac"),
        CheckConstraint(
            "vehicle_type IN ('motorbike', 'car', 'bicycle', 'other')",
            name="ck_employee_vehicles_vehicle_type",
        ),
        Index("ix_employee_vehicles_employee_id", "employee_id"),
        Index("ix_employee_vehicles_owner_name_hmac", "owner_name_hmac"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=True
    )
    owner_name_masked: Mapped[str | None] = mapped_column(String(240), nullable=True)
    owner_name_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner_name_hmac: Mapped[str | None] = mapped_column(String(64), nullable=True)
    license_plate_masked: Mapped[str] = mapped_column(String(40), nullable=False)
    license_plate_enc: Mapped[str] = mapped_column(Text, nullable=False)
    license_plate_hmac: Mapped[str] = mapped_column(String(64), nullable=False)
    color: Mapped[str | None] = mapped_column(String(60), nullable=True)
    brand_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    vehicle_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="motorbike", server_default="motorbike"
    )
    monthly_parking_enrolled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class PublicHoliday(Timestamped, Base):
    __tablename__ = "public_holidays"
    __table_args__ = (
        UniqueConstraint("holiday_date", name="uq_public_holidays_date"),
        Index("ix_public_holidays_year", "year"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    holiday_date: Mapped[date] = mapped_column(Date, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    is_working_day_override: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class AttendanceException(Timestamped, Base):
    __tablename__ = "attendance_exceptions"
    __table_args__ = (
        CheckConstraint(
            "exception_type IN ('late', 'early_leave', 'absent', 'wfh')",
            name="ck_attendance_exceptions_type",
        ),
        CheckConstraint(
            "session IN ('full', 'am', 'pm')",
            name="ck_attendance_exceptions_session",
        ),
        CheckConstraint(
            "status IN ('awaiting_confirmation', 'logged', 'acknowledged', 'cancelled', "
            "'expired')",
            name="ck_attendance_exceptions_status",
        ),
        Index("ix_attendance_exceptions_employee_date", "employee_id", "exception_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    exception_date: Mapped[date] = mapped_column(Date, nullable=False)
    exception_type: Mapped[str] = mapped_column(String(20), nullable=False)
    minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    session: Mapped[str] = mapped_column(
        String(10), nullable=False, default="full", server_default="full"
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="logged", server_default="logged"
    )
    source_channel: Mapped[str] = mapped_column(
        String(30), nullable=False, default="discord", server_default="discord"
    )
    source_message_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    platform: Mapped[str | None] = mapped_column(String(20), nullable=True)
    platform_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    confirmation_code_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    hr_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class InternshipRegistration(Timestamped, Base):
    __tablename__ = "internship_registrations"
    __table_args__ = (
        CheckConstraint(
            "program_type IN ('SV_PROJECT', 'TTDN', 'OTHER')",
            name="ck_internship_registrations_program_type",
        ),
        CheckConstraint(
            "status IN ('pending_confirm', 'confirmed', 'exported', 'cancelled')",
            name="ck_internship_registrations_status",
        ),
        Index("ix_internship_registrations_student_id", "hust_student_id"),
        Index("ix_internship_registrations_name_hmac", "intern_name_hmac"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="SET NULL"), nullable=True
    )
    intern_name_masked: Mapped[str] = mapped_column(String(240), nullable=False)
    intern_name_enc: Mapped[str] = mapped_column(Text, nullable=False)
    intern_name_hmac: Mapped[str] = mapped_column(String(64), nullable=False)
    hust_student_id: Mapped[str] = mapped_column(String(40), nullable=False)
    program_type: Mapped[str] = mapped_column(
        String(40), nullable=False, default="TTDN", server_default="TTDN"
    )
    semester: Mapped[str | None] = mapped_column(String(40), nullable=True)
    supervisor_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending_confirm", server_default="pending_confirm"
    )
    source_channel: Mapped[str] = mapped_column(
        String(30), nullable=False, default="discord", server_default="discord"
    )
    source_message_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class EmployeeAsset(Timestamped, Base):
    __tablename__ = "employee_assets"
    __table_args__ = (
        UniqueConstraint("asset_code", name="uq_employee_assets_asset_code"),
        CheckConstraint(
            "status IN ('in_stock', 'assigned', 'maintenance', 'retired')",
            name="ck_employee_assets_status",
        ),
        Index("ix_employee_assets_assigned_employee", "assigned_employee_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    asset_code: Mapped[str] = mapped_column(String(60), nullable=False)
    company_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(
        String(60), nullable=False, default="other", server_default="other"
    )
    serial_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="in_stock", server_default="in_stock"
    )
    assigned_employee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="SET NULL"), nullable=True
    )
    assigned_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    purchase_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class AssetHandover(Base):
    __tablename__ = "asset_handovers"
    __table_args__ = (
        CheckConstraint("action IN ('assign', 'return')", name="ck_asset_handovers_action"),
        Index("ix_asset_handovers_asset_date", "asset_id", "handover_date"),
        Index("ix_asset_handovers_employee_date", "employee_id", "handover_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employee_assets.id", ondelete="CASCADE"), nullable=False
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    handover_date: Mapped[date] = mapped_column(Date, nullable=False)
    condition_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employee_documents.id", ondelete="SET NULL"), nullable=True
    )
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DocumentTemplate(Timestamped, Base):
    __tablename__ = "document_templates"
    __table_args__ = (
        UniqueConstraint("code", "version", name="uq_document_templates_code_version"),
        CheckConstraint(
            "category IN ('contract', 'handover', 'decision', 'parking', 'other')",
            name="ck_document_templates_category",
        ),
        CheckConstraint("audience IN ('self', 'hr')", name="ck_document_templates_audience"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    company_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=True
    )
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    required_placeholders: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    # Who may request it in chat: "self" (any employee, for themselves) or "hr"
    # (official papers: only roles whose scope reaches beyond themselves).
    audience: Mapped[str] = mapped_column(
        String(10), nullable=False, default="hr", server_default=text("'hr'")
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Vietnamese labels for the placeholders the requester has to supply.
    field_labels: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class GeneratedDocument(Base):
    __tablename__ = "generated_documents"
    __table_args__ = (Index("ix_generated_documents_employee_id", "employee_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_templates.id", ondelete="RESTRICT"), nullable=False
    )
    employee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="SET NULL"), nullable=True
    )
    company_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=True
    )
    output_docx_path: Mapped[str] = mapped_column(Text, nullable=False)
    output_docx_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    preview_pdf_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    preview_pdf_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    printed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    printed_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    printer_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    generated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DashboardSession(Base):
    __tablename__ = "dashboard_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TelegramLinkCode(Base):
    __tablename__ = "telegram_link_codes"
    __table_args__ = (
        Index("ix_telegram_link_codes_employee_expires", "employee_id", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    platform: Mapped[str] = mapped_column(
        String(20), nullable=False, default="telegram", server_default="telegram"
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RecurringTask(Base):
    """A recurring HCNS task (gửi vé xe ngày 27, mùng 1 và ngày rằm…) for the morning digest."""

    __tablename__ = "recurring_tasks"
    __table_args__ = (
        CheckConstraint(
            "frequency IN ('daily', 'weekly', 'monthly', 'lunar_monthly', 'on_demand')",
            name="ck_recurring_tasks_frequency",
        ),
        CheckConstraint(
            "category IN ('hanh_chinh', 'nhan_su', 'khac')", name="ck_recurring_tasks_category"
        ),
        CheckConstraint(
            "weekday IS NULL OR weekday BETWEEN 0 AND 6", name="ck_recurring_tasks_weekday"
        ),
        CheckConstraint(
            "month_day IS NULL OR month_day = -1 OR month_day BETWEEN 1 AND 31",
            name="ck_recurring_tasks_month_day",
        ),
        CheckConstraint("lead_days BETWEEN 0 AND 14", name="ck_recurring_tasks_lead_days"),
        Index("ix_recurring_tasks_active", "active", "frequency"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    category: Mapped[str] = mapped_column(
        String(30), nullable=False, default="hanh_chinh", server_default="hanh_chinh"
    )
    frequency: Mapped[str] = mapped_column(String(20), nullable=False)
    weekday: Mapped[int | None] = mapped_column(Integer, nullable=True)
    month_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lunar_days: Mapped[list[int] | None] = mapped_column(JSONB, nullable=True)
    lead_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=True
    )
