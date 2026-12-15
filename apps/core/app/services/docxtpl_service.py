from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from docxtpl import DocxTemplate  # type: ignore[import-untyped]
from jinja2 import Environment, StrictUndefined


class TemplateIntegrityError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RenderedDocument:
    output_docx_path: Path
    output_docx_sha256: str
    preview_pdf_path: Path | None
    preview_pdf_sha256: str | None


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def render_docx_template(
    *,
    template_path: Path,
    expected_sha256: str,
    context: dict[str, Any],
    output_docx_path: Path,
    libreoffice_path: str | None = None,
) -> RenderedDocument:
    if not template_path.is_file():
        raise FileNotFoundError(f"Template not found: {template_path}")
    actual_sha = file_sha256(template_path)
    if actual_sha.casefold() != expected_sha256.strip().casefold():
        raise TemplateIntegrityError(
            f"Template SHA-256 mismatch: expected {expected_sha256}, got {actual_sha}"
        )

    output_docx_path.parent.mkdir(parents=True, exist_ok=True)
    if output_docx_path.exists():
        raise FileExistsError(f"Output already exists: {output_docx_path}")

    doc = DocxTemplate(str(template_path))
    jinja_env = Environment(undefined=StrictUndefined, autoescape=False)
    doc.render(context, jinja_env=jinja_env)
    doc.save(str(output_docx_path))
    docx_sha = file_sha256(output_docx_path)

    pdf_path: Path | None = None
    pdf_sha: str | None = None
    if libreoffice_path:
        lo_bin = Path(libreoffice_path)
        if lo_bin.is_file():
            proc = subprocess.run(
                [
                    str(lo_bin),
                    "--headless",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(output_docx_path.parent),
                    str(output_docx_path),
                ],
                capture_output=True,
                timeout=60,
                check=False,
            )
            candidate_pdf = output_docx_path.with_suffix(".pdf")
            if proc.returncode == 0 and candidate_pdf.is_file():
                pdf_path = candidate_pdf
                pdf_sha = file_sha256(candidate_pdf)

    return RenderedDocument(
        output_docx_path=output_docx_path,
        output_docx_sha256=docx_sha,
        preview_pdf_path=pdf_path,
        preview_pdf_sha256=pdf_sha,
    )
