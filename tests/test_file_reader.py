"""Reading chat files and answering table questions without running code."""

import io
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

import packages.file_reader as fr


def _xlsx(rows: list[list[object]], title: str = "NhanSu") -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


ROWS = [
    ["Mã NV", "Họ tên", "Phòng ban", "Lương", "Ngày vào"],
    ["NV01", "Nguyễn Văn A", "Kế toán", 15000000, "01/03/2024"],
    ["NV02", "Trần Thị B", "Kế toán", 18000000, "15/06/2025"],
    ["NV03", "Lê Văn C", "Kinh doanh", 22000000, "10/01/2023"],
    ["NV04", "Phạm D", "Kinh doanh", "", "20/11/2026"],
]


def test_kinds_and_limits():
    assert fr.kind_of("Bao cao.XLSX") == "xlsx"
    assert fr.kind_of("anh.jpeg") == "jpg"
    with pytest.raises(fr.FileReadError):
        fr.kind_of("virus.exe")
    with pytest.raises(fr.FileReadError):
        fr.extract(b"x" * (fr.MAX_BYTES + 1), "a.txt")


def test_text_csv_and_xlsx_are_extracted():
    assert "xin chào" in fr.extract("xin chào".encode(), "a.txt").text
    csv_file = fr.extract("Tên;Tuổi\nAn;30\n".encode("utf-8-sig"), "a.csv")
    assert csv_file.text.splitlines()[1] == "An | 30" and csv_file.meta == {"rows": 2}
    book = fr.extract(_xlsx(ROWS), "ns.xlsx")
    assert "[Sheet: NhanSu]" in book.text and "Nguyễn Văn A" in book.text
    assert book.meta["sheets"] == {"NhanSu": 5}


def test_vietnamese_numbers():
    assert fr.to_number("15.000.000") == 15_000_000
    assert fr.to_number("1,5") == 1.5
    assert fr.to_number("1,234.5") == 1234.5
    assert fr.to_number("12%") == 12
    assert fr.to_number("20/11/2026") is None
    assert fr.to_number("NV01") is None


def test_query_filters_groups_and_sorts_whole_table():
    _, headers, rows = fr.load_table(_xlsx(ROWS), "ns.xlsx")
    by_department = fr.query_table(
        headers,
        rows,
        {
            "group_by": ["phong ban"],  # accents and case do not matter
            "aggregates": [
                {"op": "count", "as": "Số người"},
                {"op": "sum", "column": "Lương", "as": "Tổng lương"},
            ],
            "sort": [{"column": "Tổng lương", "desc": True}],
        },
    )
    assert by_department["columns"] == ["Phòng ban", "Số người", "Tổng lương"]
    assert by_department["rows"] == [["Kế toán", 2, 33_000_000], ["Kinh doanh", 2, 22_000_000]]

    recent = fr.query_table(
        headers,
        rows,
        {
            "filters": [{"column": "Ngày vào", "op": "gte", "value": "01/01/2025"}],
            "columns": ["Họ tên"],
            "sort": [{"column": "Họ tên"}],
        },
    )
    assert recent["rows"] == [["Phạm D"], ["Trần Thị B"]] and recent["matched_rows"] == 2

    missing = fr.query_table(headers, rows, {"filters": [{"column": "Lương", "op": "empty"}]})
    assert missing["matched_rows"] == 1
    with pytest.raises(fr.FileReadError):
        fr.query_table(headers, rows, {"filters": [{"column": "Không có", "op": "eq"}]})


def test_describe_reports_types_and_sample():
    _, headers, rows = fr.load_table(_xlsx(ROWS), "ns.xlsx")
    summary = fr.describe_table(headers, rows)
    types = {column["name"]: column["type"] for column in summary["columns"]}
    assert types == {
        "Mã NV": "text",
        "Họ tên": "text",
        "Phòng ban": "text",
        "Lương": "number",
        "Ngày vào": "date",
    }
    assert summary["row_count"] == 4 and len(summary["sample_rows"]) == 4


def test_unknown_sheet_lists_the_real_ones():
    with pytest.raises(fr.FileReadError, match="NhanSu"):
        fr.load_table(_xlsx(ROWS), "ns.xlsx", sheet="Khác")


def test_xlsx_header_row_is_inferred_after_titles_and_blank_rows():
    workbook = _xlsx(
        [
            ["Operational work list"],
            [],
            ["ID", "Task", "Cadence"],
            [1, "Review requests", "Weekly"],
            [2, "Prepare report", "Monthly"],
            [3, "Check inbox", "Weekly"],
        ]
    )
    _, headers, rows = fr.load_table(workbook, "tasks.xlsx")
    result = fr.query_table(
        headers,
        rows,
        {"group_by": ["Cadence"], "aggregates": [{"op": "count", "as": "Rows"}]},
    )
    assert headers == ["ID", "Task", "Cadence"]
    assert result["rows"] == [["Weekly", 2], ["Monthly", 1]]
    assert fr.infer_header_row(fr._xlsx_sheets(workbook, 50, preserve_empty=True)["NhanSu"]) == 3


def test_workbook_inspection_distinguishes_reference_sheet_and_structured_table():
    from openpyxl import Workbook

    book = Workbook()
    glossary = book.active
    glossary.title = "Reference"
    glossary.append(["Attendance codes"])
    glossary.append(["P", "Present"])
    glossary.append(["L", "Leave"])
    table = book.create_sheet("Export_2026")
    table.append(["Export generated 2026-12-01"])
    table.append([])
    table.append(["Employee", "Work date", "Code"])
    table.append(["E-01", "2026-12-01", "P"])
    table.append(["E-01", "2026-12-02", "L"])
    raw = io.BytesIO()
    book.save(raw)

    inspected = fr.inspect_tables(raw.getvalue(), "attendance.xlsx")

    assert [item["suggested_role"] for item in inspected] == ["reference", "table"]
    assert inspected[1]["header_row"] == 3
    assert inspected[1]["columns"] == ["Employee", "Work date", "Code"]
    assert inspected[1]["row_count"] == 2


def test_header_inference_refuses_unstructured_notes():
    workbook = _xlsx([["Notes"], ["A paragraph"], ["Another paragraph"], ["More notes"]])
    with pytest.raises(fr.FileReadError, match="dòng tiêu đề"):
        fr.load_table(workbook, "notes.xlsx")


def test_zip_extracts_supported_documents_with_source_paths():
    archive = _zip(
        {
            "wiki/leave-policy.md": "# Quy định nghỉ phép\nRequest leave through HR.",
            "wiki/workflow.txt": "Monthly export and review.",
            "assets/logo.png": b"ignored image bytes",
            "nested/archive.zip": b"ignored nested archive",
        }
    )
    result = fr.extract(archive, "knowledge.zip")
    assert result.kind == "zip"
    assert "[Archive file: wiki/leave-policy.md | type=md]" in result.text
    assert "[Archive file: wiki/workflow.txt | type=txt]" in result.text
    assert result.meta["archive"] is True
    assert len(result.meta["included_files"]) == 2
    assert result.meta["skipped_formats"] == {"png": 1, "zip": 1}
    matches = fr.search_text(result.text, "nghi phep")
    assert matches[0]["source"] == "wiki/leave-policy.md"


def test_zip_rejects_traversal_and_caps_file_count(monkeypatch: pytest.MonkeyPatch):
    traversal = _zip({"../outside.md": b"unsafe"})
    with pytest.raises(fr.FileReadError, match="không an toàn"):
        fr.extract(traversal, "source.zip")

    monkeypatch.setattr(fr, "MAX_ARCHIVE_FILES", 1)
    oversized = _zip({"a.md": b"one", "b.md": b"two"})
    with pytest.raises(fr.FileReadError, match="file"):
        fr.extract(oversized, "source.zip")
