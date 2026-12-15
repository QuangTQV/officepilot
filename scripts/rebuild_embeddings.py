"""Recreate missing document and Wiki vectors with the configured local model."""

from __future__ import annotations

import asyncio

from sqlalchemy import select, update

from apps.core.app.config import get_settings
from apps.core.app.db import SessionLocal, engine
from apps.core.app.models.documents import DocumentChunk, WikiPage
from apps.core.app.services.audit import append_audit
from packages.llm_gateway.registry import LLMGateway

BATCH_SIZE = 32


async def rebuild() -> tuple[int, int]:
    gateway = LLMGateway(
        get_settings().llm_config_file,
        sensitive_data_local_only=get_settings().sensitive_data_local_only,
    )
    chunk_count = 0
    page_count = 0
    try:
        async with SessionLocal() as session:
            while rows := (
                await session.execute(
                    select(DocumentChunk.id, DocumentChunk.content)
                    .where(DocumentChunk.embedding.is_(None))
                    .order_by(DocumentChunk.id)
                    .limit(BATCH_SIZE)
                )
            ).all():
                vectors = await gateway.embed([row.content for row in rows], sensitivity="high")
                for row, vector in zip(rows, vectors, strict=True):
                    await session.execute(
                        update(DocumentChunk)
                        .where(DocumentChunk.id == row.id, DocumentChunk.embedding.is_(None))
                        .values(embedding=vector)
                    )
                await append_audit(
                    session,
                    action="local_embeddings_rebuilt",
                    object_type="document_chunks",
                    metadata={"vector_count": len(rows)},
                    ip_or_channel="local_cli",
                )
                await session.commit()
                chunk_count += len(rows)

            while rows := (
                await session.execute(
                    select(WikiPage.id, WikiPage.title, WikiPage.content_md)
                    .where(WikiPage.embedding.is_(None))
                    .order_by(WikiPage.id)
                    .limit(BATCH_SIZE)
                )
            ).all():
                texts = [f"{row.title}\n{row.content_md}" for row in rows]
                vectors = await gateway.embed(texts, sensitivity="high")
                for row, vector in zip(rows, vectors, strict=True):
                    await session.execute(
                        update(WikiPage)
                        .where(WikiPage.id == row.id, WikiPage.embedding.is_(None))
                        .values(embedding=vector)
                    )
                await append_audit(
                    session,
                    action="local_embeddings_rebuilt",
                    object_type="wiki_pages",
                    metadata={"vector_count": len(rows)},
                    ip_or_channel="local_cli",
                )
                await session.commit()
                page_count += len(rows)
    finally:
        await engine.dispose()
    return chunk_count, page_count


async def main() -> None:
    chunks, pages = await rebuild()
    print(f"Đã tạo embedding cục bộ cho {chunks} đoạn tài liệu và {pages} trang Wiki.")


if __name__ == "__main__":
    asyncio.run(main())
