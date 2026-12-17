"""Store structured sources encrypted and separate from vector RAG.

Revision ID: 0035_structured_datasets
Revises: 0034_recurring_tasks
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0035_structured_datasets"
down_revision = "0034_recurring_tasks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "structured_datasets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("source_name", sa.String(500), nullable=False),
        sa.Column("file_kind", sa.String(10), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("content_enc", sa.Text(), nullable=False),
        sa.Column("schema_json", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column(
            "uploaded_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "reviewed_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("content_hash", name="uq_structured_datasets_content_hash"),
    )
    op.create_index(
        "ix_structured_datasets_status_created",
        "structured_datasets",
        ["status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_structured_datasets_status_created", table_name="structured_datasets")
    op.drop_table("structured_datasets")
