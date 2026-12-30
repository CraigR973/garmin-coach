"""The return rule for long rides (Batch 420, Craig's yes of 30 Dec 2026).

The hard sessions already pick up from what he last rode after a break
(``return_after_break``); the long ride did not, so after four weeks off the plan could ask
for its longest one. On the morning, a planned long ride more than 15 minutes above the
longest ride he has actually ridden in the last four weeks is shortened to that, never below
an hour and never above the plan. The app says so in the words Craig signed off::

    Today's long ride is 1 hour 45, not 2 hours 15: the longest you've ridden in the last
    four weeks is 1½ hours.

* **A long ride** is a steady ride of :data:`~src.services.next_plan.LONG_RIDE_MIN_MINUTES`
  or more, or the plan's own "Long Z2" at any length. One he or Craig edited by hand is kept,
  as the step cap keeps it (``return_after_break.KEPT_SOURCES``).
* **It only takes away.** A change of under :data:`SMALLEST_CHANGE_MIN` minutes is not made.
  Where the morning already shortens the ride (Red, or a tired morning's offer), the shorter
  of the two is what he gets (:func:`settle_caps`), never the longer.
* **The morning's packet carries the ride at the shorter length** (:func:`capped_workout`),
  so the brief describes the ride he is sent with no rule of its own to follow. The line is
  the app's: it is placed with the repeat's and the step's (``return_floor_line``) and the
  model never sees it (``morning_model_view``).

The plan's own row never changes. Pure: no database, no model call.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from src.models.coaching import PlannedWorkout
from src.services.long_rides import (
    LONG_RIDE_START_MIN,
    LONG_RIDE_STEP_MIN,
    duration_words,
    steady_shape,
    with_length,
)
from src.services.next_plan import LONG_RIDE_MIN_MINUTES, LONG_RIDE_TITLE
from src.services.return_after_break import KEPT_SOURCES, PLANNED
from src.services.return_floor_line import LONG_PACKET_KEY
from src.services.verdict_grading import (
    ACTION_AS_PLANNED,
    ACTION_HOLD_TARGETS,
    ACTION_OFFER_SHORTER,
    ACTION_SHORTENED_Z2,
)
from src.services.verdict_scaling import AMBER_DURATION_SCALE, RED_ENDURANCE_DURATION_SCALE
from src.services.workout_categories import is_bike_workout_type

__all__ = [
    "LONG_PACKET_KEY",
    "LongRideCap",
    "capped_workout",
    "long_ride_cap",
    "settle_caps",
    "stored_long_rides",
    "week_with_caps",
    "with_caps",
]

#: Less than this off the plan is not worth a change to his ride.
SMALLEST_CHANGE_MIN: Final = 10

#: Signed off by Craig on 30 Dec 2026 (docs/drafts/2026-12-30-batch-420-wording.md).
LONG_LINE: Final = (
    "Today's long ride is {today}, not {planned}: the longest you've ridden in the last four "
    "weeks is {longest}."
)
LONG_LINE_NONE: Final = (
    "Today's long ride is {today}, not {planned}: you haven't ridden in the last four weeks."
)

#: The actions that still ride it.
_RIDDEN: Final = frozenset(
    {ACTION_AS_PLANNED, ACTION_HOLD_TARGETS, ACTION_OFFER_SHORTER, ACTION_SHORTENED_Z2}
)
#: What the morning's own shortening leaves of the ride.
_MORNING_SCALE: Final[Mapping[str, float]] = {
    ACTION_OFFER_SHORTER: AMBER_DURATION_SCALE,
    ACTION_SHORTENED_Z2: RED_ENDURANCE_DURATION_SCALE,
}


@dataclass(frozen=True, slots=True)
class LongRideCap:
    """Today's long ride, and the length it is shortened to."""

    workout_id: str
    title: str
    planned_min: int
    minutes: int
    longest_min: int

    @property
    def line(self) -> str:
        template = LONG_LINE if self.longest_min > 0 else LONG_LINE_NONE
        return template.format(
            today=duration_words(self.minutes),
            planned=duration_words(self.planned_min),
            longest=duration_words(self.longest_min),
        )

    def to_packet(self) -> dict[str, Any]:
        return {
            "plannedWorkoutId": self.workout_id,
            "kind": "long",
            "sessionTitle": self.title,
            "plannedMin": self.planned_min,
            "minutes": self.minutes,
            "longestRiddenMin": self.longest_min,
            "line": self.line,
        }


def long_ride_cap(workout: PlannedWorkout, longest_min: int | None) -> LongRideCap | None:
    """The length today's long ride is shortened to, or ``None`` where the plan's stands
    (module docstring). ``longest_min`` is ``None`` when his rides could not be read."""

    if longest_min is None or workout.status != PLANNED:
        return None
    if (workout.source or "") in KEPT_SOURCES or not is_bike_workout_type(workout.workout_type):
        return None
    planned = workout.planned_duration_min or 0
    ramps = steady_shape(workout.structured_workout)
    if ramps is None or not (planned >= LONG_RIDE_MIN_MINUTES or workout.title == LONG_RIDE_TITLE):
        return None
    minutes = max(LONG_RIDE_START_MIN, longest_min + LONG_RIDE_STEP_MIN)
    if planned - minutes < SMALLEST_CHANGE_MIN or minutes <= sum(ramps):
        return None
    return LongRideCap(
        workout_id=str(workout.id),
        title=workout.title,
        planned_min=planned,
        minutes=minutes,
        longest_min=longest_min,
    )


def capped_workout(workout: PlannedWorkout, minutes: int) -> PlannedWorkout:
    """A copy of today's row at ``minutes``, with its own identity. It is never added to a
    session, so the plan's row is left as it is."""

    structured, title = with_length(workout.structured_workout, workout.title, minutes)
    return PlannedWorkout(
        id=workout.id,
        user_id=workout.user_id,
        plan_block_id=workout.plan_block_id,
        workout_date=workout.workout_date,
        version=workout.version,
        title=title,
        workout_type=workout.workout_type,
        status=workout.status,
        is_active=workout.is_active,
        planned_duration_min=minutes,
        intensity_target=workout.intensity_target,
        structured_workout=structured,
        source=workout.source,
    )


def with_caps(
    workouts: Sequence[PlannedWorkout], caps: Sequence[LongRideCap]
) -> list[PlannedWorkout]:
    """Today's sessions, each shortened long ride at its shorter length."""

    minutes = {cap.workout_id: cap.minutes for cap in caps}
    return [
        capped_workout(workout, minutes[str(workout.id)]) if str(workout.id) in minutes else workout
        for workout in workouts
    ]


def week_with_caps(week: dict[str, Any], caps: Sequence[LongRideCap]) -> dict[str, Any]:
    """The training week's packet with the same lengths, so the brief is never given two."""

    minutes = {cap.workout_id: cap.minutes for cap in caps}
    days = week.get("days")
    if not minutes or not isinstance(days, list):
        return week
    return {
        **week,
        "days": [
            {
                **day,
                "planned": [
                    {**item, "plannedDurationMin": minutes[str(item.get("id"))]}
                    if str(item.get("id")) in minutes
                    else item
                    for item in day.get("planned") or []
                ],
            }
            for day in days
        ],
    }


def settle_caps(
    caps: Sequence[LongRideCap], actions: Mapping[str, str]
) -> tuple[list[LongRideCap], dict[str, str]]:
    """The caps in force this morning, and the session actions they change.

    A morning that rules the ride out has nothing to shorten. One that already shortens it
    to within the cap keeps its own words and its own ride. On a tired morning whose offer
    would still be longer than the cap, the cap is the ride and there is nothing to pick.
    """

    kept: list[LongRideCap] = []
    changed: dict[str, str] = {}
    for cap in caps:
        action = actions.get(cap.workout_id)
        if action is None or action not in _RIDDEN:
            continue
        scale = _MORNING_SCALE.get(action)
        if scale is not None and cap.planned_min * scale <= cap.minutes:
            continue
        kept.append(cap)
        if action == ACTION_OFFER_SHORTER:
            changed[cap.workout_id] = ACTION_AS_PLANNED
    return kept, changed


def stored_long_rides(packet: Any) -> dict[str, Mapping[str, Any]]:
    """``{planned workout id: stored cap}`` for a stored morning."""

    stored = packet.get(LONG_PACKET_KEY) if isinstance(packet, Mapping) else None
    items: Iterable[Any] = stored if isinstance(stored, list) else ()
    return {
        str(item["plannedWorkoutId"]): item
        for item in items
        if isinstance(item, Mapping)
        and item.get("plannedWorkoutId")
        and isinstance(item.get("minutes"), int)
    }
