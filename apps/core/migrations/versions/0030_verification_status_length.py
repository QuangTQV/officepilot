"""Fit the chat leave status "awaiting_confirmation" (21 characters).

Revision ID: 0030_verification_status_length
Revises: 0029_chat_files
"""

import sqlalchemy as sa
from alembic import op

revision = "0030_verification_status_length"
down_revision = "0029_chat_files"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "verification_items",
        "status",
        type_=sa.String(length=30),
        existing_type=sa.String(length=20),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.execute(
        "UPDATE verification_items SET status = 'expired' "
        "WHERE status = 'awaiting_confirmation'"
    )
    op.alter_column(
        "verification_items",
        "status",
        type_=sa.String(length=20),
        existing_type=sa.String(length=30),
        existing_nullable=False,
    )
