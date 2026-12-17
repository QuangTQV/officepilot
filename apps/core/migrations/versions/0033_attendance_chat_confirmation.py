"""Attendance exceptions reported through chat wait for the sender's confirmation.

Revision ID: 0033_attendance_chat_confirmation
Revises: 0032_assets_templates_and_vehicle_owners
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0033_attendance_chat_confirmation"
down_revision = "0032_assets_templates_and_vehicle_owners"
branch_labels = None
depends_on = None

TABLE = "attendance_exceptions"


def upgrade() -> None:
    op.alter_column(
        TABLE,
        "status",
        type_=sa.String(length=30),
        existing_type=sa.String(length=20),
        existing_nullable=False,
        existing_server_default="logged",
    )
    op.drop_constraint("ck_attendance_exceptions_status", TABLE, type_="check")
    op.create_check_constraint(
        "ck_attendance_exceptions_status",
        TABLE,
        "status IN ('awaiting_confirmation', 'logged', 'acknowledged', 'cancelled', 'expired')",
    )
    op.add_column(TABLE, sa.Column("platform", sa.String(20), nullable=True))
    op.add_column(TABLE, sa.Column("platform_user_id", sa.BigInteger(), nullable=True))
    op.add_column(TABLE, sa.Column("confirmation_code_hash", sa.String(64), nullable=True))
    op.add_column(TABLE, sa.Column("payload_hash", sa.String(64), nullable=True))
    op.add_column(TABLE, sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        TABLE,
        sa.Column(
            "acknowledged_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(TABLE, sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("hr_note", sa.Text(), nullable=True))
    op.create_index(
        "uq_attendance_exceptions_code",
        TABLE,
        ["confirmation_code_hash"],
        unique=True,
        postgresql_where=sa.text("confirmation_code_hash IS NOT NULL"),
    )
    op.create_index("ix_attendance_exceptions_date_status", TABLE, ["exception_date", "status"])


def downgrade() -> None:
    op.drop_index("ix_attendance_exceptions_date_status", table_name=TABLE)
    op.drop_index("uq_attendance_exceptions_code", table_name=TABLE)
    for column in (
        "hr_note",
        "acknowledged_at",
        "acknowledged_by",
        "confirmed_at",
        "expires_at",
        "payload_hash",
        "confirmation_code_hash",
        "platform_user_id",
        "platform",
    ):
        op.drop_column(TABLE, column)
    op.execute(
        "UPDATE attendance_exceptions SET status = 'cancelled' "
        "WHERE status IN ('awaiting_confirmation', 'expired')"
    )
    op.drop_constraint("ck_attendance_exceptions_status", TABLE, type_="check")
    op.create_check_constraint(
        "ck_attendance_exceptions_status",
        TABLE,
        "status IN ('logged', 'acknowledged', 'cancelled')",
    )
    op.alter_column(
        TABLE,
        "status",
        type_=sa.String(length=20),
        existing_type=sa.String(length=30),
        existing_nullable=False,
        existing_server_default="logged",
    )
