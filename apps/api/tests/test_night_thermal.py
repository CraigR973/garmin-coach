"""Batch 268 — the bedroom peak is measured over the night, not the day.

``NIGHTS`` is an invented fortnight and two nights after it, each with the two figures the
app once gave for the same room:

* ``old_rule_peak`` is what ``_temperature_peaks``/``_indoor_peaks`` computed before this
  batch — every reading in the period, anything from 18:00 local attributed to the next
  morning, keep the maximum. The weekly review showed it, and Mark was right to dispute it.
* ``sleep_window_peak`` is the maximum between ``sleep_start_utc`` and ``sleep_end_utc`` —
  the hours he was actually asleep, which is what the morning brief has always shown.

The gap between the two columns is the bug: two or three degrees every night, enough to
turn a bedroom that stayed cool into a week of "thermal disruption".
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from src.models.coaching import Sleep, TemperatureReading
from src.services.night_thermal import night_indoor_peaks
from src.services.reviews import (
    THERMAL_DISRUPTION_C,
    ReviewThermalNight,
    compute_review_rollup,
)

LONDON = ZoneInfo("Europe/London")


@dataclass(frozen=True)
class RoomNight:
    wake_date: date
    old_rule_peak: float
    sleep_window_peak: float
    sleep_start_local: time
    sleep_end_local: time


# In June, so London is an hour ahead of UTC. See the module docstring.
NIGHTS: tuple[RoomNight, ...] = (
    RoomNight(date(2032, 6, 7), 21.30, 18.30, time(22, 10), time(6, 0)),
    RoomNight(date(2032, 6, 8), 20.60, 17.60, time(23, 5), time(6, 45)),
    RoomNight(date(2032, 6, 9), 22.10, 18.85, time(22, 50), time(7, 5)),
    RoomNight(date(2032, 6, 10), 21.05, 18.05, time(22, 35), time(6, 30)),
    RoomNight(date(2032, 6, 11), 20.45, 17.95, time(23, 15), time(6, 50)),
    RoomNight(date(2032, 6, 12), 21.75, 19.40, time(23, 40), time(7, 20)),
    RoomNight(date(2032, 6, 13), 22.40, 18.70, time(22, 20), time(6, 40)),
    RoomNight(date(2032, 6, 14), 21.60, 18.15, time(22, 45), time(6, 20)),
    RoomNight(date(2032, 6, 15), 20.90, 17.35, time(22, 5), time(5, 55)),
    RoomNight(date(2032, 6, 16), 19.55, 17.80, time(23, 20), time(7, 0)),
    RoomNight(date(2032, 6, 17), 20.75, 18.60, time(22, 30), time(6, 35)),
    RoomNight(date(2032, 6, 18), 19.70, 17.90, time(22, 55), time(6, 10)),
    RoomNight(date(2032, 6, 19), 21.15, 19.25, time(23, 50), time(7, 30)),
    RoomNight(date(2032, 6, 20), 20.85, 18.45, time(22, 15), time(6, 25)),
    # The one genuinely warm night, and the reason the threshold must not be tuned away.
    RoomNight(date(2032, 6, 21), 22.30, 20.60, time(22, 40), time(6, 5)),
    RoomNight(date(2032, 6, 22), 21.45, 19.10, time(22, 25), time(6, 30)),
)
#: The night the tests of one night use.
WAKE = date(2032, 6, 18)


def _utc(local: datetime) -> datetime:
    """Local wall-clock to the UTC-naive form the ``*_utc`` columns hold."""
    return local.replace(tzinfo=LONDON).astimezone(UTC).replace(tzinfo=None)


def _reading(user_id: uuid.UUID, local: datetime, celsius: float) -> TemperatureReading:
    return TemperatureReading(user_id=user_id, captured_at_utc=_utc(local), temperature_c=celsius)


def _sleep(user_id: uuid.UUID, night: RoomNight) -> Sleep:
    wake = night.wake_date
    return Sleep(
        user_id=user_id,
        calendar_date=wake,
        sleep_start_utc=_utc(datetime.combine(wake - timedelta(days=1), night.sleep_start_local)),
        sleep_end_utc=_utc(datetime.combine(wake, night.sleep_end_local)),
    )


def _two_readings_a_night(
    user_id: uuid.UUID, nights: tuple[RoomNight, ...]
) -> tuple[list[TemperatureReading], list[Sleep]]:
    """The daytime peak, and the peak while he was asleep.

    The daytime reading is placed at 14:07 on the wake date, which is exactly
    where the old rule put it — before 18:00, so attributed to that same morning.
    """
    rows: list[TemperatureReading] = []
    sleeps: list[Sleep] = []
    for night in nights:
        rows.append(
            _reading(
                user_id,
                datetime.combine(night.wake_date, time(14, 7)),
                night.old_rule_peak,
            )
        )
        rows.append(
            _reading(
                user_id,
                datetime.combine(night.wake_date, time(2, 30)),
                night.sleep_window_peak,
            )
        )
        sleeps.append(_sleep(user_id, night))
    return rows, sleeps


def _peaks_for(nights: tuple[RoomNight, ...]) -> dict[date, float]:
    user_id = uuid.uuid4()
    rows, sleeps = _two_readings_a_night(user_id, nights)
    result = night_indoor_peaks(
        rows,
        sleeps,
        start=nights[0].wake_date,
        end=nights[-1].wake_date,
        timezone_name="Europe/London",
    )
    return {day: peak.peak_c for day, peak in result.items()}


def _window(start: date, end: date) -> tuple[RoomNight, ...]:
    return tuple(n for n in NIGHTS if start <= n.wake_date <= end)


def _disruption_nights(peaks: dict[date, float]) -> int:
    return sum(1 for value in peaks.values() if value >= THERMAL_DISRUPTION_C)


def test_an_afternoon_reading_is_not_the_bedroom() -> None:
    """The defect in one fixture: 21.6 at 14:07, 17.9 asleep — report 17.9."""
    user_id = uuid.uuid4()
    wake = WAKE
    rows = [
        _reading(user_id, datetime.combine(wake, time(14, 7)), 21.6),
        _reading(user_id, datetime.combine(wake, time(2, 30)), 17.9),
    ]
    sleeps = [
        Sleep(
            user_id=user_id,
            calendar_date=wake,
            sleep_start_utc=_utc(datetime.combine(wake - timedelta(days=1), time(22, 35))),
            sleep_end_utc=_utc(datetime.combine(wake, time(6, 20))),
        )
    ]
    peaks = night_indoor_peaks(rows, sleeps, start=wake, end=wake, timezone_name="Europe/London")
    assert peaks[wake].peak_c == 17.9
    assert peaks[wake].window_source == "sleep"
    assert _disruption_nights({wake: peaks[wake].peak_c}) == 0


def test_the_first_week_reports_zero_not_seven() -> None:
    """The old rule said 7 of 7, at an average of 21.4."""
    nights = _window(date(2032, 6, 7), date(2032, 6, 13))
    assert len(nights) == 7
    old_rule_disruptions = sum(1 for n in nights if n.old_rule_peak >= THERMAL_DISRUPTION_C)
    assert old_rule_disruptions == 7, "the nights must show the fault"

    peaks = _peaks_for(nights)
    assert _disruption_nights(peaks) == 0
    assert max(peaks.values()) == 19.40
    assert min(peaks.values()) == 17.60


def test_the_second_week_reports_zero_not_five() -> None:
    """The old rule said 5 of 7, at an average of 20.6."""
    nights = _window(date(2032, 6, 14), date(2032, 6, 20))
    assert len(nights) == 7
    old_rule_disruptions = sum(1 for n in nights if n.old_rule_peak >= THERMAL_DISRUPTION_C)
    assert old_rule_disruptions == 5, "the nights must show the fault"

    peaks = _peaks_for(nights)
    assert _disruption_nights(peaks) == 0
    assert max(peaks.values()) == 19.25


def test_the_one_genuinely_warm_night_still_counts() -> None:
    """15-21 Jun reports exactly one disruption night — 21 Jun, at 20.6.

    Without this the suite cannot tell a working detector from a dead one: every
    other assertion here is that the count went to zero.
    """
    nights = _window(date(2032, 6, 15), date(2032, 6, 21))
    assert len(nights) == 7
    peaks = _peaks_for(nights)
    assert _disruption_nights(peaks) == 1
    assert peaks[date(2032, 6, 21)] == 20.60
    assert peaks[date(2032, 6, 21)] >= THERMAL_DISRUPTION_C


def test_a_night_without_a_sleep_row_falls_back_to_the_clock() -> None:
    """No sleep row: the 21:30-09:00 window, and the source says so.

    Verified at /batch-start that this path has never run in production, so it is
    defensive, and only a synthetic fixture can cover it.
    """
    user_id = uuid.uuid4()
    wake = WAKE
    rows = [
        _reading(user_id, datetime.combine(wake, time(14, 7)), 21.6),
        _reading(user_id, datetime.combine(wake - timedelta(days=1), time(20, 45)), 21.2),
        _reading(user_id, datetime.combine(wake - timedelta(days=1), time(22, 0)), 18.4),
        _reading(user_id, datetime.combine(wake, time(3, 0)), 17.9),
        _reading(user_id, datetime.combine(wake, time(10, 30)), 21.8),
    ]
    peaks = night_indoor_peaks(rows, [], start=wake, end=wake, timezone_name="Europe/London")
    assert peaks[wake].window_source == "night_fallback"
    # 20:45 is before the window opens and 10:30 is after it closes; neither is
    # his night, and the old rule would have taken both.
    assert peaks[wake].peak_c == 18.4
    assert peaks[wake].sample_count == 2


def test_a_long_sleep_row_cannot_drag_daytime_back_in() -> None:
    """The window is the intersection, not the sleep row alone."""
    user_id = uuid.uuid4()
    wake = WAKE
    rows = [
        _reading(user_id, datetime.combine(wake - timedelta(days=1), time(19, 0)), 22.5),
        _reading(user_id, datetime.combine(wake - timedelta(days=1), time(23, 0)), 18.2),
        _reading(user_id, datetime.combine(wake, time(11, 0)), 23.1),
    ]
    sleeps = [
        Sleep(
            user_id=user_id,
            calendar_date=wake,
            # Deliberately absurd: 19:00 to 11:00, wider than the clock window.
            sleep_start_utc=_utc(datetime.combine(wake - timedelta(days=1), time(19, 0))),
            sleep_end_utc=_utc(datetime.combine(wake, time(11, 0))),
        )
    ]
    peaks = night_indoor_peaks(rows, sleeps, start=wake, end=wake, timezone_name="Europe/London")
    assert peaks[wake].peak_c == 18.2
    assert peaks[wake].window_source == "sleep"


def test_an_unmeasured_night_is_absent_rather_than_cold() -> None:
    """A night with no readings must not enter the rollup as a zero or a None."""
    user_id = uuid.uuid4()
    measured = WAKE
    rows = [_reading(user_id, datetime.combine(measured, time(2, 30)), 17.9)]
    sleeps = [
        Sleep(
            user_id=user_id,
            calendar_date=measured,
            sleep_start_utc=_utc(datetime.combine(measured - timedelta(days=1), time(22, 35))),
            sleep_end_utc=_utc(datetime.combine(measured, time(6, 20))),
        )
    ]
    peaks = night_indoor_peaks(
        rows,
        sleeps,
        start=measured,
        end=measured + timedelta(days=2),
        timezone_name="Europe/London",
    )
    assert set(peaks) == {measured}


def test_rollup_labels_the_outdoor_low_and_counts_its_window_sources() -> None:
    """268.2 — the packet key says outdoor, and fallback nights are visible."""
    nights = [
        ReviewThermalNight(
            day=WAKE,
            indoor_peak_c=17.9,
            outdoor_overnight_low_c=11.4,
            indoor_window_source="sleep",
        ),
        ReviewThermalNight(
            day=WAKE + timedelta(days=1),
            indoor_peak_c=19.2,
            outdoor_overnight_low_c=11.4,
            indoor_window_source="night_fallback",
        ),
    ]
    rollup = compute_review_rollup(
        [],
        [],
        [],
        nights,
        period="weekly",
        period_start=WAKE,
        period_end=WAKE + timedelta(days=1),
        planned_count=0,
    )
    assert rollup.thermal.avg_outdoor_overnight_low_c == 11.4
    assert rollup.thermal.disruption_nights == 0
    assert rollup.thermal.nights_from_sleep_window == 1
    assert rollup.thermal.nights_from_clock_fallback == 1
