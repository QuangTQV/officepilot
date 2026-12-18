"""Local typed Desktop Agent API. No shell or arbitrary code execution endpoints."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field

from apps.desktop_agent.config import DEFAULT_DESKTOP_AGENT_ROOT as DEFAULT_DESKTOP_AGENT_ROOT
from apps.desktop_agent.config import (
    load_desktop_enabled,
    load_sandbox_root_str,
    save_desktop_enabled,
    save_sandbox_root,
    validate_sandbox_root,
)
from apps.desktop_agent.ocr_settings import (
    OcrSettingsUpdate,
    describe,
    load_ocr_settings,
    save_ocr_settings,
    tesseract_options,
)

TOKEN = os.getenv("DESKTOP_AGENT_TOKEN", "")
_runtime_root: Path | None = None
_runtime_root_raw: str | None = None


def get_root() -> Path:
    if _runtime_root is not None:
        return _runtime_root
    return Path(load_sandbox_root_str()).resolve()


def get_root_str() -> str:
    if _runtime_root_raw is not None:
        return _runtime_root_raw
    return load_sandbox_root_str()


def get_versions() -> Path:
    return get_root() / "HR_AI" / ".versions"


def set_runtime_root(raw: str, *, persist: bool = False) -> tuple[str, Path]:
    global _runtime_root, _runtime_root_raw
    normalized = save_sandbox_root(raw) if persist else validate_sandbox_root(raw)
    resolved = Path(normalized).resolve()
    _runtime_root_raw = normalized
    _runtime_root = resolved
    return normalized, resolved


def reset_runtime_root() -> None:
    global _runtime_root, _runtime_root_raw
    _runtime_root = None
    _runtime_root_raw = None


ROOT = get_root()
VERSIONS = get_versions()
DENIED_PARTS = {"$recycle.bin", "system volume information", "secrets", "chrome_profile"}
DENIED_SUFFIXES = {
    ".pem",
    ".key",
    ".pfx",
    ".kdbx",
    ".exe",
    ".bat",
    ".cmd",
    ".ps1",
    ".vbs",
    ".js",
    ".msi",
    ".lnk",
    ".dll",
    ".sys",
    ".reg",
    ".scr",
}
ALLOWED_SUFFIXES = {".md", ".txt", ".csv", ".json", ".xml", ".yaml", ".yml", ".log"}
app = FastAPI(title="OfficePilot Desktop Agent", docs_url=None, redoc_url=None)
paused = not load_desktop_enabled()
heartbeat_task = None


def _configure_tesseract(pytesseract) -> None:
    command = os.getenv("TESSERACT_CMD", "").strip()
    if command:
        pytesseract.pytesseract.tesseract_cmd = command


async def _sync_sandbox_root_from_core() -> None:
    token = os.getenv("INTERNAL_TOKEN", "").strip()
    if not token:
        return
    base_url = os.getenv("CORE_API_URL", "http://127.0.0.1:8000/api/v1").rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            response = await client.get(
                f"{base_url}/internal/desktop-config",
                headers={"X-Internal-Token": token},
            )
        if not response.is_success:
            return
        data = response.json()
        if data.get("source") == "database" and isinstance(data.get("desktop_agent_root"), str):
            set_runtime_root(data["desktop_agent_root"], persist=False)
    except (httpx.HTTPError, ValueError):
        return


@app.on_event("startup")
async def start_heartbeat() -> None:
    global heartbeat_task
    from apps.workers.heartbeats import heartbeat_loop

    await _sync_sandbox_root_from_core()
    heartbeat_task = asyncio.create_task(heartbeat_loop("desktop_agent"))


@app.on_event("shutdown")
async def stop_heartbeat() -> None:
    if heartbeat_task is not None:
        heartbeat_task.cancel()


class ReadRequest(BaseModel):
    path: str
    max_chars: int = Field(default=20000, ge=1, le=20000)


class WriteRequest(BaseModel):
    path: str
    content: str = Field(max_length=1_000_000)
    overwrite: bool = False


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    root: str | None = None
    extensions: list[str] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=20, ge=1, le=50)
    content: bool = False
    max_files_to_scan: int = Field(default=500, ge=1, le=2000)


class OfficeReadRequest(BaseModel):
    path: str
    max_chars: int = Field(default=20000, ge=1, le=20000)


class XLSXCellEdit(BaseModel):
    sheet: str = Field(min_length=1, max_length=100)
    cell: str = Field(pattern=r"^[A-Za-z]{1,3}[1-9][0-9]{0,6}$")
    value: str | int | float | bool | None


class XLSXEditRequest(BaseModel):
    source_path: str = Field(min_length=1, max_length=1000)
    output_name: str = Field(min_length=1, max_length=120)
    edits: list[XLSXCellEdit] = Field(min_length=1, max_length=500)


class ContractTemplateInspectRequest(BaseModel):
    file_name: str = Field(pattern=r"^[A-Za-z0-9._-]{1,120}\.docx$")


class DocxFillRequest(BaseModel):
    template_path: str = Field(min_length=1, max_length=1000)
    output_name: str = Field(min_length=1, max_length=120)
    replacements: dict[str, str] = Field(min_length=1, max_length=100)
    expected_template_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class DocxPreviewRequest(BaseModel):
    template_path: str = Field(min_length=1, max_length=1000)
    replacements: dict[str, str] = Field(min_length=1, max_length=100)
    expected_template_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class PDFTransformRequest(BaseModel):
    operation: str
    input_paths: list[str] = Field(min_length=1, max_length=10)
    output_name: str = Field(min_length=1, max_length=120)
    pages: list[int] = Field(default_factory=list, max_length=200)
    rotation: int | None = None


class PrintInspectRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


class PrintRequest(PrintInspectRequest):
    printer_name: str = Field(min_length=1, max_length=250)
    copies: int = Field(default=1, ge=1, le=5)
    expected_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class SandboxRootRequest(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    persist: bool = True


def _auth(token: str | None) -> None:
    _auth_internal(token)
    if paused:
        raise HTTPException(503, "Desktop Agent is paused")


def _auth_internal(token: str | None) -> None:
    if not TOKEN or not token or not hmac.compare_digest(TOKEN, token):
        raise HTTPException(401, "Unauthorized")


class DesktopEnabledUpdate(BaseModel):
    enabled: bool


@app.get("/config/enabled")
async def get_enabled(x_internal_token: str | None = Header(default=None)) -> dict[str, bool]:
    _auth_internal(x_internal_token)
    return {"enabled": not paused}


@app.put("/config/enabled")
async def set_enabled(
    payload: DesktopEnabledUpdate, x_internal_token: str | None = Header(default=None)
) -> dict[str, bool]:
    global paused
    _auth_internal(x_internal_token)
    save_desktop_enabled(payload.enabled)
    paused = not payload.enabled
    return {"enabled": not paused}


@app.get("/config/ocr")
async def get_ocr_settings(
    x_internal_token: str | None = Header(default=None),
) -> dict[str, object]:
    _auth_internal(x_internal_token)
    return describe(load_ocr_settings())


@app.put("/config/ocr")
async def set_ocr_settings(
    payload: OcrSettingsUpdate, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth_internal(x_internal_token)
    try:
        saved = save_ocr_settings(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return describe(saved)


def _path(raw: str, *, writing: bool = False) -> Path:
    root = get_root()
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve(strict=False)
    try:
        relative = resolved.relative_to(root)
    except ValueError as exc:
        raise HTTPException(400, "Path is outside the configured root") from exc
    if any(part.casefold() in DENIED_PARTS or part.startswith(".") for part in relative.parts):
        raise HTTPException(403, "Path is denied")
    if (
        resolved.suffix.casefold() in DENIED_SUFFIXES
        or resolved.name.casefold() == ".env"
        or "password" in resolved.name.casefold()
    ):
        raise HTTPException(403, "File type or name is denied")
    if writing and resolved.suffix.casefold() not in ALLOWED_SUFFIXES:
        raise HTTPException(403, "File type is not allowed for writing")
    return resolved


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "paused" if paused else "ready"}


@app.get("/config/sandbox-root")
async def get_sandbox_root_endpoint(
    x_internal_token: str | None = Header(default=None),
) -> dict[str, str]:
    _auth(x_internal_token)
    return {"sandbox_root": get_root_str(), "resolved_path": str(get_root())}


@app.put("/config/sandbox-root")
async def update_sandbox_root_endpoint(
    payload: SandboxRootRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    try:
        normalized, resolved = set_runtime_root(payload.path, persist=payload.persist)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": True, "sandbox_root": normalized, "resolved_path": str(resolved)}


@app.post("/fs/read")
async def read_file(
    payload: ReadRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    path = _path(payload.path)
    if not path.exists():
        raise HTTPException(404, "File not found")
    if not path.is_file() or path.stat().st_size > 2_000_000:
        raise HTTPException(400, "File is missing or exceeds the 2 MB text limit")
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise HTTPException(400, "File is not readable UTF-8 text") from exc
    return {
        "ok": True,
        "path": str(path),
        "content": text[: payload.max_chars],
        "truncated": len(text) > payload.max_chars,
    }


_NAME_SEPARATORS = re.compile(r"[\s_\-.,()\[\]*?]+")


def fold_name(text: str) -> str:
    """Accent-, case- and separator-insensitive form, so "hợp đồng" finds hop_dong.pdf."""
    decomposed = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _NAME_SEPARATORS.sub(" ", plain.casefold()).strip()


@app.post("/fs/search")
async def search_files(
    payload: SearchRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    root = _path(payload.root) if payload.root else get_root()
    if not root.is_dir():
        raise HTTPException(400, "Search root is not a directory")
    extensions = {
        ext.casefold() if ext.startswith(".") else f".{ext.casefold()}"
        for ext in payload.extensions
    }
    terms = fold_name(payload.query).split()
    if not terms:
        raise HTTPException(422, "Search query must include a non-space character")
    results = []
    near: list[tuple[int, str]] = []
    scanned = 0
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [
            name
            for name in dirnames
            if name.casefold() not in DENIED_PARTS and not name.startswith(".")
        ]
        for filename in filenames:
            if filename.startswith(".") or (
                extensions and Path(filename).suffix.casefold() not in extensions
            ):
                continue
            path = _path(str(Path(directory) / filename))
            try:
                stat = path.stat()
            except OSError:
                continue
            relative_name = fold_name(str(path.relative_to(root)))
            name_match = all(term in relative_name for term in terms)
            if not name_match:
                hits = sum(term in relative_name for term in terms)
                if hits:
                    near.append((hits, str(path)))
            content_match = False
            snippet = ""
            if (
                payload.content
                and path.suffix.casefold() in ALLOWED_SUFFIXES
                and stat.st_size <= 2_000_000
            ):
                scanned += 1
                if scanned > payload.max_files_to_scan:
                    return {"ok": True, "results": results, "truncated": True}
                try:
                    content = path.read_text(encoding="utf-8").casefold()
                except (UnicodeDecodeError, OSError):
                    content = ""
                content_match = all(term in fold_name(content) for term in terms)
                if content_match:
                    positions = [
                        content.find(word) for word in payload.query.casefold().split()
                    ]
                    match_at = min((pos for pos in positions if pos >= 0), default=0)
                    snippet = content[max(0, match_at - 100) : match_at + 300]
            if not name_match and not content_match:
                continue
            results.append(
                {
                    "path": str(path),
                    "size": stat.st_size,
                    "modified_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
                    "match": "content" if content_match else "name",
                    "snippet": snippet,
                }
            )
            if len(results) >= payload.limit:
                return {"ok": True, "results": results}
    if results:
        return {"ok": True, "results": results}
    # Nothing matched every word: offer the files that matched the most words instead.
    near.sort(key=lambda item: -item[0])
    return {"ok": True, "results": [], "similar_files": [path for _, path in near[:10]]}


@app.post("/office/read")
async def read_office(
    payload: OfficeReadRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    path = _path(payload.path)
    if not path.exists():
        raise HTTPException(404, "File not found")
    if not path.is_file() or path.stat().st_size > 20_000_000:
        raise HTTPException(400, "Office/PDF file is missing or exceeds the 20 MB limit")
    extension = path.suffix.casefold()
    try:
        if extension == ".docx":
            from docx import Document

            document = Document(path)
            sections = [paragraph.text for paragraph in document.paragraphs if paragraph.text]
            for table_index, table in enumerate(document.tables, start=1):
                sections.append(f"[Bảng {table_index}]")
                sections.extend(" | ".join(cell.text for cell in row.cells) for row in table.rows)
            for section in document.sections:
                sections.extend(
                    paragraph.text
                    for paragraph in [*section.header.paragraphs, *section.footer.paragraphs]
                    if paragraph.text
                )
            content = "\n".join(sections)
            metadata = {"paragraphs": len(document.paragraphs), "tables": len(document.tables)}
        elif extension == ".xlsx":
            from openpyxl import load_workbook

            workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
            sections = []
            cell_count = 0
            from openpyxl.utils import get_column_letter

            sections.append(
                "Mỗi dòng ghi số dòng Excel và địa chỉ cột (A, B, …); ô trống được bỏ qua. "
                "Dùng đúng số dòng và chữ cột này khi sửa ô."
            )
            for sheet in workbook.worksheets:
                sections.append(f"[Sheet: {sheet.title}]")
                for row_number, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                    values = [
                        f"{get_column_letter(column)}={value}"
                        for column, value in enumerate(row, start=1)
                        if value is not None and str(value).strip() != ""
                    ]
                    cell_count += len(values)
                    if values:
                        sections.append(f"Dòng {row_number}: " + " | ".join(values))
                    if cell_count >= 10000:
                        sections.append("[Đã giới hạn 10.000 ô]")
                        break
                if cell_count >= 10000:
                    break
            sheet_count = len(workbook.worksheets)
            workbook.close()
            content = "\n".join(sections)
            metadata = {"sheets": sheet_count, "cells_read": min(cell_count, 10000)}
        elif extension == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(path, strict=False)
            pages = reader.pages[:200]
            extracted_pages = []
            ocr_pages = 0
            ocr_skipped = 0
            ocr = load_ocr_settings()
            for index, page in enumerate(pages):
                page_text = page.extract_text() or ""
                if not page_text.strip():
                    if not ocr.enabled or ocr_pages >= ocr.max_pages:
                        ocr_skipped += 1
                    else:
                        import pytesseract
                        from pdf2image import convert_from_path

                        _configure_tesseract(pytesseract)
                        rendered = convert_from_path(
                            str(path),
                            first_page=index + 1,
                            last_page=index + 1,
                            dpi=ocr.dpi,
                            poppler_path=os.getenv("POPPLER_PATH") or None,
                        )
                        if rendered:
                            page_text = pytesseract.image_to_string(
                                rendered[0], **tesseract_options(ocr)
                            )
                            ocr_pages += 1
                extracted_pages.append(f"[Trang {index + 1}]\n{page_text}")
            content = "\n".join(extracted_pages)
            metadata = {"pages": len(reader.pages), "pages_read": len(pages)}
            metadata["ocr_pages"] = ocr_pages
            if ocr_skipped:
                # Tell the reader that scanned pages were not read, rather than return silence.
                metadata["ocr_skipped_pages"] = ocr_skipped
                metadata["ocr_skipped_reason"] = "disabled" if not ocr.enabled else "page_limit"
        elif extension in {".png", ".jpg", ".jpeg"}:
            from io import BytesIO

            import pytesseract
            from PIL import Image

            ocr = load_ocr_settings()
            if not ocr.enabled:
                raise HTTPException(422, "OCR đang tắt trên Desktop Agent")
            _configure_tesseract(pytesseract)
            Image.MAX_IMAGE_PIXELS = 40_000_000
            image = Image.open(BytesIO(path.read_bytes()))
            content = pytesseract.image_to_string(image, **tesseract_options(ocr))
            metadata = {"image_ocr": True}
        else:
            raise HTTPException(415, "Chỉ hỗ trợ DOCX, XLSX, PDF, PNG, JPG và JPEG")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "Không thể trích xuất nội dung tệp Office/PDF") from exc
    return {
        "ok": True,
        "path": str(path),
        "format": extension[1:],
        "content": content[: payload.max_chars],
        "truncated": len(content) > payload.max_chars,
        "metadata": metadata,
    }


@app.post("/office/xlsx/edit")
async def edit_xlsx(
    payload: XLSXEditRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    source = _path(payload.source_path)
    workspace = get_root() / "HR_AI" / "workspace"
    if source.suffix.casefold() != ".xlsx" or workspace.resolve() not in source.parents:
        raise HTTPException(403, "Tệp XLSX nguồn phải nằm trong HR_AI/workspace")
    if not source.is_file() or source.stat().st_size > 20_000_000:
        raise HTTPException(404, "Không tìm thấy XLSX hoặc tệp vượt quá 20 MB")
    output_name = Path(payload.output_name).name
    if output_name != payload.output_name or not output_name.casefold().endswith(".xlsx"):
        raise HTTPException(422, "Tên tệp kết quả phải là tên XLSX, không chứa đường dẫn")
    if any(char in output_name for char in '<>:"/\\|?*') or output_name.startswith("."):
        raise HTTPException(422, "Tên tệp kết quả không hợp lệ")
    workspace.mkdir(parents=True, exist_ok=True)
    destination = workspace / output_name
    if destination.exists():
        raise HTTPException(409, "Tệp kết quả đã tồn tại; hãy chọn tên khác")
    targets = [(edit.sheet, edit.cell.upper()) for edit in payload.edits]
    if len(set(targets)) != len(targets):
        raise HTTPException(422, "Một ô không được xuất hiện nhiều lần trong cùng thao tác")
    if any(
        isinstance(edit.value, str) and edit.value.lstrip().startswith("=")
        for edit in payload.edits
    ):
        raise HTTPException(422, "Không cho phép nhập công thức mới vào bảng tính")
    started = time.monotonic()
    workbook = None
    created_destination = False
    try:
        from openpyxl import load_workbook
        from openpyxl.utils.cell import coordinate_to_tuple

        workbook = load_workbook(source, data_only=False, keep_links=False, read_only=False)
        for edit in payload.edits:
            if edit.sheet not in workbook.sheetnames:
                raise HTTPException(422, f"Không tìm thấy sheet '{edit.sheet}'")
            row, column = coordinate_to_tuple(edit.cell.upper())
            if row > 1_048_576 or column > 16_384:
                raise HTTPException(422, "Địa chỉ ô nằm ngoài giới hạn XLSX")
            workbook[edit.sheet][edit.cell.upper()] = edit.value
        with destination.open("xb") as output:
            created_destination = True
            workbook.save(output)
    except HTTPException:
        if created_destination:
            destination.unlink(missing_ok=True)
        raise
    except Exception as exc:
        if created_destination:
            destination.unlink(missing_ok=True)
        raise HTTPException(422, "Không thể cập nhật bảng tính XLSX") from exc
    finally:
        if workbook is not None:
            workbook.close()
    return {
        "ok": True,
        "source_path": str(source),
        "path": str(destination),
        "sha256": _sha256(destination),
        "edits_applied": len(payload.edits),
        "duration_ms": round((time.monotonic() - started) * 1000),
    }


@app.post("/office/docx/fill")
async def fill_docx_template(
    payload: DocxFillRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    template = _path(payload.template_path)
    if template.suffix.casefold() != ".docx" or not template.is_file():
        raise HTTPException(415, "Mẫu phải là tệp DOCX có thể đọc")
    if template.stat().st_size > 20_000_000:
        raise HTTPException(413, "Mẫu DOCX vượt quá 20 MB")
    output_name = Path(payload.output_name).name
    if output_name != payload.output_name or not output_name.casefold().endswith(".docx"):
        raise HTTPException(422, "Tên tệp kết quả phải là một tên DOCX, không chứa đường dẫn")
    if any(char in output_name for char in '<>:"/\\|?*') or output_name.startswith("."):
        raise HTTPException(422, "Tên tệp kết quả không hợp lệ")
    root = get_root()
    output_dir = root / "HR_AI" / "contracts"
    try:
        output_dir.resolve(strict=False).relative_to(root)
    except ValueError as exc:
        raise HTTPException(403, "Thư mục hợp đồng không được phép") from exc
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / output_name
    if destination.exists():
        raise HTTPException(409, "Tệp kết quả đã tồn tại; hãy dùng tên khác")
    try:
        from io import BytesIO

        from docx import Document

        template_bytes = template.read_bytes()
        actual_template_hash = hashlib.sha256(template_bytes).hexdigest()
        if payload.expected_template_sha256 and not hmac.compare_digest(
            actual_template_hash, payload.expected_template_sha256
        ):
            raise HTTPException(409, "Mẫu DOCX đã thay đổi sau khi được kiểm định")
        document = Document(BytesIO(template_bytes))
        unresolved = _replace_docx_placeholders(document, payload.replacements)
        if unresolved:
            raise HTTPException(
                422,
                "Mẫu còn placeholder chưa được điền: " + ", ".join(sorted(unresolved)[:30]),
            )
        document.save(destination)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "Không thể tạo bản hợp đồng từ mẫu DOCX") from exc
    office_path = os.getenv("LIBREOFFICE_PATH", "")
    office = Path(office_path) if office_path else None
    if office is None or not office.is_file():
        destination.unlink(missing_ok=True)
        raise HTTPException(503, "Cần cấu hình LibreOffice để xuất PDF hợp đồng")
    pdf_destination = destination.with_suffix(".pdf")
    if pdf_destination.exists():
        destination.unlink(missing_ok=True)
        raise HTTPException(409, "Tệp PDF cùng tên đã tồn tại; hãy dùng tên hợp đồng khác")
    # TemporaryDirectory is not a path; use its name, and clean up the DOCX on any failure.
    with tempfile.TemporaryDirectory(prefix="contract-pdf-", dir=output_dir) as temporary:
        try:
            converted = subprocess.run(
                [
                    str(office),
                    "--headless",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    temporary,
                    str(destination),
                ],
                capture_output=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            destination.unlink(missing_ok=True)
            raise HTTPException(504, "Hết thời gian chờ xuất PDF") from exc
        except OSError as exc:
            destination.unlink(missing_ok=True)
            raise HTTPException(503, "Không chạy được LibreOffice để xuất PDF hợp đồng") from exc
        pdf_temporary = Path(temporary) / pdf_destination.name
        if converted.returncode != 0 or not pdf_temporary.is_file():
            destination.unlink(missing_ok=True)
            raise HTTPException(502, "Không xuất được bản PDF hợp đồng")
        shutil.move(str(pdf_temporary), str(pdf_destination))
    return {
        "ok": True,
        "path": str(destination),
        "pdf_path": str(pdf_destination),
        "bytes": destination.stat().st_size,
    }


@app.post("/office/docx/preview")
async def preview_docx_template(
    payload: DocxPreviewRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    template = _path(payload.template_path)
    if template.suffix.casefold() != ".docx" or not template.is_file():
        raise HTTPException(415, "Mẫu phải là tệp DOCX có thể đọc")
    if template.stat().st_size > 20_000_000:
        raise HTTPException(413, "Mẫu DOCX vượt quá 20 MB")
    try:
        from io import BytesIO

        from docx import Document

        raw = template.read_bytes()
        actual_hash = hashlib.sha256(raw).hexdigest()
        if not hmac.compare_digest(actual_hash, payload.expected_template_sha256):
            raise HTTPException(409, "Mẫu DOCX đã thay đổi sau khi được kiểm định")
        document = Document(BytesIO(raw))
        unresolved = _replace_docx_placeholders(document, payload.replacements)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "Không thể mở mẫu DOCX") from exc
    if unresolved:
        raise HTTPException(
            422, "Mẫu còn placeholder chưa được điền: " + ", ".join(unresolved[:30])
        )
    preview = _docx_preview_text(document, max_chars=20_001)
    return {
        "preview_text": preview[:20_000],
        "truncated": len(preview) > 20_000,
        "sha256": actual_hash,
    }


@app.post("/office/pdf/transform")
async def transform_pdf(
    payload: PDFTransformRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    if payload.operation not in {"merge", "rotate", "extract_pages"}:
        raise HTTPException(422, "Thao tác PDF không được hỗ trợ")
    if payload.operation == "rotate" and payload.rotation not in {90, 180, 270}:
        raise HTTPException(422, "Góc xoay phải là 90, 180 hoặc 270 độ")
    if payload.operation != "rotate" and payload.rotation is not None:
        raise HTTPException(422, "Góc xoay chỉ dùng với rotate")
    if payload.operation == "extract_pages" and not payload.pages:
        raise HTTPException(422, "Cần chọn trang cần trích xuất")
    if payload.operation != "extract_pages" and payload.pages:
        raise HTTPException(422, "Danh sách trang chỉ dùng với extract_pages")
    if len(set(payload.input_paths)) != len(payload.input_paths):
        raise HTTPException(422, "Tệp PDF đầu vào bị lặp")
    output_name = Path(payload.output_name).name
    if output_name != payload.output_name or not output_name.casefold().endswith(".pdf"):
        raise HTTPException(422, "Tên kết quả phải là tên PDF không chứa đường dẫn")
    if any(char in output_name for char in '<>:"/\\|?*') or output_name.startswith("."):
        raise HTTPException(422, "Tên tệp kết quả không hợp lệ")
    workspace = get_root() / "HR_AI" / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    inputs = []
    total_bytes = 0
    for raw in payload.input_paths:
        path = _path(raw)
        if path.suffix.casefold() != ".pdf" or workspace.resolve() not in path.parents:
            raise HTTPException(403, "PDF đầu vào phải nằm trong HR_AI/workspace")
        if not path.is_file():
            raise HTTPException(404, "Không tìm thấy tệp PDF đầu vào")
        total_bytes += path.stat().st_size
        if total_bytes > 100_000_000:
            raise HTTPException(413, "Tổng dung lượng PDF vượt 100 MB")
        inputs.append(path)
    if payload.operation == "rotate" and len(inputs) != 1:
        raise HTTPException(422, "Rotate chỉ nhận một tệp PDF")
    if payload.operation == "extract_pages" and len(inputs) != 1:
        raise HTTPException(422, "Extract pages chỉ nhận một tệp PDF")
    destination = workspace / output_name
    if destination.exists():
        raise HTTPException(409, "Tệp kết quả đã tồn tại; hãy dùng tên khác")
    try:
        from pypdf import PdfReader, PdfWriter

        readers = [PdfReader(path, strict=False) for path in inputs]
        page_total = sum(len(reader.pages) for reader in readers)
        if page_total > 2000:
            raise HTTPException(413, "Tổng số trang PDF vượt 2.000")
        writer = PdfWriter()
        if payload.operation == "merge":
            for reader in readers:
                for page in reader.pages:
                    writer.add_page(page)
        elif payload.operation == "rotate":
            for page in readers[0].pages:
                page.rotate(payload.rotation)
                writer.add_page(page)
        else:
            count = len(readers[0].pages)
            if any(page < 1 or page > count for page in payload.pages):
                raise HTTPException(422, "Số trang nằm ngoài phạm vi PDF")
            if len(set(payload.pages)) != len(payload.pages):
                raise HTTPException(422, "Danh sách trang có số bị lặp")
            for page_number in payload.pages:
                writer.add_page(readers[0].pages[page_number - 1])
        with destination.open("xb") as output:
            writer.write(output)
    except HTTPException:
        raise
    except Exception as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(422, "Không thể xử lý tệp PDF") from exc
    return {
        "ok": True,
        "path": str(destination),
        "pages": len(writer.pages),
        "bytes": destination.stat().st_size,
    }


def _printable_path(raw: str) -> Path:
    path = _path(raw)
    root = get_root()
    allowed = [
        root / "HR_AI" / "contracts",
        root / "HR_AI" / "workspace",
        root / "HR_AI" / "documents",
    ]
    if not any(path == base or base in path.parents for base in allowed):
        raise HTTPException(403, "Tệp không nằm trong thư mục được phép in")
    if not path.is_file() or path.stat().st_size > 50_000_000:
        raise HTTPException(404, "Không tìm thấy tệp hoặc tệp vượt giới hạn 50 MB")
    if path.suffix.casefold() not in {".pdf", ".docx"}:
        raise HTTPException(415, "Chỉ hỗ trợ PDF và DOCX")
    return path


def _windows_printers() -> set[str] | None:
    """Printer names on Windows, or None when this is not Windows."""
    try:
        import win32print
    except ImportError:
        return None
    try:
        return {item[2] for item in win32print.EnumPrinters(2)}
    except Exception as exc:
        raise HTTPException(503, "Không đọc được danh sách máy in") from exc


def _cups_printers() -> set[str]:
    """Printer names from CUPS (macOS, Linux)."""
    lpstat = shutil.which("lpstat")
    if lpstat is None:
        raise HTTPException(503, "Máy này chưa có hệ thống in (Windows hoặc CUPS)")
    result = subprocess.run([lpstat, "-e"], capture_output=True, text=True, timeout=15)
    if result.returncode != 0 and result.stdout.strip() == "":
        return set()
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def _printers() -> set[str]:
    found = _windows_printers()
    return found if found is not None else _cups_printers()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_docx_placeholders(raw: bytes) -> list[str]:
    from io import BytesIO
    from zipfile import BadZipFile, ZipFile

    from docx import Document

    try:
        with ZipFile(BytesIO(raw)) as archive:
            members = archive.infolist()
            if len(members) > 2000 or sum(item.file_size for item in members) > 100_000_000:
                raise HTTPException(413, "Mẫu DOCX giải nén vượt quá giới hạn")
    except BadZipFile as exc:
        raise HTTPException(422, "Tệp DOCX không hợp lệ") from exc
    try:
        document = Document(BytesIO(raw))
    except Exception as exc:
        raise HTTPException(422, "Không thể mở mẫu DOCX") from exc
    paragraphs = list(document.paragraphs)
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                paragraphs.extend(cell.paragraphs)
    for section in document.sections:
        paragraphs.extend(section.header.paragraphs)
        paragraphs.extend(section.footer.paragraphs)
    placeholders = sorted(
        {
            match.group(1)
            for paragraph in paragraphs
            for match in re.finditer(r"\{\{([A-Za-z0-9_.-]+)\}\}", paragraph.text)
        }
    )
    if not placeholders:
        raise HTTPException(422, "Mẫu DOCX không có placeholder dạng {{ten_truong}}")
    if len(placeholders) > 100:
        raise HTTPException(422, "Mẫu DOCX có quá 100 placeholder khác nhau")
    return placeholders


def _replace_docx_placeholders(document, replacements: dict[str, str]) -> list[str]:
    unresolved: set[str] = set()

    def replace_in_paragraph(paragraph) -> None:
        runs = paragraph.runs
        combined = "".join(run.text for run in runs)
        owners = [index for index, run in enumerate(runs) for _ in run.text]
        if not owners:
            unresolved.update(re.findall(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}", combined))
            return
        matches = list(re.finditer(r"\{\{([A-Za-z0-9_.-]+)\}\}", combined))
        new_runs = [""] * len(runs)

        def append_segment(segment: str, offset: int) -> None:
            for position, character in enumerate(segment, start=offset):
                new_runs[owners[position]] += character

        cursor = 0
        for match in matches:
            append_segment(combined[cursor : match.start()], cursor)
            key = match.group(1)
            if key in replacements:
                new_runs[owners[match.start()]] += replacements[key]
            else:
                append_segment(match.group(0), match.start())
            cursor = match.end()
        append_segment(combined[cursor:], cursor)
        for index, run in enumerate(runs):
            run.text = new_runs[index]
        unresolved.update(re.findall(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}", paragraph.text))

    def visit_tables(tables) -> None:
        for table in tables:
            for row in table.rows:
                for cell in row.cells:
                    for paragraph in cell.paragraphs:
                        replace_in_paragraph(paragraph)
                    visit_tables(cell.tables)

    for paragraph in document.paragraphs:
        replace_in_paragraph(paragraph)
    visit_tables(document.tables)
    for section in document.sections:
        for paragraph in [*section.header.paragraphs, *section.footer.paragraphs]:
            replace_in_paragraph(paragraph)
        visit_tables(section.header.tables)
        visit_tables(section.footer.tables)
    return sorted(unresolved)


def _docx_preview_text(document, max_chars: int = 20000) -> str:
    sections = [paragraph.text for paragraph in document.paragraphs if paragraph.text]
    for table_index, table in enumerate(document.tables, start=1):
        sections.append(f"[Bảng {table_index}]")
        sections.extend(" | ".join(cell.text for cell in row.cells) for row in table.rows)
    for section in document.sections:
        sections.extend(
            paragraph.text
            for paragraph in [*section.header.paragraphs, *section.footer.paragraphs]
            if paragraph.text
        )
    return "\n".join(sections)[:max_chars]


def _contract_template_path(file_name: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}\.docx", file_name) or file_name.startswith("."):
        raise HTTPException(422, "Tên mẫu DOCX không hợp lệ")
    root = get_root()
    directory = root / "HR_AI" / "templates" / "contracts"
    resolved_directory = directory.resolve(strict=False)
    try:
        resolved_directory.relative_to(root)
    except ValueError as exc:
        raise HTTPException(403, "Thư mục mẫu nằm ngoài vùng được phép") from exc
    return resolved_directory / file_name


@app.post("/contracts/templates/inspect")
async def inspect_contract_template(
    payload: ContractTemplateInspectRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    file_name = payload.file_name
    path = _contract_template_path(file_name)
    if not path.is_file() or path.stat().st_size > 20_000_000:
        raise HTTPException(404, "Không tìm thấy mẫu DOCX hoặc tệp vượt quá 20 MB")
    raw = path.read_bytes()
    return {
        "file_name": file_name,
        "path": str(path),
        "sha256": _sha256(path),
        "placeholders": _extract_docx_placeholders(raw),
    }


@app.post("/contracts/templates/upload")
async def upload_contract_template(
    file: UploadFile = File(...),
    x_internal_token: str | None = Header(default=None),
) -> dict[str, object]:
    _auth(x_internal_token)
    file_name = (file.filename or "").strip()
    destination = _contract_template_path(file_name)
    if destination.exists():
        raise HTTPException(409, "Mẫu cùng tên đã tồn tại; hãy dùng tên khác")
    raw = await file.read(20_000_001)
    if len(raw) > 20_000_000:
        raise HTTPException(413, "Mẫu DOCX vượt quá 20 MB")
    placeholders = _extract_docx_placeholders(raw)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("xb") as output:
            output.write(raw)
    except FileExistsError as exc:
        raise HTTPException(409, "Mẫu cùng tên đã tồn tại; hãy dùng tên khác") from exc
    return {
        "file_name": file_name,
        "path": str(destination),
        "sha256": _sha256(destination),
        "placeholders": placeholders,
    }


@app.post("/print/inspect")
async def inspect_print_file(
    payload: PrintInspectRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    path = _printable_path(payload.path)
    return {
        "ok": True,
        "sha256": _sha256(path),
        "name": path.name,
        "size_bytes": path.stat().st_size,
    }


@app.get("/print/printers")
async def list_printers(x_internal_token: str | None = Header(default=None)) -> dict[str, object]:
    _auth(x_internal_token)
    return {"printers": sorted(_printers())}


@app.post("/print/send")
async def send_to_printer(
    payload: PrintRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    path = _printable_path(payload.path)
    if not hmac.compare_digest(_sha256(path), payload.expected_sha256):
        raise HTTPException(409, "Tệp đã thay đổi sau khi xác nhận")
    windows = _windows_printers() is not None
    printers = _printers()
    if payload.printer_name not in printers:
        raise HTTPException(422, "Không tìm thấy máy in đã chọn")
    printable = path
    temporary = None
    if path.suffix.casefold() == ".docx":
        office_path = os.getenv("LIBREOFFICE_PATH", "")
        office = Path(office_path) if office_path else None
        if office is None or not office.is_file():
            raise HTTPException(503, "Cần cấu hình LibreOffice để chuyển DOCX sang PDF")
        workspace = get_root() / "HR_AI" / "workspace"
        workspace.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="print-convert-", dir=workspace)
        pdf_path = Path(temporary.name) / path.with_suffix(".pdf").name
        try:
            conversion = subprocess.run(
                [
                    str(office),
                    "--headless",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    temporary.name,
                    str(path),
                ],
                capture_output=True,
                timeout=90,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            temporary.cleanup()
            raise HTTPException(504, "Hết thời gian chờ chuyển PDF") from exc
        if conversion.returncode != 0 or not pdf_path.is_file():
            temporary.cleanup()
            raise HTTPException(502, "Không chuyển được DOCX sang PDF")
        printable = pdf_path
    try:
        if windows:
            sumatra_path = os.getenv("SUMATRA_PDF_PATH", "")
            sumatra = Path(sumatra_path) if sumatra_path else None
            if sumatra is None or not sumatra.is_file():
                raise HTTPException(503, "Cần cấu hình SumatraPDF để gửi lệnh in")
            command = [
                str(sumatra),
                "-print-to",
                payload.printer_name,
                "-print-settings",
                f"{payload.copies}x",
                str(printable),
            ]
        else:
            lp = shutil.which("lp")
            if lp is None:
                raise HTTPException(503, "Máy này chưa có lệnh in lp (CUPS)")
            command = [lp, "-d", payload.printer_name, "-n", str(payload.copies), str(printable)]
        result = subprocess.run(command, capture_output=True, timeout=60, check=False)
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(504, "Hết thời gian chờ máy in") from exc
    finally:
        if temporary is not None:
            temporary.cleanup()
    if result.returncode != 0:
        raise HTTPException(502, "Không gửi được lệnh in")
    return {
        "ok": True,
        "status": "sent",
        "message": "Đã gửi lệnh in; chưa xác nhận giấy đã được in.",
    }


@app.post("/fs/write")
async def write_file(
    payload: WriteRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    path = _path(payload.path, writing=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not payload.overwrite:
        raise HTTPException(409, "File exists; explicit overwrite confirmation is required")
    if path.exists():
        relative = path.relative_to(get_root())
        backup = (
            get_versions()
            / relative.parent
            / f"{relative.name}.{datetime.now(UTC).strftime('%Y%m%dT%H%M%S.%fZ')}.{time.time_ns()}"
        )
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup)
    started = time.monotonic()
    path.write_text(payload.content, encoding="utf-8")
    return {
        "ok": True,
        "path": str(path),
        "bytes": path.stat().st_size,
        "duration_ms": round((time.monotonic() - started) * 1000),
    }


from apps.desktop_agent import browser as _browser  # noqa: E402,F401
from apps.desktop_agent import gmail_browser as _gmail_browser  # noqa: E402,F401

if __name__ == "__main__":
    import uvicorn

    # Serve by import path: under ``python -m`` this module is ``__main__``, and the browser
    # routes register on the ``apps.desktop_agent.service`` copy of ``app`` instead.
    uvicorn.run(
        "apps.desktop_agent.service:app",
        host="127.0.0.1",
        port=int(os.getenv("DESKTOP_AGENT_PORT", "8765")),
    )
