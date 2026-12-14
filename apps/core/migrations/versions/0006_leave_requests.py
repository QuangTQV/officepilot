"""Create leave request records for approved HR leave.

Revision ID: 0006_leave_requests
Revises: 0005_jobs_queue
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006_leave_requests"
down_revision = "0005_jobs_queue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "leave_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("start_session", sa.String(10), nullable=False),
        sa.Column("end_session", sa.String(10), nullable=False),
        sa.Column("days", sa.Float(), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("source_email_id", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "supersedes_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("leave_requests.id", ondelete="SET NULL"),
        ),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("notified_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "start_session IN ('full', 'am', 'pm')", name="ck_leave_requests_valid_start_session"
        ),
        sa.CheckConstraint(
            "end_session IN ('full', 'am', 'pm')", name="ck_leave_requests_valid_end_session"
        ),
        sa.CheckConstraint(
            "status IN ('approved', 'cancelled', 'superseded')",
            name="ck_leave_requests_valid_status",
        ),
        sa.CheckConstraint("end_date >= start_date", name="ck_leave_requests_valid_date_range"),
    )
    op.create_index(
        "ix_leave_requests_employee_dates",
        "leave_requests",
        ["employee_id", "start_date", "end_date"],
    )


def downgrade() -> None:
    op.drop_index("ix_leave_requests_employee_dates", table_name="leave_requests")
    op.drop_table("leave_requests")
