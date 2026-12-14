"""Add versioned HR Wiki pages with document source links.

Revision ID: 0013_wiki_pages
Revises: 0012_pgvector_embeddings
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013_wiki_pages"
down_revision = "0012_pgvector_embeddings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid, jsonb = postgresql.UUID(as_uuid=True), postgresql.JSONB()
    op.create_table(
        "wiki_pages",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("slug", sa.String(160), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("content_md", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("source_document_ids", jsonb, nullable=False),
        sa.Column(
            "last_updated_by", uuid, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("slug", name="uq_wiki_pages_slug"),
    )
    op.create_table(
        "wiki_page_versions",
        sa.Column("id", uuid, primary_key=True),
        sa.Column(
            "page_id", uuid, sa.ForeignKey("wiki_pages.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content_md", sa.Text(), nullable=False),
        sa.Column("source_document_ids", jsonb, nullable=False),
        sa.Column(
            "changed_by", uuid, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("page_id", "version", name="uq_wiki_page_version"),
    )
    op.create_index("ix_wiki_pages_status_slug", "wiki_pages", ["status", "slug"])


def downgrade() -> None:
    op.drop_index("ix_wiki_pages_status_slug", table_name="wiki_pages")
    op.drop_table("wiki_page_versions")
    op.drop_table("wiki_pages")
