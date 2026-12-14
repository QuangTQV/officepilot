"""Track document conflicts and immutable reviewer decisions.

Revision ID: 0010_document_conflicts
Revises: 0009_leave_notifications
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010_document_conflicts"
down_revision = "0009_leave_notifications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_conflicts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "document_a_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "document_b_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("differences", postgresql.JSONB(), nullable=False),
        sa.Column("resolution", sa.String(30)),
        sa.Column(
            "resolved_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("document_a_id", "document_b_id", name="uq_document_conflict_pair"),
    )
    op.create_index("ix_document_conflicts_status", "document_conflicts", ["status", "created_at"])
    op.create_table(
        "document_conflict_decisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "conflict_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("document_conflicts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "decided_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("choice", sa.String(30), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_document_conflict_decisions_conflict",
        "document_conflict_decisions",
        ["conflict_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_document_conflict_decisions_conflict", table_name="document_conflict_decisions"
    )
    op.drop_table("document_conflict_decisions")
    op.drop_index("ix_document_conflicts_status", table_name="document_conflicts")
    op.drop_table("document_conflicts")
