import hashlib
import math
import re
import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user
from apps.core.app.config import get_settings
from apps.core.app.db import get_db
from apps.core.app.models.documents import Document, DocumentChunk
from apps.core.app.models.hr import User
from apps.core.app.rbac.authorize import authorize
from apps.core.app.schemas.documents import (
    DocumentIngestRequest,
    DocumentSearchHit,
    DocumentSearchRequest,
)
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.services.audit import append_audit
from packages.llm_gateway import LLMGateway

router = APIRouter(prefix="/documents", tags=["documents"])
PII_PATTERNS = (
    re.compile(r"\b\d{9,12}\b"),
    re.compile(r"(?:\+?84|0)(?:\s|[-.])?\d(?:[\s.-]?\d){8,9}\b"),
    re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE),
)


def _identity_query(payload: DocumentIngestRequest | DocumentSearchRequest):
    if payload.platform_user_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Thiếu định danh nền tảng")
    field = f"{payload.platform}_user_id"
    return select(User).where(getattr(User, field) == payload.platform_user_id)


def _chunks(content: str, size: int = 1200) -> list[str]:
    paragraphs = [part.strip() for part in content.splitlines() if part.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        while len(paragraph) > size:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(paragraph[:size])
            paragraph = paragraph[size:]
        if len(current) + len(paragraph) + 1 > size and current:
            chunks.append(current)
            current = paragraph
        else:
            current = f"{current}\n{paragraph}".strip()
    if current:
        chunks.append(current)
    return chunks


@router.post("/ingest", status_code=202)
async def ingest_document(
    payload: DocumentIngestRequest,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    if not internal_token_matches(x_internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Gateway không được xác thực")
    user = await session.scalar(_identity_query(payload))
    if user is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản chưa được liên kết")
    decision = await authorize(session, user, "docs.upload", channel=f"{payload.platform}_gateway")
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền tải tài liệu")
    if any(pattern.search(payload.content) for pattern in PII_PATTERNS):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Tài liệu có vẻ chứa dữ liệu cá nhân; hãy loại bỏ dữ liệu này trước khi "
            "đưa vào kho chính sách.",
        )
    digest = hashlib.sha256(payload.content.encode("utf-8")).hexdigest()
    existing = await session.scalar(select(Document).where(Document.content_hash == digest))
    if existing:
        return {"id": str(existing.id), "duplicate": True, "chunks": 0}

    parts = _chunks(payload.content)
    document = Document(
        title=payload.title.strip(),
        document_no=payload.document_no,
        version=payload.version,
        status="pending",
        access_level=payload.access_level,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        source_name=payload.source_name,
        content_hash=digest,
        content_text=payload.content,
        created_by=user.id,
    )
    session.add(document)
    await session.flush()
    gateway = LLMGateway(
        get_settings().llm_config_file,
        sensitive_data_local_only=get_settings().sensitive_data_local_only,
    )
    embeddings: list[list[float] | None] = [None] * len(parts)
    try:
        vectors = await gateway.embed(parts, sensitivity="normal")
        embeddings = vectors
    except Exception:
        # Keep ingestion available; lexical retrieval remains available without vectors.
        pass
    session.add_all(
        [
            DocumentChunk(
                document_id=document.id,
                chunk_index=index,
                content=part,
                embedding=embeddings[index],
                metadata_json={},
            )
            for index, part in enumerate(parts)
        ]
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="document_ingested",
        object_type="document",
        object_id=str(document.id),
        metadata={"chunk_count": len(parts), "source_name": payload.source_name},
        ip_or_channel=f"{payload.platform}_gateway",
    )
    await session.commit()
    return {
        "id": str(document.id),
        "duplicate": False,
        "chunks": len(parts),
        "embedded": all(v is not None for v in embeddings),
    }


@router.post("/search", response_model=list[DocumentSearchHit])
async def search_documents(
    payload: DocumentSearchRequest,
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> list[DocumentSearchHit]:
    if not internal_token_matches(x_internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Gateway không được xác thực")
    user = await session.scalar(_identity_query(payload))
    if user is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản chưa được liên kết")
    decision = await authorize(session, user, "docs.read", channel=f"{payload.platform}_gateway")
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền đọc tài liệu")
    rows = (
        await session.execute(
            select(DocumentChunk, Document)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(Document.status == "active", Document.access_level.in_(["public", "internal"]))
            .where((Document.effective_from.is_(None)) | (Document.effective_from <= date.today()))
            .where((Document.effective_to.is_(None)) | (Document.effective_to >= date.today()))
            .limit(5000)
        )
    ).all()
    query_words = {word.casefold() for word in payload.query.split() if len(word) > 1}
    query_vector = None
    try:
        query_vector = (
            await LLMGateway(
                get_settings().llm_config_file,
                sensitive_data_local_only=get_settings().sensitive_data_local_only,
            ).embed([payload.query], sensitivity="normal")
        )[0]
    except Exception:
        pass
    ranked = []
    for chunk, document in rows:
        words = {word.casefold() for word in chunk.content.split()}
        lexical = len(query_words & words) / max(1, len(query_words))
        vector_score = 0.0
        if query_vector and chunk.embedding and len(query_vector) == len(chunk.embedding):
            dot = sum(a * b for a, b in zip(query_vector, chunk.embedding, strict=False))
            norms = math.sqrt(sum(a * a for a in query_vector)) * math.sqrt(
                sum(b * b for b in chunk.embedding)
            )
            vector_score = dot / norms if norms else 0.0
        score = 0.55 * lexical + 0.45 * max(0.0, vector_score)
        if score > 0:
            ranked.append((score, chunk, document))
    ranked.sort(key=lambda row: row[0], reverse=True)
    await append_audit(
        session,
        actor_user_id=user.id,
        action="document_search",
        object_type="knowledge_base",
        metadata={"result_count": min(len(ranked), payload.limit)},
        ip_or_channel=f"{payload.platform}_gateway",
    )
    await session.commit()
    return [
        DocumentSearchHit(
            document_id=doc.id,
            title=doc.title,
            document_no=doc.document_no,
            version=doc.version,
            source_name=doc.source_name,
            chunk=chunk.content,
            score=round(score, 4),
        )
        for score, chunk, doc in ranked[: payload.limit]
    ]


@router.post("/upload", status_code=202)
async def upload_document(
    platform: str = Form(...),
    telegram_user_id: int | None = Form(default=None),
    discord_user_id: int | None = Form(default=None),
    title: str = Form(...),
    document_no: str | None = Form(default=None),
    version: str | None = Form(default=None),
    effective_from: date | None = Form(default=None),  # noqa: B008
    effective_to: date | None = Form(default=None),  # noqa: B008
    access_level: str = Form(default="internal"),
    file: UploadFile = File(...),  # noqa: B008
    x_internal_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    filename = (file.filename or "").strip()
    suffix = filename.rsplit(".", 1)[-1].casefold() if "." in filename else ""
    if suffix not in {"txt", "md", "docx", "pdf"}:
        raise HTTPException(415, "Chỉ nhận TXT, Markdown, DOCX hoặc PDF")
    raw = await file.read(20_000_001)
    if len(raw) > 20_000_000:
        raise HTTPException(413, "File vượt quá giới hạn 20 MB")
    try:
        if suffix in {"txt", "md"}:
            content = raw.decode("utf-8")
        elif suffix == "docx":
            from io import BytesIO

            from docx import Document as WordDocument

            word = WordDocument(BytesIO(raw))
            content = "\n".join(paragraph.text for paragraph in word.paragraphs)
            content += "\n" + "\n".join(
                " | ".join(cell.text for row in table.rows for cell in row.cells)
                for table in word.tables
            )
        else:
            from io import BytesIO

            from pypdf import PdfReader

            reader = PdfReader(BytesIO(raw), strict=True)
            if len(reader.pages) > 500:
                raise HTTPException(413, "PDF vượt quá 500 trang")
            content = "\n".join(page.extract_text() or "" for page in reader.pages)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "Không đọc được nội dung file") from exc
    if not content.strip():
        raise HTTPException(422, "File không có văn bản trích xuất được")
    payload = DocumentIngestRequest(
        platform=platform,
        telegram_user_id=telegram_user_id,
        discord_user_id=discord_user_id,
        title=title,
        document_no=document_no,
        version=version,
        source_name=filename,
        content=content,
        effective_from=effective_from,
        effective_to=effective_to,
        access_level=access_level,
    )
    return await ingest_document(payload, x_internal_token, session)


class DocumentReviewRequest(BaseModel):
    status: str = Field(pattern=r"^(active|disputed|superseded)$")


@router.get("")
async def list_documents(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, object]]:
    decision = await authorize(session, user, "docs.conflict.decide", channel="dashboard")
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không có quyền duyệt tài liệu")
    statement = select(Document).order_by(Document.created_at.desc()).limit(limit)
    if status_filter:
        statement = statement.where(Document.status == status_filter)
    rows = (await session.scalars(statement)).all()
    await append_audit(
        session,
        actor_user_id=user.id,
        action="document_list_read",
        object_type="document",
        metadata={"count": len(rows)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return [
        {
            "id": str(row.id),
            "title": row.title,
            "document_no": row.document_no,
            "version": row.version,
            "status": row.status,
            "source_name": row.source_name,
            "effective_from": row.effective_from.isoformat() if row.effective_from else None,
            "effective_to": row.effective_to.isoformat() if row.effective_to else None,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


@router.get("/{document_id}")
async def get_document_for_review(
    document_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    decision = await authorize(session, user, "docs.conflict.decide", channel="dashboard")
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không có quyền xem tài liệu chờ duyệt")
    try:
        document_uuid = uuid.UUID(document_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài liệu") from exc
    document = await session.get(Document, document_uuid)
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài liệu")
    await append_audit(
        session, actor_user_id=user.id, action="document_review_read", object_type="document",
        object_id=str(document.id), metadata={"status": document.status}, ip_or_channel="dashboard",
    )
    await session.commit()
    return {"id": str(document.id), "title": document.title, "content": document.content_text}


@router.patch("/{document_id}/review")
async def review_document(
    document_id: str,
    payload: DocumentReviewRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    decision = await authorize(session, user, "docs.conflict.decide", channel="dashboard")
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn không có quyền duyệt tài liệu")
    try:
        document_uuid = uuid.UUID(document_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài liệu") from exc
    document = await session.scalar(
        select(Document).where(Document.id == document_uuid).with_for_update()
    )
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài liệu")
    previous_status = document.status
    document.status = payload.status
    await append_audit(
        session,
        actor_user_id=user.id,
        action="document_status_changed",
        object_type="document",
        object_id=str(document.id),
        metadata={"old_status": previous_status, "new_status": payload.status},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"id": str(document.id), "status": document.status}
