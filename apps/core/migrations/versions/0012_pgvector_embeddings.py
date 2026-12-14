"""Move document embeddings to pgvector for indexed semantic retrieval.

Revision ID: 0012_pgvector_embeddings
Revises: 0011_operations_contracts_mcp
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0012_pgvector_embeddings"
down_revision = "0011_operations_contracts_mcp"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.alter_column(
        "document_chunks",
        "embedding",
        type_=Vector(1536),
        postgresql_using="embedding::text::vector(1536)",
    )
    op.create_index(
        "ix_document_chunks_embedding_hnsw",
        "document_chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_with={"m": 16, "ef_construction": 64},
    )


def downgrade() -> None:
    op.drop_index("ix_document_chunks_embedding_hnsw", table_name="document_chunks")
    op.alter_column(
        "document_chunks",
        "embedding",
        type_=sa.dialects.postgresql.JSONB(),
        postgresql_using="to_json(embedding::real[])::jsonb",
    )
