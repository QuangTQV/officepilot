"""Switch stored embeddings to local BGE-M3 vectors.

Revision ID: 0020_local_bge_m3_embeddings
Revises: 0019_contract_template_hash
"""

from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0020_local_bge_m3_embeddings"
down_revision = "0019_contract_template_hash"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Azure and BGE-M3 vectors use different spaces; old vectors cannot be reused.
    op.drop_index("ix_document_chunks_embedding_hnsw", table_name="document_chunks")
    op.drop_index("ix_wiki_pages_embedding_hnsw", table_name="wiki_pages")
    op.execute("UPDATE document_chunks SET embedding = NULL WHERE embedding IS NOT NULL")
    op.execute("UPDATE wiki_pages SET embedding = NULL WHERE embedding IS NOT NULL")
    op.alter_column(
        "document_chunks",
        "embedding",
        type_=Vector(1024),
        postgresql_using="embedding::text::vector(1024)",
    )
    op.alter_column(
        "wiki_pages",
        "embedding",
        type_=Vector(1024),
        postgresql_using="embedding::text::vector(1024)",
    )
    op.create_index(
        "ix_document_chunks_embedding_hnsw",
        "document_chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_with={"m": 16, "ef_construction": 64},
    )
    op.create_index(
        "ix_wiki_pages_embedding_hnsw",
        "wiki_pages",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    # The previous vectors were intentionally invalidated and must be regenerated.
    op.drop_index("ix_document_chunks_embedding_hnsw", table_name="document_chunks")
    op.drop_index("ix_wiki_pages_embedding_hnsw", table_name="wiki_pages")
    op.alter_column(
        "document_chunks",
        "embedding",
        type_=Vector(1536),
        postgresql_using="embedding::text::vector(1536)",
    )
    op.alter_column(
        "wiki_pages",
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
    op.create_index(
        "ix_wiki_pages_embedding_hnsw",
        "wiki_pages",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
