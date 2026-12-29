from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import Activity
from src.services.day_sessions import load_day

WORKOUT_STATUS_COMPLETED = "completed"


@dataclass(frozen=True)
class PlannedWorkoutMatch:
    """What an arriving activity did to the day's plan.

    ``planned_workout_id`` is the row the activity *completed*. It is ``None`` when the
    day held no session of the category, when the one it held turned out to be a different
    session (Batch 278), and when another activity of the day did it (Batch 414). The read
    this activity produces is a read of what was ridden, so linking it to a planned session
    it did not do would let every surface that asks "has this session got a read?" answer
    yes.
    """

    planned_workout_id: uuid.UUID | None
    deviation: dict[str, Any] | None = None

    @property
    def completed(self) -> bool:
        return self.planned_workout_id is not None


async def complete_matched_planned_workout(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    subject_date: date,
    category: str,
    activity: Activity,
    ftp_watts: int | None = None,
) -> PlannedWorkoutMatch:
    """Flip the planned workout an activity completed to ``completed`` (Batch 60),
    or record why it did not.

    **Batch 414:** which activity did which session is decided for the day as a whole, by
    ``day_sessions``. Before this each activity took the first row nobody had claimed and,
    when every row was claimed, the first row anyway, so a short second ride was linked to
    the session the first had already done and was graded against it.

    **Batch 278:** the session is then read against the activity, and a row that describes a
    materially different session is left alone. Before this the match tested date and
    category and nothing else, so whatever bike row sat on the date was flipped by whatever
    bike activity arrived — which is how Mark's Zone-2 ride came to be recorded as the VO2
    he had not done. ``material_difference`` holds the two rules and the evidence behind
    them. That holds for the changed version he was sent too: an easy spin ridden in place
    of a hard session, as agreed, is read against the spin but never records the hard
    session as done.

    The flip is left uncommitted for the caller to persist in its own transaction, and
    is idempotent: re-running for the same activity re-selects the same row and
    re-reaches the same verdict. It does not *un*-flip a row an earlier run completed
    — this batch stops the wrong record being written, and correcting one already
    written stays a deliberate act.
    """
    day = await load_day(
        session,
        user_id=user_id,
        subject_date=subject_date,
        activity=activity,
        ftp_watts=ftp_watts,
        categories={category},
    )
    match = day.match_for(activity.id)
    if match is None:
        return PlannedWorkoutMatch(planned_workout_id=None)
    if match.difference is not None:
        return PlannedWorkoutMatch(
            planned_workout_id=None,
            deviation={"plannedWorkoutId": str(match.workout.id), **match.difference},
        )

    match.workout.status = WORKOUT_STATUS_COMPLETED
    return PlannedWorkoutMatch(planned_workout_id=match.workout.id)
