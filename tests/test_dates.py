from datetime import date

import pytest

from app.agent.dates import resolve_day, resolve_time

SAT = date(2026, 12, 12)  # a Saturday


@pytest.mark.parametrize("text, expected", [
    ("next Tuesday", date(2026, 12, 15)),
    ("Tuesday", date(2026, 12, 15)),
    ("on tue", date(2026, 12, 15)),
    ("this coming Monday", date(2026, 12, 14)),
    ("Saturday", date(2026, 12, 19)),  # same weekday as today -> next week
    ("today", SAT),
    ("tomorrow", date(2026, 12, 13)),
    ("2026-12-20", date(2026, 12, 20)),
    ("Dec 18", date(2026, 12, 18)),
    ("18th December", date(2026, 12, 18)),
    ("January 5", date(2027, 1, 5)),  # no year and already past -> next year
    ("sometime soon", None),
    ("2026-02-30", None),
])
def test_resolve_day(text, expected):
    assert resolve_day(text, SAT) == expected


@pytest.mark.parametrize("text, expected", [
    ("3pm", (15, 0)), ("3:30 PM", (15, 30)), ("15:00", (15, 0)), ("10 am", (10, 0)),
    ("12am", (0, 0)), ("noon", (12, 0)), ("25:00", None), ("afternoon", None),
])
def test_resolve_time(text, expected):
    assert resolve_time(text) == expected
