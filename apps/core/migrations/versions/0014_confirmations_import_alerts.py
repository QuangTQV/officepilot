"""Add durable MCP confirmations, reusable import mappings and alert retry state.

Revision ID: 0014_confirmations_import_alerts
Revises: 0013_wiki_pages
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014_confirmations_import_alerts"
down_revision = "0013_wiki_pages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    jsonb = postgresql.JSONB()
    op.add_column(
        "import_batches",
        sa.Column("column_mapping", jsonb, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_table(
        "import_mappings",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("mapping", jsonb, nullable=False),
        sa.Column(
            "created_by", uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("created_by", "name", name="uq_import_mapping_user_name"),
    )
    op.add_column(
        "incidents",
        sa.Column("alert_status", sa.String(20), nullable=False, server_default="pending"),
    )
    op.add_column(
        "incidents", sa.Column("alert_attempts", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column("incidents", sa.Column("alert_next_attempt_at", sa.DateTime(timezone=True)))
    op.add_column("incidents", sa.Column("alert_sent_at", sa.DateTime(timezone=True)))
    op.create_index(
        "ix_incidents_alert_retry", "incidents", ["alert_status", "alert_next_attempt_at"]
    )
    op.create_table(
        "incident_alert_deliveries",
        sa.Column("id", uuid, primary_key=True),
        sa.Column(
            "incident_id", uuid, sa.ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("occurrence", sa.Integer(), nullable=False),
        sa.Column(
            "recipient_user_id", uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(100)),
        sa.UniqueConstraint(
            "incident_id",
            "occurrence",
            "recipient_user_id",
            name="uq_incident_alert_recipient_occurrence",
        ),
    )
    op.create_index(
        "ix_incident_alert_delivery_due", "incident_alert_deliveries", ["status", "next_attempt_at"]
    )
    op.create_table(
        "mcp_tool_confirmations",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("code_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("confirmation_hash", sa.String(64), nullable=False),
        sa.Column("arguments_hash", sa.String(64), nullable=False),
        sa.Column("arguments_enc", sa.Text(), nullable=False),
        sa.Column("user_id", uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("platform_user_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "tool_id", uuid, sa.ForeignKey("mcp_tools.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("definition_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_mcp_tool_confirmation_owner_status",
        "mcp_tool_confirmations",
        ["user_id", "platform", "platform_user_id", "status", "expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_mcp_tool_confirmation_owner_status", table_name="mcp_tool_confirmations")
    op.drop_table("mcp_tool_confirmations")
    op.drop_index("ix_incident_alert_delivery_due", table_name="incident_alert_deliveries")
    op.drop_table("incident_alert_deliveries")
    op.drop_index("ix_incidents_alert_retry", table_name="incidents")
    op.drop_column("incidents", "alert_sent_at")
    op.drop_column("incidents", "alert_next_attempt_at")
    op.drop_column("incidents", "alert_attempts")
    op.drop_column("incidents", "alert_status")
    op.drop_table("import_mappings")
    op.drop_column("import_batches", "column_mapping")
