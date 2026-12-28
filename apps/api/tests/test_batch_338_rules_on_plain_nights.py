"""Rules of the verdict that only the old replay season exercised, each on a few plain nights.

Batch 338 gave the replay tests an invented season. Breaking the verdict's rules one at a
time showed a few that nothing but the shape of the old season's mornings had held. Each has
a test of its own here, so breaking it still fails one.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

import pytest

from src.models.coaching import PlanBlock
from src.services.verdict_grading import (
    DOMAIN_SUBJECTIVE,
    GradingInputs,
    _hrv_streak,
    _hrv_week_on,
    block_flags,
    build_grading_inputs,
    grade,
    light_week_name,
    recovery_week_nights,
)

#: A Tuesday, the second day of a training week.
DAY = date(2032, 9, 14)
USUAL = (68.0, 70.0, 72.0)
RECOVERY_USUAL = 63.0
#: The latest recovery week and the two mornings after it.
LATELY = 62.0


def _week(first: date, kind: str) -> PlanBlock:
    return PlanBlock(start_date=first, end_date=first + timedelta(days=6), block_type=kind)


#: A recovery week a while back, one that ended the day before yesterday, then training.
BLOCKS = (
    _week(date(2032, 8, 9), "recovery"),
    _week(date(2032, 9, 6), "recovery"),
    _week(date(2032, 9, 13), "build"),
)


def _night(day: date) -> float:
    """Recovery weeks run low. The low readings then last into the training week."""
    if day >= date(2032, 9, 6):
        return LATELY
    if date(2032, 8, 9) <= day <= date(2032, 8, 15):
        return RECOVERY_USUAL
    return USUAL[day.toordinal() % 3]


def _inputs(
    day: date = DAY,
    *,
    nights: int = 84,
    blocks: Sequence[PlanBlock] = BLOCKS,
    feels: dict[date, int] | None = None,
    minutes: dict[date, float] | None = None,
) -> GradingInputs:
    history = {
        day - timedelta(days=n): _night(day - timedelta(days=n)) for n in range(1, nights + 1)
    }
    values: dict[str, Any] = {
        "sleep_score_raw": None,
        "sleep_score_age_adjusted": None,
        "sleep_minutes": None,
        "acwr": None,
        "recovery_time_min": None,
        "yesterday_load": None,
        "feel": None,
        "readiness_level": None,
        "readiness_score": None,
        "readiness_lower_quartile": None,
    }
    return build_grading_inputs(
        subject_date=day,
        acute={},
        last_night_hrv_ms=_night(day),
        hrv_history=history,
        sleep_minutes_history=minutes or {},
        feel_history=feels or {},
        planned_workouts=(),
        rest_day=False,
        blocks=blocks,
        **values,
    )


def test_an_earlier_morning_is_rated_against_its_own_kind_of_week() -> None:
    """In the recovery week he sat at his recovery-week usual, so the run of low mornings
    starts on the Monday, not a week before it."""
    inputs = _inputs()
    sunday = DAY - timedelta(days=2)
    assert _hrv_week_on(inputs, DAY, in_recovery_week=False).rating != "none"
    assert _hrv_week_on(inputs, sunday, in_recovery_week=True).rating == "none"
    assert _hrv_week_on(inputs, sunday, in_recovery_week=False).rating != "none"
    assert _hrv_streak(inputs) == 2


def test_a_recovery_week_is_judged_against_the_recovery_weeks_before_it() -> None:
    """The nights of the week being judged are never part of what it is judged against."""
    sunday = DAY - timedelta(days=2)
    week = _hrv_week_on(_inputs(sunday), sunday, in_recovery_week=True)
    assert (week.recovery_week, week.centre) == (True, RECOVERY_USUAL)
    # With no recovery week before this one, his usual is all there is.
    first = _hrv_week_on(_inputs(sunday, blocks=BLOCKS[1:]), sunday, in_recovery_week=True)
    assert first.recovery_week is False
    assert first.centre is not None and first.centre > RECOVERY_USUAL + 4


@pytest.mark.parametrize(("nights", "judged"), [(20, False), (21, True)])
def test_the_week_is_judged_once_there_are_21_nights_before_it(nights: int, judged: bool) -> None:
    week = _hrv_week_on(_inputs(nights=nights), DAY, in_recovery_week=False)
    assert (week.centre is not None) is judged
    assert (week.rating != "none") is judged


def test_his_history_is_the_84_days_before_this_morning() -> None:
    days = {"today": DAY, "first": DAY - timedelta(days=84), "too old": DAY - timedelta(days=85)}
    inputs = _inputs(
        feels={days["today"]: 9, days["first"]: 7, days["too old"]: 3, DAY - timedelta(days=1): 6},
        minutes={
            days["today"]: 500.0,
            days["first"]: 430.0,
            days["too old"]: 300.0,
            DAY - timedelta(days=1): 410.0,
        },
    )
    assert inputs.feel_history == (7, 6)
    assert inputs.sleep_minutes_history == (430.0, 410.0)


def test_a_week_of_the_plan_holds_its_first_day_and_its_last() -> None:
    block = _week(date(2032, 9, 6), "recovery")
    days = [date(2032, 9, 5), date(2032, 9, 6), date(2032, 9, 12), date(2032, 9, 13)]
    assert [block_flags(day, [block]) for day in days] == [
        (False, False),
        (True, True),
        (True, True),
        (False, False),
    ]
    assert [light_week_name(day, [block]) for day in days] == [None, "recovery", "recovery", None]
    nights = recovery_week_nights([block])
    assert (min(nights), max(nights), len(nights)) == (days[1], days[2], 7)


@pytest.mark.parametrize(
    ("feel", "rating"), [(3, "marked"), (4, "marked"), (5, "mild"), (6, "none"), (8, "none")]
)
def test_with_few_check_ins_his_feel_is_read_on_fixed_lines(feel: int, rating: str) -> None:
    """Too few check-ins to know his usual: the score is read as it stands."""
    inputs = replace(_inputs(feels={DAY - timedelta(days=1): 9}), feel=feel)
    assert grade(inputs).domain(DOMAIN_SUBJECTIVE).rating == rating
