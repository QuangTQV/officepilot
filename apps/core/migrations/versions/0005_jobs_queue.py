"""Create the PostgreSQL job queue.

Revision ID: 0005_jobs_queue
Revises: 0004_discord_identity
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005_jobs_queue"
down_revision = "0004_discord_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("platform", sa.String(length=20), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("bot", sa.String(length=20), nullable=False),
        sa.Column("request_text", sa.Text(), nullable=False),
        sa.Column("attachments", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column(
            "enqueued_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("result", postgresql.JSONB()),
        sa.Column("error", sa.Text()),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'awaiting_confirmation', 'succeeded', 'failed', 'cancelled')",
            name="ck_jobs_valid_status",
        ),
        sa.CheckConstraint(
            "platform IN ('telegram', 'discord')",
            name="ck_jobs_valid_platform",
        ),
        sa.CheckConstraint("bot IN ('employee', 'executive')", name="ck_jobs_valid_bot"),
        sa.UniqueConstraint(
            "platform", "chat_id", "message_id", name="uq_jobs_source_message"
        ),
    )
    op.create_index(
        "ix_jobs_status_priority_enqueued",
        "jobs",
        ["status", "priority", "enqueued_at"],
    )
    op.create_index(
        "ix_jobs_user_status_enqueued",
        "jobs",
        ["user_id", "status", "enqueued_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_jobs_user_status_enqueued", table_name="jobs")
    op.drop_index("ix_jobs_status_priority_enqueued", table_name="jobs")
    op.drop_table("jobs")
