"""Restore an encrypted OfficePilot backup (.opb).

Shared by ``scripts/restore.py`` (manual restore, asks for confirmation) and the backup
worker's automatic restore drill, which restores into a throw-away database.
"""

from __future__ import annotations

import base64
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path

from sqlalchemy.engine import make_url

# HR file folders under HR_DATA_DIR that a backup carries next to the database dump.
BACKUP_FOLDERS = ("originals", "wiki", "contracts", "templates", "documents")


def backup_key() -> bytes:
    value = os.getenv("BACKUP_ENCRYPTION_KEY", "").strip()
    raw = (
        bytes.fromhex(value)
        if len(value) == 64
        else base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    )
    if len(raw) != 32:
        raise ValueError("BACKUP_ENCRYPTION_KEY must decode to 32 bytes")
    return raw


def postgres_command(database: str, url) -> list[str]:
    command = ["psql", "--no-psqlrc", "--tuples-only", "--no-align"]
    if url.host:
        command.extend(["--host", url.host])
    if url.port:
        command.extend(["--port", str(url.port)])
    if url.username:
        command.extend(["--username", url.username])
    command.extend(["--dbname", database])
    return command


def restore_backup(database_url: str, backup: Path, data_root: Path) -> None:
    """Decrypt an .opb file and restore it into an empty database and data folder."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    if backup.stat().st_size < 32:
        raise ValueError("Unknown backup format")
    url = make_url(database_url)
    if url.get_backend_name() != "postgresql":
        raise ValueError("Only PostgreSQL targets are supported")
    env = os.environ.copy()
    if url.password:
        env["PGPASSWORD"] = url.password
    emptiness = subprocess.run(
        postgres_command(url.database or "", url)
        + [
            "--command",
            "SELECT count(*) FROM pg_tables "
            "WHERE schemaname NOT IN ('pg_catalog','information_schema')",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    if int(emptiness.stdout.strip() or "0") != 0:
        raise ValueError("Restore target is not empty; choose a new empty database")
    with tempfile.TemporaryDirectory(prefix="officepilot-restore-") as temporary:
        root = Path(temporary).resolve()
        archive_path = root / "backup.tar.gz"
        total_size = backup.stat().st_size
        with backup.open("rb") as encrypted:
            header = encrypted.read(16)
            if header[:4] != b"OPB1":
                raise ValueError("Unknown backup format")
            encrypted.seek(total_size - 16)
            tag = encrypted.read(16)
            ciphertext_size = total_size - 32
            encrypted.seek(16)
            cipher = Cipher(algorithms.AES(backup_key()), modes.GCM(header[4:16], tag))
            decryptor = cipher.decryptor()
            decryptor.authenticate_additional_data(b"OfficePilot backup v1")
            with archive_path.open("wb") as plain:
                remaining = ciphertext_size
                while remaining:
                    chunk = encrypted.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ValueError("Backup file ended unexpectedly")
                    remaining -= len(chunk)
                    plain.write(decryptor.update(chunk))
                plain.write(decryptor.finalize())
        with tarfile.open(archive_path, "r:gz") as archive:
            members = archive.getmembers()
            for member in members:
                target = (root / member.name).resolve()
                if not target.is_relative_to(root):
                    raise ValueError("Unsafe backup archive path")
            archive.extractall(root, filter="data")
        dump = root / "database.dump"
        if not dump.is_file():
            raise ValueError("Database dump is missing")
        for name in BACKUP_FOLDERS:
            destination = data_root / name
            if destination.exists() and any(destination.iterdir()):
                raise FileExistsError(f"Restore target directory is not empty: {destination}")
        command = ["pg_restore", "--no-owner", "--no-privileges", "--clean", "--if-exists"]
        if url.host:
            command.extend(["--host", url.host])
        if url.port:
            command.extend(["--port", str(url.port)])
        if url.username:
            command.extend(["--username", url.username])
        command.extend(["--dbname", url.database or "", str(dump)])
        subprocess.run(command, env=env, check=True, timeout=1800)
        data_root.mkdir(parents=True, exist_ok=True)
        for name in BACKUP_FOLDERS:
            source = root / name
            if source.exists():
                destination = data_root / name
                destination.mkdir(parents=True, exist_ok=True)
                for item in source.iterdir():
                    target = destination / item.name
                    if target.exists():
                        raise FileExistsError(f"Restore target exists: {target}")
                    item.rename(target)
