from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest

from apps.core.app.api import documents as documents_api
from apps.core.app.api import wiki as wiki_api
from apps.core.app.models.documents import Document, DocumentChunk, WikiPage
from apps.core.app.models.hr import User
from apps.core.app.schemas.documents import DocumentSearchRequest
from scripts.sync_hr_wiki_repo import chunk_markdown, sanitize_policy_markdown


def test_sanitize_policy_markdown_redacts_personal_emails_and_cleans_obsidian_links() -> None:
    raw = """---
title: Danh Ba Va Bieu Mau
pham_vi_theo_nguon: "A-Star Group"
---

# Danh bạ và biểu mẫu

![Logo](<../../raw/image/A_Star_Group/Logo.png>)

- HCNS: `hcns@a-star.group`
- Kế toán: `accounting@a-star.group`
- Cá nhân 1: `tranvanan1990@gmail.com`
- Cá nhân 2: `lethibich2024@gmail.com`
- Điện thoại: 0398765432
- CCCD: 012345678901
- Nội bộ 1: [[Nhan_Su/00001_Tran_Van_An/Ho_So|Trần Văn An]]
- [[Nhan_Su/B01_Do_Hoang_Nam/Ho_So]] — Đỗ Hoàng Nam (B01)
- Quy định liên quan: [[So_Tay_Nhan_Vien/04_Thoi_Gian_Lam_Viec_Cham_Cong_Va_Nghi_Phep]]
- Cần xác nhận: [[So_Tay_Nhan_Vien/Cac_Diem_Can_CEO_A_Star_X_Xac_Nhan]]
- Công ty: [[Cong_Ty_A_Star_X]] và [[A_Star_Group/Ho_So_A_Star_Group]]
- File gốc: [mở tệp gốc](<../../raw/So_Tay_Nhan_Vien/2026-12-1-so-tay-chi-tiet-a-star-group.md>)
- Link online: [Canva](<https://www.canva.com/design/example>)
"""
    frontmatter, cleaned = sanitize_policy_markdown(raw)

    assert frontmatter["title"] == "Danh Ba Va Bieu Mau"
    assert not cleaned.startswith("---")
    assert "hcns@a-star.group" in cleaned
    assert "accounting@a-star.group" in cleaned
    assert "tranvanan1990@gmail.com" not in cleaned
    assert "lethibich2024@gmail.com" not in cleaned
    assert "0398765432" not in cleaned
    assert "012345678901" not in cleaned
    assert "Nhan_Su/" not in cleaned
    assert "../../raw/" not in cleaned
    assert "Trần Văn An" in cleaned
    assert "- Đỗ Hoàng Nam (B01)" in cleaned
    assert "(xem danh bạ nhân sự) —" not in cleaned
    assert "Sổ tay nhân viên (Phần 04: Thời gian làm việc, chấm công và nghỉ phép)" in cleaned
    assert "Các điểm chính sách cần CEO A-STAR X xác nhận" in cleaned
    assert "Công ty Cổ phần A-STAR X" in cleaned
    assert "Hồ sơ A-Star Group" in cleaned
    assert "Cac Diem Can CEO" not in cleaned
    assert "04 Thoi Gian Lam Viec" not in cleaned
    assert "https://www.canva.com/design/example" in cleaned
    assert wiki_api.contains_personal_pii(cleaned) is False


def test_chunk_markdown_preserves_heading_context_within_size_limit() -> None:
    md = "\n".join(
        [
            "# Sổ tay nhân viên",
            "## PHẦN II: NỘI QUY",
            "#### Điều 4: Nghỉ phép và nghỉ lễ",
            *[f"- Quy định nghỉ phép mục {i}: " + ("chi tiết " * 20) for i in range(1, 10)],
        ]
    )
    chunks = chunk_markdown(md, size=400)

    assert len(chunks) >= 3
    assert all(len(chunk) <= 450 for chunk in chunks)
    assert all("Điều 4: Nghỉ phép và nghỉ lễ" in chunk for chunk in chunks)


def test_wiki_upsert_allows_corporate_email_and_blocks_personal_pii() -> None:
    assert wiki_api.contains_personal_pii("Liên hệ HCNS qua hcns@a-star.group") is False
    assert wiki_api.contains_personal_pii("Liên hệ kế toán accounting@a-star.group") is False
    assert wiki_api.contains_personal_pii("Liên hệ cá nhân user@gmail.com") is True
    assert wiki_api.contains_personal_pii("Số điện thoại 0398765432") is True
    assert wiki_api.contains_personal_pii("CCCD 012345678901") is True


@dataclass
class _FakeDecision:
    allowed: bool = True


class _FakeScalarsResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _FakeExecuteResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _FakeWikiSearchDB:
    def __init__(
        self,
        *,
        user: User,
        pages: list[WikiPage],
        docs: list[Document],
        vector_rows: list[tuple[uuid.UUID, float]],
    ) -> None:
        self._user = user
        self._pages = pages
        self._docs = {doc.id: doc for doc in docs}
        self._vector_rows = vector_rows
        self.audits: list[dict[str, Any]] = []

    async def scalar(self, stmt: Any) -> Any:
        sql = str(stmt)
        if "FROM users" in sql:
            return self._user
        if "FROM document_conflicts" in sql:
            return None
        return None

    async def scalars(self, stmt: Any) -> _FakeScalarsResult:
        sql = str(stmt)
        if "FROM wiki_pages" in sql:
            return _FakeScalarsResult(self._pages)
        if "FROM documents" in sql:
            return _FakeScalarsResult(list(self._docs.values()))
        return _FakeScalarsResult([])

    async def execute(self, stmt: Any) -> _FakeExecuteResult:
        sql = str(stmt)
        if "FROM wiki_pages" in sql:
            return _FakeExecuteResult(self._vector_rows)
        return _FakeExecuteResult([])

    async def commit(self) -> None:
        return None


@pytest.mark.asyncio
async def test_wiki_search_returns_semantic_only_and_unaccented_vietnamese_hits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = User(id=uuid.uuid4(), discord_user_id=883359186493268009, is_active=True)
    doc = Document(
        id=uuid.uuid4(),
        title="Sổ tay nhân viên chi tiết A-Star Group",
        document_no="STNV-ASG",
        version="2026-12-01",
        status="active",
        access_level="internal",
        source_name="quan-ly-nhan-su:raw/So_Tay_Nhan_Vien/2026-12-1-so-tay-chi-tiet-a-star-group.md",
        content_hash="abc",
        content_text="Quy định chấm công và xử lý đi muộn.",
        created_by=user.id,
        created_at=datetime.now(UTC),
    )
    page = WikiPage(
        id=uuid.uuid4(),
        slug="so-tay-04-thoi-gian-lam-viec-cham-cong-va-nghi-phep",
        title="Thời gian làm việc, chấm công và nghỉ phép",
        content_md="Nhân viên đi muộn quá 30 phút sẽ bị xử lý theo quy chế chấm công TTS.",
        status="active",
        source_document_ids=[str(doc.id)],
        embedding=[1.0, 0.0],
        last_updated_by=user.id,
        updated_at=datetime.now(UTC),
    )
    db = _FakeWikiSearchDB(
        user=user,
        pages=[page],
        docs=[doc],
        vector_rows=[(page.id, 0.18)],
    )

    class _FakeGateway:
        async def embed(self, texts: list[str], **_kw: Any) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

    async def allow_authorize(*_a: Any, **_kw: Any) -> _FakeDecision:
        return _FakeDecision(allowed=True)

    async def record_audit(*_a: Any, **kwargs: Any) -> None:
        db.audits.append(kwargs)

    monkeypatch.setattr(wiki_api, "internal_token_matches", lambda _t: True)
    monkeypatch.setattr(wiki_api, "create_llm_gateway", lambda: _FakeGateway())
    monkeypatch.setattr(wiki_api, "append_audit", record_audit)
    monkeypatch.setattr("apps.core.app.rbac.authorize.authorize", allow_authorize)

    # 1) Semantic-only query (zero verbatim tokens overlap with "đi muộn")
    semantic_hits = await wiki_api.search_wiki(
        wiki_api.WikiSearchRequest(
            platform="discord",
            discord_user_id=883359186493268009,
            query="tre gio",
        ),
        session=db,  # type: ignore[arg-type]
        x_internal_token="ok",
    )
    assert len(semantic_hits) == 1
    assert semantic_hits[0]["slug"] == page.slug
    assert semantic_hits[0]["matched_terms"] == 0

    # 2) Unaccented lexical query still matches when embeddings fail
    class _OfflineGateway:
        async def embed(self, texts: list[str], **_kw: Any) -> list[list[float]]:
            raise RuntimeError("offline")

    monkeypatch.setattr(wiki_api, "create_llm_gateway", lambda: _OfflineGateway())
    lexical_hits = await wiki_api.search_wiki(
        wiki_api.WikiSearchRequest(
            platform="discord",
            discord_user_id=883359186493268009,
            query="cham cong tts",
        ),
        session=db,  # type: ignore[arg-type]
        x_internal_token="ok",
    )
    assert len(lexical_hits) == 1
    assert lexical_hits[0]["slug"] == page.slug
    assert lexical_hits[0]["matched_terms"] == 3


class _FakeDocumentSearchDB:
    def __init__(self, user: User, rows: list[tuple[DocumentChunk, Document]]) -> None:
        self._user = user
        self._rows = rows
        self.audits: list[dict[str, Any]] = []

    async def scalar(self, stmt: Any) -> Any:
        if "FROM users" in str(stmt):
            return self._user
        return None

    async def execute(self, _stmt: Any) -> _FakeExecuteResult:
        return _FakeExecuteResult(self._rows)

    async def commit(self) -> None:
        return None


@pytest.mark.asyncio
async def test_document_search_normalizes_vietnamese_accents_and_scores_vectors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = User(id=uuid.uuid4(), discord_user_id=883359186493268009, is_active=True)
    doc = Document(
        id=uuid.uuid4(),
        title="Sổ tay nhân viên chi tiết A-Star Group",
        document_no="STNV-ASG",
        version="2026-12-01",
        status="active",
        access_level="internal",
        applies_to="A-Star Group",
        source_name="quan-ly-nhan-su:raw/So_Tay_Nhan_Vien/2026-12-1-so-tay-chi-tiet-a-star-group.md",
        content_hash="def",
        content_text="Quy định nghỉ phép năm.",
        created_by=user.id,
        created_at=datetime.now(UTC),
    )
    chunk = DocumentChunk(
        id=uuid.uuid4(),
        document_id=doc.id,
        chunk_index=0,
        content="Điều 4: Quy định nghỉ phép năm (12 ngày/năm).",
        embedding=[0.8, 0.6],
        metadata_json={},
    )
    db = _FakeDocumentSearchDB(user=user, rows=[(chunk, doc)])

    class _FakeGateway:
        async def embed(self, texts: list[str], **_kw: Any) -> list[list[float]]:
            return [[0.8, 0.6] for _ in texts]

    async def allow_authorize(*_a: Any, **_kw: Any) -> _FakeDecision:
        return _FakeDecision(allowed=True)

    async def record_audit(*_a: Any, **kwargs: Any) -> None:
        db.audits.append(kwargs)

    monkeypatch.setattr(documents_api, "internal_token_matches", lambda _t: True)
    monkeypatch.setattr(documents_api, "authorize", allow_authorize)
    monkeypatch.setattr(documents_api, "create_llm_gateway", lambda: _FakeGateway())
    monkeypatch.setattr(documents_api, "append_audit", record_audit)

    hits = await documents_api.search_documents(
        DocumentSearchRequest(
            platform="discord",
            discord_user_id=883359186493268009,
            query="nghi phep",
            limit=5,
        ),
        x_internal_token="ok",
        session=db,  # type: ignore[arg-type]
    )
    assert len(hits) == 1
    assert hits[0].document_no == "STNV-ASG"
    assert hits[0].score == 1.0
