"""Add a heartbeat lease to running jobs.

Revision ID: 0023_job_heartbeat_lease
Revises: 0022_browser_domain_guides
"""

import sqlalchemy as sa
from alembic import op

revision = "0023_job_heartbeat_lease"
down_revision = "0022_browser_domain_guides"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE jobs SET heartbeat_at = started_at WHERE status = 'running'")


def downgrade() -> None:
    op.drop_column("jobs", "heartbeat_at")
