from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath

import yaml  # type: ignore[import-untyped]

DEFAULT_DESKTOP_AGENT_ROOT = "D:/HR_Agent_Box"
DEFAULT_DESKTOP_CONFIG_FILE = "config/desktop_agent.yaml"

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[/\\]")
_DENIED_PARTS = {"$recycle.bin", "system volume information", "secrets", "chrome_profile"}
_DENIED_POSIX_ROOTS = {
    "bin",
    "boot",
    "dev",
    "etc",
    "library",
    "proc",
    "root",
    "sbin",
    "sys",
    "system",
    "usr",
}
_DENIED_WINDOWS_ROOTS = {
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "system volume information",
    "$recycle.bin",
}


def validate_sandbox_root(raw: str) -> str:
    if not isinstance(raw, str):
        raise ValueError("Đường dẫn sandbox phải là chuỗi.")
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Đường dẫn sandbox không được để trống.")
    if len(cleaned) > 500 or "\x00" in cleaned or "\n" in cleaned or "\r" in cleaned:
        raise ValueError("Đường dẫn sandbox chứa ký tự không hợp lệ hoặc quá dài.")

    is_windows = bool(_WINDOWS_DRIVE_RE.match(cleaned))
    is_posix = cleaned.startswith("/") and not cleaned.startswith("//")
    if not is_windows and not is_posix:
        raise ValueError(
            "Đường dẫn sandbox phải là đường dẫn tuyệt đối "
            "(ví dụ D:/HR_Agent_Box hoặc /tmp/hr-box)."
        )

    if is_windows:
        drive = cleaned[0].upper()
        rest = cleaned[2:].replace("\\", "/")
        segments = [seg for seg in rest.split("/") if seg]
        if not segments:
            raise ValueError("Không được chọn toàn bộ ổ đĩa làm sandbox; hãy chọn một thư mục con.")
        if any(seg in {".", ".."} for seg in segments):
            raise ValueError("Đường dẫn sandbox không được chứa '.' hoặc '..'.")
        if segments[0].casefold() in _DENIED_WINDOWS_ROOTS:
            raise ValueError("Không được chọn thư mục hệ thống làm sandbox.")
        if any(seg.casefold() in _DENIED_PARTS or seg.startswith(".") for seg in segments):
            raise ValueError("Đường dẫn sandbox chứa thư mục bị cấm.")
        parsed = PureWindowsPath(f"{drive}:/" + "/".join(segments))
        return parsed.as_posix()

    segments = [seg for seg in cleaned.split("/") if seg]
    if not segments:
        raise ValueError("Không được chọn thư mục gốc '/' làm sandbox; hãy chọn một thư mục con.")
    if any(seg in {".", ".."} for seg in segments):
        raise ValueError("Đường dẫn sandbox không được chứa '.' hoặc '..'.")
    if segments[0].casefold() in _DENIED_POSIX_ROOTS:
        raise ValueError("Không được chọn thư mục hệ thống làm sandbox.")
    if any(seg.casefold() in _DENIED_PARTS or seg.startswith(".") for seg in segments):
        raise ValueError("Đường dẫn sandbox chứa thư mục bị cấm.")
    return str(PurePosixPath("/" + "/".join(segments)))


def resolve_config_file(config_file: str | Path | None = None) -> Path:
    if config_file is not None:
        return Path(config_file)
    return Path(os.getenv("DESKTOP_AGENT_CONFIG_FILE", DEFAULT_DESKTOP_CONFIG_FILE))


def load_sandbox_root_str(config_file: str | Path | None = None) -> str:
    env_override = os.getenv("DESKTOP_AGENT_ROOT", "").strip()
    if env_override:
        return validate_sandbox_root(env_override)
    cfg_path = resolve_config_file(config_file)
    if cfg_path.is_file():
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        if isinstance(raw, dict):
            configured = raw.get("sandbox_root")
            if isinstance(configured, str) and configured.strip():
                return validate_sandbox_root(configured)
    return DEFAULT_DESKTOP_AGENT_ROOT


def save_sandbox_root(raw: str, config_file: str | Path | None = None) -> str:
    normalized = validate_sandbox_root(raw)
    cfg_path = resolve_config_file(config_file)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    current = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    config = current if isinstance(current, dict) else {}
    config["sandbox_root"] = normalized
    content = yaml.safe_dump(config, sort_keys=False, allow_unicode=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=cfg_path.parent,
        prefix=".desktop_agent.",
        suffix=".tmp",
        delete=False,
    ) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)
    tmp_path.replace(cfg_path)
    return normalized


def load_desktop_enabled(config_file: str | Path | None = None) -> bool:
    cfg_path = resolve_config_file(config_file)
    if not cfg_path.is_file():
        return True
    try:
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return True
    if not isinstance(raw, dict):
        return True
    return raw.get("desktop_enabled") is not False


def save_desktop_enabled(enabled: bool, config_file: str | Path | None = None) -> bool:
    cfg_path = resolve_config_file(config_file)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    current = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    config = current if isinstance(current, dict) else {}
    config["desktop_enabled"] = enabled
    content = yaml.safe_dump(config, sort_keys=False, allow_unicode=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=cfg_path.parent,
        prefix=".desktop_agent.",
        suffix=".tmp",
        delete=False,
    ) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)
    tmp_path.replace(cfg_path)
    return enabled
