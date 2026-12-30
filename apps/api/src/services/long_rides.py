"""What the next plan and the return rule share about long rides (Batch 420).

A long ride is sized from the longest ride he has actually ridden in the last four weeks:
at most :data:`LONG_RIDE_STEP_MIN` minutes more, never below :data:`LONG_RIDE_START_MIN`.
What he rode is his recorded rides' own length, never the plan's: a session ticked off as a
long ride can have been under an hour.

Pure: no database, no model call.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, Final

#: "The last four weeks", in days before the day in question.
RECENT_RIDE_DAYS: Final = 28
#: The most a long ride goes up by.
LONG_RIDE_STEP_MIN: Final = 15
#: The shortest a long ride is made, however little he has ridden.
LONG_RIDE_START_MIN: Final = 60
#: His rides are read to the nearest five minutes: a 90-minute ride records as 88 or 91.
_NEAREST_MIN: Final = 5

_MAIN_MINUTES = re.compile(r"→ (\d+) min @")
_TITLE_MINUTES = re.compile(r"\((\d+) min @")


def longest_ridden(durations_sec: Iterable[float | None]) -> int:
    """The longest of his rides, in minutes to the nearest five; 0 with none."""

    longest = max((float(value) for value in durations_sec if value), default=0.0)
    return _NEAREST_MIN * round(longest / 60 / _NEAREST_MIN)


def duration_words(minutes: int) -> str:
    """``45 minutes``, ``1 hour``, ``1½ hours``, ``1 hour 45``, ``2 hours 15``."""

    hours, rest = divmod(minutes, 60)
    if hours == 0:
        return f"{rest} minutes"
    if rest == 30:
        return f"{hours}½ hours"
    whole = f"{hours} hour" if hours == 1 else f"{hours} hours"
    return whole if rest == 0 else f"{whole} {rest}"


def steady_shape(structured: Any) -> tuple[int, int] | None:
    """A steady ride's ramps, ``(in, out)`` minutes: a ramp, one steady block, a ramp."""

    if not isinstance(structured, Mapping) or structured.get("format") != "bike":
        return None
    steps = structured.get("steps")
    if not isinstance(steps, list) or len(steps) != 3:
        return None
    first, main, last = steps
    if not (isinstance(first, dict) and isinstance(main, dict) and isinstance(last, dict)):
        return None
    if "ramp" not in first or "ramp" not in last:
        return None
    if any(key in main for key in ("ramp", "pattern", "block")):
        return None
    ramps = (first.get("minutes"), last.get("minutes"), main.get("minutes"))
    if not all(isinstance(value, int) and not isinstance(value, bool) for value in ramps):
        return None
    return int(first["minutes"]), int(last["minutes"])


def with_length(
    structured: Mapping[str, Any], title: str, minutes: int
) -> tuple[dict[str, Any], str]:
    """A steady ride (:func:`steady_shape`) and its title at ``minutes`` in all: only the
    steady block changes, never a ramp or a target."""

    ramps = steady_shape(structured)
    if ramps is None:
        raise ValueError("not a steady ride")
    steps = [dict(step) for step in structured["steps"]]
    old_main, main = int(steps[1]["minutes"]), minutes - sum(ramps)
    steps[1]["minutes"] = main
    changed = {**structured, "steps": steps}
    summary = structured.get("summary")
    if isinstance(summary, str):
        changed["summary"] = _MAIN_MINUTES.sub(
            lambda match: f"→ {main} min @" if int(match.group(1)) == old_main else match[0],
            summary,
            count=1,
        )
    return changed, _TITLE_MINUTES.sub(f"({minutes} min @", title, count=1)
