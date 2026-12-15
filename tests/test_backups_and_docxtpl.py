from __future__ import annotations

from pathlib import Path

import docx  # type: ignore[import-untyped]
import pytest
from jinja2 import UndefinedError

from apps.core.app.services.docxtpl_service import (
    TemplateIntegrityError,
    file_sha256,
    render_docx_template,
)
from scripts.backup_pg_age import build_pg_dump_cmd, parse_database_url, prune_old_backups
from scripts.print_confirmed_pdf import build_sumatra_print_command, sha256_file


def _make_template_docx(path: Path, body: str) -> str:
    document = docx.Document()
    document.add_paragraph(body)
    document.save(str(path))
    return file_sha256(path)


def test_docxtpl_renders_with_sha256_check_and_strict_undefined(tmp_path: Path) -> None:
    tpl = tmp_path / "handover.docx"
    sha = _make_template_docx(
        tpl,
        "Biên bản bàn giao cho {{ full_name }} ({{ employee_code }}) tại {{ company_name }}.",
    )

    out = tmp_path / "outbox" / "handover_NV01.docx"
    rendered = render_docx_template(
        template_path=tpl,
        expected_sha256=sha,
        context={
            "full_name": "Nguyễn Văn A",
            "employee_code": "NV01",
            "company_name": "A-STAR X",
        },
        output_docx_path=out,
    )
    assert out.is_file()
    assert rendered.output_docx_sha256 == file_sha256(out)
    text = "\n".join(p.text for p in docx.Document(str(out)).paragraphs)
    assert "Nguyễn Văn A (NV01) tại A-STAR X" in text

    with pytest.raises(TemplateIntegrityError):
        render_docx_template(
            template_path=tpl,
            expected_sha256="0" * 64,
            context={"full_name": "A", "employee_code": "1", "company_name": "X"},
            output_docx_path=tmp_path / "outbox" / "tampered.docx",
        )

    with pytest.raises(UndefinedError):
        render_docx_template(
            template_path=tpl,
            expected_sha256=sha,
            context={"full_name": "Nguyễn Văn A"},
            output_docx_path=tmp_path / "outbox" / "missing.docx",
        )


def test_backup_url_parser_pg_dump_cmd_and_retention(tmp_path: Path) -> None:
    spec = parse_database_url("postgresql+asyncpg://hr_ai:secret@127.0.0.1:5432/hr_ai")
    assert spec.host == "127.0.0.1"
    assert spec.port == 5432
    assert spec.user == "hr_ai"
    assert spec.database == "hr_ai"

    native_cmd = build_pg_dump_cmd(spec)
    assert native_cmd[:2] == ["pg_dump", "--format=custom"]
    docker_cmd = build_pg_dump_cmd(spec, docker_service="postgres")
    assert docker_cmd[:4] == ["docker", "compose", "exec", "-T"]

    for i in range(4):
        f = tmp_path / f"officepilot_2026120{i}T020000Z.dump.age"
        f.write_bytes(b"age")
    removed = prune_old_backups(tmp_path, keep_latest=2)
    assert len(removed) == 2
    assert len(list(tmp_path.glob("officepilot_*.dump.age"))) == 2


def test_sumatra_print_cli_enforces_sandbox_allowlist_and_sha256(tmp_path: Path) -> None:
    sandbox = tmp_path / "sandbox"
    outbox = sandbox / "outbox"
    outbox.mkdir(parents=True)
    pdf = outbox / "draft.pdf"
    pdf.write_bytes(b"%PDF-1.4 sample")
    digest = sha256_file(pdf)

    cmd = build_sumatra_print_command(
        pdf_path=pdf,
        expected_sha256=digest,
        printer_name="HR_LaserJet",
        allowed_printers={"HR_LaserJet"},
        sumatra_path="SumatraPDF.exe",
        sandbox_root=sandbox,
    )
    assert cmd == ["SumatraPDF.exe", "-print-to", "HR_LaserJet", "-silent", str(pdf.resolve())]

    with pytest.raises(ValueError, match="allowlist"):
        build_sumatra_print_command(
            pdf_path=pdf,
            expected_sha256=digest,
            printer_name="UnknownPrinter",
            allowed_printers={"HR_LaserJet"},
            sumatra_path="SumatraPDF.exe",
            sandbox_root=sandbox,
        )

    with pytest.raises(ValueError, match="SHA-256"):
        build_sumatra_print_command(
            pdf_path=pdf,
            expected_sha256="f" * 64,
            printer_name="HR_LaserJet",
            allowed_printers={"HR_LaserJet"},
            sumatra_path="SumatraPDF.exe",
            sandbox_root=sandbox,
        )

    outside_pdf = tmp_path / "outside.pdf"
    outside_pdf.write_bytes(b"%PDF-1.4 bad")
    with pytest.raises(ValueError, match="sandbox"):
        build_sumatra_print_command(
            pdf_path=outside_pdf,
            expected_sha256=sha256_file(outside_pdf),
            printer_name="HR_LaserJet",
            allowed_printers={"HR_LaserJet"},
            sumatra_path="SumatraPDF.exe",
            sandbox_root=sandbox,
        )
