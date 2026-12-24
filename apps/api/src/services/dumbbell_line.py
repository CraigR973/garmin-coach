"""The app's own line on the day's dumbbell session, in the morning brief (Batch 405).

On 5 Dec 2026 Mark asked for his dumbbell sessions to be talked about plainly. The engine
passes a dumbbell session through as planned with nothing to say about it ("Not a ride"), so
of the 23 briefs on a dumbbell day from 15 Oct, 15 never mentioned the session and only 3
gave it a call; and nothing said whether it goes before or after a ride on the same day. So
the app writes the line itself, from the stored morning, in the words Craig signed off
(``docs/drafts/2026-12-07-batch-405-wording.md``)::

    Your Dumbbells B (upper body) session stands as planned, and it's on your watch. Do it
    after your ride.

The line is due for each Dumbbells A or B the graded verdict leaves as planned, on a
morning the app could judge, when the stored morning says whether it is on his watch
(``dumbbellsOnWatch``, read from the watch's audit rows when the brief was written; a
morning stored before Batch 405 has none, and gets no line). It says:

* that it stands as planned;
* whether it is on his watch: on it; an older version on it, which his next tap on Home's
  button replaces; or not on it yet, with the button to tap;
* the order, when he has a ride to do today: after the ride; and for Dumbbells A (legs and
  back) on a day whose ride keeps its hard efforts, after the ride or on another day
  (``coach_policy.SAME_DAY_ORDER_RULE`` says the same to the reads and the coach).

A morning that swaps the session for gentle mobility, or rules out training, already says
so in the plan's own lines (``morning_verdict``), so it gets no line here.

The brief carries the line straight after the call's first line, after the holiday line when
there is one (``disruption_cause``) and the first-days-back line when there is one (Batch 406,
``holiday_return``), placed after the one repair call so the repair never trims or moves it.
``brief_check`` reads the call without it, because the model was not asked to write it.

Pure: no database, no model call.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from src.services.disruption_cause import call_heading_end
from src.services.garmin_strength_export import moves_for
from src.services.holiday_return import after_call_opening
from src.services.return_floor_line import after_floor_lines, after_return_line
from src.services.strength_watch import WATCH_BUTTON, WATCH_NOT_ON, WATCH_OLD_VERSION, WATCH_ON
from src.services.verdict_grading import (
    ACTION_AS_PLANNED,
    ACTION_HOLD_TARGETS,
    ACTION_MOVE_OR_HOLD,
    ACTION_MOVE_TEST,
    ACTION_NO_TRAINING,
    ACTION_OFF_THE_BIKE,
    ACTION_PICK_ZONE2_OR_TEMPO,
)
from src.services.workout_categories import is_bike_workout_type

#: The stored morning's key: each of the day's dumbbell sessions and whether it was on his
#: watch when the brief was written. The app's alone: the model never sees it.
PACKET_KEY: Final = "dumbbellsOnWatch"

#: The words, signed off by Craig (Batch 405).
STANDS: Final = "Your {title} session stands as planned"
ON_WATCH: Final = ", and it's on your watch."
OLD_VERSION: Final = (
    f'. Your watch has an older version of it: tap "{WATCH_BUTTON}" on Home to update it.'
)
NOT_ON_WATCH: Final = f'. It isn\'t on your watch yet: tap "{WATCH_BUTTON}" on Home.'
AFTER_RIDE: Final = " Do it after your ride."
HARD_RIDE_LEGS: Final = " Today's ride has hard efforts, so do it after the ride or on another day."

_WATCH_WORDS: Final[Mapping[str, str]] = {
    WATCH_ON: ON_WATCH,
    WATCH_OLD_VERSION: OLD_VERSION,
    WATCH_NOT_ON: NOT_ON_WATCH,
}
#: A ride he has no ride to do after.
_NO_RIDE: Final = frozenset({ACTION_OFF_THE_BIKE, ACTION_NO_TRAINING})
#: What a hard ride can be left as and still be ridden hard today: kept, held at its
#: targets, moved or held, a test, or his pick of Zone 2 or tempo (the cautious reading).
_HARD_KEPT: Final = frozenset(
    {
        ACTION_AS_PLANNED,
        ACTION_HOLD_TARGETS,
        ACTION_MOVE_OR_HOLD,
        ACTION_MOVE_TEST,
        ACTION_PICK_ZONE2_OR_TEMPO,
    }
)

#: The line as the app writes it, for taking a copy out of a brief whatever it says.
DUMBBELL_LINE: Final = re.compile(
    r"^Your Dumbbells [AB]\b[^\n]* session stands as planned[,.][^\n]*$", re.MULTILINE
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _actions(packet: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    verdict = _mapping(packet.get("verdict"))
    graded = _mapping(verdict.get("graded"))
    acute = _mapping(verdict.get("acutePhysiology"))
    if _mapping(acute.get("dataSufficiency")).get("status") == "insufficient_data":
        return []
    actions = graded.get("actions")
    return (
        [item for item in actions if isinstance(item, Mapping)] if isinstance(actions, list) else []
    )


def dumbbell_lines(packet: Mapping[str, Any]) -> list[str]:
    """The line for each dumbbell session due one this morning (module docstring)."""

    stored = packet.get(PACKET_KEY)
    actions = _actions(packet)
    if not isinstance(stored, list) or not actions:
        return []
    on_watch = {
        str(item.get("plannedWorkoutId")): item.get("onWatch")
        for item in stored
        if isinstance(item, Mapping)
    }
    rides = [
        item
        for item in actions
        if is_bike_workout_type(item.get("workoutType")) and item.get("action") not in _NO_RIDE
    ]
    hard_ride = any(
        item.get("isHard") is True and item.get("action") in _HARD_KEPT for item in rides
    )
    lines: list[str] = []
    for item in actions:
        title = item.get("title")
        moves = moves_for(title if isinstance(title, str) else None)
        watch = _WATCH_WORDS.get(str(on_watch.get(str(item.get("plannedWorkoutId")))))
        if moves is None or item.get("action") != ACTION_AS_PLANNED or watch is None:
            continue
        line = STANDS.format(title=title) + watch
        if rides:
            legs = str(title).lower().startswith("dumbbells a")
            line += HARD_RIDE_LEGS if legs and hard_ride else AFTER_RIDE
        lines.append(line)
    return lines


def strip_dumbbell_line(markdown: str) -> str:
    """``markdown`` with any copy of the line taken out, with the blank line it stood in."""

    return re.sub(r"\n?" + DUMBBELL_LINE.pattern + r"\n?", "", markdown, flags=re.MULTILINE)


def place_dumbbell_line(packet: Mapping[str, Any], markdown: str) -> str:
    """The brief with the line after the call's first line, any holiday line and any
    first-days-back line.

    Placing twice is placing once. A brief with no "Today's call" heading is left as it is.
    """

    text = strip_dumbbell_line(markdown)
    lines = dumbbell_lines(packet)
    heading_end = call_heading_end(text)
    if not lines or heading_end is None:
        return text
    block = "\n\n".join(lines)
    at = after_call_opening(text, heading_end)
    if at is None:
        return f"{text[:heading_end]}\n\n{block}\n\n{text[heading_end:].lstrip(chr(10))}"
    # Batch 406: past the first-days-back line too, which follows the holiday line. Batch
    # 408: and past the line on a hard session that repeats his last one, which follows it.
    at = after_floor_lines(text, after_return_line(text, at))
    rest = text[at:].lstrip("\n")
    return f"{text[:at]}\n\n{block}\n\n{rest}" if rest else f"{text[:at]}\n\n{block}\n"
