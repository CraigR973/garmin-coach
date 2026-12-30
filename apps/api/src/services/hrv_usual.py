"""His usual HRV, said one way in the morning brief (Batch 407.7).

The loop's reviewer found the brief giving his usual HRV more than one way in a week: rounded
down where the metrics list rounds up (52 for a usual of 52.5), the usual his recovery week
was judged against called simply "your usual", and once last night's reading given as his
usual. The packet holds one usual (``acutePhysiology.overnightHrv.usualMs``, Batch 317),
and on a recovery week the usual that week was judged against (the graded signal's
reference). The one repair call cannot change a figure, so the app corrects the figure
itself, as it writes dates (Batch 404.6):

* "your usual N" in a clause about his HRV is his usual, rounded as the metrics list rounds
  it, a half up;
* said for a recovery week ("your usual for a recovery week", "your recovery-week usual"),
  it is the usual that week was judged against, when the morning has one.

* "your usual 57-58", two roundings of the one usual, is the usual once (Batch 419: only the
  first figure was corrected, so a range came out as the same number twice, and a true usual
  range lost its low end). Any other range is not his usual and is left alone.

A clause is about his HRV when the last measure named before the figure in its sentence is
his HRV, or the figure is in milliseconds. Only the figure changes; each correction is
recorded with the brief. The metrics list is the app's own and is left alone.

Pure: no database, no model call.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any, Final

from src.services.brief_app_sections import (
    METRICS_HEADING,
    RECOVERY_WEEK_REFERENCE,
    section_span,
)

#: "your usual 62", "his usual HRV of 62 ms", "your recovery-week usual 64", "your usual 64
#: for a recovery week".
_USUAL: Final = re.compile(
    r"\b(?:your|his)\s+(?P<week_before>recovery[- ]week\s+)?usual(?:\s+HRV)?(?:\s+of)?\s+"
    r"(?P<figure>\d{2,3}(?:\.\d+)?)(?P<unit>\s?ms)?\b"
    r"(?P<week_after>,?\s+(?:(?:your|his)\s+usual\s+)?for\s+a\s+recovery\s+week)?",
    re.IGNORECASE,
)
#: "against 64, your usual for a recovery week" (the graded summary's own shape).
_AGAINST: Final = re.compile(
    r"\bagainst\s+(?P<figure>\d{2,3}(?:\.\d)?)(?P<unit>\s?ms)?,\s+(?:your|his)\s+usual"
    r"(?P<week_after>\s+for\s+a\s+recovery\s+week)?\b",
    re.IGNORECASE,
)
#: The rest of a range that opens with the figure: "-58", "–58 ms", " to 62". "From your usual
#: 57 to 51" is a fall, not a range, so " to " counts only when it goes up.
_RANGE_END: Final = re.compile(
    r"(?:\s?ms)?(?P<join>\s?[-–—]\s?|\s+to\s+)(?P<high>\d{2,3}(?:\.\d+)?)(?![\d.]*\d)(?P<unit>\s?ms)?"
    r"(?P<range>\s+range\b)?",
    re.IGNORECASE,
)
#: The measures a brief names, so a figure is read against the last one named before it.
_MEASURE: Final = re.compile(
    r"\bHRV\b|\bresting heart rate\b|\bheart rate\b|\bsleep score\b|\bscore\b|\breadiness\b"
    r"|\bBody Battery\b|\bbreathing\b|\brespiration\b|\boxygen\b|\bSpO2\b|\bREM\b"
    r"|\bdeep sleep\b|\blight sleep\b|\bstress\b|\bbpm\b",
    re.IGNORECASE,
)
_SENTENCE_START: Final = re.compile(r"[.!?](?=\s)|\n")


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _whole(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return math.floor(float(value) + 0.5)


def usual_hrv(packet: Mapping[str, Any]) -> int | None:
    """His usual HRV as the brief gives it: whole, a half rounding up."""

    acute = _mapping(_mapping(packet.get("verdict")).get("acutePhysiology"))
    return _whole(_mapping(acute.get("overnightHrv")).get("usualMs"))


def recovery_week_usual(packet: Mapping[str, Any]) -> int | None:
    """The usual his week was judged against, when that was a recovery week's own."""

    graded = _mapping(_mapping(packet.get("verdict")).get("graded"))
    for domain in graded.get("domains") or []:
        for signal in _mapping(domain).get("signals") or []:
            reference = " ".join(str(_mapping(signal).get("reference") or "").split())
            match = RECOVERY_WEEK_REFERENCE.match(reference)
            if match is not None:
                return _whole(float(match.group(1)))
    return None


def _about_hrv(text: str, at: int, unit: str | None) -> bool:
    if unit and unit.strip().lower() == "ms":
        return True
    starts = [match.end() for match in _SENTENCE_START.finditer(text, 0, at)]
    measures = list(_MEASURE.finditer(text, starts[-1] if starts else 0, at))
    return bool(measures) and measures[-1].group(0).upper() == "HRV"


def _range_from(markdown: str, at: int, low: float) -> re.Match[str] | None:
    match = _RANGE_END.match(markdown, at)
    if match is None or ("to" in match.group("join").lower() and float(match["high"]) <= low):
        return None
    return match


def correct_usual_hrv(packet: Mapping[str, Any], markdown: str) -> tuple[str, list[dict[str, Any]]]:
    """``(markdown with each wrong usual HRV corrected, the corrections)`` (module docstring)."""

    usual, week = usual_hrv(packet), recovery_week_usual(packet)
    if usual is None:
        return markdown, []
    span = section_span(markdown, METRICS_HEADING)
    found: list[tuple[int, int, str, int, str]] = []
    for pattern in (_USUAL, _AGAINST):
        for match in pattern.finditer(markdown):
            start, end = match.span("figure")
            if span is not None and span[0] <= start < span[2]:
                continue
            span_end = _range_from(markdown, end, float(match.group("figure")))
            unit = match.group("unit") or (span_end["unit"] if span_end is not None else None)
            if not _about_hrv(markdown, match.start(), unit):
                continue
            groups = match.groupdict()
            for_week = bool(groups.get("week_before") or groups.get("week_after"))
            expected = week if for_week else usual
            if expected is None:
                continue
            said = match.group("figure")
            if span_end is not None:
                ends = (float(said), float(span_end["high"]))
                if (
                    span_end["range"]
                    or "to" in span_end["join"].lower()
                    or any(abs(value - expected) > 1 for value in ends)
                ):
                    continue
                end = span_end.end("high")
                kind = "recoveryWeek" if for_week else "usual"
                found.append((start, end, markdown[start:end], expected, kind))
                continue
            if float(said) != float(expected):
                kind = "recoveryWeek" if for_week else "usual"
                found.append((start, end, said, expected, kind))
    corrections: list[dict[str, Any]] = []
    text = markdown
    for start, end, said, expected, kind in sorted(set(found), reverse=True):
        text = f"{text[:start]}{expected}{text[end:]}"
        corrections.append({"said": said, "corrected": str(expected), "kind": kind})
    corrections.reverse()
    return text, corrections
