from __future__ import annotations

import os
from datetime import date, timedelta

WEEKDAY_CODES = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4, "SAT": 5, "SUN": 6}


def working_weekdays() -> set[int]:
    configured = os.getenv("WORKING_DAYS", "MON-FRI").strip().upper()
    if configured == "MON-FRI":
        return {0, 1, 2, 3, 4}
    days = {
        WEEKDAY_CODES[part.strip()]
        for part in configured.split(",")
        if part.strip() in WEEKDAY_CODES
    }
    return days or {0, 1, 2, 3, 4}


def holidays() -> set[date]:
    result = set()
    for value in os.getenv("HR_HOLIDAYS", "").split(","):
        try:
            result.add(date.fromisoformat(value.strip()))
        except ValueError:
            continue
    return result


def day_slots(
    start: date,
    end: date,
    start_session: str,
    end_session: str,
    current: date,
    configured_weekdays: set[int] | None = None,
    configured_holidays: set[date] | None = None,
) -> set[str]:
    if current.weekday() not in (
        configured_weekdays if configured_weekdays is not None else working_weekdays()
    ) or current in (configured_holidays if configured_holidays is not None else holidays()):
        return set()
    if start == end:
        if start_session == end_session == "full":
            return {"am", "pm"}
        if start_session == end_session:
            return {start_session}
        return {"am", "pm"}
    if current == start:
        return {"am", "pm"} if start_session == "full" else {start_session}
    if current == end:
        return {"am", "pm"} if end_session == "full" else {end_session}
    return {"am", "pm"}


def count_workdays(
    start: date,
    end: date,
    start_session: str = "full",
    end_session: str = "full",
    configured_weekdays: set[int] | None = None,
    configured_holidays: set[date] | None = None,
) -> float:
    if end < start:
        return 0.0
    total = 0.0
    current = start
    while current <= end:
        total += (
            len(
                day_slots(
                    start,
                    end,
                    start_session,
                    end_session,
                    current,
                    configured_weekdays,
                    configured_holidays,
                )
            )
            / 2
        )
        current += timedelta(days=1)
    return total
