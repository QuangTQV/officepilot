"""Add contracts, operations, imports, settings and MCP administration.

Revision ID: 0011_operations_contracts_mcp
Revises: 0010_document_conflicts
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011_operations_contracts_mcp"
down_revision = "0010_document_conflicts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    jsonb = postgresql.JSONB()
    op.create_table(
        "contract_templates",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("contract_type", sa.String(30), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("placeholders", jsonb, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_by", uuid, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("name", "version", name="uq_contract_template_version"),
    )
    op.create_table(
        "contract_generation_drafts",
        sa.Column("id", uuid, primary_key=True),
        sa.Column(
            "employee_id", uuid, sa.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "template_id",
            uuid,
            sa.ForeignKey("contract_templates.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("contract_no", sa.String(80), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date()),
        sa.Column("replacements_enc", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_by", uuid, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "print_jobs",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("contract_id", uuid, sa.ForeignKey("employee_contracts.id", ondelete="SET NULL")),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("printer_name", sa.String(250), nullable=False),
        sa.Column("copies", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("file_hash", sa.String(64), nullable=False),
        sa.Column(
            "requested_by", uuid, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("confirmation_hash", sa.String(64), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "incidents",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("dedupe_key", sa.String(240), nullable=False, unique=True),
        sa.Column("component", sa.String(100), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("details", sa.Text()),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("occurrence_count", sa.Integer(), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("acknowledged_by", uuid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "component_heartbeats",
        sa.Column("component", sa.String(100), primary_key=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("details", jsonb, nullable=False),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "backup_runs",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("size_bytes", sa.Integer()),
        sa.Column("drive_file_id", sa.String(300)),
        sa.Column("checksum", sa.String(64)),
        sa.Column("error_code", sa.String(100)),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "import_batches",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("source_name", sa.String(300), nullable=False),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("preview", jsonb, nullable=False),
        sa.Column("errors", jsonb, nullable=False),
        sa.Column(
            "created_by", uuid, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "mcp_servers",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("transport", sa.String(30), nullable=False),
        sa.Column("config", jsonb, nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("data_policy", sa.String(20), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_by", uuid, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "mcp_tools",
        sa.Column("id", uuid, primary_key=True),
        sa.Column(
            "server_id", uuid, sa.ForeignKey("mcp_servers.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("remote_name", sa.String(200), nullable=False),
        sa.Column("local_name", sa.String(64), nullable=False, unique=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("input_schema", jsonb, nullable=False),
        sa.Column("definition_hash", sa.String(64), nullable=False),
        sa.Column("approved_hash", sa.String(64)),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("required_permission", sa.String(160), nullable=False),
        sa.Column("risk_level", sa.String(20), nullable=False),
        sa.Column("sensitivity", sa.String(20), nullable=False),
        sa.Column("requires_confirmation", sa.Boolean(), nullable=False),
        sa.Column("read_only", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("server_id", "remote_name", name="uq_mcp_tool_server_remote"),
    )
    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(160), primary_key=True),
        sa.Column("value", jsonb, nullable=False),
        sa.Column("updated_by", uuid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.add_column("employee_contracts", sa.Column("contract_type_label", sa.String(100)))
    op.add_column("employee_contracts", sa.Column("pdf_path", sa.Text()))
    op.add_column("employee_contracts", sa.Column("created_by", uuid, nullable=True))
    op.create_foreign_key(
        "fk_employee_contracts_created_by_users",
        "employee_contracts",
        "users",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_employee_contracts_created_by_users", "employee_contracts", type_="foreignkey"
    )
    op.drop_column("employee_contracts", "created_by")
    op.drop_column("employee_contracts", "pdf_path")
    op.drop_column("employee_contracts", "contract_type_label")
    for table in (
        "system_settings",
        "mcp_tools",
        "mcp_servers",
        "import_batches",
        "backup_runs",
        "component_heartbeats",
        "incidents",
        "print_jobs",
        "contract_generation_drafts",
        "contract_templates",
    ):
        op.drop_table(table)
