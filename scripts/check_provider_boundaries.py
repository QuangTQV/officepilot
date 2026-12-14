import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROVIDER_DIR = ROOT / "packages/llm_gateway/providers"
FORBIDDEN = re.compile(
    r"\b(import\s+(anthropic|openai|ollama|google\.genai)|from\s+(anthropic|openai|ollama|google\.genai))\b"
)
violations: list[str] = []
for path in ROOT.rglob("*.py"):
    if ".venv" in path.parts or "site-packages" in path.parts:
        continue
    if path.is_relative_to(PROVIDER_DIR):
        continue
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if FORBIDDEN.search(line):
            violations.append(
                f"{path.relative_to(ROOT)}:{line_number}: provider SDK import outside providers/"
            )
if violations:
    print("\n".join(violations), file=sys.stderr)
    raise SystemExit(1)
print("Provider boundary check passed")
