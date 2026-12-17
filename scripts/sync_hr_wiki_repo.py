"""Sync curated clean HR policies and Employee Handbook into OfficePilot RAG & Wiki."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.app.api.wiki import (
    ALLOWED_CORPORATE_EMAIL_DOMAINS,
    EMAIL_PATTERN,
    NON_EMAIL_PII_PATTERNS,
    contains_personal_pii,
)
from apps.core.app.db import SessionLocal, engine
from apps.core.app.models.documents import Document, DocumentChunk, WikiPage, WikiPageVersion
from apps.core.app.models.hr import Role, User
from apps.core.app.services.audit import append_audit
from apps.core.app.services.markdown_text import retrieval_text
from scripts.rebuild_embeddings import rebuild


@dataclass(frozen=True)
class SourceDocumentSpec:
    key: str
    rel_path: str
    title: str
    document_no: str
    version: str
    applies_to: str
    effective_from: date | None = None


@dataclass(frozen=True)
class WikiPageSpec:
    slug: str
    rel_path: str
    title: str
    source_keys: tuple[str, ...]


SOURCE_DOCUMENTS: tuple[SourceDocumentSpec, ...] = (
    SourceDocumentSpec(
        key="handbook",
        rel_path="raw/So_Tay_Nhan_Vien/2026-12-1-so-tay-chi-tiet-a-star-group.md",
        title="Sổ tay nhân viên chi tiết A-Star Group",
        document_no="STNV-ASG",
        version="2026-12-01",
        applies_to="A-Star Group (tạm kế thừa cho A-STAR X, chờ CEO xác nhận)",
    ),
    SourceDocumentSpec(
        key="cham_cong_2022",
        rel_path="wiki/Quy_Dinh_Cham_Cong.md",
        title="Quy định chấm công",
        document_no="QD-CC-2022",
        version="2022-02-14",
        effective_from=date(2022, 2, 14),
        applies_to="Toàn thể CBNV A-Star Group (chưa xác nhận hiệu lực hiện tại cho A-STAR X)",
    ),
    SourceDocumentSpec(
        key="cham_cong_tts_pt",
        rel_path="wiki/Quy_Dinh_Cham_Cong_TTS_PT.md",
        title="Quy định chấm công TTS và Part-time",
        document_no="QD-CC-TTS-PT",
        version="2026-12-11",
        applies_to="TTS các cấp và Part-time (tạm áp dụng cho A-STAR X)",
    ),
    SourceDocumentSpec(
        key="nghi_viec",
        rel_path="wiki/Quy_Trinh_Nghi_Viec.md",
        title="Quy trình xin nghỉ việc",
        document_no="QT-NV-ASG",
        version="2026-12-10",
        applies_to="A-Star Group (chưa xác nhận hiệu lực riêng cho A-STAR X)",
    ),
    SourceDocumentSpec(
        key="gioi_thieu",
        rel_path="wiki/A_Star_Group/Gioi_Thieu_A_Star_Group.md",
        title="Giới thiệu A-Star Group",
        document_no="GT-ASG",
        version="2026-12-08",
        applies_to="A-Star Group (tài liệu giới thiệu và onboarding)",
    ),
    SourceDocumentSpec(
        key="van_hoa",
        rel_path="wiki/A_Star_Group/Van_Hoa_A_Star_Group.md",
        title="Văn hóa và Nội quy A-Star Group",
        document_no="VH-ASG",
        version="2026-12-08",
        applies_to="A-Star Group (checklist văn hóa và nội quy)",
    ),
    SourceDocumentSpec(
        key="onboarding",
        rel_path="wiki/Tai_Lieu_Onboarding.md",
        title="Danh mục tài liệu Onboarding",
        document_no="OB-ASG",
        version="2026-12-11",
        applies_to="A-Star Group và A-STAR X",
    ),
    SourceDocumentSpec(
        key="ceo_confirmations",
        rel_path="wiki/So_Tay_Nhan_Vien/Cac_Diem_Can_CEO_A_Star_X_Xac_Nhan.md",
        title="Các điểm chính sách cần CEO A-STAR X xác nhận",
        document_no="STNV-XAC-NHAN",
        version="2026-12-08",
        applies_to="A-STAR X (các điểm mâu thuẫn và chờ CEO xác nhận)",
    ),
)

WIKI_PAGES: tuple[WikiPageSpec, ...] = (
    WikiPageSpec(
        slug="so-tay-nhan-vien",
        rel_path="wiki/So_Tay_Nhan_Vien/index.md",
        title="Sổ tay nhân viên (Tổng quan)",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-01-van-hoa-va-ung-xu",
        rel_path="wiki/So_Tay_Nhan_Vien/01_Van_Hoa_Va_Ung_Xu.md",
        title="Sổ tay 01: Văn hóa và ứng xử",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-02-bao-mat-va-dao-duc-nghe-nghiep",
        rel_path="wiki/So_Tay_Nhan_Vien/02_Bao_Mat_Va_Dao_Duc_Nghe_Nghiep.md",
        title="Sổ tay 02: Bảo mật và đạo đức nghề nghiệp",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-03-khen-thuong-va-xu-ly-vi-pham",
        rel_path="wiki/So_Tay_Nhan_Vien/03_Khen_Thuong_Va_Xu_Ly_Vi_Pham.md",
        title="Sổ tay 03: Khen thưởng và xử lý vi phạm",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-04-thoi-gian-lam-viec-cham-cong-va-nghi-phep",
        rel_path="wiki/So_Tay_Nhan_Vien/04_Thoi_Gian_Lam_Viec_Cham_Cong_Va_Nghi_Phep.md",
        title="Sổ tay 04: Thời gian làm việc, chấm công và nghỉ phép",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-05-noi-quy-van-phong-tai-san-va-an-toan",
        rel_path="wiki/So_Tay_Nhan_Vien/05_Noi_Quy_Van_Phong_Tai_San_Va_An_Toan.md",
        title="Sổ tay 05: Nội quy văn phòng, tài sản và an toàn",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-06-cong-cu-phan-mem-va-giao-tiep",
        rel_path="wiki/So_Tay_Nhan_Vien/06_Cong_Cu_Phan_Mem_Va_Giao_Tiep.md",
        title="Sổ tay 06: Công cụ, phần mềm và giao tiếp",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-07-gop-y-va-phan-anh",
        rel_path="wiki/So_Tay_Nhan_Vien/07_Gop_Y_Va_Phan_Anh.md",
        title="Sổ tay 07: Góp ý và phản ánh",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-08-hop-dong-onboarding-dieu-dong-va-nghi-viec",
        rel_path="wiki/So_Tay_Nhan_Vien/08_Hop_Dong_Onboarding_Dieu_Dong_Va_Nghi_Viec.md",
        title="Sổ tay 08: Hợp đồng, onboarding, điều động và nghỉ việc",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-09-luong-thuong-phu-cap-va-phuc-loi",
        rel_path="wiki/So_Tay_Nhan_Vien/09_Luong_Thuong_Phu_Cap_Va_Phu_Loi.md",
        title="Sổ tay 09: Lương, thưởng, phụ cấp và phúc lợi",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-10-chinh-sach-dao-tao",
        rel_path="wiki/So_Tay_Nhan_Vien/10_Chinh_Sach_Dao_Tao.md",
        title="Sổ tay 10: Chính sách đào tạo",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-11-chinh-sach-tuyen-dung",
        rel_path="wiki/So_Tay_Nhan_Vien/11_Chinh_Sach_Tuyen_Dung.md",
        title="Sổ tay 11: Chính sách tuyển dụng",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="so-tay-12-danh-ba-va-bieu-mau",
        rel_path="wiki/So_Tay_Nhan_Vien/12_Danh_Ba_Va_Bieu_Mau.md",
        title="Sổ tay 12: Danh bạ và biểu mẫu",
        source_keys=("handbook",),
    ),
    WikiPageSpec(
        slug="quy-dinh-cham-cong",
        rel_path="wiki/Quy_Dinh_Cham_Cong.md",
        title="Quy định chấm công",
        source_keys=("cham_cong_2022",),
    ),
    WikiPageSpec(
        slug="quy-dinh-cham-cong-tts-pt",
        rel_path="wiki/Quy_Dinh_Cham_Cong_TTS_PT.md",
        title="Quy định chấm công TTS và Part-time",
        source_keys=("cham_cong_tts_pt",),
    ),
    WikiPageSpec(
        slug="quy-trinh-nghi-viec",
        rel_path="wiki/Quy_Trinh_Nghi_Viec.md",
        title="Quy trình xin nghỉ việc",
        source_keys=("nghi_viec",),
    ),
    WikiPageSpec(
        slug="gioi-thieu-a-star-group",
        rel_path="wiki/A_Star_Group/Gioi_Thieu_A_Star_Group.md",
        title="Giới thiệu A-Star Group",
        source_keys=("gioi_thieu",),
    ),
    WikiPageSpec(
        slug="van-hoa-a-star-group",
        rel_path="wiki/A_Star_Group/Van_Hoa_A_Star_Group.md",
        title="Văn hóa và Nội quy A-Star Group",
        source_keys=("van_hoa",),
    ),
    WikiPageSpec(
        slug="tai-lieu-onboarding",
        rel_path="wiki/Tai_Lieu_Onboarding.md",
        title="Danh mục tài liệu Onboarding",
        source_keys=("onboarding",),
    ),
    WikiPageSpec(
        slug="so-tay-cac-diem-can-ceo-xac-nhan",
        rel_path="wiki/So_Tay_Nhan_Vien/Cac_Diem_Can_CEO_A_Star_X_Xac_Nhan.md",
        title="Các điểm chính sách cần CEO A-STAR X xác nhận",
        source_keys=("ceo_confirmations",),
    ),
)

WIKILINK_TITLES: dict[str, str] = {
    "So_Tay_Nhan_Vien/index": "Sổ tay nhân viên",
    "So_Tay_Nhan_Vien/Cac_Diem_Can_CEO_A_Star_X_Xac_Nhan": (
        "Các điểm chính sách cần CEO A-STAR X xác nhận"
    ),
    "So_Tay_Nhan_Vien/01_Van_Hoa_Va_Ung_Xu": "Sổ tay nhân viên (Phần 01: Văn hóa và ứng xử)",
    "So_Tay_Nhan_Vien/02_Bao_Mat_Va_Dao_Duc_Nghe_Nghiep": (
        "Sổ tay nhân viên (Phần 02: Bảo mật và đạo đức nghề nghiệp)"
    ),
    "So_Tay_Nhan_Vien/03_Khen_Thuong_Va_Xu_Ly_Vi_Pham": (
        "Sổ tay nhân viên (Phần 03: Khen thưởng và xử lý vi phạm)"
    ),
    "So_Tay_Nhan_Vien/04_Thoi_Gian_Lam_Viec_Cham_Cong_Va_Nghi_Phep": (
        "Sổ tay nhân viên (Phần 04: Thời gian làm việc, chấm công và nghỉ phép)"
    ),
    "So_Tay_Nhan_Vien/05_Noi_Quy_Van_Phong_Tai_San_Va_An_Toan": (
        "Sổ tay nhân viên (Phần 05: Nội quy văn phòng, tài sản và an toàn)"
    ),
    "So_Tay_Nhan_Vien/06_Cong_Cu_Phan_Mem_Va_Giao_Tiep": (
        "Sổ tay nhân viên (Phần 06: Công cụ, phần mềm và giao tiếp)"
    ),
    "So_Tay_Nhan_Vien/07_Gop_Y_Va_Phan_Anh": "Sổ tay nhân viên (Phần 07: Góp ý và phản ánh)",
    "So_Tay_Nhan_Vien/08_Hop_Dong_Onboarding_Dieu_Dong_Va_Nghi_Viec": (
        "Sổ tay nhân viên (Phần 08: Hợp đồng, onboarding, điều động và nghỉ việc)"
    ),
    "So_Tay_Nhan_Vien/09_Luong_Thuong_Phu_Cap_Va_Phu_Loi": (
        "Sổ tay nhân viên (Phần 09: Lương, thưởng, phụ cấp và phúc lợi)"
    ),
    "So_Tay_Nhan_Vien/10_Chinh_Sach_Dao_Tao": "Sổ tay nhân viên (Phần 10: Chính sách đào tạo)",
    "So_Tay_Nhan_Vien/11_Chinh_Sach_Tuyen_Dung": (
        "Sổ tay nhân viên (Phần 11: Chính sách tuyển dụng)"
    ),
    "So_Tay_Nhan_Vien/12_Danh_Ba_Va_Bieu_Mau": "Sổ tay nhân viên (Phần 12: Danh bạ và biểu mẫu)",
    "A_Star_Group/Van_Hoa_A_Star_Group": "Văn hóa và Nội quy A-Star Group",
    "A_Star_Group/Ho_So_A_Star_Group": "Hồ sơ A-Star Group",
    "A_Star_Group/Gioi_Thieu_A_Star_Group": "Giới thiệu A-Star Group",
    "Cong_Ty_A_Star_X": "Công ty Cổ phần A-STAR X",
    "Quy_Trinh_Nghi_Viec": "Quy trình xin nghỉ việc",
    "Quy_Dinh_Cham_Cong": "Quy định chấm công",
    "Quy_Dinh_Cham_Cong_TTS_PT": "Quy định chấm công TTS và Part-time",
    "Tai_Lieu_Onboarding": "Danh mục tài liệu Onboarding",
    "Quan_Ly_Tai_Khoan_HCNS": "Danh mục tài khoản HCNS",
    "Dai_Hoc_Bach_Khoa_Ha_Noi": "Đại học Bách khoa Hà Nội",
    "Nhan_Su/index": "Quy trình quản lý hồ sơ nhân sự",
    "Nhan_Su/Mau_Ho_So_Nhan_Su": "Mẫu hồ sơ nhân sự",
    "Nhan_Su/Mau_Danh_Muc_Tai_Lieu_Nhan_Su": "Mẫu danh mục tài liệu nhân sự",
}
_WIKILINK_LEAF_TITLES: dict[str, str] = {
    key.rsplit("/", 1)[-1]: title
    for key, title in WIKILINK_TITLES.items()
    if key.rsplit("/", 1)[-1] != "index"
}

_PERSON_LINK_PREFIX_RE = re.compile(r"\[\[Nhan_Su/[^\]|]+\]\][ \t]*[—–-][ \t]*")
_WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
_LOCAL_IMAGE_RE = re.compile(r"!\[[^\]]*\]\((?:<)?(?:\.\./)+raw/[^)>]+(?:>)?\)")
_LOCAL_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:<)?(?:\.\./)+raw/[^)>]+(?:>)?\)")
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")


def _replace_wikilink(match: re.Match[str]) -> str:
    inner = match.group(1).strip()
    if "|" in inner:
        target, display = inner.split("|", 1)
        if display.strip():
            return display.strip()
        inner = target.strip()
    if inner in WIKILINK_TITLES:
        return WIKILINK_TITLES[inner]
    leaf = inner.rsplit("/", 1)[-1]
    if leaf in _WIKILINK_LEAF_TITLES:
        return _WIKILINK_LEAF_TITLES[leaf]
    if inner.startswith("Nhan_Su/"):
        return "(xem danh bạ nhân sự)"
    if leaf.casefold() == "index":
        parts = [part for part in inner.split("/") if part and part.casefold() != "index"]
        leaf = parts[-1] if parts else "Mục lục"
    return leaf.replace("_", " ").strip()


def _replace_personal_email(match: re.Match[str]) -> str:
    domain = match.group(1).casefold()
    if domain in ALLOWED_CORPORATE_EMAIL_DOMAINS:
        return match.group(0)
    return "[email cá nhân, liên hệ HCNS]"


def sanitize_policy_markdown(raw_text: str) -> tuple[dict[str, str], str]:
    frontmatter: dict[str, str] = {}
    body = raw_text.replace("\r\n", "\n")
    if body.startswith("---\n"):
        end_idx = body.find("\n---\n", 4)
        if end_idx != -1:
            fm_block = body[4:end_idx]
            body = body[end_idx + 5 :]
            for line in fm_block.splitlines():
                if ":" in line and not line.startswith((" ", "\t", "-")):
                    key, value = line.split(":", 1)
                    frontmatter[key.strip()] = value.strip().strip('"').strip("'")

    cleaned = _LOCAL_IMAGE_RE.sub("", body)
    cleaned = _LOCAL_LINK_RE.sub(r"\1", cleaned)
    cleaned = _PERSON_LINK_PREFIX_RE.sub("", cleaned)
    cleaned = _WIKILINK_RE.sub(_replace_wikilink, cleaned)
    cleaned = EMAIL_PATTERN.sub(_replace_personal_email, cleaned)
    for pattern in NON_EMAIL_PII_PATTERNS:
        cleaned = pattern.sub("[đã ẩn thông tin liên hệ/định danh]", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    if contains_personal_pii(cleaned):
        raise ValueError("Sanitized policy markdown still contains personal PII")
    return frontmatter, cleaned


def chunk_markdown(content: str, size: int = 1200) -> list[str]:
    content = retrieval_text(content)
    headings: dict[int, str] = {}
    chunks: list[str] = []
    current = ""

    def active_prefix() -> str:
        if not headings:
            return ""
        ordered = [headings[level] for level in sorted(headings)]
        return " > ".join(ordered)

    def flush_current() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            headings[level] = line
            for deeper in [k for k in headings if k > level]:
                del headings[deeper]
            if current and len(current) >= size // 2:
                flush_current()
            if not current:
                current = active_prefix()
            elif line not in current:
                if len(current) + len(line) + 1 > size:
                    flush_current()
                    current = active_prefix()
                else:
                    current = f"{current}\n{line}"
            continue

        prefix = active_prefix()
        effective_prefix = f"{prefix}\n" if prefix else ""
        max_body = max(200, size - len(effective_prefix))

        segment = line
        while len(segment) > max_body:
            flush_current()
            chunks.append(f"{effective_prefix}{segment[:max_body]}".strip())
            segment = segment[max_body:]

        if not current:
            current = f"{effective_prefix}{segment}".strip()
        elif len(current) + len(segment) + 1 > size:
            flush_current()
            current = f"{effective_prefix}{segment}".strip()
        else:
            current = f"{current}\n{segment}".strip()

    flush_current()
    return chunks


async def sync_repo_to_db(
    session: AsyncSession,
    repo_path: Path,
    actor_user_id: uuid.UUID,
    rechunk: bool = False,
) -> dict[str, int]:
    doc_ids: dict[str, uuid.UUID] = {}
    docs_synced = 0
    chunks_created = 0

    for spec in SOURCE_DOCUMENTS:
        file_path = repo_path / spec.rel_path
        if not file_path.is_file():
            raise FileNotFoundError(f"Missing required HR policy file: {file_path}")
        _, cleaned = sanitize_policy_markdown(file_path.read_text(encoding="utf-8"))
        digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
        source_name = f"quan-ly-nhan-su:{spec.rel_path}"

        existing = await session.scalar(select(Document).where(Document.source_name == source_name))
        if existing is None:
            existing = await session.scalar(select(Document).where(Document.content_hash == digest))

        if existing is not None:
            chunk_count = int(
                await session.scalar(
                    select(func.count(DocumentChunk.id)).where(
                        DocumentChunk.document_id == existing.id
                    )
                )
                or 0
            )
            metadata_changed = (
                existing.title != spec.title
                or existing.document_no != spec.document_no
                or existing.version != spec.version
                or existing.applies_to != spec.applies_to
                or existing.effective_from != spec.effective_from
                or existing.status != "active"
                or existing.access_level != "internal"
                or existing.source_name != source_name
            )
            content_changed = rechunk or existing.content_hash != digest or chunk_count == 0
            if metadata_changed or content_changed:
                existing.title = spec.title
                existing.document_no = spec.document_no
                existing.version = spec.version
                existing.applies_to = spec.applies_to
                existing.effective_from = spec.effective_from
                existing.status = "active"
                existing.access_level = "internal"
                existing.source_name = source_name
                if content_changed:
                    existing.content_text = cleaned
                    existing.content_hash = digest
                    await session.execute(
                        delete(DocumentChunk).where(DocumentChunk.document_id == existing.id)
                    )
                    parts = chunk_markdown(cleaned)
                    session.add_all(
                        [
                            DocumentChunk(
                                document_id=existing.id,
                                chunk_index=idx,
                                content=part,
                                embedding=None,
                                metadata_json={"source_key": spec.key, "rel_path": spec.rel_path},
                            )
                            for idx, part in enumerate(parts)
                        ]
                    )
                    chunks_created += len(parts)
                await append_audit(
                    session,
                    actor_user_id=actor_user_id,
                    action="hr_repo_document_synced",
                    object_type="document",
                    object_id=str(existing.id),
                    metadata={"source_name": source_name, "updated": True},
                    ip_or_channel="local_cli",
                )
                docs_synced += 1
            doc_ids[spec.key] = existing.id
        else:
            document = Document(
                title=spec.title,
                document_no=spec.document_no,
                version=spec.version,
                status="active",
                access_level="internal",
                applies_to=spec.applies_to,
                effective_from=spec.effective_from,
                source_name=source_name,
                content_hash=digest,
                content_text=cleaned,
                created_by=actor_user_id,
            )
            session.add(document)
            await session.flush()
            parts = chunk_markdown(cleaned)
            session.add_all(
                [
                    DocumentChunk(
                        document_id=document.id,
                        chunk_index=idx,
                        content=part,
                        embedding=None,
                        metadata_json={"source_key": spec.key, "rel_path": spec.rel_path},
                    )
                    for idx, part in enumerate(parts)
                ]
            )
            await append_audit(
                session,
                actor_user_id=actor_user_id,
                action="hr_repo_document_synced",
                object_type="document",
                object_id=str(document.id),
                metadata={
                    "source_name": source_name,
                    "chunk_count": len(parts),
                    "created": True,
                },
                ip_or_channel="local_cli",
            )
            doc_ids[spec.key] = document.id
            docs_synced += 1
            chunks_created += len(parts)

    wiki_synced = 0
    for page_spec in WIKI_PAGES:
        file_path = repo_path / page_spec.rel_path
        if not file_path.is_file():
            raise FileNotFoundError(f"Missing required HR wiki file: {file_path}")
        _, cleaned = sanitize_policy_markdown(file_path.read_text(encoding="utf-8"))
        source_doc_ids = [str(doc_ids[key]) for key in page_spec.source_keys]

        page = await session.scalar(select(WikiPage).where(WikiPage.slug == page_spec.slug))
        if page is None:
            page = WikiPage(
                slug=page_spec.slug,
                title=page_spec.title,
                content_md=cleaned,
                status="active",
                source_document_ids=source_doc_ids,
                embedding=None,
                last_updated_by=actor_user_id,
            )
            session.add(page)
            await session.flush()
            session.add(
                WikiPageVersion(
                    page_id=page.id,
                    version=1,
                    content_md=cleaned,
                    source_document_ids=source_doc_ids,
                    changed_by=actor_user_id,
                )
            )
            await append_audit(
                session,
                actor_user_id=actor_user_id,
                action="hr_repo_wiki_synced",
                object_type="wiki_page",
                object_id=str(page.id),
                metadata={"slug": page.slug, "version": 1, "created": True},
                ip_or_channel="local_cli",
            )
            wiki_synced += 1
        elif (
            page.title != page_spec.title
            or page.content_md != cleaned
            or page.source_document_ids != source_doc_ids
            or page.status != "active"
        ):
            latest_ver = int(
                await session.scalar(
                    select(WikiPageVersion.version)
                    .where(WikiPageVersion.page_id == page.id)
                    .order_by(WikiPageVersion.version.desc())
                    .limit(1)
                )
                or 0
            )
            next_ver = latest_ver + 1
            page.title = page_spec.title
            page.content_md = cleaned
            page.status = "active"
            page.source_document_ids = source_doc_ids
            page.embedding = None
            page.last_updated_by = actor_user_id
            session.add(
                WikiPageVersion(
                    page_id=page.id,
                    version=next_ver,
                    content_md=cleaned,
                    source_document_ids=source_doc_ids,
                    changed_by=actor_user_id,
                )
            )
            await append_audit(
                session,
                actor_user_id=actor_user_id,
                action="hr_repo_wiki_synced",
                object_type="wiki_page",
                object_id=str(page.id),
                metadata={"slug": page.slug, "version": next_ver, "updated": True},
                ip_or_channel="local_cli",
            )
            wiki_synced += 1

    await session.commit()
    return {
        "documents_total": len(SOURCE_DOCUMENTS),
        "documents_synced": docs_synced,
        "chunks_created": chunks_created,
        "wiki_pages_total": len(WIKI_PAGES),
        "wiki_pages_synced": wiki_synced,
    }


async def _resolve_actor(session: AsyncSession, username: str) -> User:
    actor = await session.scalar(
        select(User).where(User.dashboard_username == username.casefold(), User.is_active.is_(True))
    )
    if actor is not None:
        return actor
    actor = await session.scalar(
        select(User)
        .join(Role, Role.id == User.role_id)
        .where(Role.code == "superadmin", User.is_active.is_(True))
        .limit(1)
    )
    if actor is None:
        raise RuntimeError(f"No active actor user found for '{username}' or role 'superadmin'")
    return actor


async def run_sync(
    repo_path: Path, actor_username: str, skip_embeddings: bool, rechunk: bool = False
) -> dict[str, int]:
    try:
        async with SessionLocal() as session:
            actor = await _resolve_actor(session, actor_username)
            summary = await sync_repo_to_db(session, repo_path, actor.id, rechunk=rechunk)
    finally:
        await engine.dispose()

    if not skip_embeddings:
        chunks_embedded, pages_embedded = await rebuild()
        summary["chunks_embedded"] = chunks_embedded
        summary["wiki_pages_embedded"] = pages_embedded
    else:
        summary["chunks_embedded"] = 0
        summary["wiki_pages_embedded"] = 0
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync clean HR policies & Employee Handbook into OfficePilot RAG & Wiki."
    )
    parser.add_argument("--repo-path", required=True, type=Path, help="Local path to policy repo")
    parser.add_argument("--actor-username", default="admin", help="Audit actor dashboard username")
    parser.add_argument(
        "--rechunk",
        action="store_true",
        help="Rebuild chunks even when the source text is unchanged (after chunker changes)",
    )
    parser.add_argument(
        "--skip-embeddings",
        action="store_true",
        help="Skip local BGE-M3 embedding generation after DB sync",
    )
    args = parser.parse_args()
    summary = asyncio.run(
        run_sync(args.repo_path, args.actor_username, args.skip_embeddings, args.rechunk)
    )
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
