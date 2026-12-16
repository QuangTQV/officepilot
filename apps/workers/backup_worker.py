"""Encrypted PostgreSQL and HR document backup worker."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import subprocess
import tarfile
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.engine import make_url

from apps.core.app.config import get_settings
from apps.core.app.db import SessionLocal
from apps.core.app.logging import configure_logging
from apps.core.app.models.operations import BackupRun, SystemSetting
from apps.core.app.services.audit import append_audit
from apps.workers.heartbeats import heartbeat_loop

logger = logging.getLogger("officepilot.backup")
POLL_SECONDS = 15
DRIVE_API = "https://www.googleapis.com/drive/v3/files"


def _key() -> bytes:
    value = os.getenv("BACKUP_ENCRYPTION_KEY", "").strip()
    if not value:
        raise RuntimeError("backup_key_missing")
    try:
        raw = (
            bytes.fromhex(value)
            if len(value) == 64
            else base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        )
    except (ValueError, base64.binascii.Error) as exc:
        raise RuntimeError("backup_key_invalid") from exc
    if len(raw) != 32:
        raise RuntimeError("backup_key_invalid")
    return raw


def _dump_database(destination: Path) -> None:
    database_url = make_url(get_settings().database_url)
    if database_url.get_backend_name() != "postgresql":
        raise RuntimeError("unsupported_database")
    command = ["pg_dump", "--format=custom", "--no-owner", "--no-privileges"]
    if database_url.host:
        command.extend(["--host", database_url.host])
    if database_url.port:
        command.extend(["--port", str(database_url.port)])
    if database_url.username:
        command.extend(["--username", database_url.username])
    if database_url.database:
        command.extend(["--dbname", database_url.database])
    env = os.environ.copy()
    if database_url.password:
        env["PGPASSWORD"] = database_url.password
    with destination.open("wb") as output:
        result = subprocess.run(
            command, stdout=output, stderr=subprocess.DEVNULL, env=env, timeout=900, check=False
        )
    if result.returncode != 0:
        raise RuntimeError("database_dump_failed")


def _make_encrypted_archive(destination: Path) -> tuple[int, str]:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = _key()
    data_root = Path(os.getenv("HR_DATA_DIR", "D:/HR_AI")).resolve()
    with tempfile.TemporaryDirectory(prefix="officepilot-backup-") as temporary:
        working = Path(temporary)
        db_dump = working / "database.dump"
        _dump_database(db_dump)
        archive_path = working / "backup.tar.gz"
        with tarfile.open(archive_path, "w:gz") as archive:
            archive.add(db_dump, arcname="database.dump")
            for name in ("originals", "wiki", "contracts", "templates"):
                folder = data_root / name
                if folder.exists():
                    archive.add(folder, arcname=name, recursive=True)
        nonce = os.urandom(12)
        encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
        encryptor.authenticate_additional_data(b"OfficePilot backup v1")
        digest = hashlib.sha256()
        with archive_path.open("rb") as source, destination.open("wb") as output:
            prefix = b"OPB1" + nonce
            output.write(prefix)
            digest.update(prefix)
            while chunk := source.read(1024 * 1024):
                encrypted_chunk = encryptor.update(chunk)
                output.write(encrypted_chunk)
                digest.update(encrypted_chunk)
            final = encryptor.finalize()
            output.write(final)
            digest.update(final)
            output.write(encryptor.tag)
            digest.update(encryptor.tag)
        return destination.stat().st_size, digest.hexdigest()


async def _google_token(http: httpx.AsyncClient) -> str:
    client_path = Path(os.getenv("GOOGLE_OAUTH_CLIENT_FILE", ""))
    token_path = Path(os.getenv("GOOGLE_OAUTH_TOKEN_FILE", ""))
    if not client_path.is_file() or not token_path.is_file():
        raise RuntimeError("google_oauth_missing")
    client_data = json.loads(client_path.read_text(encoding="utf-8"))
    client = client_data.get("installed") or client_data.get("web") or client_data
    token_data = json.loads(token_path.read_text(encoding="utf-8"))
    response = await http.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "refresh_token": token_data["refresh_token"],
            "grant_type": "refresh_token",
        },
    )
    response.raise_for_status()
    return str(response.json()["access_token"])


async def _upload_and_verify(http: httpx.AsyncClient, path: Path, checksum: str) -> str:
    folder_id = os.getenv("BACKUP_DRIVE_FOLDER_ID", "").strip()
    if not folder_id:
        raise RuntimeError("drive_folder_missing")
    token = await _google_token(http)
    filename = f"officepilot-backup-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.opb"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": "application/octet-stream",
        "X-Upload-Content-Length": str(path.stat().st_size),
    }
    metadata = {"name": filename, "parents": [folder_id], "mimeType": "application/octet-stream"}
    start = await http.post(
        "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable",
        params={"fields": "id,name,size,md5Checksum"},
        headers=headers,
        json=metadata,
    )
    start.raise_for_status()
    upload_url = start.headers.get("location")
    if not upload_url:
        raise RuntimeError("drive_upload_session_missing")

    async def stream_backup():
        with path.open("rb") as stream:
            while chunk := await asyncio.to_thread(stream.read, 1024 * 1024):
                yield chunk

    uploaded = await http.put(
        upload_url,
        content=stream_backup(),
        headers={
            "Content-Type": "application/octet-stream",
            "Content-Length": str(path.stat().st_size),
        },
    )
    uploaded.raise_for_status()
    file_id = str(uploaded.json()["id"])
    verified_hash = hashlib.sha256()
    async with http.stream(
        "GET",
        f"{DRIVE_API}/{file_id}",
        params={"alt": "media"},
        headers={"Authorization": f"Bearer {token}"},
    ) as verified:
        verified.raise_for_status()
        async for chunk in verified.aiter_bytes(1024 * 1024):
            verified_hash.update(chunk)
    if verified_hash.hexdigest() != checksum:
        raise RuntimeError("drive_checksum_mismatch")
    await _prune_old_backups(http, token, folder_id)
    return file_id


async def _prune_old_backups(http: httpx.AsyncClient, token: str, folder_id: str) -> None:
    try:
        retention = max(1, min(100, int(os.getenv("BACKUP_RETENTION", "8"))))
    except ValueError:
        retention = 8
    async with SessionLocal() as session:
        setting = await session.get(SystemSetting, "backup_retention")
        if setting and isinstance(setting.value, dict):
            configured = setting.value.get("value")
            if (
                isinstance(configured, int)
                and not isinstance(configured, bool)
                and 1 <= configured <= 100
            ):
                retention = configured
    query = f"'{folder_id}' in parents and trashed = false and name contains 'officepilot-backup-'"
    response = await http.get(
        DRIVE_API,
        params={
            "q": query,
            "orderBy": "createdTime desc",
            "fields": "files(id,name,createdTime)",
            "pageSize": 100,
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    response.raise_for_status()
    files = response.json().get("files", [])
    for item in files[retention:]:
        removed = await http.delete(
            f"{DRIVE_API}/{item['id']}", headers={"Authorization": f"Bearer {token}"}
        )
        removed.raise_for_status()


async def _run_one(run_id: uuid.UUID) -> None:
    with tempfile.TemporaryDirectory(prefix="officepilot-backup-upload-") as temporary:
        encrypted_path = Path(temporary) / "backup.opb"
        try:
            size, checksum = await asyncio.to_thread(_make_encrypted_archive, encrypted_path)
            async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=20)) as http:
                drive_id = await _upload_and_verify(http, encrypted_path, checksum)
            state, error_code = "succeeded", None
        except Exception as exc:
            logger.warning("Backup run failed: %s", type(exc).__name__)
            size, checksum, drive_id = None, None, None
            safe_codes = {
                "backup_key_missing",
                "backup_key_invalid",
                "unsupported_database",
                "database_dump_failed",
                "google_oauth_missing",
                "drive_folder_missing",
                "drive_upload_session_missing",
                "drive_checksum_mismatch",
            }
            candidate = str(exc)
            state = "failed"
            error_code = (
                candidate if candidate in safe_codes else type(exc).__name__.casefold()[:100]
            )
    async with SessionLocal() as session:
        row = await session.get(BackupRun, run_id)
        if row is None:
            return
        row.status = state
        row.size_bytes = size
        row.checksum = checksum
        row.drive_file_id = drive_id
        row.error_code = error_code
        row.finished_at = datetime.now(UTC)
        await append_audit(
            session,
            action=f"backup_{state}",
            object_type="backup_run",
            object_id=str(row.id),
            metadata={"size_bytes": size, "error_code": error_code},
            ip_or_channel="backup_worker",
        )
        await session.commit()


async def _schedule_weekly_backup() -> None:
    schedule = None
    async with SessionLocal() as session:
        setting = await session.get(SystemSetting, "backup_schedule")
        if setting and isinstance(setting.value, dict):
            schedule = setting.value
    if schedule and all(
        isinstance(schedule.get(key), int) for key in ("weekday", "hour", "minute")
    ):
        weekday = max(0, min(6, schedule["weekday"]))
        hour = max(0, min(23, schedule["hour"]))
        minute = max(0, min(59, schedule["minute"]))
    else:
        try:
            parts = os.getenv("BACKUP_CRON", "0 2 * * 0").split()
            if len(parts) != 5 or parts[2:4] != ["*", "*"]:
                raise ValueError("invalid cron")
            minute, hour, cron_weekday = int(parts[0]), int(parts[1]), int(parts[4])
            weekday = (cron_weekday - 1) % 7
            if not 0 <= minute <= 59 or not 0 <= hour <= 23 or not 0 <= cron_weekday <= 6:
                raise ValueError("invalid cron range")
        except (ValueError, IndexError):
            minute, hour, weekday = 0, 2, 6
    zone = ZoneInfo(os.getenv("TZ", "Asia/Ho_Chi_Minh"))
    local_now = datetime.now(zone)
    days_back = (local_now.weekday() - weekday) % 7
    due = (local_now - timedelta(days=days_back)).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    if due > local_now:
        due -= timedelta(days=7)
    async with SessionLocal() as session:
        existing = await session.scalar(
            select(BackupRun.id).where(BackupRun.started_at >= due.astimezone(UTC)).limit(1)
        )
        if existing is None:
            row = BackupRun(status="queued")
            session.add(row)
            await append_audit(
                session,
                action="scheduled_backup_requested",
                object_type="backup_run",
                metadata={"scheduled_at": due.isoformat()},
                ip_or_channel="backup_worker",
            )
            await session.commit()


async def run() -> None:
    configure_logging()
    asyncio.create_task(heartbeat_loop("backup_worker"))
    while True:
        await _schedule_weekly_backup()
        async with SessionLocal() as session:
            row = await session.scalar(
                select(BackupRun)
                .where(BackupRun.status == "queued")
                .order_by(BackupRun.started_at)
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if row is not None:
                row.status = "running"
                await session.commit()
                run_id = row.id
            else:
                run_id = None
        if run_id is None:
            await asyncio.sleep(POLL_SECONDS)
        else:
            await _run_one(run_id)


if __name__ == "__main__":
    asyncio.run(run())
