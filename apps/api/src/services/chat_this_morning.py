"""This morning, as the coach is given it on every question (Batch 416).

The coach has held the week's mornings (their reasons and what each did to its sessions)
since Batch 289, but two things only when he asked from the brief itself: the call he was
reading on Home, and which of his readings sat outside his usual range. Two of the reviewer's
findings came of that: an answer that called a morning's readings all clear when some were
not, and one that set the move Home suggests beside the easier ride as if the app had no view
of which it would rather.

So one small section says what Home says now:

* today's call, its move left out once he has made it or it can no longer be made
  (``todays_call.call_without_move``, the rule Home uses);
* the morning's readings, split by the metrics list's own rule into those outside his usual
  range, in the brief's words, and those inside it;
* the move he can still take, and what the Week page says of a hard session this morning
  takes out of the week.

The answer is checked against the same split before he reads it (``chat_answer_check``).

Read-only: it reads the stored morning and the plan rows, and decides nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Final

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from src.models.coaching import Analysis
from src.models.profile import Profile
from src.services.brief_app_sections import metric_position
from src.services.move_offer import MoveOffer, open_move_offer
from src.services.recorded_disruptions import day_words
from src.services.ride_read_facts import morning_readings
from src.services.todays_call import call_without_move, stored_call
from src.services.weekly_mix import WeeklyMixService

ANALYSIS_TYPE_MORNING: Final = "morning"

THIS_MORNING_MEANING: Final = (
    "This morning as Home shows it now. `todaysCall` is the call he is reading. "
    "`outsideHisUsualRange` holds each of this morning's readings that sits outside his usual "
    "range, in the words he reads, and `insideHisUsualRange` names the ones inside it; "
    "`notCompared` names any with no reading or no usual range. `moveOnOffer` is the move he "
    "can still make in one tap on Home: the hard session, its day, the day it would go to and "
    "the ride that would come forward in its place. Null means none can be made now, whatever "
    "`swapOffered` in recentMornings says this morning suggested. `weekPage` is what the Week "
    "page says of a hard session this morning takes out of the week."
)


@dataclass(frozen=True, slots=True)
class OffReading:
    """One of this morning's readings outside his usual range, as the metrics list has it."""

    key: str
    label: str
    #: "above", "just above", "just below" or "below" (``brief_app_sections.range_position``).
    position: str
    #: The brief's line for it, with the night or day it covers.
    line: str


@dataclass(frozen=True, slots=True)
class ThisMorning:
    """The section the coach is given, and the readings its answer is checked against."""

    state: dict[str, Any]
    off: tuple[OffReading, ...]
    #: The stored morning the readings came from. Never sent: the check reads its ranges.
    packet: Mapping[str, Any]


def off_readings(packet: Mapping[str, Any]) -> tuple[OffReading, ...]:
    """The morning's readings outside his usual range, in the order the brief lists them."""

    found: list[OffReading] = []
    labels = _labels(packet)
    for key, line in morning_readings(packet).items():
        position = metric_position(packet, key)
        if position is None or position == "inside":
            continue
        found.append(OffReading(key=key, label=labels.get(key, key), position=position, line=line))
    return tuple(found)


def describe_morning(
    packet: Any,
    *,
    offer: MoveOffer | None = None,
    week_line: str | None = None,
) -> ThisMorning:
    """The section for one stored morning. Pure: the offer and the week's line are given."""

    packet = packet if isinstance(packet, Mapping) else {}
    call = stored_call(packet).to_packet()
    if offer is None:
        call = call_without_move(packet, call)
    off = off_readings(packet)
    labels = _labels(packet)
    inside = [label for key, label in labels.items() if metric_position(packet, key) == "inside"]
    not_compared = [label for key, label in labels.items() if metric_position(packet, key) is None]
    state: dict[str, Any] = {
        "todaysCall": {
            key: call[key]
            for key in ("headline", "readingWords", "line", "weekMove")
            if key in call
        },
        "outsideHisUsualRange": [reading.line for reading in off],
        "insideHisUsualRange": inside,
        **({"notCompared": not_compared} if not_compared else {}),
        "moveOnOffer": _move(offer),
        **({"weekPage": week_line} if week_line else {}),
        "meaning": THIS_MORNING_MEANING,
    }
    return ThisMorning(state=state, off=off, packet=packet)


async def load_this_morning(
    db: AsyncSession, player: Profile, *, today: date, as_of_utc: datetime
) -> ThisMorning | None:
    """Today's stored morning as it stands now, or ``None`` before there is one.

    ``as_of_utc`` bounds which stored morning is read, as ``recent_mornings`` bounds its own,
    so a replay of an earlier question sees the morning that question could have seen.
    """

    morning = await _todays_morning(db, player.id, today=today, as_of_utc=as_of_utc)
    if morning is None:
        return None
    offer = await open_move_offer(db, player.id, morning, today=today)
    mix = await WeeklyMixService(db).live_packet(player, morning, offer=offer)
    shortfall = mix.get("shortfall") if isinstance(mix, dict) else None
    message = shortfall.get("message") if isinstance(shortfall, dict) else None
    return describe_morning(
        morning.context_packet,
        offer=offer,
        week_line=message if isinstance(message, str) else None,
    )


async def _todays_morning(
    db: AsyncSession, user_id: uuid.UUID, *, today: date, as_of_utc: datetime
) -> Analysis | None:
    as_of = as_of_utc.astimezone(UTC).replace(tzinfo=None) if as_of_utc.tzinfo else as_of_utc
    morning: Analysis | None = await db.scalar(
        select(Analysis)
        # The reply's own record is large and nothing here reads it.
        .options(defer(Analysis.raw_response))
        .where(
            Analysis.user_id == user_id,
            Analysis.analysis_type == ANALYSIS_TYPE_MORNING,
            Analysis.subject_date == today,
            Analysis.generated_at_utc <= as_of,
        )
        .order_by(desc(Analysis.generated_at_utc))
        .limit(1)
    )
    return morning


def _labels(packet: Mapping[str, Any]) -> dict[str, str]:
    """Each measure of the metrics list by its key, as it is named there."""

    rows = packet.get("metricsVsBaselines")
    return {
        str(row["metricKey"]): str(row.get("label") or row["metricKey"])
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, Mapping) and row.get("metricKey")
    }


def _move(offer: MoveOffer | None) -> dict[str, str] | None:
    if offer is None:
        return None
    return {
        "session": offer.hard.title,
        "from": day_words(offer.hard_date),
        "to": day_words(offer.move_to_date),
        "bringForward": offer.brought_forward.title,
    }
