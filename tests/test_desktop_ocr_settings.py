import sys
import types
from pathlib import Path

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from pypdf import PdfWriter

from apps.desktop_agent import ocr_settings, service
from apps.desktop_agent.ocr_settings import OcrSettingsUpdate


@pytest.fixture
def agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "hrroot"
    (root / "HR_AI" / "workspace").mkdir(parents=True)
    models = tmp_path / "ocr_models"
    monkeypatch.setenv("DESKTOP_AGENT_CONFIG_FILE", str(tmp_path / "desktop.yaml"))
    monkeypatch.setenv("OCR_MODELS_DIR", str(models))
    monkeypatch.delenv("OCR_LANGUAGES", raising=False)
    monkeypatch.setattr(service, "_runtime_root", root)
    monkeypatch.setattr(service, "TOKEN", "test-token")
    return root, models


@pytest.fixture
def fake_ocr(monkeypatch: pytest.MonkeyPatch):
    calls: list[dict] = []
    tesseract = types.ModuleType("pytesseract")
    tesseract.pytesseract = types.SimpleNamespace(tesseract_cmd="tesseract")

    def image_to_string(_image, **kwargs):
        calls.append({"kind": "ocr", **kwargs})
        return "Nội dung OCR"

    tesseract.image_to_string = image_to_string
    pdf2image = types.ModuleType("pdf2image")

    def convert_from_path(_path, **kwargs):
        calls.append({"kind": "render", **kwargs})
        return ["page-image"]

    pdf2image.convert_from_path = convert_from_path
    monkeypatch.setitem(sys.modules, "pytesseract", tesseract)
    monkeypatch.setitem(sys.modules, "pdf2image", pdf2image)
    return calls


def _scanned_pdf(path: Path, pages: int) -> None:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    with open(path, "wb") as stream:
        writer.write(stream)


def _model_set(models: Path, name: str, languages: list[str]) -> None:
    folder = models / name
    folder.mkdir(parents=True)
    for language in languages:
        (folder / f"{language}.traineddata").write_bytes(b"model")


# --- validation --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "values",
    [
        {"languages": ["vie;rm"]},
        {"languages": []},
        {"model": "../etc"},
        {"model": "best/../../x"},
        {"dpi": 50},
        {"dpi": 900},
        {"max_pages": 0},
        {"page_mode": 13},
    ],
)
def test_invalid_settings_are_rejected(values: dict) -> None:
    with pytest.raises(ValidationError):
        OcrSettingsUpdate(**values)


def test_languages_are_normalized_and_deduplicated() -> None:
    assert OcrSettingsUpdate(languages=["VIE", " eng", "vie"]).languages == ["vie", "eng"]


# --- storage -----------------------------------------------------------------------------


def test_defaults_follow_the_environment_until_saved(agent, monkeypatch):
    monkeypatch.setenv("OCR_LANGUAGES", "vie")
    loaded = ocr_settings.load_ocr_settings()
    assert loaded.source == "environment" and loaded.languages == ["vie"] and loaded.dpi == 150

    ocr_settings.save_ocr_settings(OcrSettingsUpdate(dpi=300, page_mode=6, max_pages=5))
    loaded = ocr_settings.load_ocr_settings()
    assert (loaded.source, loaded.dpi, loaded.page_mode, loaded.max_pages) == ("file", 300, 6, 5)


def test_a_broken_config_file_falls_back_to_defaults(agent, tmp_path):
    (tmp_path / "desktop.yaml").write_text("ocr: {dpi: 5000, languages: ['x;y']}\n")
    assert ocr_settings.load_ocr_settings().source == "environment"


def test_saving_keeps_other_agent_settings(agent, tmp_path):
    (tmp_path / "desktop.yaml").write_text("browser_allowed_domains: [hr.example.vn]\n")
    ocr_settings.save_ocr_settings(OcrSettingsUpdate())
    assert "hr.example.vn" in (tmp_path / "desktop.yaml").read_text()


# --- model sets --------------------------------------------------------------------------


def test_model_sets_are_listed_and_must_have_every_language(agent):
    _, models = agent
    _model_set(models, "best", ["vie", "eng"])
    _model_set(models, "fast", ["eng"])
    (models / "empty").mkdir()
    assert ocr_settings.available_models() == {"best": ["eng", "vie"], "fast": ["eng"]}

    saved = ocr_settings.save_ocr_settings(OcrSettingsUpdate(model="best"))
    assert saved.model == "best"
    with pytest.raises(ValueError, match="thiếu ngôn ngữ: vie"):
        ocr_settings.save_ocr_settings(OcrSettingsUpdate(model="fast"))
    with pytest.raises(ValueError, match="Không tìm thấy"):
        ocr_settings.save_ocr_settings(OcrSettingsUpdate(model="missing"))


def test_tesseract_options_point_at_the_chosen_model_set(agent):
    _, models = agent
    _model_set(models, "best", ["vie", "eng"])
    saved = ocr_settings.save_ocr_settings(OcrSettingsUpdate(model="best", page_mode=4))
    options = ocr_settings.tesseract_options(saved)
    assert options["lang"] == "vie+eng"
    assert "--psm 4" in options["config"]
    assert str((models / "best").resolve()) in options["config"]
    system = ocr_settings.tesseract_options(
        ocr_settings.OcrSettings(**OcrSettingsUpdate().model_dump(), source="file")
    )
    assert "--tessdata-dir" not in system["config"]


# --- reading files -----------------------------------------------------------------------


async def test_scanned_pages_use_the_saved_dpi_mode_and_page_limit(agent, fake_ocr):
    root, _ = agent
    _scanned_pdf(root / "HR_AI" / "workspace" / "scan.pdf", pages=3)
    ocr_settings.save_ocr_settings(OcrSettingsUpdate(dpi=300, page_mode=6, max_pages=2))

    result = await service.read_office(
        service.OfficeReadRequest(path="HR_AI/workspace/scan.pdf"), "test-token"
    )

    renders = [call for call in fake_ocr if call["kind"] == "render"]
    ocr_calls = [call for call in fake_ocr if call["kind"] == "ocr"]
    assert [call["dpi"] for call in renders] == [300, 300]
    assert all("--psm 6" in call["config"] for call in ocr_calls)
    assert result["metadata"]["ocr_pages"] == 2
    assert result["metadata"]["ocr_skipped_pages"] == 1
    assert result["metadata"]["ocr_skipped_reason"] == "page_limit"


async def test_disabled_ocr_skips_scans_and_refuses_images(agent, fake_ocr):
    root, _ = agent
    workspace = root / "HR_AI" / "workspace"
    _scanned_pdf(workspace / "scan.pdf", pages=1)
    (workspace / "scan.png").write_bytes(b"not used")
    ocr_settings.save_ocr_settings(OcrSettingsUpdate(enabled=False))

    result = await service.read_office(
        service.OfficeReadRequest(path="HR_AI/workspace/scan.pdf"), "test-token"
    )
    assert fake_ocr == []
    assert result["metadata"]["ocr_skipped_reason"] == "disabled"
    with pytest.raises(HTTPException) as refused:
        await service.read_office(
            service.OfficeReadRequest(path="HR_AI/workspace/scan.png"), "test-token"
        )
    assert refused.value.status_code == 422


# --- Core proxy (/api/v1/desktop/config/ocr) -------------------------------------------------


def _core_proxy_to_agent(monkeypatch, tmp_path, token: str = "proxy-token"):
    import types as _types

    import httpx
    from pydantic import SecretStr

    from apps.core.app.api import desktop as core_desktop

    monkeypatch.setenv("DESKTOP_AGENT_CONFIG_FILE", str(tmp_path / "agent.yaml"))
    monkeypatch.setenv("DESKTOP_AGENT_TOKEN", token)
    monkeypatch.setattr(service, "TOKEN", token, raising=False)
    monkeypatch.setattr(
        core_desktop,
        "get_settings",
        lambda: _types.SimpleNamespace(
            desktop_agent_token=SecretStr(token), desktop_agent_url="http://agent.test"
        ),
    )
    real_client = httpx.AsyncClient

    def _client(**kwargs):
        kwargs.pop("transport", None)
        return real_client(transport=httpx.ASGITransport(app=service.app), **kwargs)

    monkeypatch.setattr(core_desktop.httpx, "AsyncClient", _client)
    return core_desktop


def test_core_proxy_saves_settings_and_passes_validation_errors(monkeypatch, tmp_path) -> None:
    import asyncio

    from fastapi import HTTPException

    core_desktop = _core_proxy_to_agent(monkeypatch, tmp_path)
    saved = asyncio.run(
        core_desktop._desktop_config_request(
            "PUT", "/config/ocr", {"languages": ["vie"], "dpi": 200, "max_pages": 5}
        )
    )
    assert saved["dpi"] == 200 and saved["languages"] == ["vie"] and saved["source"] == "file"

    with pytest.raises(HTTPException) as missing:
        asyncio.run(
            core_desktop._desktop_config_request(
                "PUT", "/config/ocr", {"languages": ["vie"], "model": "khong-co"}
            )
        )
    assert missing.value.status_code == 422
    assert "model OCR" in missing.value.detail


def test_core_proxy_requires_configured_token(monkeypatch) -> None:
    import asyncio
    import types as _types

    from fastapi import HTTPException
    from pydantic import SecretStr

    from apps.core.app.api import desktop as core_desktop

    monkeypatch.setattr(
        core_desktop,
        "get_settings",
        lambda: _types.SimpleNamespace(
            desktop_agent_token=SecretStr(""), desktop_agent_url="http://agent.test"
        ),
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(core_desktop._desktop_config_request("GET", "/config/ocr"))
    assert exc.value.status_code == 503


def test_core_ocr_config_rejects_out_of_range_values() -> None:
    from pydantic import ValidationError

    from apps.core.app.api.desktop import OcrConfig

    with pytest.raises(ValidationError):
        OcrConfig(languages=["vie"], dpi=1200)
    with pytest.raises(ValidationError):
        OcrConfig(languages=["vie"], page_mode=13)
    with pytest.raises(ValidationError):
        OcrConfig(languages=[])
