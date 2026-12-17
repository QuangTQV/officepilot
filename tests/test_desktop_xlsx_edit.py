from pathlib import Path

import pytest
from fastapi import HTTPException
from openpyxl import Workbook, load_workbook

from apps.desktop_agent import service


@pytest.mark.asyncio
async def test_xlsx_edit_creates_copy_preserving_existing_formulas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "hrroot"
    workspace = root / "HR_AI" / "workspace"
    workspace.mkdir(parents=True)
    source = workspace / "source.xlsx"
    workbook = Workbook()
    workbook.active.title = "Roster"
    workbook["Roster"]["A1"] = "=SUM(B1:B2)"
    workbook["Roster"]["B1"] = 2
    workbook["Roster"]["B2"] = 3
    workbook.save(source)
    workbook.close()
    monkeypatch.setattr(service, "_runtime_root", root)
    monkeypatch.setattr(service, "TOKEN", "test-token")

    result = await service.edit_xlsx(
        service.XLSXEditRequest(
            source_path=str(source),
            output_name="edited.xlsx",
            edits=[{"sheet": "Roster", "cell": "C1", "value": "đã sửa"}],
        ),
        "test-token",
    )

    edited = load_workbook(result["path"], data_only=False)
    original = load_workbook(source, data_only=False)
    assert edited["Roster"]["A1"].value == "=SUM(B1:B2)"
    assert edited["Roster"]["C1"].value == "đã sửa"
    assert original["Roster"]["C1"].value is None
    edited.close()
    original.close()


@pytest.mark.asyncio
async def test_xlsx_edit_rejects_formula_injection_and_repeated_cells(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "hrroot"
    workspace = root / "HR_AI" / "workspace"
    workspace.mkdir(parents=True)
    source = workspace / "source.xlsx"
    Workbook().save(source)
    monkeypatch.setattr(service, "_runtime_root", root)
    monkeypatch.setattr(service, "TOKEN", "test-token")

    for edits in (
        [{"sheet": "Sheet", "cell": "A1", "value": '=HYPERLINK("https://example.test")'}],
        [
            {"sheet": "Sheet", "cell": "A1", "value": "first"},
            {"sheet": "Sheet", "cell": "a1", "value": "second"},
        ],
    ):
        with pytest.raises(HTTPException) as exc:
            await service.edit_xlsx(
                service.XLSXEditRequest(
                    source_path=str(source), output_name="edited.xlsx", edits=edits
                ),
                "test-token",
            )
        assert exc.value.status_code == 422
        assert not (workspace / "edited.xlsx").exists()
