"""Pin registered contract templates to the inspected DOCX content."""

import sqlalchemy as sa
from alembic import op

revision = "0019_contract_template_hash"
down_revision = "0018_document_conflict_alerts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contract_templates", sa.Column("file_sha256", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("contract_templates", "file_sha256")
