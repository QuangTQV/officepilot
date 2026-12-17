"""Company holidays and events HR publishes through the assistant.

Revision ID: 0039_company_events
Revises: 0038_document_requests
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0039_company_events"
down_revision = "0038_document_requests"
branch_labels = None
depends_on = None

OLD_KINDS = "kind IN ('cancel_request', 'handoff_reply', 'announcement', 'document')"
NEW_KINDS = (
    "kind IN ('cancel_request', 'handoff_reply', 'announcement', 'document', 'company_event')"
)


def upgrade() -> None:
    op.create_table(
        "company_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("is_day_off", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column(
            "department_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("departments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("announced_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "kind IN ('holiday', 'event', 'notice')", name="ck_company_events_valid_kind"
        ),
        sa.CheckConstraint("end_date >= start_date", name="ck_company_events_valid_range"),
    )
    op.create_index("ix_company_events_start_date", "company_events", ["start_date"])
    op.drop_constraint("ck_agent_actions_valid_kind", "agent_actions", type_="check")
    op.create_check_constraint("ck_agent_actions_valid_kind", "agent_actions", NEW_KINDS)


def downgrade() -> None:
    op.execute("DELETE FROM agent_actions WHERE kind = 'company_event'")
    op.drop_constraint("ck_agent_actions_valid_kind", "agent_actions", type_="check")
    op.create_check_constraint("ck_agent_actions_valid_kind", "agent_actions", OLD_KINDS)
    op.drop_index("ix_company_events_start_date", table_name="company_events")
    op.drop_table("company_events")
