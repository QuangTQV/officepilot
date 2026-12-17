"""Persist agent chat sessions and add HR handoff requests.

Revision ID: 0025_agent_sessions_and_hr_handoffs
Revises: 0024_chat_leave_submissions
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0025_agent_sessions_and_hr_handoffs"
down_revision = "0024_chat_leave_submissions"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "agent_sessions",
        sa.Column("id", UUID, nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column("chat_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("messages_enc", sa.Text(), nullable=False),
        sa.Column("message_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_agent_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_sessions")),
        sa.UniqueConstraint("platform", "chat_id", "user_id", name="uq_agent_sessions_key"),
    )
    op.create_index("ix_agent_sessions_expires_at", "agent_sessions", ["expires_at"])

    op.create_table(
        "hr_handoffs",
        sa.Column("id", UUID, nullable=False),
        sa.Column("requester_user_id", UUID, nullable=False),
        sa.Column("employee_id", UUID, nullable=True),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column("platform_user_id", sa.BigInteger(), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("summary_enc", sa.Text(), nullable=False),
        sa.Column("transcript_enc", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("confirmation_code_hash", sa.String(length=64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assigned_to", UUID, nullable=True),
        sa.Column("resolution_enc", sa.Text(), nullable=True),
        sa.Column("resolved_by", UUID, nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notify_status", sa.String(length=20), nullable=False, server_default="none"),
        sa.Column("notify_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "category IN ('leave', 'policy', 'payroll', 'contract', 'personal_info', "
            "'complaint', 'other')",
            name=op.f("ck_hr_handoffs_valid_category"),
        ),
        sa.CheckConstraint(
            "status IN ('awaiting_confirmation', 'open', 'in_progress', 'resolved', 'expired')",
            name=op.f("ck_hr_handoffs_valid_status"),
        ),
        sa.CheckConstraint(
            "notify_status IN ('none', 'pending', 'sent', 'failed', 'manual')",
            name=op.f("ck_hr_handoffs_valid_notify_status"),
        ),
        sa.ForeignKeyConstraint(
            ["requester_user_id"],
            ["users.id"],
            name=op.f("fk_hr_handoffs_requester_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_hr_handoffs_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_to"],
            ["users.id"],
            name=op.f("fk_hr_handoffs_assigned_to_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by"],
            ["users.id"],
            name=op.f("fk_hr_handoffs_resolved_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hr_handoffs")),
        sa.UniqueConstraint(
            "confirmation_code_hash", name=op.f("uq_hr_handoffs_confirmation_code_hash")
        ),
    )
    op.create_index("ix_hr_handoffs_status_created_at", "hr_handoffs", ["status", "created_at"])
    op.create_index("ix_hr_handoffs_requester_user_id", "hr_handoffs", ["requester_user_id"])


def downgrade() -> None:
    op.drop_index("ix_hr_handoffs_requester_user_id", table_name="hr_handoffs")
    op.drop_index("ix_hr_handoffs_status_created_at", table_name="hr_handoffs")
    op.drop_table("hr_handoffs")
    op.drop_index("ix_agent_sessions_expires_at", table_name="agent_sessions")
    op.drop_table("agent_sessions")
