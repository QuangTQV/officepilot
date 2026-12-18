"""Regressions found by running multi-step desktop tasks through the real bot."""

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from openpyxl import Workbook

from apps.agent_runtime import action_tools, hr_tools
from apps.core.app.services import desktop_client
from apps.desktop_agent import service
from apps.workers.queue_worker import (
    confirmation_note,
    print_key,
    senders_wording,
    with_confirmation_code,
    with_senders_wording,
    without_internal_paths,
)


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "hrroot"
    (root / "HR_AI" / "workspace" / "demo").mkdir(parents=True)
    monkeypatch.setattr(service, "_runtime_root", root)
    monkeypatch.setattr(service, "TOKEN", "test-token")
    return root


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.4 test")
    return path


def test_file_names_fold_accents_case_and_separators():
    assert service.fold_name("Hợp Đồng_DEMO-02.pdf") == "hop dong demo 02 pdf"
    assert service.fold_name("*.pdf") == "pdf"


async def test_search_finds_unaccented_names_from_accented_words(root: Path):
    demo = root / "HR_AI" / "workspace" / "demo"
    _touch(demo / "hop_dong_DEMO-02.pdf")
    _touch(demo / "phu_luc_DEMO-02.pdf")
    _touch(demo / "thong_bao_tet_scan.pdf")

    found = await service.search_files(
        service.SearchRequest(query="hợp đồng DEMO-02"), "test-token"
    )
    assert [Path(r["path"]).name for r in found["results"]] == ["hop_dong_DEMO-02.pdf"]

    every_pdf = await service.search_files(service.SearchRequest(query="*.pdf"), "test-token")
    assert len(every_pdf["results"]) == 3

    # Not every word matches: the closest files are offered instead of nothing.
    near = await service.search_files(
        service.SearchRequest(query="thông báo Tết nghỉ lễ"), "test-token"
    )
    assert near["results"] == []
    assert Path(near["similar_files"][0]).name == "thong_bao_tet_scan.pdf"


async def test_missing_files_are_not_found_rather_than_refused(root: Path):
    missing = str(root / "HR_AI" / "workspace" / "demo" / "khong_co.xlsx")
    for call, request in (
        (service.read_file, service.ReadRequest(path=missing)),
        (service.read_office, service.OfficeReadRequest(path=missing)),
    ):
        with pytest.raises(HTTPException) as exc:
            await call(request, "test-token")
        assert exc.value.status_code == 404


async def test_spreadsheet_text_carries_row_numbers_and_columns(root: Path):
    source = root / "HR_AI" / "workspace" / "demo" / "cham_cong.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "T12"
    sheet.append(["Mã NV", "Họ tên", "Số lần", "Ghi chú"])
    sheet.append(["DEMO-01", "Trần Thị Mẫu", 2, None])
    sheet.append(["DEMO-02", "Lê Văn Thử", 6, None])
    workbook.save(source)

    result = await service.read_office(service.OfficeReadRequest(path=str(source)), "test-token")
    lines = result["content"].splitlines()
    assert "Dòng 1: A=Mã NV | B=Họ tên | C=Số lần | D=Ghi chú" in lines
    # Empty cells are skipped, yet the remaining cells keep their real column letters.
    assert "Dòng 3: A=DEMO-02 | B=Lê Văn Thử | C=6" in lines


def test_file_tool_errors_say_what_to_do_next():
    assert "fs_search" in hr_tools._file_tool_error("office_read", 404)
    assert "office_read" in hr_tools._file_tool_error("fs_read", 400)
    assert "bị chặn" in hr_tools._file_tool_error("fs_read", 403)


async def test_cell_edits_name_the_row_and_current_value(monkeypatch: pytest.MonkeyPatch):
    content = (
        "Mỗi dòng ghi số dòng Excel…\n[Sheet: T12]\n"
        "Dòng 1: A=Mã NV | B=Họ tên | F=Ghi chú\n"
        "Dòng 2: A=DEMO-01 | B=Trần Thị Mẫu\n"
        "Dòng 3: A=DEMO-02 | B=Lê Văn Thử | F=Đã nhắc"
    )

    async def call(endpoint, body=None, *, timeout=60):
        assert endpoint == "/office/read"
        return {"content": content}

    monkeypatch.setattr(desktop_client, "desktop_call", call)
    sheets = await action_tools._spreadsheet_rows("D:/HR_AI/workspace/a.xlsx")
    assert sheets is not None
    edit = {"sheet": "T12", "cell": "F2", "value": "Nhắc nhở lần 1"}
    assert action_tools._describe_cell_edit(edit, sheets) == (
        "T12!F2 (dòng 2: DEMO-01 · Trần Thị Mẫu; hiện đang trống) → Nhắc nhở lần 1"
    )
    edit = {"sheet": "T12", "cell": "F3", "value": None}
    assert action_tools._describe_cell_edit(edit, sheets) == (
        "T12!F3 (dòng 3: DEMO-02 · Lê Văn Thử; hiện: Đã nhắc) → (xóa trống)"
    )

    wrong_sheet = await action_tools._edit_spreadsheet(
        None,
        None,
        {
            "source_path": "D:/HR_AI/workspace/a.xlsx",
            "output_name": "b.xlsx",
            "edits": [{"sheet": "Sheet1", "cell": "A1", "value": 1}],
        },
        None,
        None,
    )
    assert "Sheet1" in wrong_sheet["error"] and wrong_sheet["sheets"] == ["T12"]


def test_unreadable_workbooks_still_describe_the_cell():
    edit = {"sheet": "S", "cell": "B2", "value": "x"}
    assert action_tools._describe_cell_edit(edit, None) == "S!B2 → x"


def test_the_draft_summary_and_code_always_reach_the_user():
    note = confirmation_note(
        {"summary": "Sửa 1 ô: T12!F3 (dòng 3: DEMO-02)", "confirm_command": "/confirm ABCD2345"}
    )
    notes = {"ABCD2345": note}

    forgot = with_confirmation_code("Em đã soạn lệnh sửa.", ["ABCD2345"], notes)
    assert "🔐 Việc cần xác nhận: Sửa 1 ô: T12!F3 (dòng 3: DEMO-02)" in forgot
    assert "`/confirm ABCD2345`" in forgot

    shown = with_confirmation_code("Xác nhận bằng /confirm ABCD2345 nhé.", ["ABCD2345"], notes)
    assert shown.count("ABCD2345") == 1 and "Việc cần xác nhận" in shown

    complete = "Sửa 1 ô: T12!F3 (dòng 3: DEMO-02). Gõ /confirm ABCD2345"
    assert with_confirmation_code(complete, ["ABCD2345"], notes) == complete
    assert with_confirmation_code("Không có gì.", [], notes) == "Không có gì."


def test_replies_show_file_names_not_machine_paths():
    reply = (
        "File: `/Users/hr/OfficePilot/hr_agent_sandbox/HR_AI/documents/NV_BB.pdf`, "
        r"bản Windows D:\HR_AI\documents\NV_BB.docx."
    )
    assert without_internal_paths(reply) == "File: `NV_BB.pdf`, bản Windows NV_BB.docx."
    untouched = "Xem https://example.com/Users/a và ngày 1/2/2026."
    assert without_internal_paths(untouched) == untouched


async def test_printing_a_drafted_word_file_prints_its_pdf(monkeypatch: pytest.MonkeyPatch):
    inspected = []

    async def call(endpoint, body=None, *, timeout=60):
        if endpoint == "/print/inspect":
            inspected.append(body["path"])
            return {"sha256": "b" * 64, "name": Path(body["path"]).name}
        return {"printers": []}

    monkeypatch.setattr(desktop_client, "desktop_call", call)
    result = await action_tools._print_document(
        None, None, {"path": "D:/HR_AI/documents/BB_v1.docx", "copies": 2}, None, None
    )
    assert inspected[-1] == "D:/HR_AI/documents/BB_v1.pdf"
    assert "chưa kết nối" in result["error"]


async def test_working_day_count_lists_counted_days_and_missing_holidays(
    monkeypatch: pytest.MonkeyPatch,
):
    async def calendar(_session):
        return {"working_days": [0, 1, 2, 3, 4], "holidays": ["2026-09-02"]}

    monkeypatch.setattr(action_tools, "get_leave_calendar_config", calendar)
    result = await action_tools._count_working_days(
        SimpleNamespace(), {"start_date": "2027-01-01", "end_date": "2027-01-03"}
    )
    assert result["working_days"] == 1.0
    assert result["counted"] == ["Thứ Sáu 01/01"]
    assert result["not_counted"] == ["Thứ Bảy 02/01", "Chủ Nhật 03/01"]
    assert result["holidays_missing_for_years"] == [2027]

    configured = await action_tools._count_working_days(
        SimpleNamespace(), {"start_date": "2026-09-01", "end_date": "2026-09-02"}
    )
    assert configured["not_counted"] == ["Thứ Tư 02/09 (ngày lễ)"]
    assert "holidays_missing_for_years" not in configured
    assert date(2026, 9, 2).weekday() == 2


ROSTER = (
    "[Sheet: T12]\n"
    "Dòng 1: A=Mã NV | B=Họ tên | D=Số lần đi muộn | F=Ghi chú\n"
    "Dòng 2: A=DEMO-01 | B=Trần Thị Mẫu | D=2\n"
    "Dòng 3: A=DEMO-02 | B=Lê Văn Thử | D=6\n"
    "Dòng 4: A=DEMO-03 | B=Phạm Minh Giả | D=1\n"
    "Dòng 5: A=DEMO-04 | B=Hoàng Anh Ví Dụ | D=4\n"
    "Dòng 7: A=DEMO-06 | B=Vũ Hải Mô Phỏng | D=3"
)


@pytest.fixture
def roster(monkeypatch: pytest.MonkeyPatch):
    async def call(endpoint, body=None, *, timeout=60):
        assert endpoint == "/office/read"
        return {"content": ROSTER}

    monkeypatch.setattr(desktop_client, "desktop_call", call)
    prepared = {}

    async def prepare(session, user, kind, payload, summary, note, platform, platform_user_id):
        prepared.update(payload=payload, summary=summary)
        return {"summary": summary, "confirm_command": "/confirm ABCD2345"}

    monkeypatch.setattr(action_tools, "_prepare_desktop", prepare)
    return prepared


async def _edit(edits):
    return await action_tools._edit_spreadsheet(
        None,
        None,
        {"source_path": "D:/HR_AI/workspace/a.xlsx", "output_name": "b.xlsx", "edits": edits},
        None,
        None,
    )


async def test_rows_are_chosen_by_a_condition_the_code_checks(roster):
    result = await _edit(
        [
            {
                "sheet": "T12",
                "column": "Ghi chú",
                "where": {"column": "D", "op": "gte", "value": 3},
                "value": "Cần nhắc nhở",
            }
        ]
    )
    assert "confirm_command" in result
    assert [e["cell"] for e in roster["payload"]["edits"]] == ["F3", "F5", "F7"]
    assert "F3 (dòng 3: DEMO-02 · Lê Văn Thử; hiện đang trống)" in roster["summary"]


async def test_one_person_is_found_by_their_code_not_a_counted_row(roster):
    await _edit(
        [
            {
                "sheet": "T12",
                "column": "F",
                "where": {"column": "Mã NV", "op": "eq", "value": "demo-02"},
                "value": "Nhắc nhở lần 1",
            }
        ]
    )
    assert roster["payload"]["edits"] == [
        {"sheet": "T12", "cell": "F3", "value": "Nhắc nhở lần 1"}
    ]


async def test_conditions_that_match_nothing_or_name_unknown_columns_are_refused(roster):
    over_nine = {"column": "D", "op": "gt", "value": 9}
    none = await _edit([{"sheet": "T12", "column": "F", "where": over_nine, "value": 1}])
    assert "Không có dòng" in none["error"]
    by_code = {"column": "A", "op": "eq", "value": "x"}
    unknown = await _edit([{"sheet": "T12", "column": "Lương", "where": by_code, "value": 1}])
    assert "Lương" in unknown["error"]
    neither = await _edit([{"sheet": "T12", "value": 1}])
    assert "where" in neither["error"]
    no_column = await _edit([{"sheet": "T12", "where": over_nine, "value": 1}])
    assert "Thiếu column" in no_column["error"]
    both = await _edit([{"sheet": "T12", "cell": "F2", "where": over_nine, "value": 1}])
    assert "không dùng cả hai" in both["error"]
    assert roster == {}


def test_values_keep_the_senders_spelling():
    message = 'Ghi "Cần nhắc nhở" vào cột Ghi chú của họ'
    assert senders_wording("Cần nhấc nhớ", message) == "Cần nhắc nhở"
    assert senders_wording("Cần nhắc nhở", message) == "Cần nhắc nhở"
    assert senders_wording("Đã xử lý", message) == "Đã xử lý"
    args = {"edits": [{"sheet": "S", "cell": "A1", "value": "cần nhắc nhở"}, {"value": 3}]}
    assert with_senders_wording(args, message)["edits"] == [
        {"sheet": "S", "cell": "A1", "value": "Cần nhắc nhở"},
        {"value": 3},
    ]


def test_a_document_is_the_same_print_job_as_docx_or_pdf():
    docx = {"path": "D:/HR_AI/documents/BB_v1.docx", "copies": 2}
    pdf = {"path": "D:/HR_AI/documents/BB_v1.PDF", "copies": 2}
    assert print_key(docx) == print_key(pdf)
    assert print_key(docx) != print_key({"path": "D:/HR_AI/documents/HD_v1.pdf"})
