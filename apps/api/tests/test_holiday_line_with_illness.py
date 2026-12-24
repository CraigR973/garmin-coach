"""The holiday line stays silent while a recorded illness covers the morning (item 7291b8e9).

Two mornings in December named the holiday as the likely cause of an HRV dip, with its
settle date, on mornings whose call rested on a reported cold and gave the cold's own date.
The line could not tell the two apart: it names the holiday for any dip in his 7-day HRV
average up to the holiday's settle date. When an illness (or alcohol) on record also covers
the morning, the app cannot say which one a dip belongs to, so it leaves the cause to the
model's rule, as it already does when two separate trips cover a morning.

Dates and figures here are invented (the holiday of ``test_batch_404_holiday_cause``).
"""

from __future__ import annotations

from datetime import date

from src.services.disruption_cause import cause_line, place_cause_line
from src.services.recorded_disruptions import BASIS_NOTE, RecordedDisruption
from tests.test_batch_404_holiday_cause import (
    HOLIDAY,
    JOURNEY_HOME,
    _packet,
    _signal,
)

#: A morning inside the holiday's settle week, five mornings after he came home.
MORNING = date(2026, 3, 15)


def _cold(first: date) -> RecordedDisruption:
    return RecordedDisruption(
        reason="illness",
        start_date=first,
        end_date=first,
        first_morning=first,
        last_morning=first,
        basis=BASIS_NOTE,
    )


def _drink(first: date) -> RecordedDisruption:
    return RecordedDisruption(
        reason="alcohol",
        start_date=first,
        end_date=first,
        first_morning=first,
        last_morning=first,
        basis=BASIS_NOTE,
    )


WEEK_DIP = _signal("hrv_7_day", streak=6)


def test_the_holiday_is_still_named_with_no_illness_on_record() -> None:
    line = cause_line(_packet(MORNING, WEEK_DIP))
    assert line is not None and line.startswith("Your holiday")


def test_an_ongoing_cold_on_the_morning_silences_the_line() -> None:
    packet = _packet(MORNING, WEEK_DIP, items=(HOLIDAY, JOURNEY_HOME, _cold(MORNING)))
    assert cause_line(packet) is None


def test_a_cold_still_settling_silences_the_line() -> None:
    packet = _packet(MORNING, WEEK_DIP, items=(HOLIDAY, JOURNEY_HOME, _cold(date(2026, 3, 12))))
    assert cause_line(packet) is None


def test_a_night_of_drinking_inside_its_week_silences_the_line() -> None:
    packet = _packet(MORNING, WEEK_DIP, items=(HOLIDAY, JOURNEY_HOME, _drink(date(2026, 3, 13))))
    assert cause_line(packet) is None


def test_a_cold_whose_week_has_passed_leaves_the_line() -> None:
    packet = _packet(MORNING, WEEK_DIP, items=(HOLIDAY, JOURNEY_HOME, _cold(date(2026, 2, 20))))
    line = cause_line(packet)
    assert line is not None and line.startswith("Your holiday")


def test_the_brief_carries_no_holiday_line_on_a_morning_with_a_cold() -> None:
    packet = _packet(MORNING, WEEK_DIP, items=(HOLIDAY, JOURNEY_HOME, _cold(MORNING)))
    brief = "## Today's call\n\nNo training today · Still recovering\n\nThe cold comes first.\n"
    assert "Your holiday" not in place_cause_line(packet, brief)
