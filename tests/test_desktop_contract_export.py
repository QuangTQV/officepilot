import hashlib
import os
import stat
import sys
from pathlib import Path

import pytest
from docx import Document
from fastapi import HTTPException

from apps.desktop_agent import service

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="uses a POSIX shell converter")

# Stands in for LibreOffice: writes <name>.pdf into --outdir, or fails when told to.
FAKE_SOFFICE = """#!/bin/sh
[ -n "$FAKE_SOFFICE_FAIL" ] && exit 1
while [ $# -gt 0 ]; do
  case "$1" in
    --outdir) OUT="$2"; shift 2 ;;
    --*|pdf) shift ;;
    *) SRC="$1"; shift ;;
  esac
done
printf '%%PDF-1.4 fake' > "$OUT/$(basename "$SRC" .docx).pdf"
"""


def _setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    root = tmp_path / "hrroot"
    templates = root / "HR_AI" / "templates" / "contracts"
    templates.mkdir(parents=True)
    template = templates / "mau.docx"
    document = Document()
    document.add_paragraph("Bên B: {{ho_ten}}")
    document.save(template)
    converter = tmp_path / "soffice"
    converter.write_text(FAKE_SOFFICE)
    converter.chmod(converter.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(service, "_runtime_root", root)
    monkeypatch.setattr(service, "TOKEN", "test-token")
    monkeypatch.setenv("LIBREOFFICE_PATH", str(converter))
    return root, hashlib.sha256(template.read_bytes()).hexdigest()


def _request(sha: str) -> service.DocxFillRequest:
    return service.DocxFillRequest(
        template_path="HR_AI/templates/contracts/mau.docx",
        output_name="hop_dong.docx",
        replacements={"ho_ten": "Nguyễn Văn Demo"},
        expected_template_sha256=sha,
    )


async def test_docx_fill_exports_pdf_and_leaves_no_temporary_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, sha = _setup(tmp_path, monkeypatch)

    result = await service.fill_docx_template(_request(sha), "test-token")

    contracts = root / "HR_AI" / "contracts"
    assert Path(result["path"]).is_file()
    assert Path(result["pdf_path"]).read_bytes().startswith(b"%PDF")
    assert "Nguyễn Văn Demo" in "\n".join(p.text for p in Document(result["path"]).paragraphs)
    assert sorted(p.name for p in contracts.iterdir()) == ["hop_dong.docx", "hop_dong.pdf"]


async def test_docx_fill_removes_the_docx_when_conversion_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, sha = _setup(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_SOFFICE_FAIL", "1")

    with pytest.raises(HTTPException) as caught:
        await service.fill_docx_template(_request(sha), "test-token")

    assert caught.value.status_code == 502
    assert os.listdir(root / "HR_AI" / "contracts") == []
