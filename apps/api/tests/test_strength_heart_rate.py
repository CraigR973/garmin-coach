"""Batch 288 — a usual heart rate is not a high one.

The sessions are invented: a month of a daily workout, a weekly one and dumbbells.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import pytest

from src.services.coach_policy import PACKET_FIELD_NAMES_RULE
from src.services.post_strength_analysis import SYSTEM_PROMPT
from src.services.strength_heart_rate import (
    ABOVE_USUAL,
    BELOW_USUAL,
    NO_READING,
    NO_USUAL_RANGE,
    USUAL_RANGE_LOOKBACK_DAYS,
    USUAL_RANGE_MIN_SESSIONS,
    USUAL_RANGE_SESSIONS,
    WITHIN_USUAL,
    StrengthHeartRateSample,
    same_workout_history,
    usual_range_review,
    workout_key,
)

DAILY = "Daily Bodyweight Workout"
WEEKLY = "Weekly Bodyweight Workout"
DUMBBELL = "Dumbbell Workout"

# (start UTC, name, average bpm, peak bpm). 18 Mar is the one unusually hard daily workout.
LOGGED: list[tuple[str, str, int, int]] = [
    ("2032-02-28T08:00:00", "Morning Mobility", 88, 107),
    ("2032-03-01T08:00:00", DAILY, 102, 118),
    ("2032-03-02T08:00:00", DAILY, 99, 121),
    ("2032-03-03T10:30:00", DUMBBELL, 94, 126),
    ("2032-03-04T08:00:00", DAILY, 104, 117),
    ("2032-03-05T08:00:00", DAILY, 101, 123),
    ("2032-03-06T08:00:00", WEEKLY, 110, 132),
    ("2032-03-07T08:00:00", DAILY, 98, 119),
    ("2032-03-08T08:00:00", DAILY, 103, 116),
    ("2032-03-09T08:00:00", DAILY, 100, 122),
    ("2032-03-10T10:30:00", DUMBBELL, 97, 122),
    ("2032-03-11T08:00:00", DAILY, 105, 120),
    ("2032-03-12T08:00:00", DAILY, 99, 118),
    ("2032-03-13T08:00:00", WEEKLY, 107, 135),
    ("2032-03-14T08:00:00", DAILY, 102, 124),
    ("2032-03-15T08:00:00", DAILY, 101, 117),
    ("2032-03-16T08:00:00", DAILY, 104, 121),
    ("2032-03-17T10:30:00", DUMBBELL, 95, 128),
    ("2032-03-18T08:00:00", DAILY, 112, 131),
    ("2032-03-19T08:00:00", DAILY, 100, 119),
    ("2032-03-20T08:00:00", WEEKLY, 113, 129),
    ("2032-03-21T08:00:00", DAILY, 103, 122),
    ("2032-03-22T08:00:00", DAILY, 98, 118),
    ("2032-03-23T08:00:00", DAILY, 105, 125),
    ("2032-03-24T10:30:00", DUMBBELL, 98, 125),
    ("2032-03-25T08:00:00", DAILY, 101, 120),
    ("2032-03-26T08:00:00", DAILY, 104, 123),
    ("2032-03-27T08:00:00", WEEKLY, 109, 136),
    ("2032-03-28T08:00:00", DAILY, 99, 119),
    ("2032-03-29T08:00:00", DAILY, 102, 121),
    ("2032-03-30T08:00:00", DAILY, 103, 124),
]


def _sample(
    start: str, name: str | None, avg: int | None, peak: int | None
) -> StrengthHeartRateSample:
    return StrengthHeartRateSample(
        activity_id=uuid.uuid4(),
        activity_name=name,
        start_utc=datetime.fromisoformat(start),
        avg_heart_rate_bpm=avg,
        max_heart_rate_bpm=peak,
    )


SESSIONS = [_sample(*row) for row in LOGGED]


def _session_on(prefix: str, name: str = DAILY) -> StrengthHeartRateSample:
    return next(
        s
        for s in SESSIONS
        if s.start_utc.isoformat().startswith(prefix) and s.activity_name == name
    )


def test_the_rule_is_the_one_chosen_from_his_sessions() -> None:
    assert (USUAL_RANGE_SESSIONS, USUAL_RANGE_MIN_SESSIONS, USUAL_RANGE_LOOKBACK_DAYS) == (
        10,
        5,
        84,
    )


def test_an_ordinary_session_is_within_his_usual_range_for_the_workout() -> None:
    """The read called an ordinary peak "a notably high relative bump" (288.5)."""

    review = usual_range_review(_session_on("2032-03-30"), SESSIONS)

    assert review["workoutName"] == DAILY
    assert review["sessionsInRange"] == 10
    assert review["firstSessionUtc"] == "2032-03-16T08:00:00"
    assert review["lastSessionUtc"] == "2032-03-29T08:00:00"
    assert review["averageHeartRate"] == {
        "todayBpm": 103,
        "usualLowBpm": 98,
        "usualHighBpm": 112,
        "sessionsCompared": 10,
        "classification": WITHIN_USUAL,
        "bpmOutsideUsual": None,
    }
    assert review["peakHeartRate"] == {
        "todayBpm": 124,
        "usualLowBpm": 118,
        "usualHighBpm": 131,
        "sessionsCompared": 10,
        "classification": WITHIN_USUAL,
        "bpmOutsideUsual": None,
    }


@pytest.mark.parametrize("day", ["2032-03-28", "2032-03-29", "2032-03-30"])
def test_three_ordinary_sessions_running_are_all_within_usual(day: str) -> None:
    """Each was once given a different yardstick: modest, then normal, then notably high."""
    review = usual_range_review(_session_on(day), SESSIONS)

    assert review["averageHeartRate"]["classification"] == WITHIN_USUAL
    assert review["peakHeartRate"]["classification"] == WITHIN_USUAL


def test_a_genuinely_higher_session_is_above_usual_and_says_by_how_much() -> None:
    """18 Mar: the highest average for the workout, and a peak above the prior ten."""

    review = usual_range_review(_session_on("2032-03-18"), SESSIONS)

    assert review["averageHeartRate"]["classification"] == ABOVE_USUAL
    assert (
        review["averageHeartRate"]["usualLowBpm"],
        review["averageHeartRate"]["usualHighBpm"],
    ) == (98, 105)
    assert review["averageHeartRate"]["bpmOutsideUsual"] == 112 - 105
    assert review["peakHeartRate"]["classification"] == ABOVE_USUAL
    assert (review["peakHeartRate"]["usualLowBpm"], review["peakHeartRate"]["usualHighBpm"]) == (
        116,
        124,
    )
    assert review["peakHeartRate"]["bpmOutsideUsual"] == 131 - 124


def test_a_session_below_the_range_is_below_usual() -> None:
    today = _sample("2032-03-31T08:00:00", DAILY, 94, 111)

    review = usual_range_review(today, SESSIONS)

    assert review["averageHeartRate"]["classification"] == BELOW_USUAL
    assert review["averageHeartRate"]["bpmOutsideUsual"] == 98 - 94
    assert review["peakHeartRate"]["classification"] == BELOW_USUAL
    assert review["peakHeartRate"]["bpmOutsideUsual"] == 118 - 111


def test_a_value_on_the_edge_of_the_range_is_within_it() -> None:
    today = _sample("2032-03-31T08:00:00", DAILY, 112, 118)

    review = usual_range_review(today, SESSIONS)

    assert review["averageHeartRate"]["classification"] == WITHIN_USUAL
    assert review["peakHeartRate"]["classification"] == WITHIN_USUAL


def test_fewer_than_five_earlier_sessions_has_no_usual_range() -> None:
    """The weekly workout has four sessions; the fifth is compared with nothing yet."""

    today = _sample("2032-04-03T08:00:00", WEEKLY, 120, 150)

    review = usual_range_review(today, SESSIONS)

    assert review["sessionsInRange"] == 4
    for metric in ("averageHeartRate", "peakHeartRate"):
        assert review[metric]["classification"] == NO_USUAL_RANGE
        assert review[metric]["usualLowBpm"] is None
        assert review[metric]["usualHighBpm"] is None
        assert review[metric]["bpmOutsideUsual"] is None
        assert review[metric]["sessionsCompared"] == 4


def test_other_workouts_never_enter_the_range() -> None:
    """A weekly session peaking at 136 must not widen the daily workout's range."""

    history = same_workout_history(_session_on("2032-03-30"), SESSIONS)

    assert {s.activity_name for s in history} == {DAILY}
    assert max(s.max_heart_rate_bpm or 0 for s in history) == 131


def test_only_the_last_ten_earlier_sessions_inside_twelve_weeks_count() -> None:
    today = _session_on("2032-03-30")
    later = _sample("2032-03-30T18:00:00", DAILY, 120, 150)
    ancient = _sample("2031-12-01T08:00:00", DAILY, 60, 70)

    history = same_workout_history(today, [*SESSIONS, later, ancient])

    assert len(history) == 10
    assert today not in history
    assert later not in history
    assert ancient not in history
    assert history == sorted(history, key=lambda s: s.start_utc)


def test_a_workout_outside_the_lookback_has_no_usual_range() -> None:
    old = [_sample(f"2031-11-{day:02d}T08:00:00", DUMBBELL, 95, 124) for day in range(1, 11)]
    today = _sample("2032-03-31T08:00:00", DUMBBELL, 96, 126)

    review = usual_range_review(today, old)

    assert review["sessionsInRange"] == 0
    assert review["peakHeartRate"]["classification"] == NO_USUAL_RANGE


def test_whitespace_and_case_do_not_make_a_different_workout() -> None:
    assert workout_key("Dumbbell Workout ") == workout_key("dumbbell  workout")
    assert workout_key("Dumbbell Workout [SEE NOTES] ") != workout_key("Dumbbell Workout")
    assert workout_key("   ") is None
    assert workout_key(None) is None


def test_an_unnamed_session_has_no_usual_range() -> None:
    history = [_sample(f"2032-03-{day:02d}T08:00:00", None, 100, 118) for day in range(1, 11)]
    today = _sample("2032-03-25T08:00:00", None, 100, 118)

    review = usual_range_review(today, history)

    assert review["sessionsInRange"] == 0
    assert review["averageHeartRate"]["classification"] == NO_USUAL_RANGE


def test_a_missing_reading_is_reported_as_missing() -> None:
    today = _sample("2032-03-31T08:00:00", DAILY, None, 120)

    review = usual_range_review(today, SESSIONS)

    assert review["averageHeartRate"]["classification"] == NO_READING
    assert review["averageHeartRate"]["todayBpm"] is None
    assert review["peakHeartRate"]["classification"] == WITHIN_USUAL


def test_history_missing_a_reading_counts_only_the_sessions_that_have_it() -> None:
    history = [_sample(f"2032-03-{day:02d}T08:00:00", DAILY, 101, None) for day in range(10, 20)]
    history[:4] = [_sample(f"2032-03-{day:02d}T08:00:00", DAILY, 101, 118) for day in range(10, 14)]
    today = _sample("2032-03-25T08:00:00", DAILY, 101, 119)

    review = usual_range_review(today, history)

    assert review["averageHeartRate"]["sessionsCompared"] == 10
    assert review["averageHeartRate"]["classification"] == WITHIN_USUAL
    assert review["peakHeartRate"]["sessionsCompared"] == 4
    assert review["peakHeartRate"]["classification"] == NO_USUAL_RANGE


def test_the_prompt_describes_heart_rate_only_through_the_classification() -> None:
    """288.3: never high or low on its own reading; the old invitation is gone."""

    prompt = " ".join(SYSTEM_PROMPT.split())
    assert "heartRateReview.usualRange" in prompt
    for classification in (WITHIN_USUAL, ABOVE_USUAL, BELOW_USUAL, NO_USUAL_RANGE, NO_READING):
        assert f"`{classification}`" in prompt
    assert "bpmOutsideUsual" in prompt
    assert (
        "Never call his heart rate high, low, elevated, notable, modest or unremarkable on "
        "your own reading" in prompt
    )
    assert "never judge it against resting heart rate" in prompt
    assert "unusually high" not in prompt
    # The rule names classification values; none of them is a word for Mark.
    assert PACKET_FIELD_NAMES_RULE in SYSTEM_PROMPT
