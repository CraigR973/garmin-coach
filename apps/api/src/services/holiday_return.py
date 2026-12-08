"""The app's own line on his first mornings home after a holiday (Batch 406).

Batch 404 answered most of Mark's holiday points of 5 Dec 2026: the app now names a holiday
as the likely cause of a dip. The last was that a holiday changed nothing in its
recommendations, so he came back to his full sessions and moved the hard ones himself. Since
Batch 406 the engine eases a hard ride a zone on his first three mornings home after a
holiday of five or more nights, whatever the colour (``verdict_grading``, Craig's option a,
7 Dec 2026). This line says so, in the app's words, on each of those mornings (draft for
Craig's sign-off, ``docs/drafts/2026-12-07-batch-406-wording.md``)::

    Day 2 of 3 back from your holiday: hard efforts are eased a zone on each of these mornings.

The line is due on a morning graded with the rule (``references.easedReturn``) that is one of
those mornings (``references.holidayReturnDay``), when:

* today has no hard ride, or every hard ride is eased a zone (``ease_hard``). A morning whose
  call does something else with a hard ride (a recovery day, a test moved, a light week held,
  a tired morning's choice) says what in the call, and the line would contradict it;
* no floor or symptom rule applies (``graded.floor``, ``graded.easing``): a health warning
  and an easy-riding-only morning keep their own words alone.

A morning stored before the rule carries neither reference and gets no line, so Home never
changes what an earlier morning said.

Home shows the line under the reason, after the holiday line when there is one
(``disruption_cause``). The brief carries it after the call's first line and the holiday
line, placed after the one repair call so the repair never trims or moves it, as the holiday
line is; the dumbbell line (``dumbbell_line``) follows it. ``brief_check`` reads the call
without it, because the model was not asked to write it.

Pure: no database, no model call.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from src.services.disruption_cause import CAUSE_LINE, MARKDOWN_HEADING, call_heading_end
from src.services.verdict_grading import ACTION_EASE_HARD, THRESHOLDS
from src.services.workout_categories import is_bike_workout_type

#: How many of his first mornings home are eased (``verdict_grading``'s line).
MORNINGS: Final = int(THRESHOLDS["holiday_return_mornings"].value)

#: The words, a draft for Craig's sign-off (Batch 406).
RETURN_LINE: Final = (
    "Day {day} of {mornings} back from your holiday: hard efforts are eased a zone on each of "
    "these mornings."
)

#: The line as the app writes it, for taking a copy out of a brief whatever its numbers.
RETURN_LINE_PATTERN: Final = re.compile(
    r"^Day \d+ of \d+ back from your holiday: hard efforts are eased a zone on each of these "
    r"mornings\.[ \t]*$",
    re.MULTILINE,
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def return_day(packet: Mapping[str, Any]) -> int | None:
    """Which of his first mornings home this stored morning is, when it was graded with the
    rule; ``None`` otherwise."""

    graded = _mapping(_mapping(packet.get("verdict")).get("graded"))
    references = _mapping(graded.get("references"))
    day = references.get("holidayReturnDay")
    if references.get("easedReturn") is not True or isinstance(day, bool):
        return None
    return day if isinstance(day, int) and 1 <= day <= MORNINGS else None


def return_line(packet: Mapping[str, Any]) -> str | None:
    """The line for this stored morning, or ``None`` when it is not due (module docstring)."""

    day = return_day(packet)
    if day is None:
        return None
    graded = _mapping(_mapping(packet.get("verdict")).get("graded"))
    if graded.get("floor") or graded.get("easing"):
        return None
    actions = graded.get("actions")
    for item in actions if isinstance(actions, list) else []:
        item = _mapping(item)
        hard_ride = is_bike_workout_type(item.get("workoutType")) and item.get("isHard") is True
        if hard_ride and item.get("action") != ACTION_EASE_HARD:
            return None
    return RETURN_LINE.format(day=day, mornings=MORNINGS)


def strip_return_line(markdown: str) -> str:
    """``markdown`` with any copy of the line taken out, with the blank line it stood in."""

    return re.sub(r"\n?" + RETURN_LINE_PATTERN.pattern + r"\n?", "", markdown, flags=re.MULTILINE)


def after_call_opening(text: str, heading_end: int) -> int | None:
    """Where the call's first line ends, past a holiday line straight after it; ``None``
    when the call opens with nothing, or with a heading."""

    body = text[heading_end:]
    first = re.search(r"\S[^\n]*", body)
    if first is None or MARKDOWN_HEADING.match(body, first.start()) is not None:
        return None
    at = heading_end + first.end()
    gap = re.match(r"\n+", text[at:])
    cause = CAUSE_LINE.match(text, at + gap.end()) if gap is not None else None
    return cause.end() if cause is not None else at


def place_return_line(packet: Mapping[str, Any], markdown: str) -> str:
    """The brief with the line after the call's first line and any holiday line.

    Placing twice is placing once. A brief with no "Today's call" heading is left as it is:
    the app places the call on every morning it writes one (Batch 396), and Home carries the
    line regardless.
    """

    text = strip_return_line(markdown)
    line = return_line(packet)
    heading_end = call_heading_end(text)
    if line is None or heading_end is None:
        return text
    at = after_call_opening(text, heading_end)
    if at is None:
        return f"{text[:heading_end]}\n\n{line}\n\n{text[heading_end:].lstrip(chr(10))}"
    rest = text[at:].lstrip("\n")
    return f"{text[:at]}\n\n{line}\n\n{rest}" if rest else f"{text[:at]}\n\n{line}\n"
