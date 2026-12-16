"""OCR options for the Desktop Agent, editable from the Dashboard.

Values live in the Desktop Agent config file on the HR machine, falling back to
environment variables and defaults. Paths to executables (``TESSERACT_CMD``,
``POPPLER_PATH``) and the model folder (``OCR_MODELS_DIR``) stay environment-only:
the Dashboard can only pick a model set by name from the folders found there.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, Field, field_validator

from apps.desktop_agent.config import resolve_config_file

CONFIG_KEY = "ocr"
DEFAULT_LANGUAGES = "vie+eng"
DEFAULT_MODELS_DIR = "config/ocr_models"
SYSTEM_MODEL = "system"
# Tesseract page segmentation modes that make sense for HR documents.
PAGE_MODES = {
    3: "Tự nhận bố cục (mặc định)",
    4: "Một cột, nhiều dòng",
    6: "Một khối văn bản đồng nhất",
    11: "Chữ rời rạc (biểu mẫu, bảng)",
}
_LANGUAGE_RE = re.compile(r"^[a-z][a-z_]{1,15}$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


class OcrSettingsUpdate(BaseModel):
    enabled: bool = True
    languages: list[str] = Field(default_factory=lambda: ["vie", "eng"], min_length=1, max_length=5)
    model: str = Field(default=SYSTEM_MODEL, max_length=40)
    dpi: int = Field(default=150, ge=100, le=400)
    max_pages: int = Field(default=20, ge=1, le=50)
    page_mode: int = 3

    @field_validator("languages")
    @classmethod
    def _languages(cls, value: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(item.strip().casefold() for item in value))
        if any(not _LANGUAGE_RE.fullmatch(item) for item in cleaned):
            raise ValueError("Mã ngôn ngữ OCR không hợp lệ")
        return cleaned

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        if value != SYSTEM_MODEL and not _MODEL_RE.fullmatch(value):
            raise ValueError("Tên bộ model OCR không hợp lệ")
        return value

    @field_validator("page_mode")
    @classmethod
    def _page_mode(cls, value: int) -> int:
        if value not in PAGE_MODES:
            raise ValueError("Chế độ bố cục trang không được hỗ trợ")
        return value


@dataclass(frozen=True, slots=True)
class OcrSettings:
    enabled: bool
    languages: list[str]
    model: str
    dpi: int
    max_pages: int
    page_mode: int
    source: str

    @property
    def lang(self) -> str:
        return "+".join(self.languages)


def models_dir() -> Path:
    return Path(os.getenv("OCR_MODELS_DIR", DEFAULT_MODELS_DIR)).resolve()


def available_models() -> dict[str, list[str]]:
    """Model sets found under the models folder: folder name -> languages it has."""
    root = models_dir()
    found: dict[str, list[str]] = {}
    if not root.is_dir():
        return found
    for child in sorted(root.iterdir()):
        if child.is_dir() and _MODEL_RE.fullmatch(child.name):
            languages = sorted(path.stem for path in child.glob("*.traineddata"))
            if languages:
                found[child.name] = languages
    return found


def tessdata_dir(model: str) -> Path | None:
    """The folder to pass to Tesseract, or None for its built-in models."""
    if model == SYSTEM_MODEL:
        return None
    if not _MODEL_RE.fullmatch(model):
        raise ValueError("Tên bộ model OCR không hợp lệ")
    folder = (models_dir() / model).resolve()
    if folder.parent != models_dir() or not folder.is_dir():
        raise ValueError("Không tìm thấy bộ model OCR đã chọn")
    return folder


def system_languages() -> list[str]:
    command = os.getenv("TESSERACT_CMD", "").strip() or shutil.which("tesseract")
    if not command:
        return []
    try:
        output = subprocess.run(
            [command, "--list-langs"], capture_output=True, text=True, timeout=10, check=False
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return sorted(line.strip() for line in output.splitlines()[1:] if line.strip())


def engine_status() -> dict[str, bool]:
    tesseract = os.getenv("TESSERACT_CMD", "").strip()
    poppler = os.getenv("POPPLER_PATH", "").strip()
    return {
        "tesseract": bool(Path(tesseract).is_file() if tesseract else shutil.which("tesseract")),
        "poppler": bool(
            (Path(poppler) / "pdftoppm").exists() or (Path(poppler) / "pdftoppm.exe").exists()
            if poppler
            else shutil.which("pdftoppm")
        ),
    }


def _read_config() -> dict[str, Any]:
    path = resolve_config_file()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, yaml.YAMLError):
        raw = {}
    return raw if isinstance(raw, dict) else {}


def load_ocr_settings() -> OcrSettings:
    stored = _read_config().get(CONFIG_KEY)
    if isinstance(stored, dict):
        try:
            update = OcrSettingsUpdate(**stored)
            return OcrSettings(**update.model_dump(), source="file")
        except ValueError:
            pass  # A hand-edited invalid file falls back to the environment.
    env_languages = os.getenv("OCR_LANGUAGES", DEFAULT_LANGUAGES)
    update = OcrSettingsUpdate(languages=[item for item in env_languages.split("+") if item])
    return OcrSettings(**update.model_dump(), source="environment")


def save_ocr_settings(update: OcrSettingsUpdate) -> OcrSettings:
    if update.model != SYSTEM_MODEL:
        installed = available_models().get(update.model)
        if installed is None:
            raise ValueError("Không tìm thấy bộ model OCR đã chọn")
        missing = [lang for lang in update.languages if lang not in installed]
        if missing:
            raise ValueError(f"Bộ model '{update.model}' thiếu ngôn ngữ: {', '.join(missing)}")
    path = resolve_config_file()
    config = _read_config()
    config[CONFIG_KEY] = update.model_dump()
    path.parent.mkdir(parents=True, exist_ok=True)
    content = yaml.safe_dump(config, sort_keys=False, allow_unicode=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".ocr.", suffix=".tmp", delete=False
    ) as stream:
        stream.write(content)
        temporary = Path(stream.name)
    temporary.replace(path)
    return OcrSettings(**update.model_dump(), source="file")


def tesseract_options(settings: OcrSettings) -> dict[str, str]:
    """Keyword arguments for ``pytesseract.image_to_string``."""
    config = f"--psm {settings.page_mode}"
    folder = tessdata_dir(settings.model)
    if folder is not None:
        config += f' --tessdata-dir "{folder}"'
    return {"lang": settings.lang, "config": config}


def describe(settings: OcrSettings) -> dict[str, Any]:
    data = asdict(settings)
    data.update(
        {
            "available_models": available_models(),
            "system_languages": system_languages(),
            "page_modes": {str(key): label for key, label in PAGE_MODES.items()},
            "engine": engine_status(),
        }
    )
    return data
