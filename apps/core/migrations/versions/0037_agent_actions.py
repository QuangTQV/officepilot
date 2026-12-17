"""Confirmed chat actions, queued chat messages and recurring-task completions.

Revision ID: 0037_agent_actions
Revises: 0036_configured_data_tools
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0037_agent_actions"
down_revision = "0036_configured_data_tools"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "agent_actions",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("platform_user_id", sa.BigInteger(), nullable=False),
        sa.Column("payload_enc", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=True, unique=True),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_note", sa.String(500), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "kind IN ('cancel_request', 'handoff_reply', 'announcement')",
            name="ck_agent_actions_valid_kind",
        ),
        sa.CheckConstraint(
            "status IN ('awaiting_confirmation', 'done', 'failed', 'cancelled', 'expired')",
            name="ck_agent_actions_valid_status",
        ),
    )
    op.create_index("ix_agent_actions_user_status", "agent_actions", ["user_id", "status"])
    op.create_table(
        "chat_outbox",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column(
            "action_id", UUID, sa.ForeignKey("agent_actions.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("text_enc", sa.Text(), nullable=False),
        sa.Column("deliver_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "source IN ('reminder', 'announcement')", name="ck_chat_outbox_valid_source"
        ),
        sa.CheckConstraint(
            "status IN ('scheduled', 'sent', 'failed', 'manual', 'cancelled')",
            name="ck_chat_outbox_valid_status",
        ),
    )
    op.create_index("ix_chat_outbox_due", "chat_outbox", ["status", "deliver_at"])
    op.create_index("ix_chat_outbox_user", "chat_outbox", ["user_id", "status"])
    op.create_table(
        "recurring_task_completions",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "task_id",
            UUID,
            sa.ForeignKey("recurring_tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("occurrence", sa.Date(), nullable=False),
        sa.Column("done_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column(
            "done_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("task_id", "occurrence", name="uq_recurring_task_completion"),
    )


def downgrade() -> None:
    op.drop_table("recurring_task_completions")
    op.drop_index("ix_chat_outbox_user", table_name="chat_outbox")
    op.drop_index("ix_chat_outbox_due", table_name="chat_outbox")
    op.drop_table("chat_outbox")
    op.drop_index("ix_agent_actions_user_status", table_name="agent_actions")
    op.drop_table("agent_actions")
