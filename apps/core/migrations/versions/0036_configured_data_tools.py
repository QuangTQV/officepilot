"""Add admin-configured, dataset-scoped read-only tools.

Revision ID: 0036_configured_data_tools
Revises: 0035_structured_datasets
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0036_configured_data_tools"
down_revision = "0035_structured_datasets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "configured_data_tools",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(59), nullable=False, unique=True),
        sa.Column("description", sa.String(1000), nullable=False),
        sa.Column("aliases_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_configured_data_tools_enabled", "configured_data_tools", ["enabled", "updated_at"]
    )
    op.add_column("structured_datasets", sa.Column("tool_id", postgresql.UUID(as_uuid=True)))
    op.create_foreign_key(
        "fk_structured_datasets_tool_id_configured_data_tools",
        "structured_datasets",
        "configured_data_tools",
        ["tool_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        "uq_structured_datasets_tool_id", "structured_datasets", ["tool_id"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_structured_datasets_tool_id", "structured_datasets", type_="unique")
    op.drop_constraint(
        "fk_structured_datasets_tool_id_configured_data_tools",
        "structured_datasets",
        type_="foreignkey",
    )
    op.drop_column("structured_datasets", "tool_id")
    op.drop_index("ix_configured_data_tools_enabled", table_name="configured_data_tools")
    op.drop_table("configured_data_tools")
