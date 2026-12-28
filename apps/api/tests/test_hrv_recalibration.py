"""Batch 271 — a moved goalpost, noticed by us instead of by Mark.

Garmin once raised the floor of his HRV band for two days and took it back, and both
mornings went Red although his own reading had held. ``tests/moved_band.py`` is an invented
series with the same shape: the two artifact mornings, then a genuine crash.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from statistics import median

from src.models.coaching import DailyMetric
from src.services.hrv_recalibration import (
    BAND_REFERENCE_WINDOW_DAYS,
    MIN_REFERENCE_SAMPLES,
    READING_REFERENCE_WINDOW_DAYS,
    detect_hrv_recalibration,
    is_band_artifact,
)
from tests.moved_band import (
    CEILING_LOWERED,
    CRASH,
    FLOOR_RAISED,
    FLOOR_STILL_RAISED,
    SERIES,
    STILL_LOW,
)

USER_ID = uuid.uuid4()


def _row(day: date, overnight: int, weekly: int, floor: int, ceiling: int) -> DailyMetric:
    return DailyMetric(
        user_id=USER_ID,
        calendar_date=day,
        phase="morning",
        hrv_last_night_avg_ms=overnight,
        hrv_weekly_avg_ms=weekly,
        hrv_baseline_low_ms=floor,
        hrv_baseline_high_ms=ceiling,
    )


def _rows() -> list[DailyMetric]:
    return [_row(*entry) for entry in SERIES]


def _event_on(day: date) -> dict:
    rows = _rows()
    subject = next(row for row in rows if row.calendar_date == day)
    history = [row for row in rows if row.calendar_date < day]
    return detect_hrv_recalibration(subject, history)


def test_the_two_raised_mornings_are_the_only_recalibrations() -> None:
    """An artifact on the two mornings the floor was up, and on no other of the last seven.

    This is 271's acceptance criterion, and it is asserted over a history longer than every
    window the detector reads - see ``tests/moved_band.py``.
    """
    flagged = [day for day, *_ in SERIES[-7:] if is_band_artifact(_event_on(day))]
    assert flagged == [FLOOR_RAISED, FLOOR_STILL_RAISED]


def test_the_first_names_the_movement_and_the_held_reading() -> None:
    event = _event_on(FLOOR_RAISED)
    assert event["status"] == "recalibrated"
    assert event["source"] == "garmin_supplied_band"
    # The fortnight before holds seven floors of 56 and seven of 57.
    assert event["bandLow"]["currentMs"] == 58.0
    assert event["bandLow"]["referenceMs"] == 56.5
    assert event["bandLow"]["deltaMs"] == 1.5
    assert event["bandLow"]["sampleCount"] == BAND_REFERENCE_WINDOW_DAYS
    # The reading did not merely hold, it rose: 61 ms against a trailing 56.
    assert event["overnightReading"]["currentMs"] == 61.0
    assert event["overnightReading"]["referenceMs"] == 56.0
    assert event["overnightReading"]["deltaMs"] == 5.0
    assert event["overnightReading"]["sampleCount"] == READING_REFERENCE_WINDOW_DAYS
    assert "did not" in event["reason"]


def test_the_second_is_caught_although_the_floor_did_not_move_that_day() -> None:
    """The floor rose on the first morning and *stayed* up on the second.

    A day-over-day detector sees one movement and calls the second morning normal, though
    it is the second Red. This is why the comparison is against a trailing reference rather
    than against yesterday.
    """
    by_date = {row.calendar_date: row for row in _rows()}
    assert (
        by_date[FLOOR_RAISED].hrv_baseline_low_ms
        == by_date[FLOOR_STILL_RAISED].hrv_baseline_low_ms
        == 58
    )
    event = _event_on(FLOOR_STILL_RAISED)
    assert event["status"] == "recalibrated"
    assert event["bandLow"]["referenceMs"] == 57.0
    assert event["bandLow"]["deltaMs"] == 1.0


def test_a_moved_ceiling_alone_is_not_an_artifact() -> None:
    """Ceiling 70 -> 69, the floor back where it was, the reading holding.

    The Red rule compares against the floor, so a falling ceiling cannot have
    caused a Red and must not suppress one.
    """
    event = _event_on(CEILING_LOWERED)
    assert event["status"] == "no_movement"
    assert not is_band_artifact(event)
    assert event["bandHigh"]["deltaMs"] == -1.0
    assert "ceiling" in event["reason"]


def test_a_genuine_crash_against_a_steady_floor_is_not_an_artifact() -> None:
    """Overnight 48 ms, floor unmoved at 57. This Red is real."""
    event = _event_on(CRASH)
    assert event["status"] == "no_movement"
    assert not is_band_artifact(event)
    assert event["overnightReading"]["currentMs"] == 48.0


def test_the_morning_after_the_crash_is_also_left_alone() -> None:
    event = _event_on(STILL_LOW)
    assert not is_band_artifact(event)


def test_a_missing_history_is_unknown_never_no_movement() -> None:
    """An absent history is not evidence of a stable band."""
    rows = _rows()
    subject = next(row for row in rows if row.calendar_date == FLOOR_RAISED)
    thin = [row for row in rows if row.calendar_date < FLOOR_RAISED][: MIN_REFERENCE_SAMPLES - 1]
    event = detect_hrv_recalibration(subject, thin)
    assert event["status"] == "unknown"
    assert not is_band_artifact(event)

    assert detect_hrv_recalibration(None, rows)["status"] == "unknown"


def test_a_band_that_moves_with_the_man_is_not_an_artifact() -> None:
    """The distinguishing test, stated as its own case.

    The same floor movement, but his overnight reading falls with it.
    Suppressing that would be suppressing a real signal.
    """
    history = [_row(date(2026, 3, 10 + i), 62, 62, 57, 70) for i in range(8)]
    subject = _row(date(2026, 3, 18), 50, 58, 58, 70)
    event = detect_hrv_recalibration(subject, history)
    assert event["status"] == "band_and_reading_moved"
    assert not is_band_artifact(event)


def test_a_reading_just_inside_tolerance_still_counts_as_held() -> None:
    """The tolerance is exercised directly, not via a day that happens to sit in it.

    Both artifact mornings of the series sit *above* their reading reference, so nothing
    there probes this boundary. This case does.
    """
    history = [_row(date(2026, 3, 4 + i), 60, 61, 57, 70) for i in range(14)]
    inside = _row(date(2026, 3, 18), 58, 59, 58, 70)  # 2 ms under a median of 60
    assert detect_hrv_recalibration(inside, history)["status"] == "recalibrated"

    outside = _row(date(2026, 3, 18), 57, 59, 58, 70)  # 3 ms under
    assert detect_hrv_recalibration(outside, history)["status"] == "band_and_reading_moved"


def test_the_reading_reference_is_shorter_than_the_bands_and_that_is_load_bearing() -> None:
    """A long reading window cannot fire during a drift, which is when it must.

    The overnight reading declines for a week while Garmin's floor steps up. Measured
    over 14 days the second morning's reading sits about 3 ms under its median purely
    because of that drift, so the detector would call a genuine band artifact a real
    deterioration and stay silent for the entire period a vendor recalibration is most
    likely. Over 7 days the same reading is *above* its median, which is the true answer
    to the acute question.
    """
    assert READING_REFERENCE_WINDOW_DAYS < BAND_REFERENCE_WINDOW_DAYS

    event = _event_on(FLOOR_STILL_RAISED)
    assert event["status"] == "recalibrated"
    assert event["readingReferenceWindowDays"] == READING_REFERENCE_WINDOW_DAYS
    assert event["overnightReading"]["deltaMs"] is not None
    assert event["overnightReading"]["deltaMs"] >= 0

    # The same day, judged against the band's longer window, inverts.
    rows = _rows()
    subject = next(r for r in rows if r.calendar_date == FLOOR_STILL_RAISED)
    window_start = FLOOR_STILL_RAISED - timedelta(days=BAND_REFERENCE_WINDOW_DAYS)
    long_history = [r for r in rows if window_start <= r.calendar_date < FLOOR_STILL_RAISED]
    long_median = median(
        float(r.hrv_last_night_avg_ms) for r in long_history if r.hrv_last_night_avg_ms is not None
    )
    assert float(subject.hrv_last_night_avg_ms or 0) < long_median - 2.0
