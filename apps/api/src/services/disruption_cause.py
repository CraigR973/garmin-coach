"""The app's own line naming a holiday or trip as the likely cause of a dip (Batch 404).

On 5 Dec 2026 three of Mark's five points were that the app ignored his recent
holiday. The reason under Home's call is the app's own words (the graded summary), and every
morning since he came home it named his HRV and never the holiday, although each of those
mornings held the holiday in ``recordedDisruptions``. The brief's rule has said since Batch
347 to give a recorded disruption "first and plainly" as the most likely cause, with the date
his numbers should be back (``coach_policy.KNOWN_DISRUPTION_RULE``), and the brief's call did
not say it once. So the app writes that sentence itself, from the stored morning, in the words
Craig signed off (``docs/drafts/2026-12-07-batch-404-wording.md``)::

    Your holiday is the most likely reason your HRV is off; it should be back in your usual
    range by 12 Mar.

The line is due on a morning when:

* the morning falls between a recorded holiday's (or a trip's) first morning and its settle
  date, a week after its last morning (``recorded_disruptions.SETTLE_DAYS``). A trip recorded
  on the day after a holiday's last morning, or inside it, is the journey home and counts as
  part of that holiday, its own settle date included. When two separate trips cover the
  morning, the app cannot say which one a dip belongs to, so it leaves the line to the
  model's rule;
* the stored graded verdict rates his HRV, resting heart rate or sleep as off. A 7-day HRV
  average still catching up after a holiday (Batch 310) is left out: its own words already
  name the holiday;
* that dip began on or after the first morning away. A number whose dip began before he
  went away is not named, because the holiday cannot explain it (the rule's "do not stretch
  it to the rest"). A dip in his 7-day HRV average began on the first morning the average
  went under his usual (its stored streak), or, with no streak stored, on the oldest night
  the average holds; the resting heart rate's two mornings began yesterday; any other dip is
  last night's;
* a single night's reading (last night's HRV, his resting heart rate, his sleep) began while
  he was away or within his first three mornings home. The settle date is a week because a
  7-day average holds the nights away that long; one night's reading a week after one night
  away is not the trip (the first proof run named a fair night seven days after a night away).

Illness and alcohol stay with the model's rule, in its own words. While one on record covers
the morning (its first morning to its settle date), the line is not due at all: the app
cannot say whether a dip is the holiday's or the cold's, as with two trips. On 10 and 11 Dec
2026 it named the holiday on mornings whose call rested on a reported cold (item 7291b8e9).
A morning the app could not judge (too little data) or a morning stored before the graded
verdict gets no line.

Home shows the line under the reason; the brief carries it straight after the call's first
line, placed after the one repair call so the repair never trims or moves it, as the
readiness line is (Batch 377.1). ``brief_check`` reads the call without it, because the
model was not asked to write it.

Pure: no database, no model call.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Final

from src.services.morning_output_contract import TODAYS_CALL_HEADING

HRV: Final = "HRV"
RESTING_HEART_RATE: Final = "resting heart rate"
SLEEP: Final = "sleep"
#: The numbers the line can name, by the graded signal that rates each.
NUMBER_BY_SIGNAL: Final[Mapping[str, str]] = {
    "hrv_7_day": HRV,
    "hrv_7_day_persistent": HRV,
    "hrv_7_day_catching_up_dip": HRV,
    "hrv_7_day_low_night": HRV,
    "hrv_overnight": HRV,
    "resting_hr": RESTING_HEART_RATE,
    "resting_hr_two_mornings": RESTING_HEART_RATE,
    "sleep_score": SLEEP,
    "total_sleep": SLEEP,
}
#: The order the line names them in, as the brief's list does.
_ORDER: Final = (HRV, RESTING_HEART_RATE, SLEEP)
#: The readings of his 7-day HRV average, named up to the settle date.
WEEK_SIGNALS: Final = frozenset(
    {"hrv_7_day", "hrv_7_day_persistent", "hrv_7_day_catching_up_dip", "hrv_7_day_low_night"}
)
#: The nights a 7-day average holds, for one stored without a streak.
_WEEK_NIGHTS: Final = 7
#: How many mornings a dip with no stored streak has lasted, by its signal.
_MORNINGS_BY_SIGNAL: Final[Mapping[str, int]] = {"resting_hr_two_mornings": 2}
#: A single night's reading is named only when it began while he was away or within this
#: many mornings of coming home.
NIGHTLY_MORNINGS_HOME: Final = 3
_OFF: Final = frozenset({"mild", "marked"})

#: Recorded reasons the line never names, and which silence it while they cover the morning.
OTHER_CAUSES: Final = frozenset({"illness", "alcohol"})

#: What the line calls each recorded reason it names (signed off, Batch 404).
CAUSE_WORDS: Final[Mapping[str, str]] = {"holiday": "Your holiday", "travel": "Your travelling"}
_ALL: Final[Mapping[int, str]] = {1: "it", 2: "both", 3: "all three"}

#: The line as the app writes it, for taking a copy out of a brief whatever its numbers.
CAUSE_LINE: Final = re.compile(
    r"^(?:Your holiday|Your travelling) is the most likely reason your [^\n;]+ (?:is|are) off; "
    r"(?:it|both|all three) should be back in your usual range by \d{1,2} [A-Z][a-z]{2}\.[ \t]*$",
    re.MULTILINE,
)

#: A markdown heading line (Batch 405's dumbbell line places itself by it too).
MARKDOWN_HEADING: Final = re.compile(
    r"^ {0,3}#{1,6}[ \t]+(?P<heading>[^\n]+?)[ \t]*#*[ \t]*$", re.MULTILINE
)


@dataclass(frozen=True, slots=True)
class _Away:
    """One spell away: a holiday with the journey home that followed it, or a trip."""

    reasons: frozenset[str]
    first_morning: date
    last_morning: date
    settle_by: date


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _day(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _spells(record: Mapping[str, Any]) -> list[_Away]:
    """The holidays and trips on record, a trip that runs on from a holiday joined to it."""

    items: list[_Away] = []
    raw = record.get("items")
    for item in raw if isinstance(raw, list) else []:
        item = _mapping(item)
        reason = item.get("reason")
        first, last = _day(item.get("firstMorning")), _day(item.get("lastMorning"))
        settle = _day(item.get("settleBy"))
        if reason not in CAUSE_WORDS or first is None or last is None or settle is None:
            continue
        items.append(_Away(frozenset({str(reason)}), first, last, settle))
    items.sort(key=lambda spell: (spell.first_morning, spell.last_morning))
    spells: list[_Away] = []
    for item in items:
        if spells and item.first_morning <= spells[-1].last_morning + timedelta(days=1):
            joined = spells[-1]
            spells[-1] = _Away(
                joined.reasons | item.reasons,
                joined.first_morning,
                max(joined.last_morning, item.last_morning),
                max(joined.settle_by, item.settle_by),
            )
        else:
            spells.append(item)
    return spells


def _other_cause_covers(record: Mapping[str, Any], as_of: date) -> bool:
    """Does an illness or alcohol on record cover this morning, up to its settle date?"""

    raw = record.get("items")
    for item in raw if isinstance(raw, list) else []:
        item = _mapping(item)
        first, settle = _day(item.get("firstMorning")), _day(item.get("settleBy"))
        if item.get("reason") in OTHER_CAUSES and first is not None and settle is not None:
            if first <= as_of <= settle:
                return True
    return False


def _dips(graded: Mapping[str, Any], as_of: date) -> Iterator[tuple[str, date, bool]]:
    """Each number the verdict rates as off, the morning its dip began, and whether it is a
    reading of his 7-day average."""

    domains = graded.get("domains")
    for domain in domains if isinstance(domains, list) else []:
        signals = _mapping(domain).get("signals")
        for signal in signals if isinstance(signals, list) else []:
            signal = _mapping(signal)
            name = signal.get("signal")
            if name not in NUMBER_BY_SIGNAL or signal.get("rating") not in _OFF:
                continue
            week = name in WEEK_SIGNALS
            streak = signal.get("streak")
            mornings = (
                streak
                if isinstance(streak, int) and not isinstance(streak, bool) and streak > 0
                else _WEEK_NIGHTS
                if week
                else _MORNINGS_BY_SIGNAL.get(str(name), 1)
            )
            yield NUMBER_BY_SIGNAL[str(name)], as_of - timedelta(days=mornings - 1), week


def _said(numbers: list[str]) -> str:
    if len(numbers) == 1:
        return numbers[0]
    return f"{', '.join(numbers[:-1])} and {numbers[-1]}"


def cause_line(packet: Mapping[str, Any]) -> str | None:
    """The line for this stored morning, or ``None`` when it is not due (module docstring)."""

    verdict = _mapping(packet.get("verdict"))
    graded = _mapping(verdict.get("graded"))
    acute = _mapping(verdict.get("acutePhysiology"))
    if not graded or _mapping(acute.get("dataSufficiency")).get("status") == "insufficient_data":
        return None
    record = _mapping(packet.get("recordedDisruptions"))
    as_of = _day(record.get("asOf")) or _day(packet.get("subjectDate"))
    if as_of is None:
        return None
    covering = [
        spell for spell in _spells(record) if spell.first_morning <= as_of <= spell.settle_by
    ]
    if len(covering) != 1 or _other_cause_covers(record, as_of):
        return None
    spell = covering[0]
    home_by = spell.last_morning + timedelta(days=NIGHTLY_MORNINGS_HOME)
    named = {
        number
        for number, began, week in _dips(graded, as_of)
        if began >= spell.first_morning and (week or began <= home_by)
    }
    numbers: list[str] = [number for number in _ORDER if number in named]
    if not numbers:
        return None
    cause = CAUSE_WORDS["holiday" if "holiday" in spell.reasons else "travel"]
    verb = "is" if len(numbers) == 1 else "are"
    settle = f"{spell.settle_by.day} {spell.settle_by.strftime('%b')}"
    return (
        f"{cause} is the most likely reason your {_said(numbers)} {verb} off; "
        f"{_ALL[len(numbers)]} should be back in your usual range by {settle}."
    )


def strip_cause_line(markdown: str) -> str:
    """``markdown`` with any copy of the line taken out, with the blank line it stood in."""

    return re.sub(r"\n?" + CAUSE_LINE.pattern + r"\n?", "", markdown, flags=re.MULTILINE)


def call_heading_end(markdown: str) -> int | None:
    """Where the "Today's call" heading line ends, or ``None`` without one."""

    wanted = TODAYS_CALL_HEADING.casefold().replace("’", "'")
    for match in MARKDOWN_HEADING.finditer(markdown):
        if match.group("heading").casefold().replace("’", "'").startswith(wanted):
            return match.end()
    return None


def place_cause_line(packet: Mapping[str, Any], markdown: str) -> str:
    """The brief with the line straight after the call's first line, on the mornings it is due.

    Placing twice is placing once. A brief with no "Today's call" heading is left as it is:
    the app places the call on every morning it writes one (Batch 396), and Home carries the
    line regardless.
    """

    text = strip_cause_line(markdown)
    line = cause_line(packet)
    heading_end = call_heading_end(text)
    if line is None or heading_end is None:
        return text
    body = text[heading_end:]
    first = re.search(r"\S[^\n]*", body)
    if first is None or MARKDOWN_HEADING.match(body, first.start()) is not None:
        return f"{text[:heading_end]}\n\n{line}\n\n{body.lstrip(chr(10))}"
    at = heading_end + first.end()
    rest = text[at:].lstrip("\n")
    return f"{text[:at]}\n\n{line}\n\n{rest}" if rest else f"{text[:at]}\n\n{line}\n"
