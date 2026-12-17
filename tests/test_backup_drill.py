"""Local encrypted backups, daily schedule and the automatic restore drill."""

from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from cryptography.exceptions import InvalidTag

from apps.workers import backup_worker

DATABASE_URL = os.getenv("OFFICEPILOT_TEST_DATABASE_URL")
KEY = "11" * 32


def test_cron_supports_daily_and_weekly() -> None:
    assert backup_worker.parse_backup_cron("0 2 * * *") == (0, 2, None)
    assert backup_worker.parse_backup_cron("30 3 * * 0") == (30, 3, 6)  # Sunday
    with pytest.raises(ValueError):
        backup_worker.parse_backup_cron("0 25 * * *")
    zone = ZoneInfo("Asia/Ho_Chi_Minh")
    morning = datetime(2026, 12, 17, 1, 0, tzinfo=zone)
    assert backup_worker.last_due(morning, minute=0, hour=2, weekday=None).day == 16
    after = datetime(2026, 12, 17, 9, 0, tzinfo=zone)
    assert backup_worker.last_due(after, minute=0, hour=2, weekday=None).day == 17
    assert backup_worker.last_due(after, minute=0, hour=2, weekday=6).day == 13


def test_local_copies_are_private_and_pruned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "bk"))
    monkeypatch.setenv("BACKUP_RETENTION", "2")
    source = tmp_path / "x.opb"
    source.write_bytes(b"OPB1" + b"0" * 40)
    folder = tmp_path / "bk"
    folder.mkdir()
    for stamp in ("20260101T000000Z", "20260102T000000Z"):
        (folder / f"officepilot-backup-{stamp}.opb").write_bytes(b"old")
    kept = backup_worker._keep_local_copy(source)
    copies = sorted(folder.glob("*.opb"))
    assert len(copies) == 2 and kept in copies
    assert (folder / "officepilot-backup-20260101T000000Z.opb") not in copies
    assert oct(kept.stat().st_mode & 0o777) == "0o600"


@pytest.mark.skipif(
    not DATABASE_URL or shutil.which("pg_dump") is None or shutil.which("pg_restore") is None,
    reason="needs a migrated throwaway PostgreSQL database and pg_dump/pg_restore",
)
def test_backup_restores_into_a_fresh_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", KEY)
    monkeypatch.setenv("HR_DATA_DIR", str(tmp_path / "hr"))
    (tmp_path / "hr" / "templates").mkdir(parents=True)
    (tmp_path / "hr" / "templates" / "mau.docx").write_bytes(b"docx")
    monkeypatch.setattr(
        backup_worker, "get_settings", lambda: type("S", (), {"database_url": DATABASE_URL})()
    )
    archive = tmp_path / "b.opb"
    backup_worker._make_encrypted_archive(archive)
    assert archive.read_bytes()[:4] == b"OPB1"

    result = backup_worker.run_restore_drill(archive, DATABASE_URL)
    assert result["schema"]

    # A tampered archive must fail the drill, never pass silently.
    data = bytearray(archive.read_bytes())
    data[100] ^= 0xFF
    broken = tmp_path / "broken.opb"
    broken.write_bytes(bytes(data))
    with pytest.raises(InvalidTag):
        backup_worker.run_restore_drill(broken, DATABASE_URL)
