"""Local typed Desktop Agent API. No shell or arbitrary code execution endpoints."""

from __future__ import annotations

import hmac
import os
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

TOKEN = os.getenv("DESKTOP_AGENT_TOKEN", "")
ROOT = Path(os.getenv("DESKTOP_AGENT_ROOT", "D:/")).resolve()
VERSIONS = ROOT / "HR_AI" / ".versions"
DENIED_PARTS = {"$recycle.bin", "system volume information", "secrets", "chrome_profile"}
DENIED_SUFFIXES = {
    ".pem",
    ".key",
    ".pfx",
    ".kdbx",
    ".exe",
    ".bat",
    ".cmd",
    ".ps1",
    ".vbs",
    ".js",
    ".msi",
    ".lnk",
    ".dll",
    ".sys",
    ".reg",
    ".scr",
}
ALLOWED_SUFFIXES = {".md", ".txt", ".csv", ".json", ".xml", ".yaml", ".yml", ".log"}
app = FastAPI(title="OfficePilot Desktop Agent", docs_url=None, redoc_url=None)
paused = False


class ReadRequest(BaseModel):
    path: str
    max_chars: int = Field(default=20000, ge=1, le=20000)


class WriteRequest(BaseModel):
    path: str
    content: str = Field(max_length=1_000_000)
    overwrite: bool = False


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    root: str | None = None
    extensions: list[str] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=20, ge=1, le=50)


def _auth(token: str | None) -> None:
    if not TOKEN or not token or not hmac.compare_digest(TOKEN, token):
        raise HTTPException(401, "Unauthorized")
    if paused:
        raise HTTPException(503, "Desktop Agent is paused")


def _path(raw: str, *, writing: bool = False) -> Path:
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = ROOT / candidate
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(ROOT)
    except ValueError as exc:
        raise HTTPException(400, "Path is outside the configured root") from exc
    if any(part.casefold() in DENIED_PARTS or part.startswith(".") for part in resolved.parts):
        raise HTTPException(403, "Path is denied")
    if (
        resolved.suffix.casefold() in DENIED_SUFFIXES
        or resolved.name.casefold() == ".env"
        or "password" in resolved.name.casefold()
    ):
        raise HTTPException(403, "File type or name is denied")
    if writing and resolved.suffix.casefold() not in ALLOWED_SUFFIXES:
        raise HTTPException(403, "File type is not allowed for writing")
    return resolved


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "paused" if paused else "ready"}


@app.post("/fs/read")
async def read_file(
    payload: ReadRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    path = _path(payload.path)
    if not path.is_file() or path.stat().st_size > 2_000_000:
        raise HTTPException(400, "File is missing or exceeds the 2 MB text limit")
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise HTTPException(400, "File is not readable UTF-8 text") from exc
    return {
        "ok": True,
        "path": str(path),
        "content": text[: payload.max_chars],
        "truncated": len(text) > payload.max_chars,
    }


@app.post("/fs/search")
async def search_files(
    payload: SearchRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    root = _path(payload.root) if payload.root else ROOT
    if not root.is_dir():
        raise HTTPException(400, "Search root is not a directory")
    extensions = {
        ext.casefold() if ext.startswith(".") else f".{ext.casefold()}"
        for ext in payload.extensions
    }
    terms = payload.query.casefold().split()
    results = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [
            name
            for name in dirnames
            if name.casefold() not in DENIED_PARTS and not name.startswith(".")
        ]
        for filename in filenames:
            if filename.startswith(".") or (
                extensions and Path(filename).suffix.casefold() not in extensions
            ):
                continue
            path = _path(str(Path(directory) / filename))
            if not all(term in filename.casefold() for term in terms):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            results.append(
                {
                    "path": str(path),
                    "size": stat.st_size,
                    "modified_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
                }
            )
            if len(results) >= payload.limit:
                return {"ok": True, "results": results}
    return {"ok": True, "results": results}


@app.post("/fs/write")
async def write_file(
    payload: WriteRequest, x_internal_token: str | None = Header(default=None)
) -> dict[str, object]:
    _auth(x_internal_token)
    path = _path(payload.path, writing=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not payload.overwrite:
        raise HTTPException(409, "File exists; explicit overwrite confirmation is required")
    if path.exists():
        relative = path.relative_to(ROOT)
        backup = (
            VERSIONS
            / relative.parent
            / f"{relative.name}.{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
        )
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup)
    started = time.monotonic()
    path.write_text(payload.content, encoding="utf-8")
    return {
        "ok": True,
        "path": str(path),
        "bytes": path.stat().st_size,
        "duration_ms": round((time.monotonic() - started) * 1000),
    }


from apps.desktop_agent import browser as _browser  # noqa: E402,F401

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("DESKTOP_AGENT_PORT", "8765")))
