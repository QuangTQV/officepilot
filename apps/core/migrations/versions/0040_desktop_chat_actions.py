"""Chat confirmations for spreadsheet edits, PDF changes and printing.

Revision ID: 0040_desktop_chat_actions
Revises: 0039_company_events
"""

from alembic import op

revision = "0040_desktop_chat_actions"
down_revision = "0039_company_events"
branch_labels = None
depends_on = None

OLD_KINDS = (
    "kind IN ('cancel_request', 'handoff_reply', 'announcement', 'document', 'company_event')"
)
NEW_KINDS = (
    "kind IN ('cancel_request', 'handoff_reply', 'announcement', 'document', 'company_event', "
    "'xlsx_edit', 'pdf_transform', 'print_file')"
)


def upgrade() -> None:
    op.drop_constraint("ck_agent_actions_valid_kind", "agent_actions", type_="check")
    op.create_check_constraint("ck_agent_actions_valid_kind", "agent_actions", NEW_KINDS)


def downgrade() -> None:
    op.execute(
        "DELETE FROM agent_actions WHERE kind IN ('xlsx_edit', 'pdf_transform', 'print_file')"
    )
    op.drop_constraint("ck_agent_actions_valid_kind", "agent_actions", type_="check")
    op.create_check_constraint("ck_agent_actions_valid_kind", "agent_actions", OLD_KINDS)
