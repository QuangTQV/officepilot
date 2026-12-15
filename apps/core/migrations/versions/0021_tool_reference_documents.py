"""Add encrypted documents attached to individual HR tools.

Revision ID: 0021_tool_reference_documents
Revises: 0020_local_bge_m3_embeddings
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0021_tool_reference_documents"
down_revision = "0020_local_bge_m3_embeddings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tool_reference_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tool_name", sa.String(length=100), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("source_name", sa.String(length=500), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("content_enc", sa.Text(), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tool_name", "content_sha256", name="uq_tool_reference_tool_hash"),
    )
    op.create_index(
        "ix_tool_reference_documents_tool",
        "tool_reference_documents",
        ["tool_name", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_tool_reference_documents_tool", table_name="tool_reference_documents")
    op.drop_table("tool_reference_documents")
