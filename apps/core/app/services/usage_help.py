"""Answers to "how do I use / configure this?" from the curated guides in docs/help.

The guides are written by the project, not users, and each one is shown only to the roles it
is for: everyone gets the employee guide, HR and managers the HR guide, administrators the
configuration guide. Search is plain keyword matching, so it works without any model.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

HELP_DIR = Path(__file__).resolve().parents[4] / "docs" / "help"


@dataclass(frozen=True, slots=True)
class Guide:
    file: str
    title: str
    # Any one of these permissions unlocks the guide; empty means everyone.
    permissions: frozenset[str]


GUIDES = (
    Guide("nhan-vien.md", "Hướng dẫn nhân viên", frozenset()),
    Guide(
        "hcns.md",
        "Hướng dẫn HCNS và quản lý",
        frozenset(
            {
                "leave.verify.resolve",
                "hr.handoff.manage",
                "hr.employee.write",
                "documents.template.manage",
                "announcement.send",
                "rbac.manage",
            }
        ),
    ),
    Guide(
        "quan-tri.md",
        "Hướng dẫn quản trị",
        frozenset({"system.llm.manage", "rbac.manage", "system.backup.manage"}),
    ),
)
MAX_SECTION_CHARS = 2500
_STOPWORDS = {
    "lam", "sao", "the", "nao", "cach", "nhu", "cua", "cho", "em", "anh", "chi", "toi", "minh",
    "la", "gi", "co", "khong", "duoc", "va", "voi", "trong", "o", "dau", "muon", "can", "phai",
    "thi", "de", "nay", "do", "ai", "khi", "bao", "nhieu", "huong", "dan", "su", "dung",
    "giup", "hoi", "ve", "mot", "cac", "nhung", "neu", "roi", "bot", "tro", "ly", "he", "thong",
}


@dataclass(frozen=True, slots=True)
class Section:
    guide: str
    heading: str
    text: str
    heading_words: frozenset[str]
    words: tuple[str, ...]


def fold(text: str) -> str:
    folded = unicodedata.normalize("NFD", text.casefold().replace("đ", "d"))
    return "".join(char for char in folded if not unicodedata.combining(char))


def _words(text: str) -> list[str]:
    """Lower-case words with their accents kept: "cấu" and "câu" stay different."""
    return re.findall(r"[^\W_][\w.]*", unicodedata.normalize("NFC", text.casefold()))


def _query_words(text: str) -> list[str]:
    return [w for w in _words(text) if len(w) >= 2 and fold(w) not in _STOPWORDS]


def _help_dir() -> Path:
    return Path(os.getenv("HELP_DOCS_DIR") or HELP_DIR)


@lru_cache(maxsize=8)
def _sections(path: str, mtime: float, title: str) -> tuple[Section, ...]:
    raw = Path(path).read_text(encoding="utf-8")
    sections: list[Section] = []
    for block in re.split(r"(?m)^## ", raw)[1:]:
        heading, _, body = block.partition("\n")
        body = body.strip()[:MAX_SECTION_CHARS]
        sections.append(
            Section(
                title,
                heading.strip(),
                body,
                frozenset(_words(heading)),
                tuple(_words(f"{heading} {body}")),
            )
        )
    return tuple(sections)


def guides_for(permissions: set[str]) -> list[Guide]:
    return [g for g in GUIDES if not g.permissions or g.permissions & permissions]


def load_sections(guides: list[Guide]) -> list[Section]:
    found: list[Section] = []
    for guide in guides:
        path = _help_dir() / guide.file
        if path.is_file():
            found.extend(_sections(str(path), path.stat().st_mtime, guide.title))
    return found


def _score(section: Section, query: list[str]) -> float:
    counts = Counter(section.words)
    folded = Counter(fold(w) for w in section.words)
    heading_folded = {fold(w) for w in section.heading_words}
    score = 0.0
    for word in set(query):
        exact = counts.get(word, 0)
        loose = folded.get(fold(word), 0)
        # Exact (accented) matches count fully; accent-less ones half, as "câu" ≠ "cấu".
        score += min(exact, 3) + 0.5 * min(loose - exact, 3)
        if word in section.heading_words:
            score += 3
        elif fold(word) in heading_folded:
            score += 1
    text = " ".join(section.words)
    for first, second in zip(query, query[1:], strict=False):
        if f"{first} {second}" in text:
            score += 3
    return score


def search(question: str, permissions: set[str], limit: int = 3) -> dict[str, object]:
    guides = guides_for(permissions)
    sections = load_sections(guides)
    query = _query_words(question)
    scored = sorted(
        ((_score(s, query), -i, s) for i, s in enumerate(sections)),
        key=lambda item: (item[0], item[1]),
        reverse=True,
    )
    top = scored[0][0] if scored else 0
    best = [s for score, _, s in scored[:limit] if score >= max(2.0, top * 0.5)]
    return {
        "guides": [g.title for g in guides],
        "sections": [{"guide": s.guide, "heading": s.heading, "text": s.text} for s in best],
        "topics": [] if best else [f"{s.guide}: {s.heading}" for s in sections],
    }
