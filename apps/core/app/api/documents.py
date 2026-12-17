import hashlib
import math
import re
import uuid
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user
from apps.core.app.db import get_db
from apps.core.app.models.documents import (
    Document,
    DocumentChunk,
    DocumentConflict,
    DocumentConflictDecision,
    WikiPage,
)
from apps.core.app.models.hr import User
from apps.core.app.rbac.authorize import authorize
from apps.core.app.schemas.documents import (
    DocumentIngestRequest,
    DocumentSearchHit,
    DocumentSearchRequest,
)
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.security.pii import normalize_search_text
from apps.core.app.services.audit import append_audit
from apps.core.app.services.document_conflict_alerts import enqueue_conflict_alerts
from apps.core.app.services.document_conflicts import compare_documents
from apps.core.app.services.llm_runtime import create_llm_gateway
from apps.core.app.services.markdown_text import retrieval_text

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
    content = retrieval_text(content)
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
    gateway = create_llm_gateway()
    query_vector = None
    try:
        query_vector = (await gateway.embed([payload.content[:1200]], sensitivity="high"))[0]
    except Exception:
        query_vector = None
    normalized_title = payload.title.strip().casefold()
    conflict_candidate = await session.scalar(
        select(Document)
        .where(
            Document.status == "active",
            or_(
                func.lower(Document.document_no) == payload.document_no.casefold()
                if payload.document_no
                else False,
                func.lower(Document.title) == normalized_title,
            ),
        )
        .order_by(Document.created_at.desc())
        .limit(1)
        .with_for_update()
    )

    candidates: list[Document] = []
    if conflict_candidate is not None:
        candidates.append(conflict_candidate)
    if query_vector is not None:
        semantic_rows = list(
            (
                await session.execute(
                    select(
                        DocumentChunk.document_id,
                        DocumentChunk.embedding.cosine_distance(query_vector),
                    )
                    .join(Document, Document.id == DocumentChunk.document_id)
                    .where(
                        Document.status == "active",
                        Document.access_level.in_(["public", "internal"]),
                        DocumentChunk.embedding.is_not(None),
                    )
                    .order_by(DocumentChunk.embedding.cosine_distance(query_vector))
                    .limit(40)
                )
            ).all()
        )
        known_ids = {item.id for item in candidates}
        for document_id, distance in semantic_rows:
            if distance is None or float(distance) > 0.28 or document_id in known_ids:
                continue
            candidate = await session.get(Document, document_id)
            if candidate is not None:
                candidates.append(candidate)
                known_ids.add(candidate.id)
            if len(candidates) >= 4:
                break
    analyzed: list[tuple[Document, dict[str, object]]] = []
    for candidate in candidates:
        try:
            differences = await compare_documents(
                gateway,
                title_a=candidate.title,
                version_a=candidate.version,
                source_a=candidate.source_name,
                content_a=candidate.content_text,
                title_b=payload.title,
                version_b=payload.version,
                source_b=payload.source_name,
                content_b=payload.content,
            )
            if differences:
                analyzed.append(
                    (
                        candidate,
                        {
                            "match_basis": "metadata_and_semantic"
                            if candidate is conflict_candidate
                            else "semantic_similarity",
                            "differences": differences,
                        },
                    )
                )
        except Exception as exc:
            if candidate is conflict_candidate:
                analyzed.append(
                    (
                        candidate,
                        {
                            "match_basis": "metadata_match",
                            "comparison_pending": True,
                            "comparison_error": type(exc).__name__,
                        },
                    )
                )
    document = Document(
        title=payload.title.strip(),
        document_no=payload.document_no,
        version=payload.version,
        status="disputed" if analyzed else "pending",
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
    conflicts = []
    for candidate, differences in analyzed:
        conflict = DocumentConflict(
            document_a_id=candidate.id,
            document_b_id=document.id,
            status="open",
            differences={
                **differences,
                "document_no": payload.document_no,
                "previous_version": candidate.version,
                "new_version": payload.version,
                "previous_effective_from": candidate.effective_from.isoformat()
                if candidate.effective_from
                else None,
                "new_effective_from": payload.effective_from.isoformat()
                if payload.effective_from
                else None,
            },
        )
        session.add(conflict)
        await session.flush()
        conflicts.append(conflict)
        await enqueue_conflict_alerts(session, conflict)
        await append_audit(
            session,
            actor_user_id=user.id,
            action="document_conflict_detected",
            object_type="document_conflict",
            object_id=str(conflict.id),
            metadata={
                "document_a_id": str(candidate.id),
                "document_b_id": str(document.id),
                "match_basis": differences["match_basis"],
                "difference_count": len(differences.get("differences", [])),
            },
            ip_or_channel=f"{payload.platform}_gateway",
        )
    embeddings: list[list[float] | None] = [None] * len(parts)
    try:
        vectors = await gateway.embed(parts, sensitivity="high")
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
        "conflict_id": str(conflicts[0].id) if conflicts else None,
        "conflict_ids": [str(item.id) for item in conflicts],
        "status": document.status,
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
    base_query = (
        select(DocumentChunk, Document)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(Document.status == "active", Document.access_level.in_(["public", "internal"]))
        .where((Document.effective_from.is_(None)) | (Document.effective_from <= date.today()))
        .where((Document.effective_to.is_(None)) | (Document.effective_to >= date.today()))
    )
    query_words = {
        word
        for word in re.findall(r"[a-z0-9]+", normalize_search_text(payload.query))
        if len(word) > 1
    } or {word.casefold() for word in payload.query.split() if len(word) > 1}
    query_vector = None
    try:
        query_vector = (await create_llm_gateway().embed([payload.query], sensitivity="high"))[0]
    except Exception:
        pass
    if query_vector is not None:
        vector_rows = (
            await session.execute(
                base_query.where(DocumentChunk.embedding.is_not(None))
                .order_by(DocumentChunk.embedding.cosine_distance(query_vector))
                .limit(100)
            )
        ).all()
        lexical_terms = [word for word in payload.query.split() if len(word) > 1][:12]
        lexical_rows = (
            (
                await session.execute(
                    base_query.where(
                        or_(*(DocumentChunk.content.ilike(f"%{word}%") for word in lexical_terms))
                    ).limit(100)
                )
            ).all()
            if lexical_terms
            else []
        )
        unique_rows = {
            (chunk.id, document.id): (chunk, document)
            for chunk, document in [*vector_rows, *lexical_rows]
        }
        rows = list(unique_rows.values())
    else:
        rows = (await session.execute(base_query.limit(5000))).all()
    ranked = []
    for chunk, document in rows:
        chunk_words = set(re.findall(r"[a-z0-9]+", normalize_search_text(chunk.content)))
        lexical = len(query_words & chunk_words) / max(1, len(query_words))
        vector_score = 0.0
        if (
            query_vector is not None
            and chunk.embedding is not None
            and len(query_vector) == len(chunk.embedding)
        ):
            dot = sum(a * b for a, b in zip(query_vector, chunk.embedding, strict=False))
            norms = math.sqrt(sum(a * a for a in query_vector)) * math.sqrt(
                sum(b * b for b in chunk.embedding)
            )
            vector_score = dot / norms if norms else 0.0
        score = 0.55 * lexical + 0.45 * max(0.0, vector_score)
        if lexical > 0 or vector_score >= 0.35:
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
            applies_to=doc.applies_to,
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
    if suffix not in {"txt", "md", "docx", "xlsx", "pdf"}:
        raise HTTPException(415, "Chỉ nhận TXT, Markdown, DOCX, XLSX hoặc PDF")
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
        elif suffix == "xlsx":
            from io import BytesIO

            from openpyxl import load_workbook

            workbook = load_workbook(
                BytesIO(raw), read_only=True, data_only=False, keep_links=False
            )
            sheets = []
            cell_count = 0
            for sheet in workbook.worksheets:
                sheets.append(f"[Sheet: {sheet.title}]")
                for row in sheet.iter_rows():
                    values = [str(cell.value) for cell in row if cell.value is not None]
                    cell_count += len(values)
                    if values:
                        sheets.append(" | ".join(values))
                    if cell_count >= 20000:
                        sheets.append("[Nội dung đã giới hạn 20.000 ô]")
                        break
                if cell_count >= 20000:
                    break
            workbook.close()
            content = "\n".join(sheets)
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


class DocumentConflictDecisionRequest(BaseModel):
    choice: str = Field(pattern=r"^(apply_a|apply_b|apply_both|reject_b)$")
    note: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def require_scope_for_both(self):
        if self.choice == "apply_both" and not (self.note or "").strip():
            raise ValueError("Cần ghi rõ phạm vi áp dụng cho từng tài liệu")
        return self


async def _require_document_decision(session: AsyncSession, user: User) -> None:
    decision = await authorize(session, user, "docs.conflict.decide", channel="dashboard")
    if not decision.allowed:
        await session.commit()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Bạn không có quyền xem hoặc quyết định xung đột tài liệu"
        )


@router.get("")
async def list_documents(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, object]]:
    await _require_document_decision(session, user)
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
            "applies_to": row.applies_to,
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
    await _require_document_decision(session, user)
    try:
        document_uuid = uuid.UUID(document_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài liệu") from exc
    document = await session.get(Document, document_uuid)
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài liệu")
    await append_audit(
        session,
        actor_user_id=user.id,
        action="document_review_read",
        object_type="document",
        object_id=str(document.id),
        metadata={"status": document.status},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "id": str(document.id),
        "title": document.title,
        "content": document.content_text,
        "applies_to": document.applies_to,
    }


@router.patch("/{document_id}/review")
async def review_document(
    document_id: str,
    payload: DocumentReviewRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await _require_document_decision(session, user)
    try:
        document_uuid = uuid.UUID(document_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài liệu") from exc
    document = await session.scalar(
        select(Document).where(Document.id == document_uuid).with_for_update()
    )
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy tài liệu")
    if payload.status == "active":
        open_conflict = await session.scalar(
            select(DocumentConflict.id)
            .where(
                DocumentConflict.status == "open",
                or_(
                    DocumentConflict.document_a_id == document.id,
                    DocumentConflict.document_b_id == document.id,
                ),
            )
            .limit(1)
        )
        if open_conflict:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Tài liệu đang có xung đột; hãy xử lý quyết định xung đột trước",
            )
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


@router.get("/conflicts/list")
async def list_document_conflicts(
    status_filter: str = Query(default="open", alias="status", pattern=r"^(open|resolved|all)$"),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, object]]:
    await _require_document_decision(session, user)
    statement = select(DocumentConflict).order_by(DocumentConflict.created_at.desc()).limit(100)
    if status_filter != "all":
        statement = statement.where(DocumentConflict.status == status_filter)
    conflicts = (await session.scalars(statement)).all()
    result = []
    for conflict in conflicts:
        document_a = await session.get(Document, conflict.document_a_id)
        document_b = await session.get(Document, conflict.document_b_id)
        if document_a is None or document_b is None:
            continue
        result.append(
            {
                "id": str(conflict.id),
                "status": conflict.status,
                "created_at": conflict.created_at.isoformat(),
                "differences": conflict.differences,
                "document_a": {
                    "id": str(document_a.id),
                    "title": document_a.title,
                    "document_no": document_a.document_no,
                    "version": document_a.version,
                    "status": document_a.status,
                    "applies_to": document_a.applies_to,
                },
                "document_b": {
                    "id": str(document_b.id),
                    "title": document_b.title,
                    "document_no": document_b.document_no,
                    "version": document_b.version,
                    "status": document_b.status,
                    "applies_to": document_b.applies_to,
                },
                "resolution": conflict.resolution,
            }
        )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="document_conflict_list_read",
        object_type="document_conflict",
        metadata={"count": len(result)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return result


@router.get("/conflicts/{conflict_id}")
async def get_document_conflict(
    conflict_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    await _require_document_decision(session, user)
    conflict = await session.get(DocumentConflict, conflict_id)
    if conflict is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy xung đột tài liệu")
    document_a = await session.get(Document, conflict.document_a_id)
    document_b = await session.get(Document, conflict.document_b_id)
    if document_a is None or document_b is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Thiếu tài liệu nguồn của xung đột")
    await append_audit(
        session,
        actor_user_id=user.id,
        action="document_conflict_content_read",
        object_type="document_conflict",
        object_id=str(conflict.id),
        metadata={"document_a_id": str(document_a.id), "document_b_id": str(document_b.id)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "id": str(conflict.id),
        "status": conflict.status,
        "differences": conflict.differences,
        "document_a": {
            "id": str(document_a.id),
            "title": document_a.title,
            "document_no": document_a.document_no,
            "version": document_a.version,
            "effective_from": document_a.effective_from.isoformat()
            if document_a.effective_from
            else None,
            "content": document_a.content_text,
            "applies_to": document_a.applies_to,
        },
        "document_b": {
            "id": str(document_b.id),
            "title": document_b.title,
            "document_no": document_b.document_no,
            "version": document_b.version,
            "effective_from": document_b.effective_from.isoformat()
            if document_b.effective_from
            else None,
            "content": document_b.content_text,
            "applies_to": document_b.applies_to,
        },
    }


@router.post("/conflicts/{conflict_id}/decision")
async def decide_document_conflict(
    conflict_id: uuid.UUID,
    payload: DocumentConflictDecisionRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await _require_document_decision(session, user)
    conflict = await session.scalar(
        select(DocumentConflict).where(DocumentConflict.id == conflict_id).with_for_update()
    )
    if conflict is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy xung đột tài liệu")
    if conflict.status != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, "Xung đột này đã có người quyết định")
    document_a = await session.scalar(
        select(Document).where(Document.id == conflict.document_a_id).with_for_update()
    )
    document_b = await session.scalar(
        select(Document).where(Document.id == conflict.document_b_id).with_for_update()
    )
    if document_a is None or document_b is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Thiếu tài liệu nguồn của xung đột")
    if payload.choice == "apply_both":
        scope_note = (payload.note or "").strip()
        document_a.status = "active"
        document_b.status = "active"
        document_a.applies_to = scope_note
        document_b.applies_to = scope_note
        winner = loser = None
    else:
        winner, loser = (
            (document_a, document_b)
            if payload.choice in {"apply_a", "reject_b"}
            else (document_b, document_a)
        )
        winner.status = "active"
        loser.status = "superseded"
    conflict.status = "resolved"
    conflict.resolution = payload.choice
    conflict.resolved_by = user.id
    conflict.resolved_at = datetime.now(UTC)
    session.add(
        DocumentConflictDecision(
            conflict_id=conflict.id,
            decided_by=user.id,
            choice=payload.choice,
            note=(payload.note or "").strip()[:1000] or None,
        )
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="document_conflict_decided",
        object_type="document_conflict",
        object_id=str(conflict.id),
        metadata={
            "choice": payload.choice,
            "winner_document_id": str(winner.id) if winner else None,
            "loser_document_id": str(loser.id) if loser else None,
            "scope_note_present": payload.choice == "apply_both",
        },
        ip_or_channel="dashboard",
    )
    affected_ids = (
        [str(document_a.id), str(document_b.id)]
        if payload.choice == "apply_both"
        else [str(loser.id)]
    )
    affected_wiki_pages = list(
        (
            await session.scalars(
                select(WikiPage)
                .where(
                    or_(
                        *(
                            WikiPage.source_document_ids.contains([document_id])
                            for document_id in affected_ids
                        )
                    )
                )
                .with_for_update()
            )
        ).all()
    )
    for page in affected_wiki_pages:
        page.status = "needs_review"
        await append_audit(
            session,
            actor_user_id=user.id,
            action="wiki_page_marked_needs_review",
            object_type="wiki_page",
            object_id=str(page.id),
            metadata={
                "slug": page.slug,
                "source_document_ids": affected_ids,
                "conflict_id": str(conflict.id),
            },
            ip_or_channel="dashboard",
        )
    await session.commit()
    return {
        "id": str(conflict.id),
        "status": conflict.status,
        "resolution": payload.choice,
        "applies_to": (payload.note or "").strip() if payload.choice == "apply_both" else "",
    }


@router.post("/conflicts/{conflict_id}/reopen")
async def reopen_document_conflict(
    conflict_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    await _require_document_decision(session, user)
    conflict = await session.scalar(
        select(DocumentConflict).where(DocumentConflict.id == conflict_id).with_for_update()
    )
    if conflict is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy xung đột tài liệu")
    if conflict.status != "resolved" or conflict.resolved_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Chỉ có thể mở lại xung đột đã quyết định")
    if datetime.now(UTC) - conflict.resolved_at > timedelta(days=30):
        raise HTTPException(status.HTTP_409_CONFLICT, "Đã quá 30 ngày để mở lại xung đột")
    document_a = await session.scalar(
        select(Document).where(Document.id == conflict.document_a_id).with_for_update()
    )
    document_b = await session.scalar(
        select(Document).where(Document.id == conflict.document_b_id).with_for_update()
    )
    if document_a is None or document_b is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Thiếu tài liệu nguồn của xung đột")
    previous_resolution = conflict.resolution
    if previous_resolution == "apply_both":
        document_a.status = "active"
        document_b.status = "disputed"
        document_a.applies_to = None
        document_b.applies_to = None
    elif previous_resolution in {"apply_a", "reject_b"}:
        document_a.status = "active"
        document_b.status = "disputed"
    else:
        document_b.status = "active"
        document_a.status = "disputed"
    conflict.status = "open"
    conflict.resolution = None
    conflict.resolved_by = None
    conflict.resolved_at = None
    session.add(
        DocumentConflictDecision(
            conflict_id=conflict.id,
            decided_by=user.id,
            choice="reopened",
            note="Được mở lại trong thời hạn 30 ngày",
        )
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="document_conflict_reopened",
        object_type="document_conflict",
        object_id=str(conflict.id),
        metadata={"previous_resolution": previous_resolution},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"id": str(conflict.id), "status": conflict.status}
