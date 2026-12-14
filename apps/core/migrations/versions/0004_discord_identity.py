"""Add Discord identity and platform-specific link codes.

Revision ID: 0004_discord_identity
Revises: 0003_telegram_link_codes
"""

import sqlalchemy as sa
from alembic import op

revision = "0004_discord_identity"
down_revision = "0003_telegram_link_codes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("discord_user_id", sa.BigInteger(), nullable=True),
    )
    op.create_unique_constraint("uq_users_discord_user_id", "users", ["discord_user_id"])
    op.add_column(
        "telegram_link_codes",
        sa.Column(
            "platform",
            sa.String(length=20),
            nullable=False,
            server_default="telegram",
        ),
    )


def downgrade() -> None:
    op.drop_column("telegram_link_codes", "platform")
    op.drop_constraint("uq_users_discord_user_id", "users", type_="unique")
    op.drop_column("users", "discord_user_id")
