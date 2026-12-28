"""The written weekly review, read back against the week it was written from (Batch 413).

Nothing looked at a review after it was written, beyond a log line for a few words, and most
of those written in the autumn of 2026 carried a claim their own week did not bear out.
:func:`check_review` looks for each kind of it, deterministically, in the stored packet and
the written markdown:

* ``kept_moving``: a reading said to have kept falling or rising when his mornings did not;
* ``usual_range``: a usual range that is not that measure's own;
* ``range_side``: a reading put on the wrong side of his usual range;
* ``morning_figure``: a reading given for a weekday that was not that morning's;
* ``unknown_figures``: an HRV or heart-rate figure the week does not hold;
* ``strength_rate`` / ``strength_days``: how often, or on which days, he did his dumbbells;
* ``key_sessions``: a count of key sessions that is not his, or the old "threshold-type";
* ``key_session_missed``: a key session he did not do, never said;
* ``cause_denied`` / ``cause_left_out``: "nothing on record" when the app holds a cause, or a
  week of cautious mornings with its main cause left out;
* ``early_warning``: a fired early warning left out, or one named that never fired;
* ``plan_week``: the plan's week number given as a week of its build (or recovery) run;
* ``advice_difference``: the evening advice given as a difference between the two sides;
* ``symptom_hold``: a symptom that still holds the week ahead left out, or its "no training"
  given as easy riding;
* ``third_person``: Mark called "he", when the review is written to him;
* ``wording``: statistics words, colours, field names and the app's own instructions.

:func:`repair_review` makes at most one call, naming each sentence and the facts to put in it.
It is kept only if it clears misses and makes no new wrong claim, brings in no figure it was
not given, and leaves the rest of the review as it was. Whatever is left is stored with the
review and reaches Craig; the review is never held back, because Mark is waiting for it.

A missing part of the packet skips its check: older reviews were written from less. Pure but
for the call it is handed.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Any, Final

from src.services.brief_app_sections import range_position
from src.services.coach_policy import STATISTICS_WORDING_LEAKS
from src.services.internal_words import internal_words
from src.services.plain_words_repair import (
    OUTCOME_ERROR,
    OUTCOME_REJECTED,
    OUTCOME_REPAIRED,
    RepairCall,
    take_reply,
)
from src.services.review_week import (
    FALLING,
    HRV,
    MEASURES,
    OFF_FEEL,
    OFF_HRV,
    OFF_LOAD,
    OFF_RESTING_HR,
    OFF_SLEEP,
    OFF_SYMPTOM,
    READINESS,
    RESTING_HR,
    RISING,
    SLEEP_SCORE,
    STATE_NOT_DONE,
    STATE_NOT_IN_YET,
    STATE_SKIPPED,
    Measure,
)

#: Where the check is stored beside the review, in ``raw_response``.
REVIEW_CHECK_KEY: Final = "reviewCheck"

MISS_KEPT_MOVING: Final = "kept_moving"
MISS_USUAL_RANGE: Final = "usual_range"
MISS_RANGE_SIDE: Final = "range_side"
MISS_MORNING_FIGURE: Final = "morning_figure"
MISS_UNKNOWN_FIGURES: Final = "unknown_figures"
MISS_STRENGTH_RATE: Final = "strength_rate"
MISS_STRENGTH_DAYS: Final = "strength_days"
MISS_KEY_SESSIONS: Final = "key_sessions"
MISS_KEY_SESSION_MISSED: Final = "key_session_missed"
MISS_CAUSE_DENIED: Final = "cause_denied"
MISS_CAUSE_LEFT_OUT: Final = "cause_left_out"
MISS_EARLY_WARNING: Final = "early_warning"
MISS_PLAN_WEEK: Final = "plan_week"
MISS_ADVICE_DIFFERENCE: Final = "advice_difference"
MISS_SYMPTOM_HOLD: Final = "symptom_hold"
MISS_THIRD_PERSON: Final = "third_person"
MISS_WORDING: Final = "wording"
#: The check itself broke, so nothing is known about the review.
MISS_CHECK_FAILED: Final = "check_failed"
#: How a thing is said, not whether it is so.
_ONLY_WORDS: Final = frozenset({MISS_THIRD_PERSON, MISS_WORDING})


@dataclass(frozen=True, slots=True)
class ReviewMiss:
    kind: str
    #: The sentence as written, or ``None`` when something was left out.
    sentence: str | None
    #: What the one repair call is asked to do, with the facts it may use.
    ask: str


@dataclass(frozen=True, slots=True)
class ReviewCheck:
    misses: tuple[ReviewMiss, ...] = ()

    @property
    def passed(self) -> bool:
        return not self.misses

    @property
    def kinds(self) -> tuple[str, ...]:
        """Each kind of miss once, in the order found."""

        return tuple(dict.fromkeys(miss.kind for miss in self.misses))

    @property
    def weight(self) -> tuple[int, int]:
        """``(wrong claims, wrong words)``: one claim put right is worth any slip in the words."""

        words = sum(miss.kind in _ONLY_WORDS for miss in self.misses)
        return len(self.misses) - words, words

    def to_packet(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "misses": [{"kind": miss.kind, "sentence": miss.sentence} for miss in self.misses],
        }


# -- the text ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Sentence:
    text: str
    #: What comes before it in the same bullet, whose measure it may still be speaking of.
    before: str


_BULLET: Final = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)?")
_SENTENCE_BREAK: Final = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(*])")
_HEADING: Final = re.compile(r"^\s*(?:#{1,6}\s*)?\*\*([^*]+?):?\*\*:?\s*$", re.MULTILINE)
_BOTTOM_LINE: Final = re.compile(r"^\s*\*\*Bottom line:?\*\*", re.IGNORECASE | re.MULTILINE)

_WEEKDAYS: Final = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
_WEEKDAY: Final = re.compile(r"\b(" + "|".join(_WEEKDAYS) + r")\b")
_NUMBER_WORDS: Final = {
    "no": 0,
    "one": 1,
    "once": 1,
    "two": 2,
    "twice": 2,
    "both": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
}
_N: Final = r"(?:\d+(?:\.\d+)?|" + "|".join(_NUMBER_WORDS) + r")"
#: A hope, a plan or a condition ("if it keeps sliding"), not a claim about the week.
_CONDITION: Final = re.compile(
    r"\b(?:if|whether|unless|until|once|when|should|would|could|may|might)\b[^.;]*$",
    re.IGNORECASE,
)
_DENIAL: Final = re.compile(
    r"(?:\b(?:not|never|rather than|instead of|no longer)\b|n't\b)[^,;.]{0,25}$", re.IGNORECASE
)


def _plain(text: str) -> str:
    return text.replace("’", "'").replace("‘", "'")


def _sentences(markdown: str) -> list[_Sentence]:
    found: list[_Sentence] = []
    for line in _plain(markdown).splitlines():
        body = _BULLET.sub("", line, count=1).strip()
        if not body or _HEADING.fullmatch(line):
            continue
        before = ""
        for part in _SENTENCE_BREAK.split(body):
            found.append(_Sentence(text=part.strip(), before=before))
            before = f"{before} {part}".strip()
    return found


def _number(text: str) -> float:
    word = text.strip().lower()
    return float(_NUMBER_WORDS[word]) if word in _NUMBER_WORDS else float(word)


def _say(value: Any) -> str:
    return f"{float(value):g}"


def _listed(items: Sequence[str]) -> str:
    return " and ".join(filter(None, [", ".join(items[:-1]), items[-1]])) if items else "no day"


def _in(sentence: _Sentence) -> str:
    return f'In the sentence "{sentence.text}": '


# -- the packet -------------------------------------------------------------------------------


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _items(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _at(packet: Mapping[str, Any], *path: str) -> Mapping[str, Any]:
    found: Any = packet
    for key in path:
        found = _mapping(found).get(key)
    return _mapping(found)


@dataclass(frozen=True, slots=True)
class _Week:
    """One measure's week, as the packet holds it."""

    measure: Measure
    row: Mapping[str, Any]
    #: ``(weekday, value)`` for each morning with a reading, in order.
    mornings: tuple[tuple[str, float], ...]
    usual: float | None

    @property
    def average(self) -> float:
        return float(self.row["average"])

    @property
    def band(self) -> tuple[float, float] | None:
        span = _mapping(self.row.get("usualRange"))
        return (float(span["from"]), float(span["to"])) if span else None

    def position(self, value: float) -> str | None:
        if self.band is None or self.usual is None:
            return None
        return range_position(value, self.usual, *self.band)

    def in_order(self) -> str:
        return ", ".join(f"{_say(value)} on {day}" for day, value in self.mornings)


def _weeks(packet: Mapping[str, Any]) -> dict[str, _Week]:
    week = _at(packet, "weekByMorning")
    rows = {str(row.get("measure")): row for row in _items(week.get("measures"))}
    mornings = _items(week.get("mornings"))
    bands = _at(packet, "personalBaselines")
    found: dict[str, _Week] = {}
    for measure in MEASURES:
        row = rows.get(measure.words)
        if row is None:
            continue
        band = _mapping(bands.get(measure.baseline_key))
        usual = band.get("median") if band.get("median") is not None else band.get("mean")
        found[measure.words] = _Week(
            measure=measure,
            row=row,
            mornings=tuple(
                (str(morning.get("weekday")), float(morning[measure.key]))
                for morning in mornings
                if morning.get(measure.key) is not None
            ),
            usual=float(usual) if usual is not None else None,
        )
    return found


# -- which measure a claim is about -----------------------------------------------------------

_MEASURE_NAMES: Final = (
    (READINESS.words, re.compile(r"\breadiness\b", re.IGNORECASE)),
    (HRV.words, re.compile(r"\bHRV\b|\bheart[- ]rate variability\b", re.IGNORECASE)),
    (RESTING_HR.words, re.compile(r"\bresting (?:heart[- ]rate|HR)\b", re.IGNORECASE)),
    (
        SLEEP_SCORE.words,
        re.compile(
            r"\bsleep(?: score| quality)?\b(?!\s+(?:window|stages?|onset|times?|timing|advice|"
            r"disrupt\w+|period|hours))",
            re.IGNORECASE,
        ),
    ),
)
#: What may stand between two measures named together ("HRV and your resting heart rate").
_JOINED: Final = re.compile(r"\s*(?:,|/|&|\band\b)*\s*(?:your|his|overnight|average)?\s*", re.I)


def _mentions(text: str) -> list[tuple[int, int, str]]:
    return sorted(
        (match.start(), match.end(), words)
        for words, pattern in _MEASURE_NAMES
        for match in pattern.finditer(text)
    )


def _about(sentence: _Sentence, start: int, end: int) -> tuple[str, ...]:
    """The measures a claim at ``start``–``end`` speaks of: those named together just before
    it, or just after it, or last in the same bullet."""

    found = _mentions(sentence.text)
    inside = [words for at, _, words in found if start <= at < end]
    if inside:
        return tuple(dict.fromkeys(inside))
    before = [mention for mention in found if mention[1] <= start]
    if before:
        named = [before[-1]]
        for earlier in reversed(before[:-1]):
            if not _JOINED.fullmatch(sentence.text[earlier[1] : named[-1][0]]):
                break
            named.append(earlier)
        return tuple(dict.fromkeys(words for _, _, words in named))
    after = [words for at, _, words in found if end <= at <= end + 30]
    if after:
        return (after[0],)
    earlier_in_bullet = _mentions(sentence.before)
    return (earlier_in_bullet[-1][2],) if earlier_in_bullet else ()


# -- did it keep moving? ----------------------------------------------------------------------

_LOWER: Final = r"(?:lower|down(?:wards?)?)"
_HIGHER: Final = r"(?:higher|up(?:wards?)?)"
_DRIFT: Final = r"(?:drift|trend|edg|head|mov|tick|creep|crept)(?:s|ed|ing)?"
_MOVES: Final = {
    FALLING: (
        r"(?:slid(?:e|es|ing)?|fall(?:s|ing)?|fell|drop(?:s|ping|ped)?|declin(?:e|es|ed|ing)|"
        r"slip(?:s|ping|ped)?|sank|sink(?:s|ing)?|erod(?:ed|ing)|eas(?:ed|ing) (?:off|"
        + _LOWER
        + r")|"
        + _DRIFT
        + " "
        + _LOWER
        + r")"
    ),
    RISING: (
        r"(?:climb(?:s|ed|ing)?|ris(?:e|es|en|ing)|rose|increas(?:e|es|ed|ing)|"
        r"improv(?:e|es|ed|ing)|" + _DRIFT + " " + _HIGHER + r")"
    ),
}
_KEPT: Final = (
    r"(?:kept|keeps|continu(?:ed|es|ing)(?:\s+(?:to|its))?|carried on|steadily|steady|"
    r"gradual(?:ly)?)"
)
_ALL_WEEK: Final = (
    r"(?:further|steadily|as the week (?:went|wore|moved) on|(?:through(?:out)?|across|over|"
    r"during) the (?:whole |entire )?week|across all (?:seven|7) (?:mornings|days|nights)|"
    r"all week|within the week|"
    r"(?:day|morning|night) (?:by|after) (?:day|morning|night)|"
    r"(?:each|every) (?:day|morning|night))"
)
_KEPT_MOVING: Final = {
    direction: re.compile(
        rf"\b{_KEPT}\s+(?:\w+\s+){{0,2}}?{moves}\b"
        # Nothing between that says where or when, so "dropped to 12 on Friday" is not caught.
        rf"|\b{moves}\b(?:(?!\b(?:lowest|highest|low|high)\b)[^.;,\d]){{0,30}}?\b{_ALL_WEEK}\b"
        rf"|\b(?:as the week (?:went|wore|moved) on|all week|day by day|"
        rf"morning after morning|(?:each|every) morning)\b[^.;\d]{{0,30}}?\b{moves}\b",
        re.IGNORECASE,
    )
    for direction, moves in _MOVES.items()
}


def _kept_moving(week: _Week, direction: str) -> bool:
    """Could his mornings bear out "kept falling" (or rising)? A run up to the last morning
    does. So, just, does a week that ended some way from where it began and has not come back:
    the prompt asks for more than this, but only a claim that is wrong is worth a repair."""

    run = _mapping(week.row.get("latestRun"))
    if run.get("direction") == direction:
        return True
    values = [value for _, value in week.mornings]
    if len(values) < 2:
        return False
    sign, extreme = (-1, min(values)) if direction == FALLING else (1, max(values))
    floor = week.measure.run_floor
    moved = sign * (values[-1] - values[0]) >= floor / 2
    turned = sign * (extreme - values[-1]) >= floor
    return moved and not turned


def _check_kept_moving(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    weeks = _weeks(packet)
    warned = set(_at(packet, "insights", "earlyWarning").get("falling") or [])
    found: list[ReviewMiss] = []
    for sentence in text:
        for direction, pattern in _KEPT_MOVING.items():
            for claim in pattern.finditer(sentence.text):
                before = sentence.text[: claim.start()]
                if _CONDITION.search(before) or _DENIAL.search(before):
                    continue
                for words in _about(sentence, claim.start(), claim.end()):
                    week = weeks.get(words)
                    if week is None or _kept_moving(week, direction):
                        continue
                    if direction == FALLING and words in warned:
                        continue
                    found.append(
                        ReviewMiss(
                            MISS_KEPT_MOVING,
                            sentence.text,
                            _in(sentence) + f"his {words} did not keep {direction}. It was "
                            f"{week.in_order()}. Say how it moved from those mornings, and "
                            "never that it kept going one way.",
                        )
                    )
    return found


# -- his usual ranges -------------------------------------------------------------------------

_USUAL: Final = r"\b(?:usual(?:ly)?|normal(?:ly)?|typical(?:ly)?)\b"
_USUAL_SPAN: Final = re.compile(
    _USUAL + r"(?P<gap>[^.;\d]{0,40}?)(?P<low>\d{1,3}(?:\.\d+)?)\s?(?:ms|bpm)?\s?"
    r"(?:–|—|-|to)\s?(?P<high>\d{1,3}(?:\.\d+)?)(?![\d.]*\d)\s?(?P<unit>ms|bpm)?"
    # Not a length of time, a power, a temperature or a date.
    r"(?!\s?(?:min|hours?\b|h\b|W\b|watts|%|°|weeks?\b|x\b|×|sessions?\b|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)))",
    re.IGNORECASE,
)
_SIDE_CLAIM: Final = re.compile(
    r"\b(?P<side>below|under|beneath|above|over|inside|within|in)\s+(?:your|his|the)\s+"
    r"(?:own\s+)?(?:usual|normal|typical)\s+(?:[\d.]+\s?(?:ms|bpm)?\s?(?:–|—|-|to)\s?[\d.]+\s?"
    r"(?:ms|bpm)?\s+)?(?:ranges?|bands?)\b",
    re.IGNORECASE,
)
_SIDES: Final = {
    "below": "below",
    "under": "below",
    "beneath": "below",
    "above": "above",
    "over": "above",
    "inside": "inside",
    "within": "inside",
    "in": "inside",
}
_FIGURE: Final = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d+)?(?![\d.]*\d)")
_AGE_ADJUSTED: Final = re.compile(r"\bage[- ]adjusted\b", re.IGNORECASE)


def _check_usual_range(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    weeks = _weeks(packet)
    found: list[ReviewMiss] = []
    for sentence in text:
        if _AGE_ADJUSTED.search(sentence.text):
            continue
        for claim in _USUAL_SPAN.finditer(sentence.text):
            low, high = float(claim["low"]), float(claim["high"])
            if low >= high:
                continue
            named = _about(sentence, claim.start(), claim.start("low"))
            unit = (claim["unit"] or "").lower()
            words = {"ms": HRV.words, "bpm": RESTING_HR.words}.get(unit) or (
                named[0] if named else None
            )
            week = weeks.get(words) if words else None
            if week is None or week.band is None:
                continue
            if abs(low - week.band[0]) < 1 and abs(high - week.band[1]) < 1:
                continue
            found.append(
                ReviewMiss(
                    MISS_USUAL_RANGE,
                    sentence.text,
                    _in(sentence) + f"his usual {words} range is {_say(week.band[0])} to "
                    f"{_say(week.band[1])}. Use those two figures together.",
                )
            )
    return found


def _reading_said(week: _Week, said: str) -> tuple[float, str] | None:
    """Which reading a claim about his usual range speaks of: one morning's, named by its
    weekday or its figure, or the week's average. ``None`` when it cannot be told."""

    single = week.measure is not HRV
    days = dict.fromkeys(match.group(1) for match in _WEEKDAY.finditer(said))
    if days:
        values = dict(week.mornings)
        day = next(iter(days))
        if len(days) > 1 or not single or day not in values:
            return None
        return values[day], f"his {week.measure.words} on {day}"
    figures = [float(match.group(0)) for match in _FIGURE.finditer(said)]
    if not figures or any(abs(figure - week.average) <= 0.5 for figure in figures):
        return week.average, f"the week's average {week.measure.words}"
    for figure in figures:
        for day, value in week.mornings if single else ():
            if value == figure:
                return value, f"his {week.measure.words} on {day}"
    return None


def _check_range_side(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    weeks = _weeks(packet)
    found: list[ReviewMiss] = []
    for sentence in text:
        for claim in _SIDE_CLAIM.finditer(sentence.text):
            before = sentence.text[: claim.start()]
            if _CONDITION.search(before) or _DENIAL.search(before):
                continue
            named = _about(sentence, claim.start(), claim.end())
            if re.search(r"\b(?:both|all)\b", before[-40:], re.IGNORECASE):
                named = tuple(dict.fromkeys(words for _, _, words in _mentions(before))) or named
            for words in named:
                week = weeks.get(words)
                if week is None or week.band is None:
                    continue
                at = max((end for _, end, name in _mentions(before) if name == words), default=0)
                reading = _reading_said(week, before[at:] if len(named) == 1 else "")
                if reading is None:
                    continue
                position = week.position(reading[0])
                side = _SIDES[claim["side"].lower()]
                near = position is not None and position.startswith("just ")
                if position is None or position == side:
                    continue
                if near and side in {"inside", position.removeprefix("just ")}:
                    continue
                found.append(
                    ReviewMiss(
                        MISS_RANGE_SIDE,
                        sentence.text,
                        _in(sentence) + f"{reading[1]} ({_say(reading[0])}) is {position} his "
                        f"usual range of {_say(week.band[0])} to {_say(week.band[1])}. Say so.",
                    )
                )
    return found


# -- the figures themselves -------------------------------------------------------------------

_NOT_A_READING: Final = r"(?!\s?(?:/10|min|minutes|hours?\b|%|W\b|watts|°|×|x\d|km|sessions?\b))"
_ON_A_DAY: Final = re.compile(
    r"(?<![\d.–—-])(?P<value>\d{1,3}(?:\.\d+)?)\s?(?:ms|bpm)?"
    + _NOT_A_READING
    + r",?\s+(?:on|by)\s+(?P<day>"
    + "|".join(_WEEKDAYS)
    + r")\b(?!'s)"
    r"|\b(?:on|by)\s+(?P<day2>"
    + "|".join(_WEEKDAYS)
    + r"),?\s+(?:at|to)\s+(?P<value2>\d{1,3}(?:\.\d+)?)\b(?![.–—-]?\d)"
    + _NOT_A_READING
)


def _check_morning_figure(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    weeks = _weeks(packet)
    found: list[ReviewMiss] = []
    for sentence in text:
        for claim in _ON_A_DAY.finditer(sentence.text):
            day = claim["day"] or claim["day2"]
            value = float(claim["value"] or claim["value2"])
            named = _about(sentence, claim.start(), claim.end())
            week = weeks.get(named[0]) if named else None
            right = dict(week.mornings).get(day) if week is not None else None
            if week is None or right is None or abs(right - value) < 1:
                continue
            # A list of readings gives each its own day; one that fits another measure named
            # in the sentence belongs to that measure.
            others = {words for _, _, words in _mentions(sentence.text)} - {named[0]}
            if any(
                dict(weeks[words].mornings).get(day) == value for words in others if words in weeks
            ):
                continue
            found.append(
                ReviewMiss(
                    MISS_MORNING_FIGURE,
                    sentence.text,
                    _in(sentence) + f"his {named[0]} on {day} was {_say(right)}, "
                    f"not {_say(value)}.",
                )
            )
    return found


_HEART_FIGURE: Final = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s?(ms|bpm)\b", re.IGNORECASE)


def _numbers(value: Any) -> Iterator[float]:
    if isinstance(value, bool):
        return
    if isinstance(value, int | float):
        yield abs(float(value))
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _numbers(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _numbers(item)


def _heart_figures(packet: Mapping[str, Any]) -> set[float]:
    """Every figure he could be quoted in ms or bpm: any the packet holds, and the distance
    between two of a measure's own mornings, average and range."""

    held = set(_numbers(packet))
    for words in (HRV.words, RESTING_HR.words):
        week = _weeks(packet).get(words)
        if week is None:
            continue
        own = {value for _, value in week.mornings} | {week.average, *(week.band or ())}
        held |= {abs(a - b) for a, b in combinations(own, 2)}
    return held


def _check_unknown_figures(
    packet: Mapping[str, Any], text: Sequence[_Sentence]
) -> list[ReviewMiss]:
    if not _at(packet, "weekByMorning"):
        return []
    held = _heart_figures(packet)
    whole = {math.floor(value) for value in held} | {math.ceil(value) for value in held}
    tenths = {round(value, 1) for value in held}
    found: list[ReviewMiss] = []
    for sentence in text:
        unknown = [
            match.group(0)
            for match in _HEART_FIGURE.finditer(sentence.text)
            if float(match.group(1)) not in (tenths if "." in match.group(1) else whole)
        ]
        if unknown:
            found.append(
                ReviewMiss(
                    MISS_UNKNOWN_FIGURES,
                    sentence.text,
                    _in(sentence) + f"the week holds no {_listed(unknown)}. Take it out, and "
                    "put no other figure in its place.",
                )
            )
    return found


# -- his strength work ------------------------------------------------------------------------

_STRENGTH_KIND: Final = re.compile(
    r"\b(?:(?P<circuits>circuits?|bodyweight)|(?P<loaded>dumbbells?|loaded|strength|lift(?:s|ing)?|"
    r"weights))\b",
    re.IGNORECASE,
)
_RATE: Final = re.compile(
    rf"(?P<about>\b(?:about|roughly|around|nearly|almost|approximately)\s+|~\s?)?"
    rf"(?<![\d.–—-])\b(?P<n>{_N})\s?(?:×|x)?\s?(?:times\s+|(?:loaded |dumbbell |strength )*"
    rf"sessions?\s?)?(?:/|per\s|an?\s|each\s|every\s)\s?(?:wk|week)\b",
    re.IGNORECASE,
)
#: Words that end what a strength word was saying: another kind of session, or a new clause.
_RIDE_WORDS: Final = re.compile(
    r"\b(?:rid(?:e|es|ing)|VO2|sweet[- ]spot|zone 2|walk\w*|threshold|rest)\b|;", re.IGNORECASE
)
_TO_COME: Final = re.compile(
    r"\b(?:next|coming|upcoming|plan(?:s|ned)?|will|due|ahead|should|move[ds]?|aim|keep)\b",
    re.IGNORECASE,
)


def _strength_facts(loaded: Mapping[str, Any], circuits: Mapping[str, Any]) -> str:
    facts = (
        f"he did {loaded.get('lastFortnight')} dumbbell sessions in the last fortnight "
        f"({_say(loaded.get('perWeekLastFortnight') or 0)} a week) and "
        f"{loaded.get('fortnightBefore')} in the fortnight before "
        f"({_say(loaded.get('perWeekFortnightBefore') or 0)} a week), "
        f"{loaded.get('lastFourWeeks')} in four weeks"
    )
    if loaded.get("plannedNextWeek") is not None:
        facts += f"; his plan asks for {loaded['plannedNextWeek']} next week"
    return f"{facts}. His {circuits.get('lastFourWeeks')} circuits in four weeks are separate"


def _rates(kind: Mapping[str, Any]) -> list[float]:
    """The weekly rates that are true of his dumbbell sessions, or of his circuits."""

    days = kind.get("daysThisWeek")
    return [
        float(kind.get("lastFourWeeks") or 0) / 4,
        *(
            float(kind[key])
            for key in (
                "perWeekLastFortnight",
                "perWeekFortnightBefore",
                "plannedThisWeek",
                "plannedNextWeek",
            )
            if kind.get(key) is not None
        ),
        *([float(len(days))] if isinstance(days, list) else []),
    ]


def _check_strength_rate(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    loaded, circuits = (
        _at(packet, "strengthBrief", "loaded"),
        _at(packet, "strengthBrief", "circuits"),
    )
    if not loaded:
        return []
    found: list[ReviewMiss] = []
    for sentence in text:
        for claim in _RATE.finditer(sentence.text):
            before = sentence.text[: claim.start()]
            kinds = list(_STRENGTH_KIND.finditer(before)) or list(
                _STRENGTH_KIND.finditer(sentence.before)
            )
            after = sentence.text[claim.start() : claim.end() + 25]
            if not kinds and not _STRENGTH_KIND.search(after):
                continue
            if _RIDE_WORDS.search(before[kinds[-1].end() :] if kinds else before):
                continue
            of_circuits = bool(kinds and kinds[-1]["circuits"])
            said = _number(claim["n"])
            slack = 0.3 if claim["about"] else 0.06
            if any(
                abs(said - rate) <= slack for rate in _rates(circuits if of_circuits else loaded)
            ):
                continue
            found.append(
                ReviewMiss(
                    MISS_STRENGTH_RATE,
                    sentence.text,
                    _in(sentence) + f"{_strength_facts(loaded, circuits)}. Give how often he "
                    "lifts from those figures only.",
                )
            )
            break
    return found


def _check_strength_days(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    loaded = _at(packet, "strengthBrief", "loaded").get("daysThisWeek")
    circuits = _at(packet, "strengthBrief", "circuits").get("daysThisWeek")
    if not isinstance(loaded, list) or not isinstance(circuits, list):
        return []
    found: list[ReviewMiss] = []
    for sentence in text:
        if _TO_COME.search(sentence.text):
            continue
        for day in _WEEKDAY.finditer(sentence.text):
            kinds = list(_STRENGTH_KIND.finditer(sentence.text[: day.start()]))
            if not kinds or _RIDE_WORDS.search(sentence.text[kinds[-1].end() : day.start()]):
                continue
            if day.group(1) not in (circuits if kinds[-1]["circuits"] else loaded):
                found.append(
                    ReviewMiss(
                        MISS_STRENGTH_DAYS,
                        sentence.text,
                        _in(sentence) + f"this week he did dumbbells on {_listed(loaded)} and "
                        f"circuits on {_listed(circuits)}. Use those days.",
                    )
                )
                break
    return found


# -- his key sessions -------------------------------------------------------------------------

_KEY: Final = r"(?:planned\s+|of\s+)?(?:\w+\s+){0,2}?key\s+(?:sessions?|rides?)"
_KEY_COUNTS: Final = (
    re.compile(
        rf"\b(?P<done>{_N})\s+(?:out\s+)?of\s+(?:your\s+|the\s+|this week's\s+)?"
        rf"(?P<total>{_N})\s+{_KEY}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\bof\s+(?:your\s+|the\s+)?(?P<total>{_N})\s+{_KEY}(?:\s+planned)?,?\s+(?:only\s+)?"
        rf"(?P<done>{_N})\b",
        re.IGNORECASE,
    ),
    re.compile(rf"\ball\s+(?:of\s+)?(?:your\s+|the\s+)?(?P<total>{_N})\s+{_KEY}", re.IGNORECASE),
    re.compile(rf"\b(?P<total>both)\s+(?:of\s+)?(?:your\s+|the\s+|this \w+'s\s+)?{_KEY}", re.I),
)
_THRESHOLD_TYPE: Final = re.compile(r"\bthreshold[- ](?:type|equivalent|style)\b", re.IGNORECASE)
_NOT_DONE: Final = re.compile(
    r"\b(?:miss(?:ed|ing)?|skipp?(?:ed)?|didn't|did not|wasn't|was not|weren't|not done|"
    r"not ridden|not completed|undone|swapped|dropped|replaced|never happened|instead of|"
    r"in place of|made way|gave way|lost|went without)\b",
    re.IGNORECASE,
)


def _session_words(session: Mapping[str, Any]) -> str:
    return f"{session.get('day')}'s {session.get('kind')}"


def _key_facts(sessions: Mapping[str, Any]) -> str:
    listed = [
        f"{_session_words(session)}, {session.get('state')}"
        for session in _items(sessions.get("sessions"))
    ]
    each = f" ({'; '.join(listed)})" if listed else ""
    done, planned = sessions.get("completed"), sessions.get("planned")
    return f"he has done {done} of {planned} key sessions{each}"


def _check_key_sessions(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    sessions = _at(packet, "rollup", "keySessions")
    each = _items(sessions.get("sessions"))
    if "sessions" not in sessions:
        return []
    planned, done = int(sessions["planned"]), int(sessions["completed"])
    # One not in yet is in neither count, and may fairly be added to the plan's.
    waiting = sum(session.get("state") == STATE_NOT_IN_YET for session in each)
    totals = {planned, planned + waiting}
    found: list[ReviewMiss] = []
    for sentence in text:
        wrong = bool(_THRESHOLD_TYPE.search(sentence.text))
        for pattern in _KEY_COUNTS:
            for claim in pattern.finditer(sentence.text):
                if _CONDITION.search(sentence.text[: claim.start()]):
                    continue
                said = claim.groupdict()
                total = _number(said["total"])
                claimed = _number(said["done"]) if said.get("done") else total
                wrong = wrong or total not in totals or claimed != done
        if wrong:
            found.append(
                ReviewMiss(
                    MISS_KEY_SESSIONS,
                    sentence.text,
                    _in(sentence) + f"{_key_facts(sessions)}. Say it from those, by name; "
                    'there is no "threshold-type" session.',
                )
            )
    lines = [f"{sentence.before} {sentence.text}" for sentence in text]
    for session in each:
        if session.get("state") not in {STATE_NOT_DONE, STATE_SKIPPED}:
            continue
        named = re.compile(
            rf"\b(?:{re.escape(str(session.get('day')))}|"
            rf"{re.escape(str(session.get('kind'))).replace('%', '.')})\b",
            re.IGNORECASE,
        )
        if any(named.search(line) and _NOT_DONE.search(line) for line in lines):
            continue
        other = session.get("rodeThatDayMin")
        rode = f", though he rode {_say(other)} minutes that day" if other is not None else ""
        found.append(
            ReviewMiss(
                MISS_KEY_SESSION_MISSED,
                None,
                f"The review never says that {_session_words(session)} was "
                f"{session.get('state')}{rode}. Say so in one short, plain sentence under "
                "Worth watching.",
            )
        )
    return found


# -- why a morning was cautious ---------------------------------------------------------------

_CAUSE_DENIED: Final = re.compile(
    r"\bnothing (?:else )?(?:on|in) (?:the |your )?record\b"
    r"|\b(?:isn't|aren't|wasn't|weren't|not) (?:\w+ ){0,2}?explained\b"
    r"|(?<!nothing )\bunexplained\b"
    r"|\bno (?:other )?(?:clear|obvious|recorded|logged|known) (?:cause|reason|explanation|"
    r"disruption)\b"
    r"|\bno (?:disruption|explanation|cause|reason) (?:on record|recorded|logged)\b"
    r"|\bwithout (?:any|a) (?:recorded |logged )?(?:disruption|cause|reason|explanation)\b"
    r"|\bnothing to pin\b",
    re.IGNORECASE,
)
#: "Nothing stands out as unexplained" says the opposite.
_NOTHING_UNEXPLAINED: Final = re.compile(
    r"\b(?:nothing|no\w*)\b[^.;]{0,80}\bunexplained\b", re.IGNORECASE
)
_CAUSE_WORDS: Final = {
    OFF_LOAD: re.compile(r"\bload\b", re.IGNORECASE),
    # Every review gives his sleep score; that is not saying his sleep was behind it.
    OFF_SLEEP: re.compile(r"\bsleep\b(?!\s+(?:scores?|advice|window)\b)", re.IGNORECASE),
    OFF_FEEL: re.compile(r"\b(?:felt|feel(?:ing)?|check-ins?|tired(?:ness)?)\b", re.IGNORECASE),
    OFF_SYMPTOM: re.compile(
        r"\b(?:symptoms?|cold|fever|ill(?:ness)?|aches?|unwell|infection|chest)\b", re.IGNORECASE
    ),
    OFF_HRV: re.compile(r"\bHRV\b"),
    OFF_RESTING_HR: re.compile(r"\bresting (?:heart[- ]rate|HR)\b", re.IGNORECASE),
}
_THE_ROOM: Final = re.compile(r"\b(?:bed)?rooms?\b|\btemperatures?\b", re.IGNORECASE)


def _denies_a_cause(sentence: str) -> bool:
    """Does it say nothing explains one of his readings or mornings? "Nothing on record
    explains the warm bedroom" says nothing about either."""

    claim = _CAUSE_DENIED.search(sentence)
    if claim is None:
        return False
    if "unexplained" in claim.group(0).lower() and _NOTHING_UNEXPLAINED.search(sentence):
        return False
    explained = re.split(r"[,.;:]", sentence[claim.end() :])[0]
    of_his = bool(_mentions(explained)) or "morning" in explained.lower()
    return of_his or _THE_ROOM.search(sentence[: claim.start()]) is None


def _check_causes(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    cautious = _at(packet, "rollup", "cautiousDays")
    causes = {
        str(cause): int(count)
        for cause, count in _mapping(cautious.get("byCause")).items()
        if cause in _CAUSE_WORDS
    }
    if not causes:
        return []
    total = int(cautious.get("total") or 0)
    ranked = sorted(causes.items(), key=lambda item: -item[1])
    named = _listed([f"{cause} on {count}" for cause, count in ranked])
    mornings = "morning" if total == 1 else "mornings"
    facts = f"on his {total} cautious {mornings} the app found this off: {named}"
    found = [
        ReviewMiss(
            MISS_CAUSE_DENIED,
            sentence.text,
            _in(sentence) + f"never say that nothing explains it: {facts}. Say that, or say "
            "only how the reading moved.",
        )
        for sentence in text
        if _denies_a_cause(sentence.text)
    ]
    # What a coach would give as the reason, when the app has one; else how his body took it.
    main = [cause for cause, count in ranked if count >= 2 and 2 * count >= total]
    main = [cause for cause in main if cause not in {OFF_HRV, OFF_RESTING_HR}] or main
    said = " ".join(sentence.text for sentence in text)
    if not found and main and not any(_CAUSE_WORDS[cause].search(said) for cause in main):
        found.append(
            ReviewMiss(
                MISS_CAUSE_LEFT_OUT,
                None,
                f"The review never says what was behind his cautious mornings: {facts}. Say so "
                "in one short, plain sentence under Trends.",
            )
        )
    return found


_EARLY_WARNING: Final = re.compile(r"\bearly[- ]warnings?\b", re.IGNORECASE)
#: Said in other words, which is enough when one has fired.
_WARNED: Final = re.compile(r"\bearly[- ](?:warning|sign)s?\b|\bwarning signs?\b", re.IGNORECASE)


def _check_early_warning(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    warning = _at(packet, "insights", "earlyWarning")
    if "falling" not in warning:
        return []
    if warning.get("fired") is True:
        if any(_WARNED.search(sentence.text) for sentence in text):
            return []
        falling = _listed([str(name) for name in warning["falling"]])
        return [
            ReviewMiss(
                MISS_EARLY_WARNING,
                None,
                f"The review never says that an early warning has fired: his {falling} trended "
                f"down together from {warning.get('from')} to {warning.get('to')}. Say so in "
                "one plain sentence under Worth watching, as something to watch and never a "
                "diagnosis.",
            )
        ]
    return [
        ReviewMiss(
            MISS_EARLY_WARNING,
            sentence.text,
            _in(sentence) + "no early warning has fired. Take that out.",
        )
        for sentence in text
        if _EARLY_WARNING.search(sentence.text)
    ]


# -- where the coming week stands in his plan ---------------------------------------------------

_WEEK_OF_RUN: Final = re.compile(
    rf"\bweek\s+(?P<n>{_N})\s+of\s+(?:(?:your|the|this|an?|current|unbroken|new)\s+)*"
    r"(?:[\w-]+\s+)?(?P<kind>build|recovery|taper|consolidation)\s+(?:block|run|phase|stretch)\b",
    re.IGNORECASE,
)


def _check_plan_week(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    focus = _at(packet, "weekAhead", "periodisation", "focusWeek")
    if not focus:
        return []
    return [
        ReviewMiss(
            MISS_PLAN_WEEK,
            sentence.text,
            _in(sentence) + f"the coming week is week {focus['planWeek']} of his "
            f"{focus['planWeeks']}-week plan, and week {focus['weekOfRun']} of "
            f"{focus['runWeeks']} of its {focus['kind']} run. Say it that way.",
        )
        for sentence in text
        if (claim := _WEEK_OF_RUN.search(sentence.text)) is not None
        # The week just done is the one before.
        and _number(claim["n"]) not in {focus["weekOfRun"], int(focus["weekOfRun"]) - 1}
    ]


# -- the evening advice -----------------------------------------------------------------------

_ADVICE: Final = re.compile(r"\badvice\b", re.IGNORECASE)
_A_DIFFERENCE: Final = re.compile(
    r"\d+(?:\.\d+)?\s?(?:ms|points?|%)?\s+(?:lower|higher|better|worse|more|less|up|down)\b"
    r"|\b(?:lower|higher|better|worse|up|down)\s+by\s+(?:about\s+|roughly\s+)?\d",
    re.IGNORECASE,
)


def _next_morning_words(side: Mapping[str, Any]) -> str:
    readings = [
        f"{words} {_say(side[key])}"
        for words, key in (("sleep score", "averageSleepScore"), ("HRV", "averageHrvMs"))
        if side.get(key) is not None
    ]
    return f"{side.get('nights')} nights, next morning averaging {_listed(readings)}"


def _check_advice(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    advice = _at(packet, "tonightAdvice")
    if "nextMornings" not in advice:
        return []
    each = _mapping(advice.get("nextMornings"))
    facts = (
        f"nights he did it: {_next_morning_words(_mapping(each.get('didIt')))}; nights he did "
        f"not: {_next_morning_words(_mapping(each.get('didNot')))}. Give those averages, and "
        "say it is weak evidence"
        if each
        else f"it was given on {advice.get('nightsAdvised')} nights and he did it on "
        f"{advice.get('nightsFollowed')}, too few to compare. Say only that"
    )
    return [
        ReviewMiss(
            MISS_ADVICE_DIFFERENCE,
            sentence.text,
            _in(sentence) + f"give no difference worked out from the evening advice: {facts}.",
        )
        for sentence in text
        if _ADVICE.search(f"{sentence.before} {sentence.text}")
        and _A_DIFFERENCE.search(sentence.text)
    ]


# -- a symptom that still holds ---------------------------------------------------------------

#: That training itself waits, or stays easy until he answers. "Once the cold clears, ease the
#: dumbbells back" says neither.
_WEEK_WAITS: Final = re.compile(
    r"\bwait(?:s|ing)?\b|\bno training\b|\bon hold\b"
    r"|\bhold(?:s|ing)? off (?:on )?(?:all |any |every )?(?:training|riding|sessions?)\b"
    r"|\beasy\b[^.;]{0,40}\buntil\b",
    re.IGNORECASE,
)
_NO_TRAINING: Final = re.compile(r"\bno training\b", re.IGNORECASE)
_STAYS_EASY: Final = re.compile(
    r"\b(?:stay|remain|keep|stick)(?:s|ing)?\b[^.;]{0,25}\b(?:easy|light|gentle)\b"
    r"|\b(?:easy|light|gentle)\b[^.;]{0,25}\b(?:only|at most|until|till|while|for now)\b",
    re.IGNORECASE,
)
#: What comes after it has gone ("then keep it easy for a few days"), or a plain refusal
#: ("not even easy riding").
_ONCE_GONE: Final = re.compile(
    r"\b(?:then|once|after(?:wards)?|when|not even|nor)\b[^.;]*$", re.IGNORECASE
)
#: A follow-up with no words of its own.
_STILL_ASKING: Final = (
    "Home asks him each morning whether it has gone, and riding stays easy until he says so"
)


def _check_symptom_hold(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    hold = _at(packet, "symptomHold")
    if not hold:
        return []
    words = str(hold.get("reason") or hold.get("planLine") or _STILL_ASKING)
    symptom = _CAUSE_WORDS[OFF_SYMPTOM]
    found: list[ReviewMiss] = []
    if not any(
        _WEEK_WAITS.search(item.text) and symptom.search(f"{item.before} {item.text}")
        for item in text
    ):
        found.append(
            ReviewMiss(
                MISS_SYMPTOM_HOLD,
                None,
                "The review never says that the week ahead waits on the symptom he reported. Say "
                "so in one short, plain sentence at the start of Recommendations, from the app's "
                f'own words: "{words}"',
            )
        )
    if _NO_TRAINING.search(f"{hold.get('planLine')} {hold.get('reason')}") is None:
        return found
    return found + [
        ReviewMiss(
            MISS_SYMPTOM_HOLD,
            item.text,
            _in(item) + f'the app\'s own words are "{words}" Until the symptom has gone, never '
            "say that training or riding stays easy or light: say it does not happen.",
        )
        for item in text
        if any(
            _ONCE_GONE.search(item.text[: claim.start()]) is None
            for claim in _STAYS_EASY.finditer(item.text)
        )
    ]


# -- the voice --------------------------------------------------------------------------------

_OF_HIM: Final = re.compile(r"\b(?:he|his|him|himself|Mark's)\b", re.IGNORECASE)
#: The same words for every sentence, so the one repair call is asked once.
_TO_HIM: Final = (
    'Wherever a sentence calls him "he", "his", "him" or "Mark", say "you" or "your", and '
    "change nothing else in it."
)


def _check_voice(packet: Mapping[str, Any], text: Sequence[_Sentence]) -> list[ReviewMiss]:
    return [
        ReviewMiss(MISS_THIRD_PERSON, sentence.text, _TO_HIM)
        for sentence in text
        if _OF_HIM.search(sentence.text)
    ]


# -- the words --------------------------------------------------------------------------------

#: Batch 347: what REVIEW_PLAIN_WORDS_RULE and the renamed section keep from Mark.
REVIEW_WORDING_LEAKS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("concerns_heading", re.compile(r"^\s*(?:#+\s*)?\*{0,2}concerns\b", re.I | re.M)),
    ("quartile_or_percentile", re.compile(r"\b(?:quartiles?|percentiles?)\b", re.I)),
    ("standard_deviation", re.compile(r"\bstandard deviations?\b", re.I)),
    ("sample_count", re.compile(r"\bn\s*=\s*\d|\bsamples?\b", re.I)),
    # camelCase, as packet keys are written; mmHg is a unit, not a key.
    ("field_name", re.compile(r"\b(?!mmHg\b)[a-z]{2,}(?:[A-Z][a-z0-9]+)+\b")),
    ("colour", re.compile(r"\b(?:green|amber|red)\b(?!\s+flags?\b)", re.I)),
    ("internal_call_term", re.compile(r"\b(?:deterministic|verdicts?)\b", re.I)),
    ("utc", re.compile(r"\bUTC\b")),
)
#: The app's instructions to the review, told back to him (Batch 413): "ignoring the broken
#: duration figure", "with no divergence flagged", "not a key session by plan type".
_INSTRUCTION_WORDS: Final = re.compile(
    r"\b(?:broken|known-bad|guardrails?|duration (?:figure|column|field)|data[- ]quality|"
    r"divergen(?:ce|ces|t)|conforming|review's own day|by (?:(?:the|your) )?plan(?:'s own)? type|"
    r"key[- ]type)\b",
    re.IGNORECASE,
)


def review_wording_leaks(output_markdown: str) -> tuple[str, ...]:
    """Which of the words a review must not show Mark appear in ``output_markdown``."""

    return tuple(name for name, pattern in REVIEW_WORDING_LEAKS if pattern.search(output_markdown))


def _check_wording(
    packet: Mapping[str, Any], text: Sequence[_Sentence], prompt_text: str
) -> list[ReviewMiss]:
    patterns = [
        *(pattern for name, pattern in REVIEW_WORDING_LEAKS if name != "concerns_heading"),
        *(pattern for _, pattern in STATISTICS_WORDING_LEAKS),
        _INSTRUCTION_WORDS,
    ]
    found: list[ReviewMiss] = []
    for sentence in text:
        words = [
            *(match.group(0) for pattern in patterns for match in pattern.finditer(sentence.text)),
            *internal_words(sentence.text, packet, prompt_text=prompt_text).words,
        ]
        if words:
            listed = ", ".join(dict.fromkeys(word.lower() for word in words))
            found.append(
                ReviewMiss(
                    MISS_WORDING,
                    sentence.text,
                    _in(sentence) + f"say it without these words: {listed}. Say the fact itself "
                    "in plain training words, or leave that part out if it says nothing to him.",
                )
            )
    return found


# -- the check --------------------------------------------------------------------------------

_CHECKS: Final[tuple[Callable[[Mapping[str, Any], Sequence[_Sentence]], list[ReviewMiss]], ...]] = (
    _check_kept_moving,
    _check_usual_range,
    _check_range_side,
    _check_morning_figure,
    _check_unknown_figures,
    _check_strength_rate,
    _check_strength_days,
    _check_key_sessions,
    _check_causes,
    _check_early_warning,
    _check_plan_week,
    _check_advice,
    _check_symptom_hold,
    _check_voice,
)
#: Each of these gives the right figure for its sentence, so the sentence is not also asked to
#: drop one.
_GIVES_THE_FIGURE: Final = frozenset(
    {
        MISS_KEPT_MOVING,
        MISS_USUAL_RANGE,
        MISS_RANGE_SIDE,
        MISS_MORNING_FIGURE,
        MISS_ADVICE_DIFFERENCE,
    }
)


def check_review(packet: Mapping[str, Any], markdown: str, *, prompt_text: str = "") -> ReviewCheck:
    """Every claim in ``markdown`` its own week does not bear out."""

    text = _sentences(markdown)
    misses = [miss for check in _CHECKS for miss in check(packet, text)]
    misses += _check_wording(packet, text, prompt_text)
    mended = {miss.sentence for miss in misses if miss.kind in _GIVES_THE_FIGURE}
    return ReviewCheck(
        misses=tuple(
            miss
            for miss in dict.fromkeys(misses)
            if miss.kind != MISS_UNKNOWN_FIGURES or miss.sentence not in mended
        )
    )


def read_back(
    packet: Mapping[str, Any], markdown: str, *, prompt_text: str = ""
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """``(the check to store with the review, what Craig is told)``; it never raises.

    A fault in the check is his to hear of too, and no reason for Mark to go without his week.
    """

    try:
        check = check_review(packet, markdown, prompt_text=prompt_text)
    except Exception as exc:  # noqa: BLE001 - the review as written always stands
        return {"passed": None, "error": type(exc).__name__}, (MISS_CHECK_FAILED,)
    return check.to_packet(), check.kinds


# -- the one repair ---------------------------------------------------------------------------

REVIEW_REPAIR_SYSTEM_PROMPT: Final = """You edit a weekly training review written to Mark, a \
cyclist, by his coach. Make only the changes listed: each in the sentence it names, in every \
sentence it describes, or as the one new sentence it asks for. Speak to him as "you", in plain \
training words, and take any figure you add from the change itself: work out none of your own. \
If a sentence only made the wrong point, say the right one in its place; if nothing is left to \
say, take the sentence out. Keep the **Bottom line:** opening, every heading, and every other \
sentence exactly as written. Return only the whole review's markdown."""

#: The least of the sentences nobody asked to change that must come back word for word.
_KEPT_SHARE: Final = 0.85
_ANY_FIGURE: Final = re.compile(r"\d+(?:\.\d+)?")


def _headings(markdown: str) -> list[str]:
    return [match.group(1).strip().lower() for match in _HEADING.finditer(markdown)]


def _untouched_share(before: str, after: str, misses: Sequence[ReviewMiss]) -> float:
    asked = {miss.sentence for miss in misses}
    kept = [sentence.text for sentence in _sentences(before) if sentence.text not in asked]
    if not kept:
        return 1.0
    now = {sentence.text for sentence in _sentences(after)}
    return sum(sentence in now for sentence in kept) / len(kept)


async def repair_review(
    packet: Mapping[str, Any], markdown: str, *, call: RepairCall, prompt_text: str = ""
) -> tuple[str, dict[str, Any]]:
    """``(the review to store, what happened)``; at most one call, and it never raises."""

    record: dict[str, Any] = {"attempted": False}
    try:
        before = check_review(packet, markdown, prompt_text=prompt_text)
        if before.passed:
            return markdown, record
        record = {"attempted": True, "misses": before.to_packet()["misses"]}
        asks = "\n".join(f"- {ask}" for ask in dict.fromkeys(miss.ask for miss in before.misses))
        user_prompt = f"Changes:\n{asks}\n\nThe review:\n\n{markdown}"
        repaired = take_reply(await call(REVIEW_REPAIR_SYSTEM_PROMPT, user_prompt), record)
        after = check_review(packet, repaired, prompt_text=prompt_text)
    except Exception as exc:  # noqa: BLE001 - the review as written always stands
        return markdown, {**record, "outcome": OUTCOME_ERROR, "error": type(exc).__name__}
    was, now = (Counter(miss.kind for miss in check.misses) for check in (before, after))
    figures = set(_ANY_FIGURE.findall(markdown)) | set(_ANY_FIGURE.findall(asks))
    reasons = {
        "empty": not repaired,
        "nothingCleared": after.weight >= before.weight,
        "newMisses": any(now[kind] > was[kind] for kind in now if kind not in _ONLY_WORDS),
        "newFigures": not set(_ANY_FIGURE.findall(repaired)) <= figures,
        "headingsChanged": _headings(repaired) != _headings(markdown),
        "bottomLineLost": bool(_BOTTOM_LINE.search(markdown))
        and _BOTTOM_LINE.match(repaired) is None,
        "restChanged": _untouched_share(markdown, repaired, before.misses) < _KEPT_SHARE,
    }
    failed = [reason for reason, applies in reasons.items() if applies]
    if failed:
        return markdown, {**record, "outcome": OUTCOME_REJECTED, "failed": failed}
    return repaired, {**record, "outcome": OUTCOME_REPAIRED, "missesLeft": list(after.kinds)}
