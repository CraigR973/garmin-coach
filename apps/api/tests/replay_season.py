"""An invented season for the replay tests (Batch 338). Nobody's readings.

One rider, one spring, dated 2032 so that no real morning can be read into it. An ordinary
night repeats a short pattern; the stretches the graded rules are about are written out by
hand, each beside what it is there for. :func:`season` returns the shape the replay's
loader reads: rows of readings, plan blocks, holidays, and the mornings to grade.

The mornings carry no engine, as one stored before the graded verdict's switch does not.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any, Final, NamedTuple


def _days(first: date, count: int) -> tuple[date, ...]:
    return tuple(first + timedelta(days=n) for n in range(count))


#: Settled rows only, before the watch's own morning rows begin.
FIRST_DAY: Final = date(2031, 12, 8)
FIRST_WAKE_ROW: Final = date(2032, 2, 9)

# -- the mornings the tests are about -------------------------------------------------------

#: The last day of a first holiday, 1-5 March: one illness-grade HRV night.
ILLNESS_NIGHT: Final = date(2032, 3, 5)
#: Back from it, his nights already normal: a very poor night's sleep, then a VO2 day.
RETURN_POOR_NIGHT: Final = date(2032, 3, 10)
RETURN_VO2: Final = date(2032, 3, 11)
#: One very poor night's sleep and nothing else.
ONE_POOR_NIGHT: Final = date(2032, 4, 28)
#: The end of a recovery week: nothing planned, then a short night, then nothing off.
RECOVERY_FRI, RECOVERY_SAT, RECOVERY_SUN = _days(date(2032, 5, 21), 3)
#: A build week under a week of low HRV, which starts to lift on the Thursday. He flies out
#: on the Sunday, so that morning's night was at home.
DIP_MON, DIP_TUE, DIP_WED, DIP_THU, DIP_FRI, DIP_SAT, DIP_SUN = _days(date(2032, 5, 24), 7)
#: The last recorded night, still away. The tests write the nights after it.
LAST_NIGHT: Final = date(2032, 6, 5)
#: Home on the Monday evening: Tuesday's is his first night at home.
HOME_TUE, HOME_WED, HOME_THU, HOME_FRI, HOME_SAT, HOME_SUN, HOME_MON = _days(date(2032, 6, 8), 7)

HOLIDAYS: Final = (
    (date(2032, 3, 1), ILLNESS_NIGHT),
    (DIP_SUN, HOME_TUE - timedelta(days=1)),
)

#: Name, type and Monday of each week of the plan.
BLOCKS: Final = (
    ("Winter W11 BUILD", "build", date(2032, 2, 9)),
    ("Winter W12 TAPER", "taper", date(2032, 2, 16)),
    ("Winter W13 CONSOLIDATION", "consolidation", date(2032, 2, 23)),
    ("Spring W01 BUILD", "build", date(2032, 3, 8)),
    ("Spring W02 BUILD", "build", date(2032, 3, 15)),
    ("Spring W03 RECOVERY", "recovery", date(2032, 3, 22)),
    ("Spring W04 BUILD", "build", date(2032, 3, 29)),
    ("Spring W05 BUILD", "build", date(2032, 4, 5)),
    ("Spring W06 BUILD", "build", date(2032, 4, 12)),
    ("Spring W07 BUILD", "build", date(2032, 4, 19)),
    ("Spring W08 BUILD", "build", date(2032, 4, 26)),
    ("Spring W09 BUILD", "build", date(2032, 5, 3)),
    ("Spring W10 BUILD", "build", date(2032, 5, 10)),
    ("Spring W11 RECOVERY", "recovery", date(2032, 5, 17)),
    ("Spring W12 PEAK", "build", date(2032, 5, 24)),
    ("Spring W13 BUILD", "build", date(2032, 5, 31)),
    ("Spring W14 CONSOLIDATION", "consolidation", date(2032, 6, 7)),
    ("Spring W15 TAPER", "taper", date(2032, 6, 14)),
)

# -- the nights -----------------------------------------------------------------------------

#: An ordinary stretch, repeated: overnight HRV around 64 ms, resting heart rate 52.
HRV: Final = (64, 60, 68, 63, 71, 65, 59, 66, 62, 67, 61)
RESTING_HR: Final = (52, 51, 53, 52, 51, 52, 53, 52, 50)
MINUTES: Final = (462, 512, 418, 490, 441, 527, 402, 484, 453, 431)
READINESS: Final = (72, 66, 79, 70, 62, 81, 74, 68, 77, 64)
SPO2: Final = ((96, 91), (97, 92), (95, 90), (96, 92), (97, 91))
BREATHS: Final = (13, 14, 13, 13, 14, 12)
FEELS: Final = (7, 8, 7, 6, 8, 7, 7)


def _from(first: date, *values: int) -> dict[date, int]:
    return dict(zip(_days(first, len(values)), values, strict=True))


#: Overnight HRV wherever it is not the ordinary stretch.
HRV_WRITTEN: Final[dict[date, int]] = {
    # The first holiday drifts down to its illness-grade night; home, three low nights, back.
    **_from(date(2032, 3, 2), 62, 61, 59, 45),
    **_from(date(2032, 3, 6), 58, 57, 58, 65, 66, 64),
    # Recovery weeks run a little lower, which the engine expects of them.
    **_from(date(2032, 3, 22), 62, 60, 63, 61, 62, 60, 63),
    **_from(date(2032, 5, 17), 65, 60, 61, 60, 65, 61, 62),
    # The dip: two nights under his acute floor, two back, one low again, two back.
    **_from(DIP_MON, 55, 56, 62, 63, 60, 62, 65),
    # The second holiday: every night low.
    **_from(DIP_SUN + timedelta(days=1), 55, 53, 54, 52, 54, 53),
}
#: Resting heart rate just above his usual range, two mornings running.
RESTING_HR_WRITTEN: Final[dict[date, int]] = {
    **_from(RETURN_POOR_NIGHT, 54, 54),
    **_from(DIP_FRI, 54, 54, 55),
}
#: Mornings the watch gave no overnight HRV.
NO_HRV: Final = frozenset({date(2032, 2, 20), date(2032, 4, 14)})

# -- the sessions ---------------------------------------------------------------------------


def _ride(title: str, kind: str, target: str, minutes: int, main: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": title,
        "workoutType": kind,
        "intensityTarget": target,
        "plannedDurationMin": minutes,
        "structuredWorkout": {
            "format": "bike",
            "steps": [
                {"label": "Warm-up ramp 50→75%", "minutes": 9, "ramp": [50, 75]},
                main,
                {"label": "Cool-down ramp", "minutes": 6, "ramp": [65, 45]},
            ],
            "summary": title,
        },
    }


def _z2(title: str, minutes: int) -> dict[str, Any]:
    main = {"label": "Z2 @66%", "minutes": minutes - 15, "target": "66%"}
    return _ride(title, "bike_endurance", "Zone 2 ~65–72% FTP", minutes, main)


def _strength(title: str, minutes: int) -> dict[str, Any]:
    step = {"label": f"{title} circuit", "minutes": minutes, "target": "40s work / 20s rest"}
    return {
        "title": title,
        "workoutType": "strength_maintenance",
        "intensityTarget": f"{title} circuit",
        "plannedDurationMin": minutes,
        "structuredWorkout": {"format": "strength", "steps": [step], "summary": title},
    }


VO2_TITLE: Final = "VO₂ (6 × 2 min @ 117%)"
VO2: Final = _ride(
    VO2_TITLE,
    "bike_vo2",
    "117% FTP intervals",
    39,
    {
        "label": "VO₂ 6×2 min @117%",
        "block": {
            "repeat": 6,
            "work": {"durationSec": 120, "powerPct": 117, "cadenceRpm": 95},
            "rest": {"durationSec": 120, "powerPct": 55},
        },
    },
)
SWEET_SPOT: Final = _ride(
    "Sweet Spot (3 × 12 min @ 90%)",
    "bike_sweet_spot",
    "Sweet Spot ~90% FTP",
    57,
    {"label": "Sweet Spot 3×12 min @90%", "pattern": "3 x 12min / 3min @55%", "target": "90%"},
)
WEIGHTS: Final = _strength("Weights", 25)

# -- the mornings to grade ------------------------------------------------------------------


class Morning(NamedTuple):
    day: date
    #: The colour he was shown at the time.
    shown: str
    sleep_score: int
    age_adjusted: int
    minutes_asleep: int
    #: Garmin's training readiness, level and score.
    level: str
    readiness: int
    yesterday: str
    #: His check-in out of ten; None when he left none.
    feel: int | None
    sessions: tuple[dict[str, Any], ...]
    away: bool = False


MORNINGS: Final = (
    Morning(
        ILLNESS_NIGHT, "Green", 62, 66, 448, "MODERATE", 69, "easy", None, (SWEET_SPOT,), away=True
    ),
    Morning(RETURN_POOR_NIGHT, "Red", 48, 52, 452, "LOW", 41, "moderate", 7, (_z2("Z2", 70),)),
    Morning(RETURN_VO2, "Red", 81, 85, 486, "MODERATE", 58, "moderate", 7, (VO2,)),
    Morning(ONE_POOR_NIGHT, "Red", 50, 50, 396, "MODERATE", 67, "moderate", 7, (WEIGHTS,)),
    Morning(RECOVERY_FRI, "Red", 88, 92, 468, "HIGH", 80, "moderate", 7, ()),
    Morning(RECOVERY_SAT, "Red", 80, 84, 393, "HIGH", 75, "easy", 7, (_z2("Easy Z2", 85),)),
    Morning(RECOVERY_SUN, "Green", 86, 86, 481, "HIGH", 84, "moderate", 7, (_z2("Easy Z2", 50),)),
    Morning(DIP_MON, "Red", 71, 75, 455, "MODERATE", 68, "moderate", 8, ()),
    Morning(DIP_TUE, "Red", 84, 84, 476, "HIGH", 76, "easy", 8, (WEIGHTS, VO2)),
    Morning(DIP_WED, "Red", 86, 86, 459, "HIGH", 77, "moderate", 7, (_z2("Z2", 70),)),
    Morning(DIP_THU, "Red", 73, 77, 470, "MODERATE", 71, "moderate", 8, (SWEET_SPOT,)),
    Morning(DIP_FRI, "Red", 85, 85, 480, "MODERATE", 67, "hard", None, ()),
    Morning(
        DIP_SAT,
        "Red",
        82,
        86,
        463,
        "MODERATE",
        70,
        "moderate",
        7,
        (_z2("Long Z2", 130), _strength("Core", 12)),
    ),
    Morning(DIP_SUN, "Red", 49, 49, 301, "LOW", 38, "easy", 7, (VO2,)),
)
GRADED: Final = {morning.day: morning for morning in MORNINGS}

# -- the rows the loader reads --------------------------------------------------------------


def _cycle(values: tuple[Any, ...], day: date) -> Any:
    return values[(day - FIRST_DAY).days % len(values)]


def overnight_hrv(day: date) -> int | None:
    return None if day in NO_HRV else HRV_WRITTEN.get(day, _cycle(HRV, day))


def _weekly_hrv(day: date) -> int:
    nights = [value for n in range(7) if (value := overnight_hrv(day - timedelta(days=n)))]
    return round(sum(nights) / len(nights))


def _resting_hr(day: date) -> int:
    return int(RESTING_HR_WRITTEN.get(day, _cycle(RESTING_HR, day)))


def _readiness(day: date) -> int:
    return GRADED[day].readiness if day in GRADED else int(_cycle(READINESS, day))


def _minutes(day: date) -> int:
    return GRADED[day].minutes_asleep if day in GRADED else int(_cycle(MINUTES, day))


def _feel(day: date) -> int | None:
    return GRADED[day].feel if day in GRADED else int(_cycle(FEELS, day))


def _metric_row(day: date) -> list[Any]:
    phase = "morning" if day >= FIRST_WAKE_ROW else "settled"
    hrv, resting = overnight_hrv(day), _resting_hr(day)
    return [day.isoformat(), phase, hrv, _weekly_hrv(day), resting, 60, 70, _readiness(day)]


def _sleep_row(day: date) -> list[Any]:
    spo2, lowest = _cycle(SPO2, day)
    breaths = float(_cycle(BREATHS, day))
    seconds = _minutes(day) * 60
    return [day.isoformat(), seconds, _resting_hr(day), float(spo2), float(lowest), breaths]


def _packet(morning: Morning) -> dict[str, Any]:
    """The parts of a stored morning packet the replay reads."""
    day = morning.day
    _, seconds, resting, spo2, lowest, breaths = _sleep_row(day)
    weekly = _weekly_hrv(day)
    status = "BALANCED" if weekly >= 60 else "UNBALANCED"
    return {
        "subjectDate": day.isoformat(),
        "verdict": morning.shown,
        "ageAdjusted": morning.age_adjusted,
        "dailyMetrics": {
            "acuteChronicLoadRatio": 0.9,
            "hrvBaselineHighMs": 70,
            "hrvBaselineLowMs": 60,
            "hrvLastNightAvgMs": overnight_hrv(day),
            "hrvStatus": status,
            "hrvWeeklyAvgMs": weekly,
            "readinessLevel": morning.level,
            "readinessScore": morning.readiness,
            "recoveryTimeMin": 30,
            "restingHeartRateBpm": resting,
        },
        "sleep": {
            "averageRespiration": breaths,
            "averageSpo2Pct": spo2,
            "avgOvernightHrvMs": overnight_hrv(day),
            "durationMin": seconds // 60,
            "hrvStatus": status,
            "lowestSpo2Pct": lowest,
            "restingHeartRateBpm": resting,
            "score": morning.sleep_score,
            "timeAsleepMin": seconds // 60,
        },
        "manualEntries": (
            [] if morning.feel is None else [{"subjectiveScore": morning.feel, "symptoms": None}]
        ),
        "plannedWorkouts": [
            {
                "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{day}/{session['title']}")),
                "version": 1,
                "status": "skipped" if morning.away else "planned",
                **session,
            }
            for session in morning.sessions
        ],
        "restDay": {"insideHolidayWindow": morning.away, "isRestDay": morning.away},
        "yesterdayLoad": {"status": morning.yesterday},
    }


def season() -> dict[str, Any]:
    """The whole season, in the shape the replay tests load."""
    recorded = _days(FIRST_DAY, (LAST_NIGHT - FIRST_DAY).days + 1)
    to_the_flight = [day for day in recorded if day <= DIP_SUN]
    checked_in = [day for day in to_the_flight if day >= FIRST_WAKE_ROW + timedelta(days=7)]
    return {
        "blocks": [
            [name, kind, monday.isoformat(), (monday + timedelta(days=6)).isoformat()]
            for name, kind, monday in BLOCKS
        ],
        "holidayWindows": [[start.isoformat(), end.isoformat()] for start, end in HOLIDAYS],
        "wakeMetrics": [_metric_row(day) for day in recorded if day >= FIRST_WAKE_ROW],
        "preferredMetrics": [_metric_row(day) for day in to_the_flight],
        "sleeps": [_sleep_row(day) for day in to_the_flight],
        "feels": [
            [day.isoformat(), feel] for day in checked_in if (feel := _feel(day)) is not None
        ],
        "mornings": [_packet(morning) for morning in MORNINGS],
    }
