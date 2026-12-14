"""One-time codes for linking Telegram identities to employee records.

Revision ID: 0003_telegram_link_codes
Revises: 0002_hr_rbac
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_telegram_link_codes"
down_revision = "0002_hr_rbac"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "telegram_link_codes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employees.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("code_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_telegram_link_codes_employee_expires",
        "telegram_link_codes",
        ["employee_id", "expires_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_telegram_link_codes_employee_expires", table_name="telegram_link_codes"
    )
    op.drop_table("telegram_link_codes")
