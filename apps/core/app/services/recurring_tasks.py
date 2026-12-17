"""Recurring HCNS tasks: when each one falls due, and how HR's checklist is read in.

A task repeats daily, weekly, monthly (a day of the month, or the last day), on lunar
days (mùng 1, ngày rằm) or only on demand (kept as a checklist, never reminded).
``lead_days`` moves the reminder earlier, e.g. buying flowers the day before mùng 1.
"""

from __future__ import annotations

import calendar
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Protocol

from apps.core.app.services.lunar import to_lunar

MANAGE_PERMISSION = "tasks.recurring.manage"
FREQUENCIES = ("daily", "weekly", "monthly", "lunar_monthly", "on_demand")
CATEGORIES = {"hanh_chinh": "Hành chính", "nhan_su": "Nhân sự", "khac": "Khác"}
ASSUMED_NOTE = "Ngày nhắc do hệ thống chọn mặc định, hãy chỉnh lại nếu cần"
WEEKDAYS = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")


class TaskRule(Protocol):
    frequency: str
    weekday: int | None
    month_day: int | None
    lunar_days: list[int] | None
    lead_days: int


def occurs_on(task: TaskRule, day: date) -> bool:
    if task.frequency == "daily":
        return True
    if task.frequency == "weekly":
        return task.weekday is not None and day.weekday() == task.weekday
    if task.frequency == "monthly":
        if task.month_day is None:
            return False
        last = calendar.monthrange(day.year, day.month)[1]
        target = last if task.month_day == -1 else min(task.month_day, last)
        return day.day == target
    if task.frequency == "lunar_monthly":
        lunar = to_lunar(day)
        return lunar.day in (task.lunar_days or [])
    return False


def reminder_for(task: TaskRule, today: date) -> date | None:
    """The occurrence today's reminder is for, or None when nothing is due today."""
    if task.frequency in {"on_demand"}:
        return None
    lead = task.lead_days if task.frequency != "daily" else 0
    occurrence = today + timedelta(days=max(0, lead))
    return occurrence if occurs_on(task, occurrence) else None


def describe_rule(task: TaskRule) -> str:
    if task.frequency == "daily":
        rule = "Hằng ngày"
    elif task.frequency == "weekly":
        rule = f"Hằng tuần, {WEEKDAYS[task.weekday]}" if task.weekday is not None else "Hằng tuần"
    elif task.frequency == "monthly":
        if task.month_day == -1:
            rule = "Ngày cuối mỗi tháng"
        else:
            rule = f"Ngày {task.month_day} hằng tháng" if task.month_day else "Hằng tháng"
    elif task.frequency == "lunar_monthly":
        names = {1: "mùng 1", 15: "ngày rằm"}
        days = [names.get(d, f"ngày {d}") for d in sorted(task.lunar_days or [])]
        rule = "Âm lịch: " + ", ".join(days) if days else "Âm lịch"
    else:
        rule = "Khi phát sinh"
    if task.lead_days and task.frequency not in {"daily", "on_demand"}:
        rule += f" (nhắc trước {task.lead_days} ngày)"
    return rule


def due_line(title: str, task: TaskRule, today: date, occurrence: date) -> str:
    if occurrence == today:
        return f"- {title}"
    when = f"{WEEKDAYS[occurrence.weekday()]} {occurrence:%d/%m}"
    if task.frequency == "lunar_monthly":
        lunar = to_lunar(occurrence)
        label = "mùng 1" if lunar.day == 1 else "rằm" if lunar.day == 15 else f"ngày {lunar.day}"
        when += f", {label} âm lịch"
    return f"- {title} (cho {when})"


# --- reading HR's own checklist -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ParsedRule:
    frequency: str
    weekday: int | None = None
    month_day: int | None = None
    lunar_days: tuple[int, ...] | None = None
    assumed: bool = False  # the sheet did not say which day; HR should check it


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFD", (text or "").casefold().replace("đ", "d"))
    return " ".join("".join(c for c in text if unicodedata.category(c) != "Mn").split())


_MONTH_DAY = re.compile(r"\bngay (\d{1,2})\b")
_WEEKDAY = re.compile(r"\bthu (hai|ba|tu|nam|sau|bay|[2-7])\b|\bchu nhat\b")
_WEEKDAY_INDEX = {
    "hai": 0, "2": 0, "ba": 1, "3": 1, "tu": 2, "4": 2,
    "nam": 3, "5": 3, "sau": 4, "6": 4, "bay": 5, "7": 5,
}  # fmt: skip


def parse_rule(frequency_text: str, note: str | None = None) -> ParsedRule:
    """Map the sheet's "Tần suất" and note to a rule; unclear wording stays on demand."""
    freq = _fold(frequency_text)
    detail = _fold(f"{frequency_text} {note or ''}")
    has_first = "mung 1" in detail
    has_full_moon = re.search(r"\bram\b", detail) is not None
    if has_first or has_full_moon:
        days = tuple(d for d, wanted in ((1, has_first), (15, has_full_moon)) if wanted)
        return ParsedRule("lunar_monthly", lunar_days=days)
    if "hang ngay" in freq:
        return ParsedRule("daily")
    if "hang tuan" in freq:
        match = _WEEKDAY.search(detail)
        if match:
            weekday = 6 if match.group(1) is None else _WEEKDAY_INDEX[match.group(1)]
            return ParsedRule("weekly", weekday=weekday)
        return ParsedRule("weekly", weekday=0, assumed=True)  # start of the week unless stated
    if "hang thang" in freq:
        if "dau thang" in detail:
            return ParsedRule("monthly", month_day=1)
        if "cuoi thang" in detail or "tuan cuoi" in detail:
            return ParsedRule("monthly", month_day=-1)
        match = _MONTH_DAY.search(detail)
        if match and 1 <= int(match.group(1)) <= 31:
            return ParsedRule("monthly", month_day=int(match.group(1)))
        return ParsedRule("monthly", month_day=1, assumed=True)
    return ParsedRule("on_demand")


def rows_from_sheet(rows: list[tuple[Any, ...]], category: str) -> list[dict[str, Any]]:
    """Read a "Danh sách công việc" sheet: a header row with "Tần suất", then one task per row."""
    tasks: list[dict[str, Any]] = []
    header: dict[str, int] | None = None
    for row in rows:
        cells = ["" if v is None else str(v).strip() for v in row]
        folded = [_fold(c) for c in cells]
        if header is None:
            if "tan suat" in folded:
                header = {name: index for index, name in enumerate(folded) if name}
            continue
        title_index = header.get("cong viec", header.get("hang muc"))
        if title_index is None:
            return tasks
        title = cells[title_index] if title_index < len(cells) else ""
        if not title:
            continue
        frequency = cells[header["tan suat"]] if header["tan suat"] < len(cells) else ""
        note_index = header.get("ghi chu")
        note_parts = [
            c for i, c in enumerate(cells) if c and i not in {title_index, header["tan suat"], 0}
        ]
        note = cells[note_index] if note_index is not None and note_index < len(cells) else ""
        extra = " · ".join(p for p in note_parts if p not in {note, title})
        rule = parse_rule(frequency, f"{note} {extra}")
        tasks.append(
            {
                "title": title[:300],
                "category": category,
                "frequency": rule.frequency,
                "weekday": rule.weekday,
                "month_day": rule.month_day,
                "lunar_days": list(rule.lunar_days) if rule.lunar_days else None,
                "note": " · ".join(
                    p
                    for p in (
                        frequency,
                        note,
                        extra,
                        ASSUMED_NOTE if rule.assumed else "",
                    )
                    if p
                )[:1000]
                or None,
            }
        )
    return tasks
