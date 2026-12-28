"""The next date of a repeating task, for accounts the server can't read."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
MODE_AFTER_COMPLETION = "after_completion"
MONTHS = {"MONTHLY": 1, "YEARLY": 12}
DAYS = {"DAILY": 1, "WEEKLY": 7}


@dataclass(frozen=True)
class Rule:
    """The part of RRULE that Mise uses: FREQ, INTERVAL and (weekly only) BYDAY."""

    frequency: str
    interval: int = 1
    weekdays: frozenset[int] = frozenset()

    @classmethod
    def parse(cls, text: str) -> Rule:
        """Read a rule; raises `ValueError` when Mise does not know it."""
        parts = dict(
            part.split("=", 1)
            for part in text.strip().upper().removeprefix("RRULE:").split(";")
            if part
        )
        frequency = parts.pop("FREQ", "")
        interval = int(parts.pop("INTERVAL", "1"))
        days = parts.pop("BYDAY", "")
        weekdays = frozenset(
            WEEKDAYS.index(day.strip()) for day in days.split(",") if day
        )
        if (
            parts
            or frequency not in (*MONTHS, *DAYS)
            or interval < 1
            or (weekdays and frequency != "WEEKLY")
        ):
            msg = f"Unknown recurrence rule: {text}"
            raise ValueError(msg)
        return cls(frequency, interval, weekdays)

    def advance(self, day: date) -> date:
        """Move a date by one interval."""
        if self.frequency in DAYS:
            return day + timedelta(days=DAYS[self.frequency] * self.interval)
        months = day.month - 1 + MONTHS[self.frequency] * self.interval
        year, month = day.year + months // 12, months % 12 + 1
        return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))

    def next_after(self, day: date) -> date:
        """Return the first occurrence after a date that is one itself."""
        if not self.weekdays:
            return self.advance(day)
        monday = day - timedelta(days=day.weekday())
        following = day + timedelta(days=1)
        while (
            following.weekday() not in self.weekdays
            or (following - monday).days // 7 % self.interval
        ):
            following += timedelta(days=1)
        return following


def next_date(rule: Rule, mode: str, previous: date | None, completed: date) -> date:
    """Return the to-do date of the task after the one completed on this day."""
    if mode == MODE_AFTER_COMPLETION:
        return rule.advance(completed)
    following = rule.next_after(previous or completed)
    # Skip missed dates, so an overdue task does not pile up.
    while following <= completed:
        following = rule.next_after(following)
    return following
