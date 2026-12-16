"""OCR of scanned PDFs and images; runs only where Tesseract (with Vietnamese) and poppler exist."""

import importlib.util
import shutil
import subprocess
import unicodedata
from pathlib import Path

import pytest

from apps.desktop_agent import service


def _ocr_ready() -> bool:
    if not all(importlib.util.find_spec(m) for m in ("pytesseract", "pdf2image", "PIL")):
        return False
    if not shutil.which("tesseract") or not shutil.which("pdftoppm"):
        return False
    langs = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True).stdout
    return "vie" in langs.split()


pytestmark = pytest.mark.skipif(not _ocr_ready(), reason="needs tesseract (vie), poppler, OCR libs")

LINES = [
    "Xét đơn xin nghỉ phép của Bà Nguyễn Thị Thử Nghiệm,",
    "mã nhân viên NV-DEMO-02, Phòng Kiểm thử.",
    "Đồng ý cho nghỉ phép từ ngày 21/12/2026 đến hết ngày 23/12/2026.",
]


def _font(size: int):
    from PIL import ImageFont

    for candidate in (
        "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
        "C:/Windows/Fonts/times.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    ):
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    pytest.skip("no font with Vietnamese glyphs")


def _scan(path: Path) -> None:
    from PIL import Image, ImageDraw

    image = Image.new("L", (1700, 900), 255)
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(LINES):
        draw.text((120, 150 + index * 70), line, font=_font(34), fill=20)
    image.rotate(0.6, fillcolor=245).convert("RGB").save(path, resolution=200)


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


@pytest.mark.parametrize("name", ["scan.pdf", "scan.png"])
async def test_scanned_files_are_read_with_ocr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    root = tmp_path / "hrroot"
    workspace = root / "HR_AI" / "workspace"
    workspace.mkdir(parents=True)
    _scan(workspace / name)
    monkeypatch.setattr(service, "_runtime_root", root)
    monkeypatch.setattr(service, "TOKEN", "test-token")

    result = await service.read_office(
        service.OfficeReadRequest(path=f"HR_AI/workspace/{name}"), "test-token"
    )

    text = _normalized(result["content"])
    # The fields HR acts on must come through exactly.
    for expected in ("Nguyễn Thị Thử Nghiệm", "NV-DEMO-02", "21/12/2026", "23/12/2026"):
        assert expected in text
    if name.endswith(".pdf"):
        assert result["metadata"]["ocr_pages"] == 1
