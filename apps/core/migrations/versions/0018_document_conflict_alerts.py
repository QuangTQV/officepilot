"""Queue conflict alerts for authorized Executive Bot recipients."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0018_document_conflict_alerts"
down_revision = "0017_document_apply_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_conflict_alert_deliveries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "conflict_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("document_conflicts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "recipient_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(100)),
        sa.UniqueConstraint("conflict_id", "recipient_user_id", name="uq_conflict_alert_recipient"),
    )
    op.create_index(
        "ix_conflict_alert_delivery_due",
        "document_conflict_alert_deliveries",
        ["status", "next_attempt_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_conflict_alert_delivery_due", table_name="document_conflict_alert_deliveries"
    )
    op.drop_table("document_conflict_alert_deliveries")
