"""Let verification items come from chat leave submissions as well as email.

Revision ID: 0024_chat_leave_submissions
Revises: 0023_job_heartbeat_lease
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0024_chat_leave_submissions"
down_revision = "0023_job_heartbeat_lease"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("verification_items", "ref_id", nullable=True)
    op.add_column(
        "verification_items",
        sa.Column("source", sa.String(length=20), server_default="email", nullable=False),
    )
    op.add_column(
        "verification_items",
        sa.Column("requester_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "verification_items",
        sa.Column("confirmation_code_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "verification_items",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_verification_items_requester_user_id_users"),
        "verification_items",
        "users",
        ["requester_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        op.f("uq_verification_items_confirmation_code_hash"),
        "verification_items",
        ["confirmation_code_hash"],
    )
    op.create_check_constraint(
        op.f("ck_verification_items_valid_source"),
        "verification_items",
        "source IN ('email', 'chat')",
    )
    op.create_check_constraint(
        op.f("ck_verification_items_email_has_ref"),
        "verification_items",
        "source <> 'email' OR ref_id IS NOT NULL",
    )


def downgrade() -> None:
    op.execute("DELETE FROM verification_items WHERE source = 'chat'")
    op.drop_constraint(
        op.f("ck_verification_items_email_has_ref"), "verification_items", type_="check"
    )
    op.drop_constraint(
        op.f("ck_verification_items_valid_source"), "verification_items", type_="check"
    )
    op.drop_constraint(
        op.f("uq_verification_items_confirmation_code_hash"), "verification_items", type_="unique"
    )
    op.drop_constraint(
        op.f("fk_verification_items_requester_user_id_users"),
        "verification_items",
        type_="foreignkey",
    )
    op.drop_column("verification_items", "expires_at")
    op.drop_column("verification_items", "confirmation_code_hash")
    op.drop_column("verification_items", "requester_user_id")
    op.drop_column("verification_items", "source")
    op.alter_column("verification_items", "ref_id", nullable=False)
