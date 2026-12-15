from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from fastapi import HTTPException, UploadFile

from apps.desktop_agent import service


def _docx_bytes(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


@pytest.mark.asyncio
async def test_template_upload_extracts_placeholders_and_never_overwrites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = _docx_bytes("Họ tên: {{full_name}} · Mã: {{employee_code}}")
    root = tmp_path / "hrroot"
    monkeypatch.setattr(service, "_runtime_root", root)
    monkeypatch.setattr(service, "TOKEN", "test-token")
    uploaded = UploadFile(file=BytesIO(raw), filename="contract.docx")

    result = await service.upload_contract_template(uploaded, "test-token")

    stored = Path(result["path"])
    assert stored.read_bytes() == raw
    assert result["sha256"] == sha256(raw).hexdigest()
    assert result["placeholders"] == ["employee_code", "full_name"]
    with pytest.raises(HTTPException) as exc:
        await service.upload_contract_template(
            UploadFile(file=BytesIO(b"replacement"), filename="contract.docx"), "test-token"
        )
    assert exc.value.status_code == 409
    assert stored.read_bytes() == raw


@pytest.mark.asyncio
async def test_template_upload_rejects_docx_without_placeholders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "hrroot"
    monkeypatch.setattr(service, "_runtime_root", root)
    monkeypatch.setattr(service, "TOKEN", "test-token")

    with pytest.raises(HTTPException) as exc:
        await service.upload_contract_template(
            UploadFile(file=BytesIO(_docx_bytes("No placeholders")), filename="contract.docx"),
            "test-token",
        )
    assert exc.value.status_code == 422
    assert not (root / "HR_AI" / "templates" / "contracts" / "contract.docx").exists()


@pytest.mark.asyncio
async def test_docx_preview_fills_split_runs_without_writing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = Document()
    paragraph = document.add_paragraph()
    paragraph.add_run("Nhân viên: {{full_")
    paragraph.add_run("name}}")
    raw = BytesIO()
    document.save(raw)
    template_bytes = raw.getvalue()
    root = tmp_path / "hrroot"
    template = root / "HR_AI" / "templates" / "contracts" / "contract.docx"
    template.parent.mkdir(parents=True)
    template.write_bytes(template_bytes)
    monkeypatch.setattr(service, "_runtime_root", root)
    monkeypatch.setattr(service, "TOKEN", "test-token")

    result = await service.preview_docx_template(
        service.DocxPreviewRequest(
            template_path=str(template),
            replacements={"full_name": "Nguyễn An"},
            expected_template_sha256=sha256(template_bytes).hexdigest(),
        ),
        "test-token",
    )

    assert result["preview_text"] == "Nhân viên: Nguyễn An"
    assert result["sha256"] == sha256(template_bytes).hexdigest()
    assert template.read_bytes() == template_bytes
    assert list(template.parent.iterdir()) == [template]


@pytest.mark.asyncio
async def test_docx_preview_rejects_changed_template_and_missing_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = _docx_bytes("Nhân viên: {{full_name}}")
    root = tmp_path / "hrroot"
    template = root / "HR_AI" / "templates" / "contracts" / "contract.docx"
    template.parent.mkdir(parents=True)
    template.write_bytes(raw)
    monkeypatch.setattr(service, "_runtime_root", root)
    monkeypatch.setattr(service, "TOKEN", "test-token")

    with pytest.raises(HTTPException) as changed:
        await service.preview_docx_template(
            service.DocxPreviewRequest(
                template_path=str(template),
                replacements={"full_name": "Nguyễn An"},
                expected_template_sha256="0" * 64,
            ),
            "test-token",
        )
    assert changed.value.status_code == 409

    with pytest.raises(HTTPException) as missing:
        await service.preview_docx_template(
            service.DocxPreviewRequest(
                template_path=str(template),
                replacements={"other": "value"},
                expected_template_sha256=sha256(raw).hexdigest(),
            ),
            "test-token",
        )
    assert missing.value.status_code == 422
