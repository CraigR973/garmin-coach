"""Batch 341 (DS328-07): a weekly review is skipped only for a week mostly away.

A holiday that began on the review's own Sunday once skipped the review of the full week
before it; the next Sunday's skip (a week wholly away) is the intended case. The dates here
are invented.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from src.services.holiday_pause import HolidayWindow, week_mostly_away

SUNDAY = date(2032, 6, 13)
PAUSED = datetime(2032, 5, 18, 8, 0)


def _away(start: date, end: date) -> HolidayWindow:
    return HolidayWindow(start_date=start, end_date=end, paused_at_utc=PAUSED)


@pytest.mark.parametrize(
    ("windows", "skipped"),
    [
        # The case that was wrong: the holiday began on the review's own Sunday.
        ([_away(date(2032, 6, 13), date(2032, 6, 26))], False),
        # The intended skip: the whole week away.
        ([_away(date(2032, 6, 5), date(2032, 6, 18))], True),
        # Most of the week away (Thu-Sun, four of seven days).
        ([_away(date(2032, 6, 10), date(2032, 6, 16))], True),
        # Less than most (Fri-Sun, three of seven).
        ([_away(date(2032, 6, 11), date(2032, 6, 16))], False),
        # Two short trips that add up to most of the week.
        (
            [
                _away(date(2032, 6, 7), date(2032, 6, 8)),
                _away(date(2032, 6, 11), date(2032, 6, 12)),
            ],
            True,
        ),
        # Back early: a resume moves the end to the day before it (Mon-Tue away).
        ([_away(date(2032, 6, 7), date(2032, 6, 8))], False),
        ([], False),
    ],
)
def test_only_a_week_mostly_away_skips_its_review(
    windows: list[HolidayWindow], skipped: bool
) -> None:
    assert week_mostly_away(windows, SUNDAY) is skipped
