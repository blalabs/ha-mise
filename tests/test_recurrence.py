"""Tests for the next date of repeating tasks."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.mise.recurrence import Rule, next_date


@pytest.mark.parametrize(
    ("rule", "previous", "completed", "expected"),
    [
        ("FREQ=DAILY", "2026-12-28", "2026-12-28", "2026-12-29"),
        ("RRULE:FREQ=DAILY;INTERVAL=3", "2026-12-20", "2026-12-28", "2026-12-29"),
        ("FREQ=WEEKLY;INTERVAL=2", "2026-12-28", "2026-12-28", "2027-01-11"),
        ("FREQ=WEEKLY;BYDAY=MO,TH", "2026-12-28", "2026-12-28", "2026-12-31"),
        ("FREQ=WEEKLY;BYDAY=MO,TH", "2026-12-31", "2026-12-31", "2027-01-04"),
        (
            "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO",
            "2026-12-28",
            "2026-12-28",
            "2027-01-11",
        ),
        ("FREQ=MONTHLY", "2027-01-31", "2027-01-31", "2027-02-28"),
        ("FREQ=MONTHLY;INTERVAL=2", "2026-12-15", "2026-12-15", "2027-02-15"),
        ("FREQ=YEARLY", "2028-02-29", "2028-02-29", "2029-02-28"),
        ("FREQ=WEEKLY", None, "2026-12-28", "2027-01-04"),
    ],
)
def test_schedule(
    rule: str, previous: str | None, completed: str, expected: str
) -> None:
    """The next date follows the rule and skips missed ones."""
    before = date.fromisoformat(previous) if previous else None
    following = next_date(
        Rule.parse(rule), "schedule", before, date.fromisoformat(completed)
    )
    assert following == date.fromisoformat(expected)


def test_after_completion_counts_from_the_day_it_was_done() -> None:
    """The old date does not matter."""
    rule = Rule.parse("FREQ=DAILY;INTERVAL=3")
    done = date(2026, 12, 28)
    assert next_date(rule, "after_completion", date(2026, 12, 1), done) == date(
        2026, 12, 31
    )


@pytest.mark.parametrize(
    "rule",
    [
        "",
        "FREQ=HOURLY",
        "FREQ=DAILY;COUNT=3",
        "FREQ=DAILY;INTERVAL=0",
        "FREQ=DAILY;BYDAY=MO",
        "FREQ=WEEKLY;BYDAY=XX",
        "nonsense",
    ],
)
def test_unknown_rules_are_refused(rule: str) -> None:
    """Never guess a date."""
    with pytest.raises(ValueError):  # noqa: PT011
        Rule.parse(rule)
