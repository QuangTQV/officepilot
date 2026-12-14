import pytest
from fastapi import HTTPException

from apps.core.app.api.imports import _parse_csv, _validate_mapping


def test_import_mapping_renames_source_columns_and_drops_unmapped_data() -> None:
    raw = (
        "Mã nhân sự,Tên đầy đủ,Email thừa\n"
        "NV-1,Nguyễn An,an@example.test\n"
    ).encode()
    mapping = {"Mã nhân sự": "employee_code", "Tên đầy đủ": "full_name"}
    rows, errors = _parse_csv(raw, mapping)
    assert not errors
    assert rows == [{"employee_code": "NV-1", "full_name": "Nguyễn An"}]


def test_import_mapping_rejects_duplicate_destination_and_missing_required_fields() -> None:
    with pytest.raises(HTTPException):
        _validate_mapping({"Code": "employee_code", "Name": "employee_code"})
    with pytest.raises(HTTPException):
        _validate_mapping({"Code": "employee_code", "Other": "position"})


def test_import_mapping_rejects_source_header_not_in_snapshot() -> None:
    raw = b"Code,Name\nNV-1,Nguyen An\n"
    with pytest.raises(HTTPException, match="cột nguồn"):
        _parse_csv(raw, {"Missing Code": "employee_code", "Name": "full_name"})
