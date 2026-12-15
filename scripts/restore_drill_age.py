from __future__ import annotations

import argparse
import os
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

from scripts.backup_pg_age import parse_database_url, send_discord_alert


def run_restore_drill(
    *,
    database_url: str,
    archive_path: Path,
    age_identity_file: Path,
    docker_service: str | None = None,
    discord_webhook: str = "",
) -> dict[str, str]:
    spec = parse_database_url(database_url)
    drill_db = f"hr_ai_drill_{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}"
    env = os.environ.copy()
    if spec.password:
        env["PGPASSWORD"] = spec.password

    def _psql(target_db: str, sql: str) -> str:
        cmd = (
            ["docker", "compose", "exec", "-T", docker_service, "psql", "-U", spec.user]
            if docker_service
            else ["psql", "-h", spec.host, "-p", str(spec.port), "-U", spec.user]
        )
        proc = subprocess.run(
            [*cmd, "-d", target_db, "-tAc", sql],
            capture_output=True,
            timeout=120,
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"psql failed: {proc.stderr.decode()}")
        return proc.stdout.decode().strip()

    try:
        _psql("postgres", f'CREATE DATABASE "{drill_db}";')
        with tempfile.TemporaryDirectory(prefix="officepilot-drill-") as tmpdir:
            plain_dump = Path(tmpdir) / "restore.dump"
            dec = subprocess.run(
                [
                    "age",
                    "-d",
                    "-i",
                    str(age_identity_file),
                    "-o",
                    str(plain_dump),
                    str(archive_path),
                ],
                capture_output=True,
                timeout=180,
                check=False,
            )
            if dec.returncode != 0:
                raise RuntimeError(f"age decrypt failed: {dec.stderr.decode()}")

            if docker_service:
                with plain_dump.open("rb") as stream:
                    res = subprocess.run(
                        [
                            "docker",
                            "compose",
                            "exec",
                            "-T",
                            docker_service,
                            "pg_restore",
                            "--no-owner",
                            "--no-privileges",
                            "-U",
                            spec.user,
                            "-d",
                            drill_db,
                        ],
                        stdin=stream,
                        capture_output=True,
                        timeout=300,
                        env=env,
                        check=False,
                    )
            else:
                res = subprocess.run(
                    [
                        "pg_restore",
                        "--no-owner",
                        "--no-privileges",
                        "-h",
                        spec.host,
                        "-p",
                        str(spec.port),
                        "-U",
                        spec.user,
                        "-d",
                        drill_db,
                        str(plain_dump),
                    ],
                    capture_output=True,
                    timeout=300,
                    env=env,
                    check=False,
                )
            if res.returncode != 0:
                raise RuntimeError(f"pg_restore failed: {res.stderr.decode()}")

        version = _psql(drill_db, "SELECT version_num FROM alembic_version LIMIT 1;")
        emp_count = _psql(drill_db, "SELECT count(*) FROM employees;")
        veh_count = _psql(drill_db, "SELECT count(*) FROM employee_vehicles;")
        return {
            "archive": archive_path.name,
            "alembic_version": version,
            "employees": emp_count,
            "employee_vehicles": veh_count,
        }
    except Exception as exc:
        send_discord_alert(
            discord_webhook,
            f"[OfficePilot Monthly Restore Drill FAILED] {type(exc).__name__}: {str(exc)[:300]}",
        )
        raise
    finally:
        try:
            _psql("postgres", f'DROP DATABASE IF EXISTS "{drill_db}" WITH (FORCE);')
        except Exception:
            pass


def main() -> None:
    load_dotenv(override=False)
    parser = argparse.ArgumentParser(description="Automated age-encrypted PostgreSQL restore drill")
    parser.add_argument("--backup-dir", type=Path, default=Path(os.getenv("BACKUP_DIR", "backups")))
    parser.add_argument("--archive", type=Path, default=None)
    parser.add_argument(
        "--identity", type=Path, default=Path(os.getenv("AGE_IDENTITY_FILE", ""))
    )
    parser.add_argument("--docker-service", default=os.getenv("BACKUP_DOCKER_POSTGRES", ""))
    args = parser.parse_args()

    archive = args.archive
    if archive is None:
        candidates = sorted(
            args.backup_dir.glob("officepilot_*.dump.age"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not candidates:
            raise SystemExit(f"No .dump.age archives found in {args.backup_dir}")
        archive = candidates[0]
    if not args.identity.is_file():
        raise SystemExit("AGE_IDENTITY_FILE is required and must point to an age identity file.")

    summary = run_restore_drill(
        database_url=os.getenv("DATABASE_URL", ""),
        archive_path=archive,
        age_identity_file=args.identity,
        docker_service=args.docker_service.strip() or None,
        discord_webhook=os.getenv("DISCORD_ALERT_WEBHOOK_URL", ""),
    )
    print(f"Restore drill OK: {summary}")


if __name__ == "__main__":
    main()
