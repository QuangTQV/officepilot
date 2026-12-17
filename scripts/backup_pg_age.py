from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx
from dotenv import load_dotenv


@dataclass(frozen=True, slots=True)
class PgConnectionSpec:
    host: str
    port: int
    user: str
    password: str
    database: str


def parse_database_url(database_url: str) -> PgConnectionSpec:
    normalized = database_url.replace("postgresql+asyncpg://", "postgresql://")
    parsed = urlparse(normalized)
    if not parsed.scheme.startswith("postgresql") or not parsed.path.lstrip("/"):
        raise ValueError("DATABASE_URL must be a valid PostgreSQL URL")
    return PgConnectionSpec(
        host=parsed.hostname or "127.0.0.1",
        port=parsed.port or 5432,
        user=parsed.username or "hr_ai",
        password=parsed.password or "",
        database=parsed.path.lstrip("/"),
    )


def build_pg_dump_cmd(spec: PgConnectionSpec, *, docker_service: str | None = None) -> list[str]:
    if docker_service:
        return [
            "docker",
            "compose",
            "exec",
            "-T",
            docker_service,
            "pg_dump",
            "--format=custom",
            "-U",
            spec.user,
            spec.database,
        ]
    return [
        "pg_dump",
        "--format=custom",
        "-h",
        spec.host,
        "-p",
        str(spec.port),
        "-U",
        spec.user,
        spec.database,
    ]


def prune_old_backups(backup_dir: Path, keep_latest: int) -> list[Path]:
    archives = sorted(
        backup_dir.glob("officepilot_*.dump.age"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed: list[Path] = []
    for stale in archives[keep_latest:]:
        stale.unlink(missing_ok=True)
        stale.with_suffix(stale.suffix + ".sha256").unlink(missing_ok=True)
        removed.append(stale)
    return removed


def send_discord_alert(webhook_url: str, message: str) -> None:
    if not webhook_url.strip():
        return
    try:
        httpx.post(webhook_url.strip(), json={"content": message[:1900]}, timeout=10)
    except httpx.HTTPError:
        return


def run_backup(
    *,
    database_url: str,
    age_recipient: str,
    backup_dir: Path,
    rclone_remote: str = "",
    retention: int = 14,
    docker_service: str | None = None,
    discord_webhook: str = "",
) -> Path:
    spec = parse_database_url(database_url)
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_file = backup_dir / f"officepilot_{ts}.dump.age"
    env = os.environ.copy()
    if spec.password:
        env["PGPASSWORD"] = spec.password

    try:
        dump_proc = subprocess.Popen(
            build_pg_dump_cmd(spec, docker_service=docker_service),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        age_proc = subprocess.Popen(
            ["age", "-r", age_recipient, "-o", str(out_file)],
            stdin=dump_proc.stdout,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        assert dump_proc.stdout is not None
        dump_proc.stdout.close()
        _, age_err = age_proc.communicate(timeout=300)
        _, dump_err = dump_proc.communicate(timeout=300)
        if dump_proc.returncode != 0:
            raise RuntimeError(f"pg_dump failed ({dump_proc.returncode}): {dump_err.decode()}")
        if age_proc.returncode != 0:
            raise RuntimeError(f"age failed ({age_proc.returncode}): {age_err.decode()}")

        digest = hashlib.sha256(out_file.read_bytes()).hexdigest()
        out_file.with_suffix(out_file.suffix + ".sha256").write_text(
            f"{digest}  {out_file.name}\n", encoding="utf-8"
        )

        if rclone_remote.strip():
            rc = subprocess.run(
                ["rclone", "copy", str(out_file), rclone_remote.strip()],
                capture_output=True,
                timeout=300,
                check=False,
            )
            if rc.returncode != 0:
                raise RuntimeError(
                    f"rclone copy failed ({rc.returncode}): {rc.stderr.decode()}"
                )
        prune_old_backups(backup_dir, retention)
        return out_file
    except Exception as exc:
        out_file.unlink(missing_ok=True)
        send_discord_alert(
            discord_webhook,
            f"[OfficePilot Backup FAILED] {type(exc).__name__}: {str(exc)[:300]}",
        )
        raise


def main() -> None:
    load_dotenv(override=False)
    parser = argparse.ArgumentParser(description="Sleep-safe pg_dump -> age -> rclone backup")
    parser.add_argument("--backup-dir", type=Path, default=Path(os.getenv("BACKUP_DIR", "backups")))
    parser.add_argument("--retention", type=int, default=int(os.getenv("BACKUP_RETENTION", "14")))
    parser.add_argument("--docker-service", default=os.getenv("BACKUP_DOCKER_POSTGRES", ""))
    args = parser.parse_args()

    recipient = os.getenv("AGE_RECIPIENT", "").strip()
    if not recipient:
        raise SystemExit("AGE_RECIPIENT is required for age-encrypted backups.")

    archive = run_backup(
        database_url=os.getenv("DATABASE_URL", ""),
        age_recipient=recipient,
        backup_dir=args.backup_dir,
        rclone_remote=os.getenv("RCLONE_REMOTE", ""),
        retention=args.retention,
        docker_service=args.docker_service.strip() or None,
        discord_webhook=os.getenv("DISCORD_ALERT_WEBHOOK_URL", ""),
    )
    print(f"Backup OK: {archive} ({archive.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
