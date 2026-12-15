"""Persist exact PDF transform payloads until a single confirmation."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016_desktop_operation_confirmations"
down_revision = "0015_expand_version_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "desktop_operation_confirmations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("payload_enc", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_desktop_operation_confirmations_user_id", "desktop_operation_confirmations", ["user_id"]
    )


def downgrade() -> None:
    op.drop_index(
        "ix_desktop_operation_confirmations_user_id", table_name="desktop_operation_confirmations"
    )
    op.drop_table("desktop_operation_confirmations")
