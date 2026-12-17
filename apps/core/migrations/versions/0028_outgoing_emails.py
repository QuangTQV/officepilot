"""Record replies sent from the HR mailbox after a person confirms them.

Revision ID: 0028_outgoing_emails
Revises: 0027_handoff_cancelled_status
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0028_outgoing_emails"
down_revision = "0027_handoff_cancelled_status"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "outgoing_emails",
        sa.Column("id", UUID, nullable=False),
        sa.Column("source_email_id", UUID, nullable=False),
        sa.Column("verification_item_id", UUID, nullable=True),
        sa.Column("created_by", UUID, nullable=False),
        sa.Column("to_address", sa.String(length=254), nullable=False),
        sa.Column("subject", sa.String(length=1000), nullable=False),
        sa.Column("body_enc", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("gmail_message_id", sa.String(length=255), nullable=True),
        sa.Column("error", sa.String(length=120), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_by", UUID, nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'sending', 'sent', 'failed', 'expired')",
            name=op.f("ck_outgoing_emails_valid_status"),
        ),
        sa.ForeignKeyConstraint(
            ["source_email_id"],
            ["email_messages.id"],
            name=op.f("fk_outgoing_emails_source_email_id_email_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["verification_item_id"],
            ["verification_items.id"],
            name=op.f("fk_outgoing_emails_verification_item_id_verification_items"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_outgoing_emails_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by"],
            ["users.id"],
            name=op.f("fk_outgoing_emails_confirmed_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outgoing_emails")),
    )
    op.create_index(
        "ix_outgoing_emails_source_created", "outgoing_emails", ["source_email_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_outgoing_emails_source_created", table_name="outgoing_emails")
    op.drop_table("outgoing_emails")
