"""The week the weekly review is written from, morning by morning (Batch 413).

Until December 2026 the review was given each measure's average and its two halves, and
nothing about the mornings between them. It filled the gap with a story: a measure that "kept
falling" in a week that had turned days before, a dumbbell rate that counted his bodyweight
circuits, an easy ride with sprints counted as a missed threshold session, and "nothing on
record" behind mornings whose cause the app had stored. This module hands it the week itself:

* every morning's readings, its call in his words and, on a cautious one, what was off;
* for each measure its average against its own usual range, its lowest, highest and latest
  morning, and a run one way up to the latest one, once it is past everyday noise;
* his dumbbell sessions apart from his circuits, by the day he did them, with what the plan
  asks for;
* his key sessions by the plan's own type, each done, skipped, not done or not in yet.

Pure: no database, no model call. ``review_check`` reads the written review back against the
same figures.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final, Protocol

from src.services.brief_app_sections import range_position
from src.services.insights import EarlyWarningResult
from src.services.strength_brief import StrengthBriefResult, is_loaded_session
from src.services.todays_call import (
    READING_RECOVERED,
    READING_SOME_FATIGUE,
    READING_STILL_RECOVERING,
    READING_WORDS,
)
from src.services.verdict_grading import (
    DOMAIN_AUTONOMIC,
    DOMAIN_LOAD,
    DOMAIN_SLEEP,
    DOMAIN_SUBJECTIVE,
    FLOOR_BIKE_REST,
    FLOOR_EASY_RIDING,
    FLOOR_HARD_WORK_TO_EASY,
    FLOOR_NO_TRAINING,
    THRESHOLDS,
    is_test_workout,
)
from src.services.weekly_mix import MIX_SWEET_SPOT, MIX_VO2, mix_bucket
from src.services.workout_categories import DAY_CATEGORY_WEIGHTS, category_for_workout_type
from src.services.workout_completion import WORKOUT_STATUS_COMPLETED

# -- each morning -----------------------------------------------------------------------------

#: The morning's call in the words Home and the brief use, never its colour.
CALL_WORDS: Final[dict[str, str]] = {
    "green": READING_WORDS[READING_RECOVERED].lower(),
    "amber": READING_WORDS[READING_SOME_FATIGUE].lower(),
    "red": READING_WORDS[READING_STILL_RECOVERING].lower(),
}
_CAUTIOUS: Final = frozenset({"amber", "red"})

OFF_SYMPTOM: Final = "a symptom he reported"
OFF_LOAD: Final = "training load"
OFF_SLEEP: Final = "sleep"
OFF_FEEL: Final = "how he felt"
OFF_HRV: Final = "HRV"
OFF_RESTING_HR: Final = "resting heart rate"
#: A cautious morning stored before the app recorded what was off.
OFF_UNRECORDED: Final = "not recorded"
#: Reasons first, then the two readings that show how his body took it.
_OFF_ORDER: Final = (OFF_SYMPTOM, OFF_LOAD, OFF_SLEEP, OFF_FEEL, OFF_HRV, OFF_RESTING_HR)
#: The floors a reported symptom sets. ``bike_rest`` is not one: his heart readings set it.
_SYMPTOM_FLOORS: Final = frozenset({FLOOR_NO_TRAINING, FLOOR_EASY_RIDING, FLOOR_HARD_WORK_TO_EASY})
_DOMAIN_WORDS: Final = {
    DOMAIN_LOAD: OFF_LOAD,
    DOMAIN_SLEEP: OFF_SLEEP,
    DOMAIN_SUBJECTIVE: OFF_FEEL,
}
_OFF_RATINGS: Final = frozenset({"mild", "marked"})


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _items(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _heart_words(domain: Mapping[str, Any]) -> set[str]:
    """Which of his two heart readings was off; both when the morning does not say."""

    names = {
        str(signal.get("signal"))
        for signal in _items(domain.get("signals"))
        if signal.get("rating") in _OFF_RATINGS
    }
    words = set()
    if any(name.startswith("hrv") for name in names):
        words.add(OFF_HRV)
    if any(name.startswith("resting_hr") for name in names):
        words.add(OFF_RESTING_HR)
    return words or {OFF_HRV, OFF_RESTING_HR}


def what_was_off(read: Any) -> tuple[str, ...]:
    """What made a cautious morning cautious, in plain words; empty for a recovered one.

    ``read`` is a stored morning's projection: ``verdict``, ``engine``, ``floor``, ``domains``.
    """

    if (read.verdict or "").strip().lower() not in _CAUTIOUS:
        return ()
    if read.engine != "graded":
        return (OFF_UNRECORDED,)
    found: set[str] = set()
    if read.floor in _SYMPTOM_FLOORS:
        found.add(OFF_SYMPTOM)
    for domain in _items(read.domains):
        if domain.get("rating") not in _OFF_RATINGS:
            continue
        if domain.get("domain") == DOMAIN_AUTONOMIC:
            found |= _heart_words(domain)
        elif (word := _DOMAIN_WORDS.get(str(domain.get("domain")))) is not None:
            found.add(word)
    if read.floor == FLOOR_BIKE_REST and not found & {OFF_HRV, OFF_RESTING_HR}:
        found |= {OFF_HRV, OFF_RESTING_HR}
    return tuple(word for word in _OFF_ORDER if word in found) or (OFF_UNRECORDED,)


def causes_by_morning(reads: Iterable[Any]) -> dict[str, int]:
    """On how many cautious mornings each thing was off, most often first."""

    counts = Counter(word for read in reads for word in what_was_off(read))
    return dict(sorted(counts.items(), key=lambda item: (-item[1], _off_rank(item[0]))))


def _off_rank(word: str) -> int:
    return _OFF_ORDER.index(word) if word in _OFF_ORDER else len(_OFF_ORDER)


# -- each measure -----------------------------------------------------------------------------


class MorningValues(Protocol):
    """One day's readings, as ``reviews.ReviewDay`` holds them."""

    @property
    def day(self) -> date: ...
    @property
    def readiness_score(self) -> int | None: ...
    @property
    def hrv_ms(self) -> float | None: ...
    @property
    def resting_hr_bpm(self) -> int | None: ...
    @property
    def sleep_score(self) -> int | None: ...


@dataclass(frozen=True, slots=True)
class Measure:
    """One measure the review speaks of: where its readings and its usual range are kept."""

    key: str
    words: str
    attribute: str
    baseline_key: str
    #: How far a run of mornings must move before it is more than everyday up and down.
    run_floor: float


READINESS: Final = Measure("readiness", "readiness", "readiness_score", "readiness_score", 15.0)
#: His usual range for HRV is a range of 7-day averages, so it is the week's average that is
#: set against it, never one night.
HRV: Final = Measure("hrvMs", "HRV", "hrv_ms", "hrv_7_day_avg_ms", 6.0)
RESTING_HR: Final = Measure(
    "restingHeartRateBpm", "resting heart rate", "resting_hr_bpm", "resting_heart_rate_bpm", 3.0
)
SLEEP_SCORE: Final = Measure("sleepScore", "sleep score", "sleep_score", "sleep_score", 15.0)
MEASURES: Final = (READINESS, HRV, RESTING_HR, SLEEP_SCORE)

FALLING: Final = "falling"
RISING: Final = "rising"
#: Two mornings are a change, not a run.
RUN_MIN_MORNINGS: Final = 3


def _whole(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(float(value), 1)


def weekday(day: date) -> str:
    return day.strftime("%A")


def latest_run(values: Sequence[tuple[date, float]], *, floor: float) -> dict[str, Any] | None:
    """The run of mornings moving one way up to the latest one, or ``None``.

    Equal neighbours do not break a run, but it is counted from the last of any equal
    mornings it opens on ("since Thursday", not since the flat days before it).
    """

    last = len(values) - 1
    for direction, sign in ((FALLING, -1), (RISING, 1)):
        start = last
        while start > 0 and sign * (values[start][1] - values[start - 1][1]) >= 0:
            start -= 1
        while start < last and values[start][1] == values[start + 1][1]:
            start += 1
        moved = sign * (values[last][1] - values[start][1]) if values else 0.0
        if last - start + 1 >= RUN_MIN_MORNINGS and moved >= floor:
            return {
                "direction": direction,
                "since": weekday(values[start][0]),
                "from": _whole(values[start][1]),
                "to": _whole(values[last][1]),
                "mornings": last - start + 1,
            }
    return None


def _band(bands: Mapping[str, Any], key: str) -> tuple[float, float, float] | None:
    """``(low, high, usual)`` from the packet's ``personalBaselines``, or ``None``."""

    row = _mapping(bands.get(key))
    low, high = row.get("lowerQuartile"), row.get("upperQuartile")
    usual = row.get("median") if row.get("median") is not None else row.get("mean")
    if low is None or high is None or usual is None:
        return None
    return float(low), float(high), float(usual)


def measure_week(
    measure: Measure, days: Sequence[MorningValues], bands: Mapping[str, Any]
) -> dict[str, Any] | None:
    """One measure's week, or ``None`` when no morning has a reading."""

    values = [
        (item.day, float(value))
        for item in sorted(days, key=lambda item: item.day)
        if (value := getattr(item, measure.attribute)) is not None
    ]
    if not values:
        return None
    average = round(sum(value for _, value in values) / len(values), 1)
    lowest = min(value for _, value in values)
    highest = max(value for _, value in values)
    packet: dict[str, Any] = {
        "measure": measure.words,
        "mornings": len(values),
        "average": _whole(average),
        "usualRange": None,
        "averageSits": None,
        "lowest": {
            "value": _whole(lowest),
            "on": [weekday(day) for day, value in values if value == lowest],
        },
        "highest": {
            "value": _whole(highest),
            "on": [weekday(day) for day, value in values if value == highest],
        },
        "latest": {"value": _whole(values[-1][1]), "on": weekday(values[-1][0])},
        "latestRun": latest_run(values, floor=measure.run_floor),
    }
    band = _band(bands, measure.baseline_key)
    if band is not None:
        low, high, usual = band
        packet["usualRange"] = {"from": _whole(low), "to": _whole(high)}
        packet["averageSits"] = range_position(average, usual, low, high)
    return packet


def week_by_morning(
    days: Sequence[MorningValues], reads: Mapping[date, Any], bands: Mapping[str, Any]
) -> dict[str, Any]:
    """The week itself: every morning, and each measure across them."""

    mornings: list[dict[str, Any]] = []
    for item in sorted(days, key=lambda item: item.day):
        read = reads.get(item.day)
        call = (getattr(read, "verdict", None) or "").strip().lower()
        morning: dict[str, Any] = {
            "weekday": weekday(item.day),
            "date": item.day.isoformat(),
            "call": CALL_WORDS.get(call),
        }
        for measure in MEASURES:
            value = getattr(item, measure.attribute)
            morning[measure.key] = _whole(float(value)) if value is not None else None
        if call in _CAUTIOUS:
            morning["whatWasOff"] = list(what_was_off(read))
        mornings.append(morning)
    return {
        "mornings": mornings,
        "measures": [
            packet
            for measure in MEASURES
            if (packet := measure_week(measure, days, bands)) is not None
        ],
        "meaning": (
            "mornings is every morning of the week in order; whatWasOff is what made a cautious "
            "one cautious. measures has each measure across them: averageSits is where the "
            "week's average falls against that measure's own usualRange, and latestRun is a run "
            "of mornings moving one way up to the latest one. latestRun null means it went up "
            "and down, or hardly moved."
        ),
    }


#: The early warning's own names for the readings it watches, as he knows them.
_WARNING_WORDS: Final = {"hrv": "HRV", "sleep": "sleep score", "readiness": "readiness"}


def early_warning_packet(warning: EarlyWarningResult) -> dict[str, Any]:
    """The five-morning early warning, in words the review can use as they stand.

    Until Batch 413 the packet held only a status and a list of short names, and a review
    could leave a fired warning out without anything noticing.
    """

    return {
        "fired": warning.fired,
        "falling": [_WARNING_WORDS.get(name, name) for name in warning.degrading_metrics]
        if warning.fired
        else [],
        "from": weekday(warning.window_start) if warning.window_start else None,
        "to": weekday(warning.window_end) if warning.window_end else None,
        "meaning": (
            "fired true: the readings in falling have trended down together from one weekday to "
            "the other, before any morning that was still recovering. It is a sign to watch, "
            "never a diagnosis."
        ),
    }


# -- his key sessions -------------------------------------------------------------------------

KIND_VO2: Final = "VO2"
KIND_SWEET_SPOT: Final = "sweet spot"
KIND_LONG_RIDE: Final = "long ride"
KIND_TEST: Final = "test"

STATE_DONE: Final = "done"
STATE_SKIPPED: Final = "skipped"
STATE_NOT_DONE: Final = "not done"
#: The review's own day: a ride of that afternoon may not have come through yet.
STATE_NOT_IN_YET: Final = "not in yet"
STATE_TO_COME: Final = "still to come"

_STATUS_SKIPPED: Final = "skipped"


@dataclass(frozen=True, slots=True)
class KeySession:
    day: date
    title: str | None
    kind: str
    state: str
    planned_min: int | None = None
    ridden_min: float | None = None
    #: The longest ride of that day that belongs to no session, when this one is not done: a
    #: spin in its place, or the session itself on the review's own day, not matched yet.
    rode_that_day_min: float | None = None

    def to_packet(self) -> dict[str, Any]:
        packet: dict[str, Any] = {
            "day": weekday(self.day),
            "title": self.title,
            "kind": self.kind,
            "state": self.state,
            "plannedMin": self.planned_min,
        }
        if self.ridden_min is not None:
            packet["riddenMin"] = _whole(self.ridden_min)
        if self.rode_that_day_min is not None:
            packet["rodeThatDayMin"] = _whole(self.rode_that_day_min)
        return packet


@dataclass(frozen=True)
class KeySessionRollup:
    """The key sessions his plan held up to the review's day, and how they went."""

    planned: int
    completed: int
    by_kind: dict[str, dict[str, int]]
    sessions: tuple[KeySession, ...] = ()


def key_session_kind(workout: Any) -> str | None:
    """VO2, sweet spot, a long ride or a test, by the plan's own type; otherwise ``None``.

    The daily call asks something else (``verdict_grading.classify_session``: does this ride
    hold anything above Zone 2?), so there an easy ride with a few sprints is hard work. His
    plan and his Week tab count it as the easy ride it is, and so does the review.
    """

    bucket = mix_bucket(workout.workout_type or "")
    if bucket is None:
        return None
    if is_test_workout(workout):
        return KIND_TEST
    if bucket == MIX_VO2:
        return KIND_VO2
    if bucket == MIX_SWEET_SPOT:
        return KIND_SWEET_SPOT
    minutes = workout.planned_duration_min
    if minutes is not None and minutes >= THRESHOLDS["long_ride_minutes"].value:
        return KIND_LONG_RIDE
    return None


def _is_ride(activity_type: Any) -> bool:
    kind = str(activity_type or "").lower()
    return "cycling" in kind or "bik" in kind or kind.endswith("_ride")


def _rides(training_week: Mapping[str, Any] | None) -> tuple[dict[str, float], dict[str, float]]:
    """``(minutes ridden by planned session, longest unmatched ride by date)``."""

    matched: dict[str, float] = {}
    others: dict[str, float] = {}
    for day in _items(_mapping(training_week).get("days")):
        for activity in _items(day.get("executed")):
            minutes = activity.get("durationMin")
            if minutes is None or not _is_ride(activity.get("activityType")):
                continue
            session_id = _mapping(activity.get("matchedPlannedWorkout")).get("id")
            target, key = (matched, session_id) if session_id else (others, day.get("date"))
            target[str(key)] = max(float(minutes), target.get(str(key), 0.0))
    return matched, others


def _state(workout: Any, as_of: date) -> str:
    if workout.status == WORKOUT_STATUS_COMPLETED:
        return STATE_DONE
    if workout.workout_date > as_of:
        return STATE_TO_COME
    if workout.status == _STATUS_SKIPPED:
        return STATE_SKIPPED
    return STATE_NOT_IN_YET if workout.workout_date == as_of else STATE_NOT_DONE


def key_session_rollup(
    workouts: Iterable[Any],
    *,
    as_of: date,
    training_week: Mapping[str, Any] | None = None,
) -> KeySessionRollup:
    """His key sessions, by the plan's own type, as they stand on ``as_of``.

    One still to come, or not in yet on the review's own day, is listed but counted in
    neither figure. ``training_week`` (the weekly packet's ``trainingWeekSoFar``) adds how
    long he rode.
    """

    matched, others = _rides(training_week)
    sessions: list[KeySession] = []
    for workout in sorted(workouts, key=lambda item: item.workout_date):
        kind = key_session_kind(workout)
        if kind is None:
            continue
        state = _state(workout, as_of)
        missing = state in {STATE_NOT_DONE, STATE_SKIPPED, STATE_NOT_IN_YET}
        sessions.append(
            KeySession(
                day=workout.workout_date,
                title=workout.title,
                kind=kind,
                state=state,
                planned_min=workout.planned_duration_min,
                ridden_min=matched.get(str(workout.id)) if state == STATE_DONE else None,
                rode_that_day_min=(
                    others.get(workout.workout_date.isoformat()) if missing else None
                ),
            )
        )
    by_kind: dict[str, dict[str, int]] = {}
    for session in sessions:
        if session.state in {STATE_TO_COME, STATE_NOT_IN_YET}:
            continue
        counts = by_kind.setdefault(session.kind, {"planned": 0, "completed": 0})
        counts["planned"] += 1
        counts["completed"] += int(session.state == STATE_DONE)
    return KeySessionRollup(
        planned=sum(counts["planned"] for counts in by_kind.values()),
        completed=sum(counts["completed"] for counts in by_kind.values()),
        by_kind=by_kind,
        sessions=tuple(sessions),
    )


def key_session_packet(rollup: KeySessionRollup, *, each: bool) -> dict[str, Any]:
    """The review's key sessions; ``each`` lists them one by one (the weekly review)."""

    packet: dict[str, Any] = {
        "planned": rollup.planned,
        "completed": rollup.completed,
        "byKind": rollup.by_kind,
        "meaning": (
            "Key sessions are the VO2 and sweet spot rides, the long rides and any test in his "
            "plan up to the day of the review, by the plan's own type; an easy ride with "
            "sprints is not one. completed means a ride he did completed the session. One that "
            "is not in yet is in neither count."
        ),
    }
    if each:
        packet["sessions"] = [session.to_packet() for session in rollup.sessions]
    return packet


# -- his strength work ------------------------------------------------------------------------

_RECOVERY_STRENGTH: Final = "strength_recovery"


def _strength_days(training_week: Mapping[str, Any] | None) -> tuple[list[str], list[str]]:
    """``(days he did a dumbbell session, days he did a circuit)`` this week, in order."""

    loaded: list[str] = []
    circuits: list[str] = []
    for day in _items(_mapping(training_week).get("days")):
        for activity in _items(day.get("executed")):
            if "strength" not in str(activity.get("activityType") or "").lower():
                continue
            days = loaded if is_loaded_session(activity.get("title")) else circuits
            days.append(str(day.get("weekday")))
    return loaded, circuits


def _planned_loaded(training_week: Mapping[str, Any] | None) -> int:
    """Dumbbell sessions the week's plan holds: every strength type but the recovery one,
    which is mobility and light work (as the daily call has it)."""

    types = [
        str(workout.get("workoutType") or "").strip().lower()
        for day in _items(_mapping(training_week).get("days"))
        for workout in _items(day.get("planned"))
    ]
    return sum(
        kind.startswith("strength")
        and kind != _RECOVERY_STRENGTH
        and category_for_workout_type(kind) == DAY_CATEGORY_WEIGHTS
        for kind in types
    )


def strength_packet(
    strength: StrengthBriefResult,
    *,
    training_week: Mapping[str, Any] | None = None,
    week_ahead: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """His dumbbell sessions and his bodyweight circuits, never added together.

    Batch 368 counted the two apart but left the trend and its sentence on both, so a
    fortnight of circuits read as dumbbell work picking up. Only the loaded sessions carry a
    rate here. The days and what the plan asks for come with a weekly review.
    """

    tracked = strength.window_12w.session_count > 0
    loaded: dict[str, Any] = {
        "lastFourWeeks": strength.window_4w.loaded_sessions,
        "lastFortnight": strength.loaded_last_fortnight,
        "fortnightBefore": strength.loaded_fortnight_before,
        "perWeekLastFortnight": strength.loaded_last_fortnight / 2,
        "perWeekFortnightBefore": strength.loaded_fortnight_before / 2,
    }
    circuits: dict[str, Any] = {"lastFourWeeks": strength.window_4w.circuit_sessions}
    if training_week is not None:
        loaded["daysThisWeek"], circuits["daysThisWeek"] = _strength_days(training_week)
        loaded["plannedThisWeek"] = _planned_loaded(training_week)
        loaded["plannedNextWeek"] = _planned_loaded(
            _mapping(_mapping(week_ahead).get("trainingWeek"))
        )
    return {
        "loaded": loaded,
        "circuits": circuits,
        "sourceState": (
            "tracked_strength_activity_present" if tracked else "no_tracked_strength_activity"
        ),
        "zeroInterpretation": (
            None
            if tracked
            else "No tracked strength activities were found in the 12-week lookback; do not "
            "describe this as strength training stopped."
        ),
    }
