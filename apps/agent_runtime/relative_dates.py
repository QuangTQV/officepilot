"""Turn Vietnamese relative dates ("thứ Sáu tuần sau", "ngày mai") into calendar dates.

A 9B model miscounted weekdays even with a calendar table in the prompt, so the
worker resolves the phrases in code and hands the model the answer. Accents are
optional because people often type without them.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

WEEKDAYS_VI = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")

_WEEKDAY_WORDS = {
    "hai": 0, "2": 0, "ba": 1, "3": 1, "tu": 2, "4": 2,
    "nam": 3, "5": 3, "sau": 4, "6": 4, "bay": 5, "7": 5,
}  # fmt: skip
_WEEK_OFFSETS = (("tuan sau nua", 2), ("tuan nay", 0), ("tuan sau", 1), ("tuan toi", 1))
_QUALIFIER = re.compile(r"\b(tuan sau nua|tuan nay|tuan sau|tuan toi)\b")
_DAY_WORDS = (
    (re.compile(r"\bhom nay\b"), 0),
    (re.compile(r"\b(?:ngay|sang|chieu|toi) mai\b"), 1),
    # Bare "mai" ("Mai em đi muộn"), but not the name after a form of address ("chị Mai")
    # and not the vague "mai mốt".
    (
        re.compile(
            r"(?<!ngay )(?<!sang )(?<!chieu )(?<!toi )(?<!chi )(?<!co )(?<!ba )(?<!ong )"
            r"(?<!ban )(?<!anh )(?<!chu )(?<!bac )(?<!thay )(?<!ten )(?<!em )\bmai\b(?! mot)"
        ),
        1,
    ),
    (re.compile(r"\b(?:ngay kia|ngay mot)\b"), 2),
)
_WEEKDAY = re.compile(
    r"\b(?:thu\s*(hai|ba|tu|nam|sau|bay|[2-7])|(chu nhat|cn))\b"
    r"(?:\s*,?\s*(tuan sau nua|tuan nay|tuan sau|tuan toi))?"
)


# "nếu bận thì chuyển qua thứ Hai", "hoặc", "cứ chọn ngày nào": the sender offers options.
_ALTERNATIVES = re.compile(
    r"\bhoac\b|\bneu\b.{0,60}\bthi\b|\bchuyen (?:qua|sang)\b|\bnao cung duoc\b"
    r"|\b(?:cu|tu|giup) chon\b|\bchon (?:giup|ho)\b"
)


_EXPLICIT_DATE = re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{4})?\b|\b\d{1,2}\s*-\s*(?=\d{1,2}/)")


def offers_date_options(text: str, today: date) -> bool:
    """Words of choice plus two or more dates: "thứ Sáu tuần sau, nếu bận thì thứ Hai"."""
    if not _ALTERNATIVES.search(_fold(unicodedata.normalize("NFC", text[:2000]))):
        return False
    mentions = len(resolve_relative_dates(text, today)) + len(_EXPLICIT_DATE.findall(text[:2000]))
    return mentions >= 2


@dataclass(frozen=True, slots=True)
class ResolvedDate:
    phrase: str
    value: date
    assumed: bool = False  # weekday without "tuần này/sau": the next one is assumed
    week_inferred: bool = False  # week taken from elsewhere in the sentence


def _fold(text: str) -> str:
    """Lower-case and strip accents one character at a time, so offsets still match."""
    out = []
    for char in text.casefold():
        if char == "đ":
            out.append("d")
            continue
        base = unicodedata.normalize("NFD", char)[0]
        out.append(base if len(base) == 1 else char)
    return "".join(out)


def resolve_relative_dates(text: str, today: date, limit: int = 6) -> list[ResolvedDate]:
    text = unicodedata.normalize("NFC", text[:2000])
    folded = _fold(text)
    found: list[tuple[int, ResolvedDate]] = []
    for pattern, offset in _DAY_WORDS:
        for match in pattern.finditer(folded):
            phrase = text[match.start() : match.end()]
            found.append((match.start(), ResolvedDate(phrase, today + timedelta(days=offset))))
    monday = today - timedelta(days=today.weekday())
    weeks = dict(_WEEK_OFFSETS)
    # "Tuần tới em nghỉ thứ Ba và thứ Năm": one week named anywhere applies to bare weekdays.
    named_weeks = {weeks[m.group(1)] for m in _QUALIFIER.finditer(folded)}
    shared_week = next(iter(named_weeks)) if len(named_weeks) == 1 else None
    for match in _WEEKDAY.finditer(folded):
        if not match.group(2) and text[match.start() : match.start() + 3].casefold() not in {
            "thứ",
            "thu",
        }:
            continue  # "thử ba lần" folds to the same letters as "thứ Ba"
        weekday = 6 if match.group(2) else _WEEKDAY_WORDS[match.group(1)]
        qualifier = match.group(3)
        phrase = " ".join(text[match.start() : match.end()].split())
        if qualifier or shared_week is not None:
            week = weeks[qualifier] if qualifier else shared_week
            value = monday + timedelta(days=7 * week + weekday)
            found.append((match.start(), ResolvedDate(phrase, value, week_inferred=not qualifier)))
        elif named_weeks:
            continue  # several weeks named: which one this weekday belongs to is unclear
        else:
            ahead = (weekday - today.weekday()) % 7 or 7
            found.append((match.start(), ResolvedDate(phrase, today + timedelta(days=ahead), True)))
    found.sort(key=lambda item: item[0])
    seen: set[tuple[str, date]] = set()
    result = []
    for _, item in found:
        key = (_fold(item.phrase), item.value)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result[:limit]


def _label(item: ResolvedDate) -> str:
    label = f"'{item.phrase}' = {WEEKDAYS_VI[item.value.weekday()]} {item.value:%d/%m/%Y}"
    return label + (" (hiểu là ngày sắp tới gần nhất)" if item.assumed else "")


def relative_date_lines(text: str, today: date) -> list[str]:
    resolved = resolve_relative_dates(text, today)
    if offers_date_options(text, today):
        # A bare "thứ Hai" offered as a fallback may mean the week after: do not pin it.
        known = "; ".join(_label(item) for item in resolved if not item.week_inferred)
        return [
            "- Tin nhắn nêu nhiều phương án ngày"
            + (f" ({known})" if known else "")
            + ". Không tự chọn và không soạn đơn: hỏi người gửi chốt một ngày cụ thể."
        ]
    if not resolved:
        return []
    return [
        "- Ngày trong tin nhắn đã được hệ thống quy đổi (dùng đúng các ngày này, "
        "không tự tính lại): " + "; ".join(_label(item) for item in resolved) + "."
    ]


DATE_DRAFTING_TOOLS = frozenset({"submit_leave_request", "report_attendance_exception"})


def mentions_a_date(text: str, today: date) -> bool:
    """The message names at least one concrete or relative day."""
    sample = text[:2000]
    return bool(_EXPLICIT_DATE.search(sample) or resolve_relative_dates(sample, today, limit=1))


def withhold_leave_drafting(tool_names: set[str], message: str, today: date) -> set[str]:
    """Tools to hide for this message: the model picked a date itself when offered options."""
    drafting = tool_names & DATE_DRAFTING_TOOLS
    if drafting and offers_date_options(message, today):
        return drafting
    return set()
