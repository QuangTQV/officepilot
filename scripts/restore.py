"""Restore an encrypted .opb backup to an explicitly selected empty PostgreSQL database."""

from __future__ import annotations

import argparse
from pathlib import Path

from sqlalchemy.engine import make_url

from apps.workers.backup_restore import restore_backup


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("backup", type=Path)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    if not args.backup.is_file():
        parser.error("Backup file does not exist")
    url = make_url(args.database_url)
    destination = f"{url.host or 'localhost'}/{url.database or ''}"
    if input(f"Type RESTORE to restore into empty database {destination}: ") != "RESTORE":
        raise SystemExit("Restore cancelled")
    restore_backup(args.database_url, args.backup, args.data_root)


if __name__ == "__main__":
    main()
