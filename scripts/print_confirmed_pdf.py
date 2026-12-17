from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
from pathlib import Path

from apps.desktop_agent.config import load_sandbox_root_str


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_sumatra_print_command(
    *,
    pdf_path: Path,
    expected_sha256: str,
    printer_name: str,
    allowed_printers: set[str],
    sumatra_path: str,
    sandbox_root: Path | None = None,
) -> list[str]:
    root = (sandbox_root or Path(load_sandbox_root_str())).resolve()
    resolved_pdf = pdf_path.resolve(strict=False)
    try:
        resolved_pdf.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"PDF path must live inside sandbox root {root}") from exc
    if not resolved_pdf.is_file() or resolved_pdf.suffix.casefold() != ".pdf":
        raise ValueError(f"Printable PDF not found: {resolved_pdf}")
    if printer_name not in allowed_printers:
        raise ValueError(f"Printer '{printer_name}' is not in HR allowlist")
    actual_sha = sha256_file(resolved_pdf)
    if actual_sha.casefold() != expected_sha256.strip().casefold():
        raise ValueError(f"SHA-256 mismatch: expected {expected_sha256}, got {actual_sha}")
    return [sumatra_path, "-print-to", printer_name, "-silent", str(resolved_pdf)]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Human-confirmed SumatraPDF printer for SHA-256 verified HR documents"
    )
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--printer", required=True)
    parser.add_argument("--allowlist", default=os.getenv("HR_ALLOWED_PRINTERS", ""))
    parser.add_argument(
        "--sumatra-path", default=os.getenv("SUMATRA_PDF_PATH", "SumatraPDF.exe")
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    allowed = {p.strip() for p in args.allowlist.split(",") if p.strip()}
    cmd = build_sumatra_print_command(
        pdf_path=args.pdf,
        expected_sha256=args.expected_sha256,
        printer_name=args.printer,
        allowed_printers=allowed,
        sumatra_path=args.sumatra_path,
    )
    if args.dry_run:
        print("DRY_RUN:", cmd)
        return

    token = f"PRINT {args.expected_sha256[:8].lower()}"
    typed = input(
        f"Confirm printing {args.pdf.name} to '{args.printer}' by typing '{token}': "
    ).strip()
    if typed != token:
        raise SystemExit("Print aborted: confirmation token did not match.")

    result = subprocess.run(cmd, capture_output=True, timeout=60, check=False)
    if result.returncode != 0:
        raise SystemExit(f"SumatraPDF exited with code {result.returncode}")
    print(f"Sent {args.pdf.name} (sha256={args.expected_sha256[:12]}...) to '{args.printer}'.")


if __name__ == "__main__":
    main()
