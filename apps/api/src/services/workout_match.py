"""Does this activity describe the session that was planned? (Batch 278)

``complete_matched_planned_workout`` matched an activity to a planned row on local
date and workout *category* alone, and flipped the row to ``completed`` without
ever testing whether the two described the same session. Mark surfaced both halves
of that:

* **the bike** — an easy Zone-2 ride flipped a VO₂ session to completed;
* **the strength session** — a ``Daily Bodyweight Workout`` flipped
  ``Dumbbells (full-body)`` to completed, which he pointed out himself: it was the daily
  circuit, and the dumbbells were still to come.

**The two cases need different evidence and one rule does not cover both**
(Decision #343). Both are deliberately one-sided: the cost of a false positive is
refusing to record a session Mark really did, so every rule here abstains unless it
can prove a contradiction, and abstaining reproduces today's behaviour exactly.

Bike — *executed intensity against the prescription.*
    A prescription whose hardest sustained step is above Zone 2 demands work the
    ride has to show. Whole-ride average and peak power cannot tell a VO2 session
    from a Zone-2 ride — an easy ride with 12-second sprints can peak higher than any
    genuine VO2 session in the plan — but
    *normalised* power can. Measured over every stored ride with a bike prescription,
    the hard sessions Mark did ride and the ones he did not fall either side of a clear
    gap in normalised power as a share of FTP, and an endurance prescription is never
    consulted at all.
    :data:`EXECUTED_ENDURANCE_CEILING` is placed at 0.70 — below the midpoint of
    that gap on purpose, because under-calling a mismatch is the cheaper error.
    A partial attempt at the session is still that session; grading how it went is
    Batch 80's job, not this one's.

Strength — *the modality each side names.*
    Both sides are ``strength_training`` of similar duration, so nothing numeric
    separates them; what separates them is the words. The plan's whole strength
    vocabulary is ``Dumbbells (full-body)``, ``Bodyweight``, ``Strength
    Maintenance`` and ``Recovery Strength + Mobility``; Garmin's is ``Dumbbell
    Workout``, ``Daily``/``Weekly Bodyweight Workout`` and ``Recovery Morning
    Routine``. A contradiction is only claimed when **both** sides name a modality
    and the modalities differ. ``Recovery Morning Routine`` against ``Bodyweight``
    names nothing on the activity side and is therefore left alone — which is
    correct, because the app cannot tell what he did in it.

Over the full production history the two rules together flag 6 pairings — the two
bike mismatches and four ``Daily Bodyweight Workout`` days including the one Mark
reported — and nothing else.

Strength, Batch 368.1 (FC360-01) — *the exercises the watch recorded.*
    The names were not enough: his own upper-body ``Dumbbell Workout`` (shoulder press,
    flye, lateral raise, row, curl, triceps) named the same modality as "Dumbbells A
    (legs and back)" and completed it, in weeks with no leg session
    recorded as done. Garmin stores each session's exercise categories
    (``summarizedExerciseSets``), so a planned A or B now needs its signature: A a hinge
    or a lunge (``DEADLIFT`` or ``LUNGE``), never ``SQUAT`` alone, which every one of his
    bodyweight circuits records; B a press (``SHOULDER_PRESS`` or ``BENCH_PRESS``). A
    session with no recorded exercises is left alone, as before. Rows completed before
    this batch are not revisited.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import Activity, PlannedWorkout
from src.services.garmin_strength_export import MOVES_A, MOVES_B, moves_for
from src.services.verdict_scaling import ENDURANCE_CEILING_PCT, ir_sustained_work_pct
from src.services.workout_categories import DAY_CATEGORY_CYCLE, DAY_CATEGORY_WEIGHTS

#: A ride's normalised power as a fraction of FTP, below which it never left
#: endurance. See the module docstring for the 63-pairing measurement behind it.
EXECUTED_ENDURANCE_CEILING = 0.70

#: Modality words, lower-cased and matched as substrings of the whole phrase.
#: Deliberately small: every token here appears in Mark's real plan or in Garmin's
#: real activity names, and a token neither side uses can only add false positives.
_WEIGHTED_TOKENS = ("dumbbell", "barbell", "kettlebell", "weights")
_BODYWEIGHT_TOKENS = ("bodyweight", "body weight", "body-weight")

MODALITY_WEIGHTED = "weighted"
MODALITY_BODYWEIGHT = "bodyweight"

#: Batch 368.1: the exercise categories that show each dumbbell session was done. A's is a
#: hinge or a lunge, never a squat alone (his circuits all record ``SQUAT``); B's a press.
SIGNATURE_A = frozenset({"DEADLIFT", "LUNGE"})
SIGNATURE_B = frozenset({"SHOULDER_PRESS", "BENCH_PRESS"})


def _modality(*phrases: str | None) -> str | None:
    """The modality a set of phrases names, or ``None`` when they name none or both."""
    haystack = " ".join(phrase for phrase in phrases if phrase).lower()
    if not haystack:
        return None
    weighted = any(token in haystack for token in _WEIGHTED_TOKENS)
    bodyweight = any(token in haystack for token in _BODYWEIGHT_TOKENS)
    if weighted == bodyweight:
        # Neither named, or both named in one phrase — no claim either way.
        return None
    return MODALITY_WEIGHTED if weighted else MODALITY_BODYWEIGHT


def _prescription_phrases(planned: PlannedWorkout) -> list[str | None]:
    phrases: list[str | None] = [planned.title, planned.intensity_target]
    structured = planned.structured_workout
    if isinstance(structured, dict):
        summary = structured.get("summary")
        if isinstance(summary, str):
            phrases.append(summary)
        steps = structured.get("steps")
        if isinstance(steps, list):
            for step in steps:
                if isinstance(step, dict) and isinstance(step.get("label"), str):
                    phrases.append(step["label"])
    return phrases


#: "Read the exercise sets off the activity itself" — the default, for a caller that
#: holds a whole ``Activity``. ``None`` cannot be the default: it already means "the watch
#: recorded no sets".
_FROM_ACTIVITY: Any = object()


async def activity_exercise_sets(session: AsyncSession, activity_id: uuid.UUID) -> Any:
    """The watch's ``summarizedExerciseSets`` for one activity, projected (Batch 340).

    The one way a reader that holds an activity loaded without ``raw_summary`` (the
    post-workout backstop's, ``without_activity_raw_summary``) gets the exercises: the
    column is projected by id, so the deferred attribute is never touched and the
    ``raiseload`` guard stays on.
    """

    return await session.scalar(
        select(Activity.raw_summary["summarizedExerciseSets"]).where(Activity.id == activity_id)
    )


def exercise_categories_from_sets(sets: Any) -> frozenset[str] | None:
    """The exercise categories in a ``summarizedExerciseSets`` value, or ``None``."""

    if not isinstance(sets, list):
        return None
    found = frozenset(
        str(item["category"])
        for item in sets
        if isinstance(item, dict) and isinstance(item.get("category"), str)
    )
    return found or None


def exercise_categories(activity: Activity) -> frozenset[str] | None:
    """The exercise categories the watch recorded, or ``None`` when it recorded none.

    Reads ``activity.raw_summary``, so only for an activity loaded whole. A reader that
    loads it without the summary passes the projected sets instead.
    """

    summary = activity.raw_summary if isinstance(activity.raw_summary, dict) else {}
    return exercise_categories_from_sets(summary.get("summarizedExerciseSets"))


def strength_exercise_difference(
    planned: PlannedWorkout,
    activity: Activity,
    *,
    exercise_sets: Any = _FROM_ACTIVITY,
) -> dict[str, Any] | None:
    """A planned A or B whose signature exercises the watch did not record (Batch 368.1)."""

    moves = moves_for(planned.title)
    if moves is None:
        return None
    signature = SIGNATURE_A if moves is MOVES_A else SIGNATURE_B if moves is MOVES_B else None
    done = (
        exercise_categories(activity)
        if exercise_sets is _FROM_ACTIVITY
        else exercise_categories_from_sets(exercise_sets)
    )
    if signature is None or done is None or done & signature:
        return None
    return {
        "kind": "exercise_mismatch",
        "reason": (
            f"The plan prescribed {planned.title}, and the activity ({activity.activity_name}) "
            f"recorded none of its signature exercises ({', '.join(sorted(signature))})."
        ),
        "prescribed": {"title": planned.title, "signature": sorted(signature)},
        "executed": {"activityName": activity.activity_name, "categories": sorted(done)},
    }


def strength_material_difference(
    planned: PlannedWorkout,
    activity: Activity,
    *,
    exercise_sets: Any = _FROM_ACTIVITY,
) -> dict[str, Any] | None:
    """A bodyweight session is not a dumbbell session, and vice versa; and since Batch
    368.1 a dumbbell session without its signature exercises is not that session."""
    prescribed = _modality(*_prescription_phrases(planned))
    executed = _modality(activity.activity_name)
    if prescribed is None or executed is None or prescribed == executed:
        return strength_exercise_difference(planned, activity, exercise_sets=exercise_sets)
    return {
        "kind": "modality_mismatch",
        "reason": (
            f"The plan prescribed a {prescribed} session ({planned.title}) and the "
            f"activity is a {executed} one ({activity.activity_name})."
        ),
        "prescribed": {"title": planned.title, "modality": prescribed},
        "executed": {"activityName": activity.activity_name, "modality": executed},
    }


def bike_material_difference(
    planned: PlannedWorkout,
    activity: Activity,
    *,
    ftp_watts: int | None,
) -> dict[str, Any] | None:
    """A ride that never left endurance did not do a session that demanded more."""
    if not ftp_watts or ftp_watts <= 0:
        return None
    # Imported here so the module stays importable from the completion path without
    # pulling the delivery service's HTTP client in at module scope.
    from src.services.workout_delivery import build_structured_workout_ir

    try:
        ir = build_structured_workout_ir(planned, ftp_watts=ftp_watts)
    except HTTPException:
        # A prescription whose target is prose ("VO₂ (see prescription)") cannot be
        # read as a number, so this rule has nothing to say about it.
        return None
    return ride_difference_from_ir(ir, activity, title=planned.title, ftp_watts=ftp_watts)


def ride_difference_from_ir(
    ir: dict[str, Any] | None,
    activity: Activity,
    *,
    title: str,
    ftp_watts: int | None,
) -> dict[str, Any] | None:
    """The bike rule against one version of the ride (Batch 414): the plan's, or the
    changed one he was sent for the day."""
    if not ftp_watts or ftp_watts <= 0:
        return None
    normalized = activity.normalized_power_watts
    if normalized is None or normalized <= 0:
        return None
    prescribed_pct = ir_sustained_work_pct(ir)
    if prescribed_pct is None or prescribed_pct <= ENDURANCE_CEILING_PCT:
        return None
    executed_fraction = normalized / ftp_watts
    if executed_fraction >= EXECUTED_ENDURANCE_CEILING:
        return None
    return {
        "kind": "intensity_mismatch",
        "reason": (
            f"The plan prescribed sustained work at {prescribed_pct}% of FTP "
            f"({title}) and the ride's normalised power was "
            f"{round(executed_fraction * 100)}% of FTP — it never left endurance."
        ),
        "prescribed": {
            "title": title,
            "sustainedWorkPctFtp": prescribed_pct,
        },
        "executed": {
            "activityName": activity.activity_name,
            "normalizedPowerWatts": normalized,
            "ftpWatts": ftp_watts,
            "normalisedFractionOfFtp": round(executed_fraction, 3),
        },
    }


def material_difference(
    planned: PlannedWorkout,
    activity: Activity,
    *,
    category: str,
    ftp_watts: int | None = None,
    exercise_sets: Any = _FROM_ACTIVITY,
) -> dict[str, Any] | None:
    """Why this activity is not the planned session, or ``None`` when it may be.

    ``None`` means "no contradiction proven", which covers both a genuine match and
    every case the rules abstain from. Only the bike and strength categories carry a
    rule; a walk or a mobility session has no prescription precise enough to
    contradict.
    """
    if category == DAY_CATEGORY_CYCLE:
        return bike_material_difference(planned, activity, ftp_watts=ftp_watts)
    if category == DAY_CATEGORY_WEIGHTS:
        return strength_material_difference(planned, activity, exercise_sets=exercise_sets)
    return None
