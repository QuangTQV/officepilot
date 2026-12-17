import re
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.dependencies import get_current_user, require_permission
from apps.core.app.db import get_db
from apps.core.app.models.documents import Document, DocumentConflict, WikiPage, WikiPageVersion
from apps.core.app.models.hr import User
from apps.core.app.security.internal import internal_token_matches
from apps.core.app.security.pii import normalize_search_text
from apps.core.app.services.audit import append_audit
from apps.core.app.services.llm_runtime import create_llm_gateway

router = APIRouter(prefix="/wiki", tags=["wiki"])
ALLOWED_CORPORATE_EMAIL_DOMAINS = frozenset({"a-star.group"})
EMAIL_PATTERN = re.compile(r"\b[A-Z0-9._%+-]+@([A-Z0-9.-]+\.[A-Z]{2,})\b", re.IGNORECASE)
NON_EMAIL_PII_PATTERNS = (
    re.compile(r"\b\d{9,12}\b"),
    re.compile(r"(?:\+?84|0)(?:\s|[-.])?\d(?:[\s.-]?\d){8,9}\b"),
)
PII_BLOCKLIST = (
    re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE),
    *NON_EMAIL_PII_PATTERNS,
)


def contains_personal_pii(text: str) -> bool:
    if any(pattern.search(text) for pattern in NON_EMAIL_PII_PATTERNS):
        return True
    for match in EMAIL_PATTERN.finditer(text):
        domain = match.group(1).casefold()
        if domain not in ALLOWED_CORPORATE_EMAIL_DOMAINS:
            return True
    return False


class WikiUpsert(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=160)
    title: str = Field(min_length=1, max_length=300)
    content_md: str = Field(min_length=1, max_length=100_000)
    source_document_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)


class WikiSearchRequest(BaseModel):
    platform: str = Field(pattern="^(telegram|discord)$")
    telegram_user_id: int | None = Field(default=None, gt=0)
    discord_user_id: int | None = Field(default=None, gt=0)
    query: str = Field(min_length=2, max_length=500)
    limit: int = Field(default=8, ge=1, le=20)


async def _validate_sources(session: AsyncSession, ids: list[uuid.UUID]) -> list[Document]:
    unique_ids = list(dict.fromkeys(ids))
    rows = (
        list((await session.scalars(select(Document).where(Document.id.in_(unique_ids)))).all())
        if unique_ids
        else []
    )
    if len(rows) != len(unique_ids):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Có tài liệu nguồn không tồn tại")
    if any(row.status != "active" for row in rows):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Wiki chỉ được liên kết tài liệu đang có hiệu lực"
        )
    return rows


@router.get("/pages")
async def list_wiki_pages(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict[str, object]]:
    await require_permission(session, user, "docs.read")
    rows = list(
        (
            await session.scalars(
                select(WikiPage).where(WikiPage.status == "active").order_by(WikiPage.title)
            )
        ).all()
    )
    await session.commit()
    return [
        {
            "slug": row.slug,
            "title": row.title,
            "updated_at": row.updated_at,
            "source_count": len(row.source_document_ids),
        }
        for row in rows
    ]


@router.get("/pages/{slug}")
async def get_wiki_page(
    slug: str, session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, object]:
    await require_permission(session, user, "docs.read")
    page = await session.scalar(
        select(WikiPage).where(WikiPage.slug == slug, WikiPage.status == "active")
    )
    if page is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy trang Wiki hiệu lực")
    sources = (
        list(
            (
                await session.scalars(
                    select(Document).where(
                        Document.id.in_([uuid.UUID(value) for value in page.source_document_ids]),
                        Document.status == "active",
                        Document.access_level.in_(["public", "internal"]),
                    )
                )
            ).all()
        )
        if page.source_document_ids
        else []
    )
    if len(sources) != len(page.source_document_ids):
        raise HTTPException(status.HTTP_409_CONFLICT, "Trang Wiki đang cần rà soát nguồn tài liệu")
    await append_audit(
        session,
        actor_user_id=user.id,
        action="wiki_page_read",
        object_type="wiki_page",
        object_id=str(page.id),
        metadata={"slug": page.slug},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {
        "slug": page.slug,
        "title": page.title,
        "content_md": page.content_md,
        "updated_at": page.updated_at,
        "sources": [
            {
                "title": doc.title,
                "document_no": doc.document_no,
                "version": doc.version,
                "effective_from": doc.effective_from,
            }
            for doc in sources
        ],
    }


@router.get("/pages/{slug}/versions")
async def wiki_page_versions(
    slug: str, session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> list[dict[str, object]]:
    await require_permission(session, user, "docs.read")
    page = await session.scalar(select(WikiPage).where(WikiPage.slug == slug))
    if page is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy trang Wiki")
    versions = list(
        (
            await session.scalars(
                select(WikiPageVersion)
                .where(WikiPageVersion.page_id == page.id)
                .order_by(WikiPageVersion.version.desc())
                .limit(50)
            )
        ).all()
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="wiki_page_versions_read",
        object_type="wiki_page",
        object_id=str(page.id),
        metadata={"count": len(versions)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return [
        {
            "version": row.version,
            "content_md": row.content_md,
            "source_document_ids": row.source_document_ids,
            "created_at": row.created_at,
        }
        for row in versions
    ]


@router.put("/pages")
async def upsert_wiki_page(
    payload: WikiUpsert,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await require_permission(session, user, "docs.upload")
    if contains_personal_pii(payload.content_md):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Nội dung có vẻ chứa dữ liệu cá nhân"
        )
    sources = await _validate_sources(session, payload.source_document_ids)
    embedding = None
    try:
        embedding = (
            await create_llm_gateway().embed(
                [f"{payload.title}\n{payload.content_md}"], sensitivity="high"
            )
        )[0]
    except Exception:
        # Lexical search remains available if the embedding provider is offline.
        embedding = None
    page = await session.scalar(
        select(WikiPage).where(WikiPage.slug == payload.slug).with_for_update()
    )
    if page is None:
        page = WikiPage(
            slug=payload.slug,
            title=payload.title.strip(),
            content_md=payload.content_md,
            status="active",
            source_document_ids=[str(row.id) for row in sources],
            embedding=embedding,
            last_updated_by=user.id,
        )
        session.add(page)
        await session.flush()
        version_number = 1
        action = "wiki_page_created"
    else:
        version_number = (
            int(
                await session.scalar(
                    select(WikiPageVersion.version)
                    .where(WikiPageVersion.page_id == page.id)
                    .order_by(WikiPageVersion.version.desc())
                    .limit(1)
                )
                or 0
            )
            + 1
        )
        page.title = payload.title.strip()
        page.content_md = payload.content_md
        page.status = "active"
        page.source_document_ids = [str(row.id) for row in sources]
        page.embedding = embedding
        page.last_updated_by = user.id
        action = "wiki_page_updated"
    session.add(
        WikiPageVersion(
            page_id=page.id,
            version=version_number,
            content_md=page.content_md,
            source_document_ids=page.source_document_ids,
            changed_by=user.id,
        )
    )
    await append_audit(
        session,
        actor_user_id=user.id,
        action=action,
        object_type="wiki_page",
        object_id=str(page.id),
        metadata={"slug": page.slug, "version": version_number, "source_count": len(sources)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return {"slug": page.slug, "version": version_number, "status": page.status}


@router.post("/search")
async def search_wiki(
    payload: WikiSearchRequest,
    session: AsyncSession = Depends(get_db),
    x_internal_token: str | None = Header(default=None),
) -> list[dict[str, object]]:
    if not internal_token_matches(x_internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Gateway không được xác thực")
    platform_id = (
        payload.telegram_user_id if payload.platform == "telegram" else payload.discord_user_id
    )
    if (
        platform_id is None
        or (payload.platform == "telegram" and payload.discord_user_id is not None)
        or (payload.platform == "discord" and payload.telegram_user_id is not None)
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Định danh nền tảng không hợp lệ")
    identity_field = f"{payload.platform}_user_id"
    user = await session.scalar(select(User).where(getattr(User, identity_field) == platform_id))
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Tài khoản chưa được liên kết")
    from apps.core.app.rbac.authorize import authorize

    decision = await authorize(session, user, "docs.read", channel=f"{payload.platform}_gateway")
    if not decision.allowed:
        await session.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bạn chưa được cấp quyền đọc Wiki")
    norm_terms = [
        token
        for token in re.findall(r"[a-z0-9]+", normalize_search_text(payload.query))
        if len(token) > 1
    ][:12]
    if not norm_terms:
        norm_terms = [
            normalize_search_text(value.strip())
            for value in payload.query.split()
            if len(value.strip()) > 1
        ][:12]
    if not norm_terms:
        return []
    pages = list(
        (
            await session.scalars(
                select(WikiPage)
                .where(WikiPage.status == "active")
                .order_by(WikiPage.updated_at.desc())
                .limit(1000)
            )
        ).all()
    )
    active_eligible: dict[uuid.UUID, tuple[WikiPage, list[Document], int]] = {}
    for page in pages:
        source_ids = [uuid.UUID(value) for value in page.source_document_ids]
        active_sources = (
            list(
                (
                    await session.scalars(
                        select(Document).where(
                            Document.id.in_(source_ids),
                            Document.status == "active",
                            Document.access_level.in_(["public", "internal"]),
                        )
                    )
                ).all()
            )
            if source_ids
            else []
        )
        active_sources = [
            doc
            for doc in active_sources
            if (doc.effective_from is None or doc.effective_from <= date.today())
            and (doc.effective_to is None or doc.effective_to >= date.today())
        ]
        if len(active_sources) != len(source_ids):
            continue
        searchable = normalize_search_text(f"{page.title}\n{page.content_md}")
        matched = sum(term in searchable for term in norm_terms)
        active_eligible[page.id] = (page, active_sources, matched)
    lexical = sorted(
        (item for item in active_eligible.values() if item[2] > 0),
        key=lambda item: item[2],
        reverse=True,
    )
    lexical_rank = {item[0].id: rank for rank, item in enumerate(lexical, start=1)}
    vector_rank: dict[uuid.UUID, int] = {}
    try:
        query_vector = (await create_llm_gateway().embed([payload.query], sensitivity="high"))[0]
        vector_rows = (
            await session.execute(
                select(WikiPage.id, WikiPage.embedding.cosine_distance(query_vector))
                .where(WikiPage.status == "active", WikiPage.embedding.is_not(None))
                .order_by(WikiPage.embedding.cosine_distance(query_vector))
                .limit(30)
            )
        ).all()
        vector_rank = {}
        for rank, row in enumerate(vector_rows, start=1):
            page_id, distance = row[0], row[1]
            if not isinstance(page_id, uuid.UUID) or page_id not in active_eligible:
                continue
            if distance is None or (isinstance(distance, int | float) and float(distance) <= 0.65):
                vector_rank[page_id] = rank
    except Exception:
        vector_rank = {}
    candidate_ids = set(lexical_rank) | set(vector_rank)
    ranked = sorted(
        (active_eligible[page_id] for page_id in candidate_ids),
        key=lambda item: (
            (1 / (60 + lexical_rank[item[0].id]) if item[0].id in lexical_rank else 0.0)
            + (1 / (60 + vector_rank[item[0].id]) if item[0].id in vector_rank else 0.0)
        ),
        reverse=True,
    )
    results = []
    for page, active_sources, matched in ranked[: payload.limit]:
        citations = [
            {
                "source_document_id": str(doc.id),
                "title": doc.title,
                "document_no": doc.document_no,
                "version": doc.version,
                "effective_from": doc.effective_from,
                "effective_to": doc.effective_to,
                "citation": ", ".join(
                    value
                    for value in (
                        doc.title,
                        f"Số hiệu {doc.document_no}" if doc.document_no else None,
                        f"phiên bản {doc.version}" if doc.version else None,
                        f"hiệu lực từ {doc.effective_from.isoformat()}"
                        if doc.effective_from
                        else None,
                    )
                    if value
                ),
            }
            for doc in active_sources
        ]
        open_conflict = (
            await session.scalar(
                select(DocumentConflict.id)
                .where(
                    DocumentConflict.status == "open",
                    (DocumentConflict.document_a_id.in_([doc.id for doc in active_sources]))
                    | (DocumentConflict.document_b_id.in_([doc.id for doc in active_sources])),
                )
                .limit(1)
            )
            if active_sources
            else None
        )
        results.append(
            {
                "title": page.title,
                "slug": page.slug,
                "content": page.content_md,
                "matched_terms": matched,
                "sources": citations,
                "warnings": (
                    ["Nguồn đang có xung đột chưa được quyết định; cần HR xác minh."]
                    if open_conflict
                    else []
                ),
            }
        )
    await append_audit(
        session,
        actor_user_id=user.id,
        action="wiki_search",
        object_type="wiki",
        metadata={"result_count": min(len(results), payload.limit)},
        ip_or_channel="dashboard",
    )
    await session.commit()
    return results[: payload.limit]


@router.get("/health")
async def wiki_health(
    session: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
) -> dict[str, int]:
    await require_permission(session, user, "docs.read")
    pages = list((await session.scalars(select(WikiPage).where(WikiPage.status == "active"))).all())
    stale = 0
    for page in pages:
        if page.source_document_ids:
            valid = list(
                (
                    await session.scalars(
                        select(Document.id).where(
                            Document.id.in_(
                                [uuid.UUID(value) for value in page.source_document_ids]
                            ),
                            Document.status == "active",
                            Document.access_level.in_(["public", "internal"]),
                        )
                    )
                ).all()
            )
            if len(valid) != len(page.source_document_ids):
                stale += 1
    await session.commit()
    return {"active_pages": len(pages), "stale_pages": stale}
