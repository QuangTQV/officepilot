"""Expand HR schema for HR_FIELDS.md and add encrypted/masked PII columns."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0017_hr_fields_and_pii_masking"
down_revision = "0016_desktop_operation_confirmations"
branch_labels = None
depends_on = None


def _timestamps() -> tuple[sa.Column[object], sa.Column[object]]:
    return (
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def upgrade() -> None:
    created_at, updated_at = _timestamps()
    op.create_table(
        "companies",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(40), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False, unique=True),
        sa.Column("tax_code", sa.String(40), nullable=True),
        sa.Column("legal_rep_name", sa.String(200), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("logo_path", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        created_at,
        updated_at,
    )

    op.add_column("employees", sa.Column("full_name_enc", sa.Text(), nullable=True))
    op.add_column("employees", sa.Column("full_name_hmac", sa.String(64), nullable=True))
    op.add_column("employees", sa.Column("personal_email_enc", sa.Text(), nullable=True))
    op.add_column("employees", sa.Column("personal_email_hmac", sa.String(64), nullable=True))
    op.add_column("employees", sa.Column("phone_enc", sa.Text(), nullable=True))
    op.add_column(
        "employees",
        sa.Column(
            "company_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column("employees", sa.Column("initial_type", sa.String(30), nullable=True))
    op.add_column("employees", sa.Column("employment_tier", sa.String(30), nullable=True))
    op.add_column("employees", sa.Column("labor_relation_type", sa.String(40), nullable=True))
    op.add_column(
        "employees", sa.Column("current_assignment_effective_date", sa.Date(), nullable=True)
    )
    op.add_column("employees", sa.Column("confirmation_source_url", sa.Text(), nullable=True))
    op.add_column("employees", sa.Column("form_respondent_email", sa.String(320), nullable=True))
    op.add_column("employees", sa.Column("cccd_issue_date", sa.Date(), nullable=True))
    op.add_column("employees", sa.Column("address_enc", sa.Text(), nullable=True))
    op.add_column("employees", sa.Column("permanent_address_enc", sa.Text(), nullable=True))
    op.add_column("employees", sa.Column("temporary_address_enc", sa.Text(), nullable=True))
    op.add_column("employees", sa.Column("emergency_contact_name_enc", sa.Text(), nullable=True))
    op.add_column(
        "employees", sa.Column("emergency_contact_relation", sa.String(80), nullable=True)
    )
    op.add_column("employees", sa.Column("emergency_contact_phone_enc", sa.Text(), nullable=True))
    op.add_column("employees", sa.Column("hust_student_id", sa.String(40), nullable=True))
    op.add_column("employees", sa.Column("yunatt_employee_id", sa.String(60), nullable=True))
    op.add_column("employees", sa.Column("notion_email", sa.String(320), nullable=True))
    op.add_column("employees", sa.Column("discord_username", sa.String(120), nullable=True))
    op.add_column("employees", sa.Column("facebook_url", sa.Text(), nullable=True))
    op.add_column(
        "employees",
        sa.Column("row_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.create_index("ix_employees_full_name_hmac", "employees", ["full_name_hmac"])
    op.create_index("ix_employees_personal_email_hmac", "employees", ["personal_email_hmac"])

    op.add_column(
        "employee_contracts",
        sa.Column(
            "company_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column(
        "employee_contracts",
        sa.Column(
            "record_kind",
            sa.String(30),
            nullable=False,
            server_default="LABOR_CONTRACT",
        ),
    )
    op.add_column("employee_contracts", sa.Column("signed_date", sa.Date(), nullable=True))
    op.add_column("employee_contracts", sa.Column("term_months", sa.Integer(), nullable=True))
    op.add_column("employee_contracts", sa.Column("source_url", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_employee_contracts_record_kind",
        "employee_contracts",
        "record_kind IN ('LABOR_CONTRACT', 'GOVERNANCE_TERM')",
    )

    op.add_column(
        "employee_compensation",
        sa.Column(
            "contract_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employee_contracts.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "employee_compensation", sa.Column("last_salary_raise_date", sa.Date(), nullable=True)
    )
    op.add_column(
        "employee_compensation",
        sa.Column("salary_basis", sa.String(10), nullable=False, server_default="GROSS"),
    )
    op.add_column("employee_compensation", sa.Column("bank_account_enc", sa.Text(), nullable=True))
    op.add_column(
        "employee_compensation", sa.Column("bank_account_masked", sa.String(40), nullable=True)
    )
    op.add_column("employee_compensation", sa.Column("bank_name", sa.String(120), nullable=True))
    op.add_column(
        "employee_compensation",
        sa.Column("bhxh_book_status", sa.String(20), nullable=False, server_default="UNKNOWN"),
    )
    op.add_column(
        "employee_compensation",
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_check_constraint(
        "ck_employee_compensation_salary_basis",
        "employee_compensation",
        "salary_basis IN ('NET', 'GROSS')",
    )
    op.create_check_constraint(
        "ck_employee_compensation_bhxh_book_status",
        "employee_compensation",
        "bhxh_book_status IN ('HAS_BOOK', 'NO_BOOK', 'UNKNOWN')",
    )

    op.add_column(
        "leave_requests",
        sa.Column("leave_type", sa.String(30), nullable=False, server_default="annual_paid"),
    )
    op.add_column(
        "leave_requests", sa.Column("disputed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("leave_requests", sa.Column("gmail_thread_id", sa.String(120), nullable=True))
    op.add_column(
        "leave_requests", sa.Column("auth_checks_json", postgresql.JSONB(), nullable=True)
    )
    op.drop_constraint("ck_leave_requests_valid_status", "leave_requests", type_="check")
    op.create_check_constraint(
        "ck_leave_requests_valid_status",
        "leave_requests",
        "status IN ('approved', 'cancelled', 'superseded', 'disputed')",
    )

    op.add_column("employee_history", sa.Column("effective_date", sa.Date(), nullable=True))
    op.add_column("employee_history", sa.Column("event_type", sa.String(60), nullable=True))
    op.add_column(
        "employee_history", sa.Column("related_code_value", sa.String(40), nullable=True)
    )
    op.add_column("employee_history", sa.Column("source_url", sa.Text(), nullable=True))

    created_at, updated_at = _timestamps()
    op.create_table(
        "employee_codes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("code_type", sa.String(20), nullable=False),
        sa.Column("code_value", sa.String(40), nullable=False),
        sa.Column("issued_date", sa.Date(), nullable=True),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("notes", sa.Text(), nullable=True),
        created_at,
        updated_at,
        sa.UniqueConstraint("code_value", name="uq_employee_codes_code_value"),
        sa.CheckConstraint(
            "code_type IN ('BOD', 'TTS', 'PART_TIME', 'FULL_TIME', 'OTHER')",
            name="ck_employee_codes_code_type",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'historical', 'revoked')",
            name="ck_employee_codes_status",
        ),
    )
    op.create_index(
        "uq_employee_codes_employee_type_non_other",
        "employee_codes",
        ["employee_id", "code_type"],
        unique=True,
        postgresql_where=sa.text("code_type <> 'OTHER'"),
    )

    created_at, updated_at = _timestamps()
    op.create_table(
        "employee_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("doc_type", sa.String(40), nullable=False),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("storage_url", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "uploaded_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        created_at,
        updated_at,
    )
    op.create_index(
        "ix_employee_documents_employee_type", "employee_documents", ["employee_id", "doc_type"]
    )

    created_at, updated_at = _timestamps()
    op.create_table(
        "employee_vehicles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("license_plate_masked", sa.String(40), nullable=False),
        sa.Column("license_plate_enc", sa.Text(), nullable=False),
        sa.Column("license_plate_hmac", sa.String(64), nullable=False),
        sa.Column("color", sa.String(60), nullable=True),
        sa.Column("brand_model", sa.String(120), nullable=True),
        sa.Column("vehicle_type", sa.String(20), nullable=False, server_default="motorbike"),
        sa.Column(
            "monthly_parking_enrolled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("notes", sa.Text(), nullable=True),
        created_at,
        updated_at,
        sa.UniqueConstraint("license_plate_hmac", name="uq_employee_vehicles_plate_hmac"),
        sa.CheckConstraint(
            "vehicle_type IN ('motorbike', 'car', 'bicycle', 'other')",
            name="ck_employee_vehicles_vehicle_type",
        ),
    )
    op.create_index("ix_employee_vehicles_employee_id", "employee_vehicles", ["employee_id"])

    created_at, updated_at = _timestamps()
    op.create_table(
        "public_holidays",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("holiday_date", sa.Date(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column(
            "is_working_day_override",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        created_at,
        updated_at,
        sa.UniqueConstraint("holiday_date", name="uq_public_holidays_date"),
    )
    op.create_index("ix_public_holidays_year", "public_holidays", ["year"])

    created_at, updated_at = _timestamps()
    op.create_table(
        "attendance_exceptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("exception_date", sa.Date(), nullable=False),
        sa.Column("exception_type", sa.String(20), nullable=False),
        sa.Column("minutes", sa.Integer(), nullable=True),
        sa.Column("session", sa.String(10), nullable=False, server_default="full"),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="logged"),
        sa.Column("source_channel", sa.String(30), nullable=False, server_default="discord"),
        sa.Column("source_message_id", sa.String(120), nullable=True),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        created_at,
        updated_at,
        sa.CheckConstraint(
            "exception_type IN ('late', 'early_leave', 'absent', 'wfh')",
            name="ck_attendance_exceptions_type",
        ),
        sa.CheckConstraint(
            "session IN ('full', 'am', 'pm')",
            name="ck_attendance_exceptions_session",
        ),
        sa.CheckConstraint(
            "status IN ('logged', 'acknowledged', 'cancelled')",
            name="ck_attendance_exceptions_status",
        ),
    )
    op.create_index(
        "ix_attendance_exceptions_employee_date",
        "attendance_exceptions",
        ["employee_id", "exception_date"],
    )

    created_at, updated_at = _timestamps()
    op.create_table(
        "internship_registrations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("intern_name_masked", sa.String(240), nullable=False),
        sa.Column("intern_name_enc", sa.Text(), nullable=False),
        sa.Column("intern_name_hmac", sa.String(64), nullable=False),
        sa.Column("hust_student_id", sa.String(40), nullable=False),
        sa.Column("program_type", sa.String(40), nullable=False, server_default="TTDN"),
        sa.Column("semester", sa.String(40), nullable=True),
        sa.Column("supervisor_name", sa.String(200), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending_confirm"),
        sa.Column("source_channel", sa.String(30), nullable=False, server_default="discord"),
        sa.Column("source_message_id", sa.String(120), nullable=True),
        sa.Column(
            "confirmed_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        created_at,
        updated_at,
        sa.CheckConstraint(
            "program_type IN ('SV_PROJECT', 'TTDN', 'OTHER')",
            name="ck_internship_registrations_program_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending_confirm', 'confirmed', 'exported', 'cancelled')",
            name="ck_internship_registrations_status",
        ),
    )
    op.create_index(
        "ix_internship_registrations_student_id", "internship_registrations", ["hust_student_id"]
    )
    op.create_index(
        "ix_internship_registrations_name_hmac", "internship_registrations", ["intern_name_hmac"]
    )


def downgrade() -> None:
    op.drop_index("ix_internship_registrations_name_hmac", table_name="internship_registrations")
    op.drop_index("ix_internship_registrations_student_id", table_name="internship_registrations")
    op.drop_table("internship_registrations")

    op.drop_index("ix_attendance_exceptions_employee_date", table_name="attendance_exceptions")
    op.drop_table("attendance_exceptions")

    op.drop_index("ix_public_holidays_year", table_name="public_holidays")
    op.drop_table("public_holidays")

    op.drop_index("ix_employee_vehicles_employee_id", table_name="employee_vehicles")
    op.drop_table("employee_vehicles")

    op.drop_index("ix_employee_documents_employee_type", table_name="employee_documents")
    op.drop_table("employee_documents")

    op.drop_index("uq_employee_codes_employee_type_non_other", table_name="employee_codes")
    op.drop_table("employee_codes")

    op.drop_column("employee_history", "source_url")
    op.drop_column("employee_history", "related_code_value")
    op.drop_column("employee_history", "event_type")
    op.drop_column("employee_history", "effective_date")

    op.drop_constraint("ck_leave_requests_valid_status", "leave_requests", type_="check")
    op.create_check_constraint(
        "ck_leave_requests_valid_status",
        "leave_requests",
        "status IN ('approved', 'cancelled', 'superseded')",
    )
    op.drop_column("leave_requests", "auth_checks_json")
    op.drop_column("leave_requests", "gmail_thread_id")
    op.drop_column("leave_requests", "disputed_at")
    op.drop_column("leave_requests", "leave_type")

    op.drop_constraint(
        "ck_employee_compensation_bhxh_book_status", "employee_compensation", type_="check"
    )
    op.drop_constraint(
        "ck_employee_compensation_salary_basis", "employee_compensation", type_="check"
    )
    op.drop_column("employee_compensation", "is_current")
    op.drop_column("employee_compensation", "bhxh_book_status")
    op.drop_column("employee_compensation", "bank_name")
    op.drop_column("employee_compensation", "bank_account_masked")
    op.drop_column("employee_compensation", "bank_account_enc")
    op.drop_column("employee_compensation", "salary_basis")
    op.drop_column("employee_compensation", "last_salary_raise_date")
    op.drop_column("employee_compensation", "contract_id")

    op.drop_constraint("ck_employee_contracts_record_kind", "employee_contracts", type_="check")
    op.drop_column("employee_contracts", "source_url")
    op.drop_column("employee_contracts", "term_months")
    op.drop_column("employee_contracts", "signed_date")
    op.drop_column("employee_contracts", "record_kind")
    op.drop_column("employee_contracts", "company_id")

    op.drop_index("ix_employees_personal_email_hmac", table_name="employees")
    op.drop_index("ix_employees_full_name_hmac", table_name="employees")
    for column_name in (
        "row_version",
        "facebook_url",
        "discord_username",
        "notion_email",
        "yunatt_employee_id",
        "hust_student_id",
        "emergency_contact_phone_enc",
        "emergency_contact_relation",
        "emergency_contact_name_enc",
        "temporary_address_enc",
        "permanent_address_enc",
        "address_enc",
        "cccd_issue_date",
        "form_respondent_email",
        "confirmation_source_url",
        "current_assignment_effective_date",
        "labor_relation_type",
        "employment_tier",
        "initial_type",
        "company_id",
        "phone_enc",
        "personal_email_hmac",
        "personal_email_enc",
        "full_name_hmac",
        "full_name_enc",
    ):
        op.drop_column("employees", column_name)

    op.drop_table("companies")
