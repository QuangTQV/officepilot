"""Track leave notification delivery and bounded retries.

Revision ID: 0009_leave_notifications
Revises: 0008_gmail_verification
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_leave_notifications"
down_revision = "0008_gmail_verification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "leave_requests",
        sa.Column("notification_status", sa.String(20), server_default="pending", nullable=False),
    )
    op.add_column(
        "leave_requests",
        sa.Column("notification_attempts", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "leave_requests",
        sa.Column("notification_next_attempt_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_leave_requests_notification_due",
        "leave_requests",
        ["notification_status", "notification_next_attempt_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_leave_requests_notification_due", table_name="leave_requests")
    op.drop_column("leave_requests", "notification_next_attempt_at")
    op.drop_column("leave_requests", "notification_attempts")
    op.drop_column("leave_requests", "notification_status")
