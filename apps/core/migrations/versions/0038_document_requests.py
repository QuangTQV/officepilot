"""Let the assistant draft papers from Word templates.

Revision ID: 0038_document_requests
Revises: 0037_agent_actions
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0038_document_requests"
down_revision = "0037_agent_actions"
branch_labels = None
depends_on = None

OLD_KINDS = "kind IN ('cancel_request', 'handoff_reply', 'announcement')"
NEW_KINDS = "kind IN ('cancel_request', 'handoff_reply', 'announcement', 'document')"


def upgrade() -> None:
    op.add_column(
        "document_templates",
        sa.Column("audience", sa.String(10), nullable=False, server_default="hr"),
    )
    op.add_column("document_templates", sa.Column("description", sa.Text(), nullable=True))
    op.add_column(
        "document_templates",
        sa.Column(
            "field_labels",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_check_constraint(
        "ck_document_templates_audience", "document_templates", "audience IN ('self', 'hr')"
    )
    op.drop_constraint("ck_agent_actions_valid_kind", "agent_actions", type_="check")
    op.create_check_constraint("ck_agent_actions_valid_kind", "agent_actions", NEW_KINDS)


def downgrade() -> None:
    op.execute("DELETE FROM agent_actions WHERE kind = 'document'")
    op.drop_constraint("ck_agent_actions_valid_kind", "agent_actions", type_="check")
    op.create_check_constraint("ck_agent_actions_valid_kind", "agent_actions", OLD_KINDS)
    op.drop_constraint("ck_document_templates_audience", "document_templates", type_="check")
    op.drop_column("document_templates", "field_labels")
    op.drop_column("document_templates", "description")
    op.drop_column("document_templates", "audience")
