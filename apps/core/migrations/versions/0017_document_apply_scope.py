"""Store the human-confirmed scope when both conflicting documents apply."""

import sqlalchemy as sa
from alembic import op

revision = "0017_document_apply_scope"
down_revision = "0016_desktop_operation_confirmations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("applies_to", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("documents", "applies_to")
