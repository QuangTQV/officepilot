"""Add vector embeddings to Wiki pages for hybrid policy retrieval.

Revision ID: 0015_wiki_embeddings
Revises: 0014_confirmations_import_alerts
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0015_wiki_embeddings"
down_revision = "0014_confirmations_import_alerts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("wiki_pages", sa.Column("embedding", Vector(1536), nullable=True))
    op.create_index(
        "ix_wiki_pages_embedding_hnsw",
        "wiki_pages",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    op.drop_index("ix_wiki_pages_embedding_hnsw", table_name="wiki_pages")
    op.drop_column("wiki_pages", "embedding")
