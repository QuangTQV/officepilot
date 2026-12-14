"""Store Gmail messages and HR verification queue.

Revision ID: 0008_gmail_verification
Revises: 0007_document_knowledge
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008_gmail_verification"
down_revision = "0007_document_knowledge"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "email_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("gmail_message_id", sa.String(255), nullable=False),
        sa.Column("thread_id", sa.String(255)),
        sa.Column("from_address", sa.String(320), nullable=False),
        sa.Column("subject", sa.String(1000), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("classification", sa.String(30), nullable=False),
        sa.Column("process_status", sa.String(30), nullable=False),
        sa.Column("parse_result", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("gmail_message_id", name="uq_email_messages_gmail_id"),
    )
    op.create_index(
        "ix_email_messages_process_status", "email_messages", ["process_status", "received_at"]
    )
    op.create_table(
        "verification_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("item_type", sa.String(40), nullable=False),
        sa.Column(
            "ref_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("email_messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("reason_code", sa.String(80), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "assigned_to",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "resolved_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_verification_items_status_type", "verification_items", ["status", "item_type"]
    )


def downgrade() -> None:
    op.drop_index("ix_verification_items_status_type", table_name="verification_items")
    op.drop_table("verification_items")
    op.drop_index("ix_email_messages_process_status", table_name="email_messages")
    op.drop_table("email_messages")
