"""Store browser action plans in the database until their owner confirms them.

Revision ID: 0026_browser_action_confirmations
Revises: 0025_agent_sessions_and_hr_handoffs
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0026_browser_action_confirmations"
down_revision = "0025_agent_sessions_and_hr_handoffs"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "browser_action_confirmations",
        sa.Column("id", UUID, nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("confirmation_hash", sa.String(length=64), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("payload_enc", sa.Text(), nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("platform", sa.String(length=20), nullable=False),
        sa.Column("platform_user_id", sa.BigInteger(), nullable=False),
        sa.Column("host", sa.String(length=253), nullable=False),
        sa.Column("step_count", sa.Integer(), nullable=False),
        sa.Column("submits", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_browser_action_confirmations_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_browser_action_confirmations")),
        sa.UniqueConstraint("code_hash", name=op.f("uq_browser_action_confirmations_code_hash")),
    )
    op.create_index(
        "ix_browser_action_confirmation_owner_status",
        "browser_action_confirmations",
        ["user_id", "platform", "platform_user_id", "status", "expires_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_browser_action_confirmation_owner_status",
        table_name="browser_action_confirmations",
    )
    op.drop_table("browser_action_confirmations")
