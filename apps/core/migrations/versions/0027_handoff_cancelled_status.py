"""Let the requester cancel an HR handoff draft before confirming it.

Revision ID: 0027_handoff_cancelled_status
Revises: 0026_browser_action_confirmations
"""

from alembic import op

revision = "0027_handoff_cancelled_status"
down_revision = "0026_browser_action_confirmations"
branch_labels = None
depends_on = None

OLD = "status IN ('awaiting_confirmation', 'open', 'in_progress', 'resolved', 'expired')"
NEW = (
    "status IN ('awaiting_confirmation', 'open', 'in_progress', 'resolved', 'expired', "
    "'cancelled')"
)


def upgrade() -> None:
    op.drop_constraint(op.f("ck_hr_handoffs_valid_status"), "hr_handoffs", type_="check")
    op.create_check_constraint(op.f("ck_hr_handoffs_valid_status"), "hr_handoffs", NEW)


def downgrade() -> None:
    op.execute("UPDATE hr_handoffs SET status = 'expired' WHERE status = 'cancelled'")
    op.drop_constraint(op.f("ck_hr_handoffs_valid_status"), "hr_handoffs", type_="check")
    op.create_check_constraint(op.f("ck_hr_handoffs_valid_status"), "hr_handoffs", OLD)
