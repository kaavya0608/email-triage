"""Deterministic date resolution.

7B models are unreliable at weekday arithmetic ("next Tuesday" -> wrong date),
so the LLM copies the day phrase from the email and this module resolves it.
"""

import re
from datetime import date, datetime, timedelta

_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_FORMATS = ["%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y",
            "%d %B", "%d %b", "%B %d", "%b %d", "%d/%m/%Y", "%d/%m"]


def resolve_day(text: str, today: date) -> date | None:
    """Turn 'next Tuesday', 'tomorrow', 'Dec 15', '2026-12-15', '15th December' into a date.

    Weekday names (with or without 'next'/'this'/'on') mean the first such day
    AFTER today. Dates without a year roll forward to next year if already past.
    """
    t = text.strip().lower()
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", t)  # 15th -> 15
    t = re.sub(r"[,.]", " ", t)
    t = re.sub(r"\b(on|the|of|this coming|coming)\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip()

    if t in ("today",):
        return today
    if t in ("tomorrow", "tmrw"):
        return today + timedelta(days=1)
    if t in ("day after tomorrow",):
        return today + timedelta(days=2)

    for i, name in enumerate(_WEEKDAYS):
        if re.search(rf"\b({name}|{name[:3]})\b", t):
            ahead = (i - today.weekday()) % 7 or 7
            return today + timedelta(days=ahead)

    for fmt in _FORMATS:
        try:
            parsed = datetime.strptime(t, fmt).date()
        except ValueError:
            continue
        if "%Y" not in fmt:
            parsed = parsed.replace(year=today.year)
            if parsed < today:
                parsed = parsed.replace(year=today.year + 1)
        return parsed
    return None


def resolve_time(text: str) -> tuple[int, int] | None:
    """'15:00', '3pm', '3:30 PM', '10 am', 'noon' -> (hour, minute)."""
    t = text.strip().lower().replace(".", "")
    if t in ("noon", "midday"):
        return 12, 0
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", t)
    if not m:
        return None
    hour, minute, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ampm == "pm" and hour < 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute
