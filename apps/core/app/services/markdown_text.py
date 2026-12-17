"""Make policy markdown easier for a small model to read before it is chunked.

Two things trip models up in the HR handbook: markdown tables, where a note in
the last column gets attached to the wrong column, and inline LaTeX used for
money ("$1.000.000\\text{đ/tháng}$"). Each table row becomes one line that names
every cell with its column header, and the LaTeX becomes plain text. Only the
text sent to retrieval changes; stored pages keep their original markdown.
"""

from __future__ import annotations

import re

_SEPARATOR = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?$")
_TEXT_CMD = re.compile(r"\\(?:text|mathrm|textbf|mathbf)\{([^{}]*)\}")
_INLINE_MATH = re.compile(r"\$([^$\n]{1,200})\$")
_SYMBOLS = {
    r"\times": "×",
    r"\rightarrow": "→",
    r"\Rightarrow": "⇒",
    r"\to": "→",
    r"\geq": "≥",
    r"\ge": "≥",
    r"\leq": "≤",
    r"\le": "≤",
    r"\%": "%",
    r"\,": " ",
    r"\ ": " ",
}


def _clean_math(expr: str) -> str:
    out = _TEXT_CMD.sub(r"\1", expr)
    for latex, plain in sorted(_SYMBOLS.items(), key=lambda kv: -len(kv[0])):
        out = out.replace(latex, plain)
    out = re.sub(r"\s+", " ", out).strip()
    # "1.000.000 đ/tháng" reads better without the gap LaTeX forced in.
    return re.sub(r"(\d) (đ(?!\w)|%)", r"\1\2", out)


def plain_latex(text: str) -> str:
    return _INLINE_MATH.sub(lambda m: _clean_math(m.group(1)), text)


def _cells(line: str) -> list[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|"):
        body = body[:-1]
    return [cell.strip() for cell in body.split("|")]


def _strip_marks(cell: str) -> str:
    return re.sub(r"[*_`]+", "", cell).strip()


def flatten_tables(text: str) -> str:
    """Rewrite each markdown table row as 'Header: value; Header: value'."""
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if line.strip().startswith("|") and _SEPARATOR.match(nxt.strip()):
            headers = [_strip_marks(h) for h in _cells(line)]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                values = _cells(lines[i])
                pairs = []
                for idx, value in enumerate(values):
                    if not value:
                        continue
                    named = idx < len(headers) and headers[idx]
                    header = headers[idx] if named else f"Cột {idx + 1}"
                    pairs.append(f"{header}: {value}")
                if pairs:
                    out.append("- " + "; ".join(pairs).rstrip(".") + ".")
                i += 1
            continue
        out.append(line)
        i += 1
    return "\n".join(out)


def retrieval_text(markdown: str) -> str:
    return flatten_tables(plain_latex(markdown))
