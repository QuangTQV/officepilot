"""Add vehicle owner PII fields, asset inventory/handover tables, and V1.5 template audit tables."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0018_assets_templates_and_vehicle_owners"
down_revision = "0017_hr_fields_and_pii_masking"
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
    op.add_column(
        "employee_vehicles", sa.Column("owner_name_masked", sa.String(240), nullable=True)
    )
    op.add_column("employee_vehicles", sa.Column("owner_name_enc", sa.Text(), nullable=True))
    op.add_column("employee_vehicles", sa.Column("owner_name_hmac", sa.String(64), nullable=True))
    op.create_index(
        "ix_employee_vehicles_owner_name_hmac", "employee_vehicles", ["owner_name_hmac"]
    )

    created_at, updated_at = _timestamps()
    op.create_table(
        "employee_assets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("asset_code", sa.String(60), nullable=False),
        sa.Column(
            "company_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("category", sa.String(60), nullable=False, server_default="other"),
        sa.Column("serial_number", sa.String(120), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="in_stock"),
        sa.Column(
            "assigned_employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("assigned_at", sa.Date(), nullable=True),
        sa.Column("purchase_date", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        created_at,
        updated_at,
        sa.UniqueConstraint("asset_code", name="uq_employee_assets_asset_code"),
        sa.CheckConstraint(
            "status IN ('in_stock', 'assigned', 'maintenance', 'retired')",
            name="ck_employee_assets_status",
        ),
    )
    op.create_index(
        "ix_employee_assets_assigned_employee", "employee_assets", ["assigned_employee_id"]
    )

    op.create_table(
        "asset_handovers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "asset_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employee_assets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("handover_date", sa.Date(), nullable=False),
        sa.Column("condition_notes", sa.Text(), nullable=True),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employee_documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "recorded_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("action IN ('assign', 'return')", name="ck_asset_handovers_action"),
    )
    op.create_index(
        "ix_asset_handovers_asset_date", "asset_handovers", ["asset_id", "handover_date"]
    )
    op.create_index(
        "ix_asset_handovers_employee_date", "asset_handovers", ["employee_id", "handover_date"]
    )

    created_at, updated_at = _timestamps()
    op.create_table(
        "document_templates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(80), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column(
            "company_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("category", sa.String(40), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column(
            "required_placeholders",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        created_at,
        updated_at,
        sa.UniqueConstraint("code", "version", name="uq_document_templates_code_version"),
        sa.CheckConstraint(
            "category IN ('contract', 'handover', 'decision', 'parking', 'other')",
            name="ck_document_templates_category",
        ),
    )

    op.create_table(
        "generated_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "template_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("document_templates.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "company_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("companies.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("output_docx_path", sa.Text(), nullable=False),
        sa.Column("output_docx_sha256", sa.String(64), nullable=False),
        sa.Column("preview_pdf_path", sa.Text(), nullable=True),
        sa.Column("preview_pdf_sha256", sa.String(64), nullable=True),
        sa.Column("printed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("printed_by", sa.String(120), nullable=True),
        sa.Column("printer_name", sa.String(200), nullable=True),
        sa.Column(
            "generated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_generated_documents_employee_id", "generated_documents", ["employee_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_generated_documents_employee_id", table_name="generated_documents")
    op.drop_table("generated_documents")
    op.drop_table("document_templates")
    op.drop_index("ix_asset_handovers_employee_date", table_name="asset_handovers")
    op.drop_index("ix_asset_handovers_asset_date", table_name="asset_handovers")
    op.drop_table("asset_handovers")
    op.drop_index("ix_employee_assets_assigned_employee", table_name="employee_assets")
    op.drop_table("employee_assets")
    op.drop_index("ix_employee_vehicles_owner_name_hmac", table_name="employee_vehicles")
    op.drop_column("employee_vehicles", "owner_name_hmac")
    op.drop_column("employee_vehicles", "owner_name_enc")
    op.drop_column("employee_vehicles", "owner_name_masked")
