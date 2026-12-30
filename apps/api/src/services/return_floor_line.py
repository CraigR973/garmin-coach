"""The app's own line when today's hard session repeats his last one (Batch 408).

After a break, a key session above his last completed one of its kind repeats that one
where the repeat fits inside it (``return_after_break.floor_repeats``). The morning stores
each such session under :data:`PACKET_KEY`, and the app says so in the words Craig signed
off on 24 Dec 2026::

    Today's VO₂ repeats your last one (10 Mar) instead of stepping up: you've missed two
    hard weeks.

The line is due for a stored repeat whose session the graded verdict still leaves to be
ridden as a hard session (:data:`DUE_ACTIONS`): as planned, held, or eased a zone on an Amber
morning, where the easing applies to the repeat. A morning that swaps the ride for a recovery
spin, rules out riding, moves a test or offers a tired morning's choice says what in its own
words, and gets no line. A morning stored before Batch 408 has no key and gets no line.

Home shows the line under the reason, after the holiday line and the first-days-back line.
The brief carries it after the call's first line, past those two lines and before the
dumbbell line, placed after the one repair call so the repair never trims or moves it.
``brief_check`` reads the call without it, because the model was not asked to write it.

**The step** (Batch 409): once the floor is over, a key session above the next step of the
block's progression from what he last rode is capped at that step
(``return_after_break.step_caps``), stored under :data:`STEP_PACKET_KEY`, with its own line
in the words Craig signed off in his overnight brief of 24 Dec 2026::

    Today's VO₂ is one step up from your last one (9 Mar), not the plan's: you're still
    working back.

It is due on the same mornings as a repeat (:data:`DUE_ACTIONS`) and goes wherever the
repeat's line goes: :func:`floor_lines` gives both, and :data:`FLOOR_LINE_PATTERN` matches
both, so the brief, Home, the Today card and the brief check treat them alike.

**The long ride** (Batch 420): a long ride shortened towards his longest recent one
(``long_ride_return``), stored under :data:`LONG_PACKET_KEY`, has its own line in the same
places. It is due wherever the ride is still ridden at that length (:data:`LONG_DUE_ACTIONS`).

Pure: no database, no model call.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from src.services.disruption_cause import call_heading_end
from src.services.holiday_return import RETURN_LINE_PATTERN, after_call_opening
from src.services.verdict_grading import (
    ACTION_AS_PLANNED,
    ACTION_EASE_HARD,
    ACTION_HOLD_TARGETS,
    ACTION_MOVE_OR_HOLD,
)

#: The stored morning's key: today's key sessions that repeat his last completed one.
PACKET_KEY: Final = "returnFloor"
#: Batch 409: today's key sessions capped one step up from his last one.
STEP_PACKET_KEY: Final = "returnStep"
#: Batch 420: today's long ride, shortened towards his longest recent one.
LONG_PACKET_KEY: Final = "returnLongRide"
#: What the graded verdict can leave a repeated session as, and still ride it hard.
DUE_ACTIONS: Final = frozenset({ACTION_AS_PLANNED, ACTION_EASE_HARD, ACTION_MOVE_OR_HOLD})
#: What it can leave a shortened long ride as, with nothing more taken off it.
LONG_DUE_ACTIONS: Final = frozenset({ACTION_AS_PLANNED, ACTION_HOLD_TARGETS})

#: The lines as the app writes them, a repeat's, a step's and a long ride's, for taking a
#: copy out of a brief whatever it says.
FLOOR_LINE_PATTERN: Final = re.compile(
    r"^Today's (?:"
    r"(?:VO₂|sweet spot) (?:repeats your last one \([^)\n]*\) instead of stepping up: you've "
    r"missed [^\n]* hard weeks?\.|is one step up from your last one \([^)\n]*\), not the "
    r"plan's: you're still working back\.)"
    r"|long ride is [^\n]*, not [^\n]*: (?:the longest you've ridden in the last four weeks is "
    r"[^\n]*|you haven't ridden in the last four weeks)\."
    r")[ \t]*$",
    re.MULTILINE,
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def due_repeats(packet: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The stored repeats this morning still rides (module docstring)."""

    return _due(packet, PACKET_KEY)


def due_steps(packet: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The stored steps this morning still rides (Batch 409)."""

    return _due(packet, STEP_PACKET_KEY)


def due_long_rides(packet: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The stored long rides this morning sends at their shorter length (Batch 420)."""

    return _due(packet, LONG_PACKET_KEY, LONG_DUE_ACTIONS)


def _due(
    packet: Mapping[str, Any], key: str, due: frozenset[str] = DUE_ACTIONS
) -> list[Mapping[str, Any]]:
    stored = packet.get(key)
    if not isinstance(stored, list):
        return []
    graded = _mapping(_mapping(packet.get("verdict")).get("graded"))
    actions = graded.get("actions")
    by_id = {
        str(item.get("plannedWorkoutId")): item.get("action")
        for item in (actions if isinstance(actions, list) else [])
        if isinstance(item, Mapping)
    }
    return [
        item
        for item in stored
        if isinstance(item, Mapping)
        and isinstance(item.get("line"), str)
        and by_id.get(str(item.get("plannedWorkoutId"))) in due
    ]


def floor_lines(packet: Mapping[str, Any]) -> list[str]:
    """The app's lines for today's repeats, then its steps (Batch 409), then its long ride
    (Batch 420)."""

    due = [*due_repeats(packet), *due_steps(packet), *due_long_rides(packet)]
    return [str(item["line"]) for item in due]


def strip_floor_line(markdown: str) -> str:
    """``markdown`` with any copy of the line taken out, with the blank line it stood in."""

    return re.sub(r"\n?" + FLOOR_LINE_PATTERN.pattern + r"\n?", "", markdown, flags=re.MULTILINE)


def after_return_line(text: str, at: int) -> int:
    """Past a first-days-back line straight after ``at``, if there is one."""

    gap = re.match(r"\n+", text[at:])
    back = RETURN_LINE_PATTERN.match(text, at + gap.end()) if gap is not None else None
    return back.end() if back is not None else at


def after_floor_lines(text: str, at: int) -> int:
    """Past any floor lines straight after ``at``."""

    while True:
        gap = re.match(r"\n+", text[at:])
        line = FLOOR_LINE_PATTERN.match(text, at + gap.end()) if gap is not None else None
        if line is None:
            return at
        at = line.end()


def place_floor_line(packet: Mapping[str, Any], markdown: str) -> str:
    """The brief with the line after the call's first line, any holiday line and any
    first-days-back line. Placing twice is placing once; a brief with no "Today's call"
    heading is left as it is."""

    text = strip_floor_line(markdown)
    lines = floor_lines(packet)
    heading_end = call_heading_end(text)
    if not lines or heading_end is None:
        return text
    block = "\n\n".join(lines)
    at = after_call_opening(text, heading_end)
    if at is None:
        return f"{text[:heading_end]}\n\n{block}\n\n{text[heading_end:].lstrip(chr(10))}"
    at = after_return_line(text, at)
    rest = text[at:].lstrip("\n")
    return f"{text[:at]}\n\n{block}\n\n{rest}" if rest else f"{text[:at]}\n\n{block}\n"
