"""Recurring HCNS tasks that HR is reminded of in the morning digest.

Revision ID: 0034_recurring_tasks
Revises: 0033_attendance_chat_confirmation
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0034_recurring_tasks"
down_revision = "0033_attendance_chat_confirmation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "recurring_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("category", sa.String(30), nullable=False, server_default="hanh_chinh"),
        sa.Column("frequency", sa.String(20), nullable=False),
        sa.Column("weekday", sa.Integer(), nullable=True),
        sa.Column("month_day", sa.Integer(), nullable=True),
        sa.Column("lunar_days", postgresql.JSONB(), nullable=True),
        sa.Column("lead_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint(
            "frequency IN ('daily', 'weekly', 'monthly', 'lunar_monthly', 'on_demand')",
            name="ck_recurring_tasks_frequency",
        ),
        sa.CheckConstraint(
            "category IN ('hanh_chinh', 'nhan_su', 'khac')", name="ck_recurring_tasks_category"
        ),
        sa.CheckConstraint(
            "weekday IS NULL OR weekday BETWEEN 0 AND 6", name="ck_recurring_tasks_weekday"
        ),
        sa.CheckConstraint(
            "month_day IS NULL OR month_day = -1 OR month_day BETWEEN 1 AND 31",
            name="ck_recurring_tasks_month_day",
        ),
        sa.CheckConstraint("lead_days BETWEEN 0 AND 14", name="ck_recurring_tasks_lead_days"),
    )
    op.create_index("ix_recurring_tasks_active", "recurring_tasks", ["active", "frequency"])


def downgrade() -> None:
    op.drop_index("ix_recurring_tasks_active", table_name="recurring_tasks")
    op.drop_table("recurring_tasks")
