"""The move a morning offers, for as long as he can still take it (Batch 415).

A morning that would rather Mark moved a hard session stores the move
(``verdict.swapSuggestion``), and Home, the brief page and the Week page offer it in one
tap. Batch 335 stopped Home offering a move he had already taken, but it looked only at the
sessions planned for today, so from then on (27 Oct 2026) a move for a later day (a rest
day's "swap tomorrow's hard session") was dropped as it was read, and no screen showed one.

One rule, for every screen: a move is on offer while

* the morning is today's, and not a holiday's;
* the hard session is still on the day the morning found it, not done, not skipped, and not
  already changed for its day (the easier ride was taken instead: choose one);
* the ride it trades places with is still on the day it would move to, not done or skipped.

Read-only.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import Analysis, PlannedWorkout
from src.services.live_ride import LIVE_RIDE_CHANGED, LiveRide, LiveRideReader

#: A session with one of these has nothing left to move.
_SETTLED = frozenset({"completed", "skipped"})


@dataclass(frozen=True, slots=True)
class MoveOffer:
    """A move he can still take: the hard session, its day, and the ride it swaps with."""

    hard: PlannedWorkout
    hard_date: date
    brought_forward: PlannedWorkout
    move_to_date: date


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _workout_id(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _still_there(workout: PlannedWorkout | None, *, user_id: uuid.UUID, on: date) -> bool:
    return (
        workout is not None
        and workout.user_id == user_id
        and workout.is_active
        and workout.workout_date == on
        and workout.status not in _SETTLED
    )


async def open_move_offer(
    db: AsyncSession,
    user_id: uuid.UUID,
    morning: Analysis | None,
    *,
    today: date,
    live_rides: Mapping[uuid.UUID, LiveRide | None] | None = None,
) -> MoveOffer | None:
    """The move this morning offers, or ``None`` once he can no longer take it.

    ``live_rides`` are the rides already read from Zwift, by planned session (Home has read
    today's); a session not in it is read here.
    """

    if morning is None or morning.subject_date != today:
        return None
    packet = _mapping(morning.context_packet)
    if _mapping(packet.get("restDay")).get("insideHolidayWindow") is True:
        return None
    swap = _mapping(_mapping(packet.get("verdict")).get("swapSuggestion"))
    hard_id, easy_id = (
        _workout_id(swap.get(key)) for key in ("hardWorkoutId", "bringForwardWorkoutId")
    )
    # A move stored without its day (before Batch 182) was always today's.
    hard_date = _day(swap.get("hardDate")) or morning.subject_date
    move_to = _day(swap.get("moveToDate"))
    if hard_id is None or easy_id is None or move_to is None:
        return None
    hard = await db.get(PlannedWorkout, hard_id)
    easy = await db.get(PlannedWorkout, easy_id)
    if (
        hard is None
        or easy is None
        or not _still_there(hard, user_id=user_id, on=hard_date)
        or not _still_there(easy, user_id=user_id, on=move_to)
    ):
        return None
    ride = (
        live_rides[hard.id]
        if live_rides is not None and hard.id in live_rides
        else await LiveRideReader(db).read(user_id, hard)
    )
    if ride is not None and ride.state == LIVE_RIDE_CHANGED:
        return None
    return MoveOffer(hard=hard, hard_date=hard_date, brought_forward=easy, move_to_date=move_to)
