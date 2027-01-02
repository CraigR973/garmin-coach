"""A finished morning brief, held against the facts it was written from (Batch 419).

What Batch 417 did for the read after exercise (``read_fact_check``), for the brief. The app
already writes the figures and the main swap lines itself; the model still explains them in
its own words, and three of its explanations kept coming out wrong:

* the easier ride a swap brings forward given the hard session's day, although it is planned
  for the day the hard one moves to;
* the bedroom said to have been above, or in, the band where warmth disturbs sleep on a night
  its peak never reached it;
* little cooling said to have been left to do before bed on a night the room stopped short of
  his pre-cool target.

Batch 427 adds the day he had a drink, given as the morning after (``drink_day_check``), and
Batch 428 a drink, trip or illness said to be past its settle date too soon
(``settle_date_check``).

:func:`check_brief_facts` runs last on the brief, after the one repair call, which can bring
a fault in. It writes no sentence of its own: it puts the right day in, or takes the
claim out, and records both wordings. A wrong correction is worse than a missed one, so each
rule needs the fact itself and leaves alone whatever it is not sure of.

Pure: no database, no model call.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import date, timedelta
from typing import Any, Final

import structlog

from src.services.brief_app_sections import section_span
from src.services.drink_day_check import drink_day_rule
from src.services.read_fact_check import apply_rule, without_claim
from src.services.settle_date_check import settle_date_rule
from src.services.thermal_lines import (
    BELOW_ALL_NIGHT,
    REACHED,
    THERMAL_HEADING,
    THERMAL_LINE,
    bedroom_facts,
)

log = structlog.get_logger(__name__)

_Rule = Callable[[str], "str | None"]
_Record = list[dict[str, str | None]]


def check_brief_facts(markdown: str, packet: Mapping[str, Any]) -> tuple[str, _Record]:
    """``(the brief to store, what was changed)``. Never raises: the brief as written stands."""

    try:
        record: _Record = []
        text = markdown
        if (swap := _swap_rule(packet)) is not None:
            text = apply_rule("swapDay", swap, text, record)
        if (drink := drink_day_rule(packet.get("recordedDisruptions"))) is not None:
            text = apply_rule("drinkDay", drink, text, record)
        if (settle := settle_date_rule(packet.get("recordedDisruptions"))) is not None:
            text = apply_rule("settleDate", settle, text, record)
        for name, claim in _bedroom_claims(packet):
            text = _bedroom_checked(name, claim, text, record)
        return text, record
    except Exception:  # noqa: BLE001 - a check never costs him the brief
        log.warning("brief_fact_check_failed", exc_info=True)
        return markdown, []


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


# -- the ride a swap brings forward --------------------------------------------------------------

#: What sits between the day and "forward": a ride's name, never a second move or a new day.
_RIDE: Final = (
    r"(?:(?!\bto\b|\bback\b|\band (?:pull|bring|mov)|\bhard|\bquality|\bstrength|\bdumbbell"
    r"|\bthreshold|\bsweet[- ]spot|\bvo[2₂]|day\b)[^.;:!?\n]){1,60}?"
)


def _swap_rule(packet: Mapping[str, Any]) -> _Rule | None:
    swap = _mapping(_mapping(packet.get("verdict")).get("swapSuggestion"))
    hard, easier = swap.get("hardWeekday"), swap.get("moveToWeekday")
    if not (isinstance(hard, str) and isinstance(easier, str)) or hard == easier:
        return None
    names = [re.escape(hard)]
    try:
        ahead = date.fromisoformat(str(swap["hardDate"])) - date.fromisoformat(
            str(packet["subjectDate"])
        )
    except (KeyError, ValueError):
        ahead = timedelta(days=-1)
    if ahead.days in (0, 1):
        names.append(("today", "tomorrow")[ahead.days])
    day = rf"(?P<day>{'|'.join(names)})"
    forms = [
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            rf"\b(?:bring|pull|mov)(?:e|es|s|ing)?\s+(?:the\s+|your\s+)?{day}(?:['’]s)?\s"
            rf"{_RIDE}\sforward\b",
            rf"\b(?:swap|switch)(?:s|es|ping|ing)?\s[^.;:!?\n]{{1,60}}?\swith\s(?:the\s+|your\s+)?"
            rf"{day}(?:['’]s)?\s(?=(?:easy|easier|light|lighter|gentle|steady|recovery|zone|z2)\b)",
        )
    ]

    def rule(said: str) -> str:
        for form in forms:
            said = form.sub(
                lambda match: (
                    match.group()[: match.start("day") - match.start()]
                    + easier
                    + match.group()[match.end("day") - match.start() :]
                ),
                said,
            )
        return said

    return rule


# -- the bedroom against its band and its target ---------------------------------------------------

_ROOM: Final = re.compile(r"\bbedroom\b|\b(?:the|your) room\b", re.IGNORECASE)
#: Another night, tonight's advice, the weather or another measure's band.
_NOT_THIS: Final = re.compile(
    r"\btonight\b|\bthis evening\b|\boutside\b|\boutdoors?\b|\bHRV\b|\bheart rate\b|\bREM\b"
    r"|\bdeep\b|\bnights\b|\bweeks?\b|\busually\b|\boften\b|\bprevious\b|\b(?:mon|tues|wednes"
    r"|thurs|fri|satur|sun)day\b|\bwould\b|\bcould\b",
    re.IGNORECASE,
)
#: Said not to be so: "never got above the band", "stayed clear of the range".
_DENIED: Final = re.compile(
    r"(?:\b(?:not|never|no|without|nowhere|neither|nor|rather than|clear of|short of|below|under"
    r"|instead of|barely|hardly)\b|n['’]t\b)[^,;–—]*\Z",
    re.IGNORECASE,
)
_NOT_HIS_TARGET: Final = r"(?!(?:\S+\s+){0,3}?(?:target|pre-?cool|ideal))"
_IN_THE_BAND: Final = re.compile(
    # "above the 19.5–20.0°C band", "drifted slightly over the usual band"
    rf"\b(?:above|over|past|beyond|reach(?:ed|ing)|cross(?:ed|ing)|touch(?:ed|ing)|hit)\s+"
    rf"(?:the|its|your|that|this)\s+{_NOT_HIS_TARGET}(?:[\w.,°–-]+\s+){{0,4}}?band\b"
    # "in the band where ...", "into the range that can disturb sleep"
    r"|\b(?:in|inside|within|into)\s+(?:the|that|this)\s+(?!\w*\s*(?:comfort|cool|healthy|good))"
    r"(?:[\d.°C–-]+\s+)?(?:disrupti(?:on|ve)\s+(?:band|range)|(?:band|range)\s+"
    r"(?:where|that|which)\b[^.;–—]*?\bdisturb\w*(?:\s+(?:your\s+)?sleep)?)"
    r"|\bwarm(?:er)?\s+(?:spell|stretch|patch)\b",
    re.IGNORECASE,
)
_NO_COOLING_LEFT: Final = re.compile(
    r"(?:\b(?:little|no|nothing|hardly any|barely any|not much|not a lot of)"
    r"|n['’]t\s+(?:much|any))\s+"
    r"(?:(?:\w+\s+){0,3}?cool(?:ing|[- ]?down)\b(?:\s+\w+){0,3}?\s+"
    r"(?:left|needed|required|to do|to be done)\b"
    r"(?:\s+to do\b)?|(?:\w+\s+){0,2}?left\s+to\s+(?:do|cool)\b)",
    re.IGNORECASE,
)


def _bedroom_claims(packet: Mapping[str, Any]) -> list[tuple[str, re.Pattern[str]]]:
    review = _mapping(_mapping(packet.get("environment")).get("thermalReview"))
    # Without his sleep times the readings are a clock window's, not his night's.
    if review.get("windowSource") != "sleep":
        return []
    facts = bedroom_facts(review)
    claims: list[tuple[str, re.Pattern[str]]] = []
    if facts.get("overnightAgainstBand") == BELOW_ALL_NIGHT:
        claims.append(("bedroomBand", _IN_THE_BAND))
    if facts.get("beforeBedAgainstTarget", REACHED) != REACHED:
        claims.append(("coolingLeft", _NO_COOLING_LEFT))
    return claims


def _bedroom_checked(name: str, claim: re.Pattern[str], markdown: str, record: _Record) -> str:
    """The bedroom's own section, then any other sentence that names the room."""

    def rule(said: str) -> str | None:
        if THERMAL_LINE.match(said):
            return said
        now: str | None = said
        while now is not None:
            match = claim.search(now)
            if match is None or (
                claim is _IN_THE_BAND and _DENIED.search(now[: match.start()]) is not None
            ):
                break
            less = without_claim(now, claim, _NOT_THIS)
            if less == now:
                break
            now = less
        return now

    span = section_span(markdown, THERMAL_HEADING)
    if span is not None:
        start, _, end = span
        section = apply_rule(name, rule, markdown[start:end], record)
        markdown = f"{markdown[:start]}{section}{markdown[end:]}"
    return apply_rule(
        name, lambda said: rule(said) if _ROOM.search(said) else said, markdown, record
    )
