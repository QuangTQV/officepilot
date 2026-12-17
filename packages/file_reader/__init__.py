"""Read files people send in chat, and answer table questions without running code.

Everything here treats the file as untrusted data: limits on size, pages, cells and
zip expansion; no macros, links or formulas are evaluated. ``query_table`` is a fixed,
declarative set of operations (filter, group, aggregate, sort) so the agent can work
with spreadsheet data flexibly without an arbitrary-code tool.
"""

from __future__ import annotations

import csv
import io
import re
import stat
import unicodedata
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import PurePosixPath
from typing import Any
from zipfile import BadZipFile, ZipFile

MAX_BYTES = 20_000_000
MAX_TEXT_CHARS = 400_000
MAX_PDF_PAGES = 300
MAX_TABLE_ROWS = 50_000
MAX_TABLE_COLUMNS = 200
MAX_RESULT_ROWS = 200
MAX_ARCHIVE_FILES = 500
TEXT_KINDS = {"txt", "md", "csv", "docx", "xlsx", "pdf", "zip"}
IMAGE_KINDS = {"png", "jpg", "jpeg", "webp"}
TABLE_KINDS = {"csv", "xlsx"}
ARCHIVE_TEXT_KINDS = {"txt", "md", "csv", "docx", "xlsx", "pdf"}


class FileReadError(ValueError):
    """The file cannot be read safely; the message is safe to show the user."""


@dataclass
class Extracted:
    kind: str
    text: str
    meta: dict[str, Any] = field(default_factory=dict)


def kind_of(filename: str) -> str:
    suffix = filename.rsplit(".", 1)[-1].casefold() if "." in filename else ""
    if suffix in TEXT_KINDS or suffix in IMAGE_KINDS:
        return "jpg" if suffix == "jpeg" else suffix
    raise FileReadError("Chỉ đọc được PDF, DOCX, XLSX, CSV, TXT, MD và ảnh PNG/JPG/WEBP.")


def _check_zip(raw: bytes) -> None:
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            members = archive.infolist()
            if len(members) > 5000 or sum(item.file_size for item in members) > 150_000_000:
                raise FileReadError("File nén bên trong quá lớn để đọc an toàn.")
    except BadZipFile as exc:
        raise FileReadError("File Office không hợp lệ.") from exc


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "cp1258", "latin-1"):
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        if encoding == "utf-16" and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            continue
        return text
    raise FileReadError("Không nhận ra bảng mã của file văn bản.")


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return (
            value.strftime("%d/%m/%Y %H:%M")
            if value.time() != datetime.min.time()
            else (value.strftime("%d/%m/%Y"))
        )
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _xlsx_sheet_names(raw: bytes) -> list[str]:
    _check_zip(raw)
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    except Exception as exc:
        raise FileReadError("Không đọc được file Excel.") from exc
    try:
        return [sheet.title for sheet in workbook.worksheets[:50]]
    finally:
        workbook.close()


def _xlsx_sheets(
    raw: bytes,
    max_rows: int,
    *,
    preserve_empty: bool = False,
    selected_sheet: str | None = None,
) -> dict[str, list[list[str]]]:
    _check_zip(raw)
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    except Exception as exc:
        raise FileReadError("Không đọc được file Excel.") from exc
    sheets: dict[str, list[list[str]]] = {}
    try:
        available = workbook.worksheets[:50]
        if selected_sheet is not None:
            selected = next((item for item in available if item.title == selected_sheet), None)
            if selected is None:
                names = ", ".join(item.title for item in available)
                raise FileReadError(f"Không có sheet “{selected_sheet}”. Các sheet: {names}")
            available = [selected]
        for sheet in available:
            rows: list[list[str]] = []
            pending_empty = 0
            for row_number, row in enumerate(sheet.iter_rows(values_only=True), 1):
                values = [_cell_text(value) for value in row[:MAX_TABLE_COLUMNS]]
                while values and values[-1] == "":
                    values.pop()
                if values:
                    if preserve_empty and pending_empty:
                        rows.extend([[] for _ in range(pending_empty)])
                    rows.append(values)
                    pending_empty = 0
                elif preserve_empty:
                    pending_empty += 1
                if row_number >= max_rows:
                    break
            sheets[sheet.title] = rows
    finally:
        workbook.close()
    return sheets


def infer_header_row(rows: list[list[str]], scan_rows: int = 50) -> int | None:
    """Return a likely one-based header row, or None when the layout is ambiguous."""
    candidates: list[tuple[float, int]] = []
    for row_index, row in enumerate(rows[:scan_rows]):
        cells = [(index, value.strip()) for index, value in enumerate(row) if value.strip()]
        if len(cells) < 2:
            continue
        labels = [value for _, value in cells]
        if any(
            "\n" in value or value.casefold().startswith(("http://", "https://"))
            for value in labels
        ):
            continue
        if max(map(len, labels), default=0) > 100:
            continue
        unique_ratio = len({_fold(value) for value in labels}) / len(labels)
        if unique_ratio < 0.8:
            continue

        following = [item for item in rows[row_index + 1 : row_index + 11] if any(item)]
        if len(following) < 2:
            continue
        minimum_cells = min(2, len(cells))
        matching_rows = sum(
            sum(index < len(item) and bool(item[index].strip()) for index, _ in cells)
            >= minimum_cells
            for item in following
        )
        continuity = matching_rows / len(following)
        if continuity < 0.5:
            continue

        average_length = sum(map(len, labels)) / len(labels)
        typed_cells = sum(
            to_number(value) is not None or to_date(value) is not None for value in labels
        )
        data_like = typed_cells / len(labels)
        score = (
            min(len(cells), 10)
            + unique_ratio * 2
            + continuity * 4
            - average_length / 20
            - data_like * 2
            - row_index * 0.35
        )
        candidates.append((score, row_index + 1))

    if not candidates:
        return None
    candidates.sort(reverse=True)
    best_score, best_row = candidates[0]
    if best_score < 6 or (len(candidates) > 1 and best_score - candidates[1][0] < 0.35):
        return None
    return best_row


def _archive_text(raw: bytes) -> tuple[str, dict[str, Any]]:
    _check_zip(raw)
    parts: list[str] = []
    included: list[dict[str, Any]] = []
    skipped_formats: dict[str, int] = {}
    skipped_invalid = 0
    truncated = False
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            entries = [item for item in archive.infolist() if not item.is_dir()]
            if len(entries) > MAX_ARCHIVE_FILES:
                raise FileReadError(f"ZIP vượt giới hạn {MAX_ARCHIVE_FILES} file.")
            for item in entries:
                normalized_name = item.filename.replace("\\", "/")
                archive_path = PurePosixPath(normalized_name)
                mode = item.external_attr >> 16
                if (
                    archive_path.is_absolute()
                    or ".." in archive_path.parts
                    or re.match(r"^[a-zA-Z]:", normalized_name)
                    or stat.S_ISLNK(mode)
                ):
                    raise FileReadError("ZIP chứa đường dẫn hoặc loại file không an toàn.")

                suffix = archive_path.suffix.casefold().lstrip(".")
                if suffix not in ARCHIVE_TEXT_KINDS:
                    skipped_formats[suffix or "không có đuôi"] = (
                        skipped_formats.get(suffix or "không có đuôi", 0) + 1
                    )
                    continue
                if item.file_size > MAX_BYTES:
                    skipped_invalid += 1
                    continue

                try:
                    extracted = extract(archive.read(item), normalized_name)
                except (FileReadError, BadZipFile, RuntimeError, OSError, zlib.error):
                    skipped_invalid += 1
                    continue
                if not extracted.text.strip():
                    skipped_invalid += 1
                    continue

                marker = f"[Archive file: {normalized_name} | type={suffix}]"
                remaining = MAX_TEXT_CHARS - sum(len(part) + 1 for part in parts)
                if remaining <= len(marker):
                    truncated = True
                    break
                content = extracted.text[: max(0, remaining - len(marker) - 1)]
                parts.extend((marker, content))
                included.append(
                    {
                        "path": normalized_name,
                        "kind": extracted.kind,
                        "characters": len(content),
                    }
                )
                if len(content) < len(extracted.text):
                    truncated = True
                    break
    except FileReadError:
        raise
    except (BadZipFile, OSError, RuntimeError) as exc:
        raise FileReadError("File ZIP không hợp lệ hoặc được mã hóa.") from exc

    if not included:
        raise FileReadError("ZIP không có tài liệu văn bản thuộc định dạng được hỗ trợ.")
    return "\n".join(parts), {
        "archive": True,
        "included_files": included,
        "skipped_formats": skipped_formats,
        "skipped_invalid_files": skipped_invalid,
        "truncated": truncated,
    }


def _csv_rows(raw: bytes, max_rows: int) -> list[list[str]]:
    text = _decode(raw)
    sample = text[:5000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = []
    for row in csv.reader(io.StringIO(text), dialect):
        values = [value.strip() for value in row[:MAX_TABLE_COLUMNS]]
        if any(values):
            rows.append(values)
        if len(rows) >= max_rows:
            break
    return rows


def extract(raw: bytes, filename: str) -> Extracted:
    if len(raw) > MAX_BYTES:
        raise FileReadError("File vượt giới hạn 20 MB.")
    kind = kind_of(filename)
    meta: dict[str, Any] = {}
    if kind in IMAGE_KINDS:
        return Extracted(kind, "", {"image": True})
    if kind in {"txt", "md"}:
        text = _decode(raw)
    elif kind == "csv":
        rows = _csv_rows(raw, MAX_TABLE_ROWS)
        meta = {"rows": len(rows)}
        text = "\n".join(" | ".join(row) for row in rows)
    elif kind == "xlsx":
        sheets = _xlsx_sheets(raw, MAX_TABLE_ROWS)
        meta = {
            "sheets": {name: sum(bool(row) for row in rows) for name, rows in sheets.items()},
            "table_sheets": [
                name for name, rows in sheets.items() if infer_header_row(rows) is not None
            ],
        }
        parts = []
        for name, rows in sheets.items():
            parts.append(f"[Sheet: {name}]")
            parts.extend(" | ".join(row) for row in rows if row)
        text = "\n".join(parts)
    elif kind == "zip":
        text, meta = _archive_text(raw)
    elif kind == "docx":
        _check_zip(raw)
        from docx import Document as WordDocument

        try:
            document = WordDocument(io.BytesIO(raw))
        except Exception as exc:
            raise FileReadError("Không đọc được file Word.") from exc
        pieces = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            pieces.extend(" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows)
        text = "\n".join(pieces)
    else:  # pdf
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(raw), strict=False)
            if reader.is_encrypted:
                raise FileReadError("PDF có mật khẩu nên không đọc được.")
            pages = reader.pages
            if len(pages) > MAX_PDF_PAGES:
                raise FileReadError(f"PDF vượt {MAX_PDF_PAGES} trang.")
            texts = [page.extract_text() or "" for page in pages]
        except FileReadError:
            raise
        except Exception as exc:
            raise FileReadError("Không đọc được file PDF.") from exc
        meta = {"pages": len(texts)}
        if not "".join(texts).strip():
            meta["scanned"] = True  # image-only PDF: needs OCR on the Desktop Agent
        text = "\n".join(f"[Trang {index}]\n{page}" for index, page in enumerate(texts, 1))
    text = text.replace("\x00", "")
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]
        meta["truncated"] = True
    return Extracted(kind, text, meta)


# --- tables -------------------------------------------------------------------------


def load_table(
    raw: bytes, filename: str, sheet: str | None = None, header_row: int | None = None
) -> tuple[list[str], list[str], list[list[str]]]:
    """(sheet names, headers, data rows) of a CSV or one XLSX sheet."""
    kind = kind_of(filename)
    scan_rows = header_row or 50
    if kind == "csv":
        names, rows = ["csv"], _csv_rows(raw, MAX_TABLE_ROWS + scan_rows)
    elif kind == "xlsx":
        names = _xlsx_sheet_names(raw)
        if not names:
            raise FileReadError("File Excel không có sheet nào.")
        if sheet is None:
            sheet = names[0]
        sheets = _xlsx_sheets(
            raw,
            MAX_TABLE_ROWS + scan_rows,
            preserve_empty=True,
            selected_sheet=sheet,
        )
        rows = sheets[sheet]
    else:
        raise FileReadError("Chỉ phân tích bảng được với file XLSX hoặc CSV.")
    if header_row is None:
        header_row = infer_header_row(rows)
        if header_row is None:
            raise FileReadError(
                "Chưa nhận diện chắc chắn được dòng tiêu đề; hãy chọn sheet và dòng tiêu đề."
            )
    if len(rows) < header_row:
        return names, [], []
    raw_headers = rows[header_row - 1]
    width = max([len(raw_headers), *(len(row) for row in rows[header_row:])], default=0)
    headers: list[str] = []
    for index in range(width):
        name = raw_headers[index] if index < len(raw_headers) and raw_headers[index] else ""
        name = name or f"Cột {index + 1}"
        while name in headers:
            name = f"{name}_{index + 1}"
        headers.append(name)
    data = [
        row + [""] * (width - len(row))
        for row in rows[header_row:]
        if any(value.strip() for value in row)
    ]
    return names, headers, data


def inspect_tables(raw: bytes, filename: str, sample_rows: int = 5) -> list[dict[str, Any]]:
    """Inspect tabular files without assuming sheet names or column labels."""
    kind = kind_of(filename)
    if kind == "csv":
        names = ["csv"]
        rows_by_sheet = {"csv": _csv_rows(raw, MAX_TABLE_ROWS + 50)}
    elif kind == "xlsx":
        rows_by_sheet = _xlsx_sheets(
            raw, MAX_TABLE_ROWS + 50, preserve_empty=True
        )
        names = list(rows_by_sheet)
    else:
        raise FileReadError("Chỉ kiểm tra cấu trúc bảng với file XLSX hoặc CSV.")

    result = []
    for name in names:
        rows = rows_by_sheet[name]
        header_row = infer_header_row(rows)
        if header_row is None:
            result.append(
                {
                    "sheet": name,
                    "suggested_role": "reference",
                    "header_row": None,
                    "columns": [],
                    "row_count": sum(bool(row) for row in rows),
                    "sample_rows": [row[:MAX_TABLE_COLUMNS] for row in rows[:sample_rows]],
                }
            )
            continue
        raw_headers = rows[header_row - 1]
        _, columns, data = load_table(raw, filename, sheet=name, header_row=header_row)
        result.append(
            {
                "sheet": name,
                "suggested_role": "table",
                "header_row": header_row,
                "columns": columns,
                "row_count": len(data),
                "sample_rows": [row[:MAX_TABLE_COLUMNS] for row in data[:sample_rows]],
                "header_preview": raw_headers[:MAX_TABLE_COLUMNS],
            }
        )
    return result


def load_sheet_rows(raw: bytes, filename: str, sheet: str | None = None) -> list[list[str]]:
    """Read one selected sheet while preserving source row positions and empty cells."""
    kind = kind_of(filename)
    if kind == "csv":
        return _csv_rows(raw, MAX_TABLE_ROWS)
    if kind != "xlsx":
        raise FileReadError("Chỉ đọc dòng sheet từ file XLSX hoặc CSV.")
    names = _xlsx_sheet_names(raw)
    selected = sheet or (names[0] if names else None)
    if selected is None:
        raise FileReadError("File Excel không có sheet nào.")
    return _xlsx_sheets(
        raw, MAX_TABLE_ROWS, preserve_empty=True, selected_sheet=selected
    )[selected]


def _fold(value: str) -> str:
    text = unicodedata.normalize("NFD", value.replace("đ", "d").replace("Đ", "D"))
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn").casefold().strip()


def search_text(
    text: str, query: str, limit: int = 8, max_chars: int = 1200
) -> list[dict[str, Any]]:
    """Find local, accent-insensitive excerpts while retaining archive source paths."""
    terms = list(dict.fromkeys(re.findall(r"[a-z0-9]+", _fold(query))))
    if not terms:
        return []
    lines = text.splitlines()
    sources: list[str | None] = []
    current_source: str | None = None
    for line in lines:
        if line.startswith("[Archive file: "):
            current_source = line.removeprefix("[Archive file: ").split(" | type=", 1)[0]
        sources.append(current_source)

    matches: list[tuple[int, int, str, str | None]] = []
    for index, line in enumerate(lines):
        source = sources[index]
        window = [line]
        for following in lines[index + 1 : index + 3]:
            next_index = index + len(window)
            if sources[next_index] != source:
                break
            window.append(following)
        excerpt = "\n".join(part for part in window if part.strip()).strip()
        if not excerpt:
            continue
        folded = _fold(excerpt)
        score = sum(term in folded for term in terms)
        if score:
            matches.append((score, index, excerpt[:max_chars], source))

    matches.sort(key=lambda item: (-item[0], item[1]))
    selected: list[tuple[int, int, str, str | None]] = []
    for match in matches:
        if any(abs(match[1] - item[1]) <= 2 for item in selected):
            continue
        selected.append(match)
        if len(selected) >= max(1, min(limit, 20)):
            break
    selected.sort(key=lambda item: item[1])
    return [
        {"line": index + 1, "source": source, "excerpt": excerpt}
        for _score, index, excerpt, source in selected
    ]


NUMBER = re.compile(r"^[-+]?[\d.,\s]+$")


def to_number(value: str) -> float | None:
    """Numbers as Vietnamese spreadsheets write them: 1.234.567 / 1,5 / 1,234.5 / 12%."""
    text = value.strip().replace(" ", "").replace(" ", "")
    for unit in ("đ", "₫", "vnd", "VND", "%"):
        text = text.removesuffix(unit)
    if not text or not NUMBER.match(text):
        return None
    if "," in text and "." in text:
        decimal = "," if text.rfind(",") > text.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        text = text.replace(thousands, "").replace(decimal, ".")
    elif text.count(".") > 1 or (text.count(".") == 1 and len(text.split(".")[1]) == 3):
        text = text.replace(".", "")
    elif text.count(",") > 1 or (text.count(",") == 1 and len(text.split(",")[1]) == 3):
        text = text.replace(",", "")
    else:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def to_date(value: str) -> date | None:
    for pattern in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d.%m.%Y"):
        try:
            return datetime.strptime(value.strip(), pattern).date()
        except ValueError:
            continue
    return None


def _comparable(value: str) -> tuple[int, Any]:
    number = to_number(value)
    if number is not None:
        return 0, number
    day = to_date(value)
    if day is not None:
        return 1, day.toordinal()
    return 2, _fold(value)


def _column(headers: list[str], name: str) -> int:
    if name in headers:
        return headers.index(name)
    folded = _fold(name)
    for index, header in enumerate(headers):
        if _fold(header) == folded:
            return index
    raise FileReadError(f"Không có cột “{name}”. Các cột: {', '.join(headers[:60])}")


def _matches(cell: str, op: str, value: Any) -> bool:
    if op == "empty":
        return cell.strip() == ""
    if op == "not_empty":
        return cell.strip() != ""
    if op in {"contains", "not_contains"}:
        found = _fold(str(value)) in _fold(cell)
        return found if op == "contains" else not found
    if op == "in":
        options = value if isinstance(value, list) else [value]
        return any(_comparable(cell) == _comparable(str(option)) for option in options)
    left, right = _comparable(cell), _comparable(str(value))
    if op == "eq":
        return left == right
    if op == "ne":
        return left != right
    if left[0] != right[0]:
        return False  # do not compare a number with text
    return {
        "gt": left > right,
        "gte": left >= right,
        "lt": left < right,
        "lte": left <= right,
    }[op]


def _aggregate(op: str, values: list[str]) -> Any:
    if op == "count":
        return len(values)
    if op == "count_distinct":
        return len({_fold(value) for value in values if value.strip()})
    numbers = [n for n in (to_number(value) for value in values) if n is not None]
    if not numbers:
        return None
    result = {
        "sum": sum(numbers),
        "avg": sum(numbers) / len(numbers),
        "min": min(numbers),
        "max": max(numbers),
    }[op]
    return round(result, 4)


def query_table(headers: list[str], rows: list[list[str]], spec: dict[str, Any]) -> dict[str, Any]:
    """Filter → group/aggregate → sort → limit. Returns at most MAX_RESULT_ROWS rows."""
    filtered = rows
    for condition in spec.get("filters") or []:
        index = _column(headers, condition["column"])
        op = condition.get("op", "eq")
        filtered = [row for row in filtered if _matches(row[index], op, condition.get("value"))]

    group_by = spec.get("group_by") or []
    aggregates = spec.get("aggregates") or []
    if group_by or aggregates:
        keys = [_column(headers, name) for name in group_by]
        plans = []
        for item in aggregates or [{"op": "count"}]:
            op = item["op"]
            index = _column(headers, item["column"]) if item.get("column") else None
            if op not in {"count", "count_distinct"} and index is None:
                raise FileReadError(f"Phép {op} cần tên cột.")
            label = item.get("as") or (f"{op}({item['column']})" if item.get("column") else op)
            plans.append((label, op, index))
        groups: dict[tuple[str, ...], list[list[str]]] = {}
        for row in filtered:
            groups.setdefault(tuple(row[index] for index in keys), []).append(row)
        out_headers = [headers[index] for index in keys] + [label for label, _, _ in plans]
        out_rows = []
        for key, members in groups.items():
            values = []
            for _label, op, index in plans:
                column = (
                    [member[index] for member in members]
                    if index is not None
                    else ["x"] * len(members)
                )
                values.append(_aggregate(op, column))
            out_rows.append([*key, *values])
    else:
        selected = [_column(headers, name) for name in spec.get("columns") or []] or list(
            range(len(headers))
        )
        out_headers = [headers[index] for index in selected]
        out_rows = [[row[index] for index in selected] for row in filtered]

    for order in reversed(spec.get("sort") or []):
        index = _column(out_headers, order["column"])
        out_rows.sort(
            key=lambda row, i=index: _comparable("" if row[i] is None else str(row[i])),
            reverse=bool(order.get("desc")),
        )
    limit = max(1, min(MAX_RESULT_ROWS, int(spec.get("limit") or 50)))
    return {
        "columns": out_headers,
        "rows": out_rows[:limit],
        "matched_rows": len(filtered),
        "result_rows": len(out_rows),
        "truncated": len(out_rows) > limit,
    }


def describe_table(headers: list[str], rows: list[list[str]]) -> dict[str, Any]:
    columns = []
    for index, name in enumerate(headers):
        values = [row[index] for row in rows if row[index].strip()]
        numeric = sum(1 for value in values if to_number(value) is not None)
        dated = sum(1 for value in values if to_date(value) is not None)
        kind = (
            "number"
            if values and numeric >= 0.8 * len(values)
            else ("date" if values and dated >= 0.8 * len(values) else "text")
        )
        columns.append({"name": name, "type": kind, "filled": len(values)})
    return {"columns": columns, "row_count": len(rows), "sample_rows": rows[:5]}
