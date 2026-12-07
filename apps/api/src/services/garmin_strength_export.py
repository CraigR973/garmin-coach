"""Dumbbells A and B as Garmin strength workouts, for his watch (Batch 340, FC331-01).

Mark lifts from named Garmin watch workouts (Decision #108 withdrew the in-app players for
that reason), and Plan No. 3's two dumbbell sessions had no route there: the delivery rail
is bike-only, so the legs session would be skipped and his old upper-body routine ticked
in its place. This builds a Garmin strength-training workout from a plan row: each move a
repeat of its sets, each set a reps step (or a timed hold) and a rest.

The exercise ids are Garmin's categories as his own recordings name them
(``summarizedExerciseSets``: SQUAT, DEADLIFT, LUNGE, ROW, CALF_RAISE, PLANK, SHOULDER_PRESS,
...). **Provisional:** a move whose exact Garmin exercise name is not on record carries its
category only; the first real upload, on Craig's go, confirms them. Pure and DB-free, like
``garmin_workout_export``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final

SPORT_TYPE_STRENGTH: Final = {
    "sportTypeId": 5,
    "sportTypeKey": "strength_training",
    "displayOrder": 5,
}
_STEP_INTERVAL: Final = {"stepTypeId": 3, "stepTypeKey": "interval", "displayOrder": 3}
_STEP_REST: Final = {"stepTypeId": 5, "stepTypeKey": "rest", "displayOrder": 5}
_STEP_REPEAT: Final = {"stepTypeId": 6, "stepTypeKey": "repeat", "displayOrder": 6}
_END_REPS: Final = {"conditionTypeId": 10, "conditionTypeKey": "reps", "displayOrder": 10}
_END_TIME: Final = {"conditionTypeId": 2, "conditionTypeKey": "time", "displayOrder": 2}
_END_ITERATIONS: Final = {
    "conditionTypeId": 7,
    "conditionTypeKey": "iterations",
    "displayOrder": 7,
}
REST_SECONDS: Final = 60
_MAX_NAME_LEN: Final = 80


@dataclass(frozen=True, slots=True)
class Move:
    """One move of a dumbbell session, as Garmin names it."""

    label: str
    category: str
    exercise_name: str | None = None
    #: A timed hold in seconds instead of reps (the side plank).
    hold_seconds: int | None = None
    #: Fixed reps whatever the week's dose (the hops).
    fixed_reps: int | None = None
    fixed_sets: int | None = None


#: Plan No. 3's sessions (``next_plan._STRENGTH_A_MOVES`` / ``_STRENGTH_B_MOVES``).
MOVES_A: Final[tuple[Move, ...]] = (
    Move("Goblet squat", "SQUAT", "GOBLET_SQUAT"),
    Move("Romanian deadlift", "DEADLIFT", "DUMBBELL_ROMANIAN_DEADLIFT"),
    # Batch 402: in place of the reverse lunge, hard on his knees (24 Nov 2026).
    Move("Glute bridge", "HIP_RAISE"),
    Move("One-arm row (each arm)", "ROW", "ONE_ARM_BENT_OVER_ROW"),
    Move("Calf raise", "CALF_RAISE"),
    Move("Side plank (30 s each side)", "PLANK", "SIDE_PLANK", hold_seconds=60),
    Move("Low hops, soft landings", "PLYO", fixed_reps=10, fixed_sets=2),
)
MOVES_B: Final[tuple[Move, ...]] = (
    Move("Shoulder press", "SHOULDER_PRESS", "DUMBBELL_SHOULDER_PRESS"),
    Move("Reverse-grip row", "ROW"),
    Move("Floor press", "BENCH_PRESS"),
    Move("Pullover", "FLYE"),
    Move("Curl", "CURL"),
    Move("Triceps extension", "TRICEPS_EXTENSION"),
    # Batch 402: in place of the step-up, hard on his knees (24 Nov 2026).
    Move("Goblet squat", "SQUAT", "GOBLET_SQUAT"),
    Move("Dead bug", "CORE"),
)


def moves_for(title: str | None) -> tuple[Move, ...] | None:
    """A or B from the plan row's title, or ``None`` for any other strength session."""

    lowered = (title or "").lower()
    if lowered.startswith("dumbbells a"):
        return MOVES_A
    if lowered.startswith("dumbbells b"):
        return MOVES_B
    return None


# -- the moves back again (Batch 405) -----------------------------------------------------
#
# On 5 Dec 2026 the strength read was handed Garmin's names for the moves of the app's own
# watch workout (floor press as BENCH_PRESS, pullover as FLYE, dead bug as CORE) and asked
# to flag a planned move that was missing, so it questioned moves he had done as written.
# His watch records exactly the categories the app sends, and within one session each
# category is used once, so the session's letter and the category give back the app's move.

#: The move each session had before Batch 402, for a session done from a copy put on his
#: watch before it (or not yet replaced by his next tap): Garmin records both as a lunge.
LEGACY_MOVES_A: Final[tuple[Move, ...]] = (Move("Reverse lunge (each leg)", "LUNGE"),)
LEGACY_MOVES_B: Final[tuple[Move, ...]] = (Move("Step-up (each leg)", "LUNGE"),)

#: The name a session the app put on his watch carries there (``strength_watch.watch_name_for``),
#: which Garmin gives the activity he records from it.
_APP_WORKOUT_NAME: Final = re.compile(r"^Dumbbells (?P<session>[AB]) · ")
#: A plan row's own list of its moves (``next_plan.strength``).
_MOVES_STEP_PREFIX: Final = "Dumbbell sets: "


def app_workout_session(activity_name: str | None) -> str | None:
    """``"A"`` or ``"B"`` for a session recorded from the app's own watch workout."""

    found = _APP_WORKOUT_NAME.match(activity_name or "")
    return found.group("session") if found else None


def every_move(session: str) -> tuple[Move, ...]:
    """Every move session A or B has had, today's first. No category is used twice."""

    return MOVES_A + LEGACY_MOVES_A if session == "A" else MOVES_B + LEGACY_MOVES_B


def app_move(session: str, category: Any) -> Move | None:
    """The app's move for a category his watch recorded in session A or B, or ``None``."""

    return next((move for move in every_move(session) if move.category == category), None)


def _move_key(move: Move) -> str:
    """How a plan row's text names the move: "one-arm row", "side plank", "low hops"."""

    return move.label.split(" (")[0].split(",")[0].lower()


def plan_moves_text(structured_workout: Any) -> str | None:
    """The list of moves a dumbbell plan row holds, as its own words give them."""

    if not isinstance(structured_workout, dict):
        return None
    steps = structured_workout.get("steps")
    for step in steps if isinstance(steps, list) else []:
        label = step.get("label") if isinstance(step, dict) else None
        if isinstance(label, str) and label.startswith(_MOVES_STEP_PREFIX):
            return label.removeprefix(_MOVES_STEP_PREFIX)
    summary = structured_workout.get("summary")
    return summary.split(". ")[0] if isinstance(summary, str) else None


def planned_moves(session: str, moves_text: str) -> tuple[Move, ...]:
    """The moves a plan row's list names, in its order: today's, or those before Batch 402.

    The low hops count only where the row names them, as on his watch (Batch 340.3).
    """

    lowered = moves_text.lower()
    named = [(lowered.find(_move_key(move)), move) for move in every_move(session)]
    return tuple(move for at, move in sorted(named, key=lambda pair: pair[0]) if at >= 0)


def dose_from(intensity_target: str | None) -> tuple[int, int, int]:
    """``(sets on the first three moves, sets on the rest, reps)`` from "Dumbbells 3 × 10"."""

    found = re.findall(r"(\d+) × (\d+)(?:–(\d+))?", intensity_target or "")
    if not found:
        raise ValueError(f"no sets and reps in {intensity_target!r}")
    first_sets, low, high = found[0]
    rest_sets = found[1][0] if len(found) > 1 else first_sets
    return int(first_sets), int(rest_sets), int(high or low)


def _step(order: int, move: Move, reps: int) -> dict[str, Any]:
    step: dict[str, Any] = {
        "type": "ExecutableStepDTO",
        "stepOrder": order,
        "stepType": _STEP_INTERVAL,
        "description": move.label,
        "category": move.category,
        "exerciseName": move.exercise_name,
    }
    if move.hold_seconds is not None:
        step.update({"endCondition": _END_TIME, "endConditionValue": move.hold_seconds})
    else:
        step.update({"endCondition": _END_REPS, "endConditionValue": reps})
    return step


def build_garmin_strength_workout(
    *, name: str, moves: tuple[Move, ...], intensity_target: str | None
) -> dict[str, Any]:
    """A Garmin strength-training workout: each move its sets of reps, each set a rest."""

    first_sets, rest_sets, reps = dose_from(intensity_target)
    steps: list[dict[str, Any]] = []
    order = 0
    for index, move in enumerate(moves):
        sets = move.fixed_sets or (first_sets if index < 3 else rest_sets)
        order += 1
        group_order = order
        order += 1
        work = _step(order, move, move.fixed_reps or reps)
        order += 1
        rest = {
            "type": "ExecutableStepDTO",
            "stepOrder": order,
            "stepType": _STEP_REST,
            "endCondition": _END_TIME,
            "endConditionValue": REST_SECONDS,
        }
        steps.append(
            {
                "type": "RepeatGroupDTO",
                "stepOrder": group_order,
                "stepType": _STEP_REPEAT,
                "numberOfIterations": sets,
                "endCondition": _END_ITERATIONS,
                "endConditionValue": sets,
                "smartRepeat": False,
                "workoutSteps": [work, rest],
            }
        )
    return {
        "workoutName": name[:_MAX_NAME_LEN],
        "sportType": SPORT_TYPE_STRENGTH,
        "workoutSegments": [
            {"segmentOrder": 1, "sportType": SPORT_TYPE_STRENGTH, "workoutSteps": steps}
        ],
    }
