"""The app's own lines on the bedroom and the wind, in the morning brief (Batch 407).

The loop's reviewer found, 8–15 Dec 2026, the brief's "Thermal / environment" section
getting the room wrong although the packet held every figure:

* a low and a wake-up reading below the disruption band said to be "at or above" it;
* the reading when he fell asleep called the start of the cool-down before bed, twice the
  wrong way round: the room cools first, to its low, and he falls asleep after;
* a gust called the wind ("winds up to 33 mph" for a sustained 17).

So the app writes the figures, from ``environment.thermalReview``, as the section's first
lines, in the words Craig signed off (``docs/drafts/2026-12-16-batch-407-wording.md``), and
the model says what they mean without restating them::

    - **Bedroom overnight:** peak 20.6°C (above the 19.5–20.0°C band where a warm room
      starts to disturb sleep), low 19.2°C (below it), 19.3°C when you woke (below it).
    - **Before bed:** the room cooled from 20.6°C to 20.2°C, short of your 17°C pre-cool
      target, and was 20.5°C when you fell asleep.
    - **Overnight wind:** up to 18 mph, with gusts to 33 mph.

* **the room overnight**, each reading set against the band on its own, when the readings
  are his night's (``windowSource`` "sleep"): without his sleep times they are a clock
  window, and neither "when you woke" nor a cool-down before bed can be known;
* **before bed**, from where the evening's readings began (``preCoolStartC``; a morning
  stored before Batch 407 has none, and takes it from the low and the drop) to their low,
  against his pre-cool target, then the reading when he fell asleep;
* **the wind**, on a night the wind is flagged (gusts of 30 mph or more), the only nights
  the brief has spoken of it: the sustained maximum as the wind, the gust as a gust, whole,
  as the Bedroom card shows the wind.

Each figure is the packet's own, to one decimal as Batch 386 carries them. A holiday has no
room review, so no lines. The lines are placed after the one repair call, so it never
trims or moves them.

Pure: no database, no model call.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any, Final

from src.services.brief_app_sections import section_span

THERMAL_HEADING: Final = "Thermal / environment"
#: The sections that follow it (``morning_output_contract``'s order), so a section the model
#: left out still lands in its place.
_AFTER_THERMAL: Final = ("experiment update", "chronic pattern actions")

#: The words, signed off by Craig (Batch 407).
OVERNIGHT: Final = (
    "- **Bedroom overnight:** peak {peak}°C ({peak_at}), low {low}°C ({low_at}), "
    "{last}°C when you woke ({last_at})."
)
BAND: Final = "{side} the {band_low}–{band_high}°C band where a warm room starts to disturb sleep"
BAND_AGAIN: Final = "{side} it"
BEFORE_BED: Final = (
    "- **Before bed:** the room cooled from {start}°C to {low}°C, {target}, and was {onset}°C "
    "when you fell asleep."
)
DID_NOT_COOL: Final = (
    "- **Before bed:** the room didn't cool: its lowest was {low}°C, {target}, and it was "
    "{onset}°C when you fell asleep."
)
SHORT_OF_TARGET: Final = "short of your {target}°C pre-cool target"
REACHED_TARGET: Final = "reaching your {target}°C pre-cool target"
WIND: Final = "- **Overnight wind:** up to {wind} mph, with gusts to {gust} mph."
GUSTS_ONLY: Final = "- **Overnight wind:** gusts to {gust} mph."

#: What ``bedroom_facts`` says (Batch 419), for the model and ``brief_fact_check``.
BELOW_ALL_NIGHT: Final = "below the band all night"
REACHED: Final = "reached his pre-cool target"
SHORT: Final = "short of his pre-cool target"

#: The flag the wind line waits on (``coach_sections.thermal_review``).
WIND_FLAG: Final = "wind_disruption_watch"

#: A line as the app writes it, or a copy of one in the model's words, for taking it out of a
#: brief whatever it says.
THERMAL_LINE: Final = re.compile(
    r"^(?:[-*] )?\*\*(?:Bedroom overnight|Before bed|Overnight wind):\*\*[^\n]*$", re.MULTILINE
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _tenth(value: float) -> float:
    """To one decimal, a half rounding up (``coach_sections`` already carries one)."""

    return math.floor(value * 10 + 0.5) / 10


def _degrees(value: float) -> str:
    return f"{_tenth(value):.1f}"


def _target(value: float) -> str:
    """His pre-cool target as his protocol gives it: ``17``, or ``16.5``."""

    tenth = _tenth(value)
    return str(int(tenth)) if tenth == int(tenth) else f"{tenth:.1f}"


def _side(value: float, low: float, high: float) -> str:
    """Where a reading sits against the band, as printed: inside it includes both edges."""

    shown = _tenth(value)
    if shown > high:
        return "above"
    return "below" if shown < low else "inside"


def _overnight(review: Mapping[str, Any]) -> str | None:
    if review.get("windowSource") != "sleep":
        return None
    peak, low, last = (
        _number(review.get(key)) for key in ("indoorPeakC", "indoorLowC", "indoorLastC")
    )
    band = _mapping(review.get("disruptionThresholdC"))
    band_low, band_high = _number(band.get("low")), _number(band.get("high"))
    if (
        peak is None
        or low is None
        or last is None
        or band_low is None
        or band_high is None
        or not review.get("sampleCount")
    ):
        return None
    first = BAND.format(
        side=_side(peak, band_low, band_high),
        band_low=_degrees(band_low),
        band_high=_degrees(band_high),
    )
    return OVERNIGHT.format(
        peak=_degrees(peak),
        peak_at=first,
        low=_degrees(low),
        low_at=BAND_AGAIN.format(side=_side(low, band_low, band_high)),
        last=_degrees(last),
        last_at=BAND_AGAIN.format(side=_side(last, band_low, band_high)),
    )


def _before_bed(review: Mapping[str, Any]) -> str | None:
    low, onset = _number(review.get("preCoolLowC")), _number(review.get("sleepOnsetC"))
    target = _number(review.get("targetPreCoolC"))
    if low is None or onset is None or target is None:
        return None
    start = _number(review.get("preCoolStartC"))
    if start is None:
        drop = _number(review.get("preCoolDropC"))
        start = low + drop if drop is not None else low
    reached = _tenth(low) <= _tenth(target)
    target_words = (REACHED_TARGET if reached else SHORT_OF_TARGET).format(target=_target(target))
    if _tenth(start) > _tenth(low):
        return BEFORE_BED.format(
            start=_degrees(start), low=_degrees(low), target=target_words, onset=_degrees(onset)
        )
    return DID_NOT_COOL.format(low=_degrees(low), target=target_words, onset=_degrees(onset))


def _wind(review: Mapping[str, Any]) -> str | None:
    flags = review.get("flags")
    gust = _number(review.get("overnightWindGustMph"))
    if not isinstance(flags, list) or WIND_FLAG not in flags or gust is None:
        return None
    wind = _number(review.get("overnightWindMaxMph"))
    whole_gust = math.floor(gust + 0.5)
    if wind is None:
        return GUSTS_ONLY.format(gust=whole_gust)
    return WIND.format(wind=math.floor(wind + 0.5), gust=whole_gust)


def thermal_lines(packet: Mapping[str, Any]) -> list[str]:
    """The section's opening lines this morning, in order; empty when it has none."""

    review = _mapping(_mapping(packet.get("environment")).get("thermalReview"))
    if not review:
        return []
    return [
        line
        for line in (_overnight(review), _before_bed(review), _wind(review))
        if line is not None
    ]


def strip_thermal_lines(markdown: str) -> str:
    """``markdown`` with every copy of the lines taken out, with the line break each held."""

    return re.sub(r"\n?" + THERMAL_LINE.pattern + r"\n?", "", markdown, flags=re.MULTILINE)


def place_thermal_lines(packet: Mapping[str, Any], markdown: str) -> str:
    """The brief with the lines first under "Thermal / environment". Placing twice is once.

    A brief without the section gets one, before the sections that follow it.
    """

    text = strip_thermal_lines(markdown)
    lines = thermal_lines(packet)
    if not lines:
        return text
    block = "\n".join(lines)
    span = section_span(text, THERMAL_HEADING)
    if span is None:
        section = f"## {THERMAL_HEADING}\n{block}\n"
        for match in re.finditer(r"^ {0,3}#{1,6}[ \t]+([^\n]+)$", text, re.MULTILINE):
            heading = " ".join(re.findall(r"[a-z0-9]+", match.group(1).casefold()))
            if heading.startswith(_AFTER_THERMAL):
                return f"{text[: match.start()]}{section}\n{text[match.start() :]}"
        return f"{text.rstrip()}\n\n{section}"
    heading_end = span[1]
    rest = text[heading_end:].lstrip("\n")
    return (
        f"{text[:heading_end]}\n{block}\n\n{rest}" if rest else f"{text[:heading_end]}\n{block}\n"
    )


def bedroom_facts(review: Mapping[str, Any]) -> dict[str, str]:
    """Where the night sat against the band and his target, in words (Batch 419).

    Carried beside the figures so the model is not left to compare them: ``flags`` says a room
    below the band was cool before bed, which is so on a night it stopped short of his target.
    Judged on the figures as printed, so the words agree with the lines above.
    """

    facts: dict[str, str] = {}
    band = _mapping(review.get("disruptionThresholdC"))
    band_low, band_high = _number(band.get("low")), _number(band.get("high"))
    peak = _number(review.get("indoorPeakC"))
    if peak is not None and band_low is not None and band_high is not None:
        facts["overnightAgainstBand"] = {
            "below": BELOW_ALL_NIGHT,
            "inside": "inside the band at its peak",
            "above": "above the band at its peak",
        }[_side(peak, band_low, band_high)]
    low, target = _number(review.get("preCoolLowC")), _number(review.get("targetPreCoolC"))
    if low is not None and target is not None:
        if _tenth(low) <= _tenth(target):
            facts["beforeBedAgainstTarget"] = REACHED
        elif band_low is not None and _tenth(low) < band_low:
            facts["beforeBedAgainstTarget"] = f"below the band, but still {SHORT}"
        else:
            facts["beforeBedAgainstTarget"] = SHORT
    return facts
