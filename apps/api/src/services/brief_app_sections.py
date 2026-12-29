"""The parts of the morning brief the app writes itself (Batch 396).

The daily reviewer's first two runs (29 and 30 Nov 2026) found figures and reasons the
brief got wrong although the packet held the right ones, and the check that followed found
more of the same. All of them were the model restating something the app had already
decided:

* the metrics list gave a usual rounded from the mean beside a gap taken from the median,
  set his HRV against two usuals without naming either, and three times in 21 briefs said
  "inside your usual range" of a reading outside it;
* four of six holiday briefs explained the rest day by his heart readings, because the
  call's shape asks every morning for a "Because…" that ends in today's session, and a rest
  day has none;
* on 26 and 29 Nov the call's first line dropped the reading, and the one repair call could
  not put it back.

So the app writes those three things from the stored packet and places them, the way it has
placed the readiness line since Batch 377. The model is asked for exactly what it was asked
for before: no prompt changes, and its own version is thrown away.

* **the metrics list** (:func:`metrics_lines`): one line for each stored figure, against the
  stored usual and range, in Batch 352's signed-off form;
* **the call on a day with no session** (:func:`app_call`): the headline, reading, line and
  reason Home shows, then tonight's advice, word for word. With nothing off the app has no
  advice, so the model's own "Tonight:" stays (23 Nov's was about something he had noted
  himself). A morning with more to say (a question waiting on him, a follow-up, a score the
  app would not trust, a night that did not come through) keeps the written call;
* **the call's first line**, on every other morning, when the model left it out.

Pure: no database, no model call.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any, Final

from src.services.morning_output_contract import TODAYS_CALL_HEADING
from src.services.personal_baselines import WHOLE_NUMBER_METRICS
from src.services.todays_call import READING_WORDS

METRICS_HEADING: Final = "Metrics vs baselines"
#: The sections that follow the metrics list (``morning_output_contract``'s order), so a
#: list the model left out still lands in its place.
_AFTER_METRICS: Final = ("thermal environment", "experiment update", "chronic pattern actions")

#: Every section a brief can carry. A section ends at the next of these whatever its heading
#: level: 4 Nov's brief opened "# Today's call" above "##" sections, so by level alone the
#: call would have run to the end of the brief.
_SECTIONS: Final = (
    "today s call",
    "your question",
    "sleep and recovery",
    "metrics vs baselines",
    *_AFTER_METRICS,
)

#: The calls that decide nothing about a session: a holiday, a rest day, no plan loaded.
NO_SESSION_CALLS: Final = frozenset({"holiday", "rest_day", "no_session_planned"})

#: The order he reads them in: last night, then how ready he is, then yesterday.
_ORDER: Final = (
    "age_adjusted_sleep_score",
    "sleep_score",
    "hrv_7_day_avg_ms",
    "resting_heart_rate_bpm",
    "readiness_score",
    "average_respiration",
    "average_spo2_pct",
    "body_battery_charge",
    "body_battery_drain",
    "rem_sleep_pct",
)
#: What follows every figure of a metric: the value, the usual and the range's upper edge.
_UNIT: Final[Mapping[str, str]] = {
    "hrv_7_day_avg_ms": " ms",
    "resting_heart_rate_bpm": " bpm",
    "average_spo2_pct": "%",
    "rem_sleep_pct": "%",
}
#: What follows the value only.
_SAID: Final[Mapping[str, str]] = {
    "average_respiration": " breaths a minute",
    # Batch 230: a stage percentage never appears without what it is a share of.
    "rem_sleep_pct": " of measured sleep (deep + light + REM + awake)",
}

#: ``notes_reader.NOTES_STATUS_FAILED`` (a test holds the two together).
NOTE_UNREAD: Final = "failed"

#: The engine's reference line when a week was judged against his recovery-week usual
#: (``verdict_grading._BASIS_RECOVERY_WEEK``; a test holds the two together).
RECOVERY_WEEK_REFERENCE: Final = re.compile(r"his recovery-week usual (\d+(?:\.\d+)?) ms")

#: The call's last sentence (``morning_output_contract``'s instruction), and the most words it
#: can hold and still be one thing to do.
_TONIGHT: Final = re.compile(r"(?:^|[.!?)\n]\s*)(?P<said>(?:\*\*)?Tonight:)", re.MULTILINE)
TONIGHT_MAX_WORDS: Final = 60
#: Where a "Tonight:" sentence the model wrote ends (Batch 407): its paragraph's end, or the
#: start of the call's other two sentences when it was not written last.
_AFTER_TONIGHT: Final = re.compile(
    r"\n[ \t]*\n|(?<=[.!?)])[ \t]+(?=(?:\*\*)?(?:Because\b|This would change it:))"
)

_HEADING: Final = re.compile(
    r"^ {0,3}(?P<level>#{1,6})[ \t]+(?P<heading>[^\n]+?)[ \t]*#*[ \t]*$", re.MULTILINE
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


# -- the metrics list ------------------------------------------------------------------------


def printed(key: str, value: Any) -> float | None:
    """A figure as he reads it: whole (a half rounds up), or one place for a percentage share."""

    number = _as_float(value)
    if number is None:
        return None
    if key in WHOLE_NUMBER_METRICS:
        return float(math.floor(number + 0.5))
    return math.floor(number * 10 + 0.5) / 10


def _say(key: str, value: float) -> str:
    return str(int(value)) if key in WHOLE_NUMBER_METRICS else f"{value:.1f}"


def range_position(value: float, usual: float, low: float, high: float) -> str:
    """Where a reading sits, by the rule the table on the same page uses.

    Inside the printed range; just outside it, by no more than 3% of his usual (at least
    half a point), which the table calls "still typical"; or above or below it.
    """

    if low <= value <= high:
        return "inside"
    side = "above" if value > high else "below"
    near = max(abs(usual) * 0.03, 0.5)
    return f"just {side}" if low - near <= value <= high + near else side


def metric_position(packet: Mapping[str, Any], key: str) -> str | None:
    """Where a metric's reading sits against his usual range, as the metrics list says it
    ("inside", "just above", "below"…); ``None`` without a reading and a range (Batch 407)."""

    rows = packet.get("metricsVsBaselines")
    row = next(
        (
            item
            for item in (rows if isinstance(rows, list) else [])
            if isinstance(item, Mapping) and item.get("metricKey") == key
        ),
        None,
    )
    if row is None or _text(row.get("unavailableReason")):
        return None
    value = printed(key, row.get("currentValue"))
    usual = printed(key, row.get("baselineMedian"))
    if usual is None:
        usual = printed(key, row.get("baselineMean"))
    low, high = printed(key, row.get("lowerQuartile")), printed(key, row.get("upperQuartile"))
    if value is None or usual is None or low is None or high is None or not low < high:
        return None
    return range_position(value, usual, low, high)


def _day_label(value: Any) -> str | None:
    """``2026-11-28`` as ``28 Nov``."""

    if not isinstance(value, str):
        return None
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return None
    return f"{day.day} {day.strftime('%b')}"


def _recovery_week_usual(packet: Mapping[str, Any]) -> float | None:
    """The usual his HRV week was judged against, when that was a recovery week's own."""

    graded = _mapping(_mapping(packet.get("verdict")).get("graded"))
    for domain in graded.get("domains") or []:
        for signal in _mapping(domain).get("signals") or []:
            match = RECOVERY_WEEK_REFERENCE.match(_text(_mapping(signal).get("reference")))
            if match is not None:
                return float(match.group(1))
    return None


def says_recovery_week_usual(call: str, week: int) -> bool:
    """Does the call set his HRV against his recovery week's usual, by its figure? (Batch 407)"""

    for sentence in re.split(r"(?<=[.!?])\s+|\n", call):
        if re.search(r"recovery[- ]week", sentence, re.IGNORECASE) and re.search(
            rf"(?<![\d.]){week}(?![\d.])", sentence
        ):
            return True
    return False


def _against_usual(key: str, value: float, row: Mapping[str, Any]) -> str:
    """ ", against your usual 40 and inside your usual range of 35–45"; empty with no usual."""

    unit = _UNIT.get(key, "")
    # The usual is the median wherever there is one; the HRV row has none and carries his
    # one usual HRV in its place (Batch 317).
    usual = printed(key, row.get("baselineMedian"))
    if usual is None:
        usual = printed(key, row.get("baselineMean"))
    if usual is None:
        return ""
    said = f", against your usual {_say(key, usual)}{unit}"
    low, high = printed(key, row.get("lowerQuartile")), printed(key, row.get("upperQuartile"))
    if low is not None and high is not None and low < high:
        said += (
            f" and {range_position(value, usual, low, high)} your usual range of "
            f"{_say(key, low)}–{_say(key, high)}{unit}"
        )
    return said


def _metric_line(packet: Mapping[str, Any], row: Mapping[str, Any], call: str = "") -> str | None:
    key = str(row.get("metricKey") or "")
    label = _text(row.get("label"))
    if not label:
        return None
    unavailable = _text(row.get("unavailableReason"))
    value = printed(key, row.get("currentValue"))
    if value is None or unavailable:
        return f"- **{label}:** {unavailable}" if unavailable else None
    if key == "body_battery_drain" and row.get("basis"):
        cost = _mapping(_mapping(packet.get("yesterdayLoad")).get("wholeDayCost"))
        day = _day_label(cost.get("calendarDate"))
        label += f" ({day}, your last finished day)" if day else " (your last finished day)"
    unit = _UNIT.get(key, "")
    said = f"{_say(key, value)}{unit}{_SAID.get(key, '')}"
    line = f"- **{label}:** {said}{_against_usual(key, value, row)}."
    if key == "hrv_7_day_avg_ms" and (
        row.get("baselineMedian") is not None or row.get("baselineMean") is not None
    ):
        week = printed(key, _recovery_week_usual(packet))
        # Batch 407: only when the call does set it against that usual; on 14 Dec the call
        # gave his ordinary usual and this line still said otherwise.
        if week is not None and says_recovery_week_usual(call, int(week)):
            line += (
                f" Today's call sets it against {_say(key, week)}{unit}, your usual for a "
                "recovery week."
            )
    return line


def _cost_line(packet: Mapping[str, Any]) -> str | None:
    """What yesterday cost beyond its drain, when Garmin's day was complete (Batch 226).

    Batch 415: each figure against his usual, in the words of the rest of the list. "There's
    no usual yet" is said only of a day whose figures have none stored.
    """

    cost = _mapping(_mapping(packet.get("yesterdayLoad")).get("wholeDayCost"))
    said: list[str] = []
    compared: list[str] = []
    for field, words in (
        ("bodyBatteryEnd", "Body Battery ended the day at"),
        ("allDayStressAvg", "stress averaged"),
    ):
        value = _as_float(cost.get(field))
        if value is None:
            continue
        baseline = _mapping(_mapping(cost.get("baselines")).get(field))
        whole = float(math.floor(value + 0.5))
        said.append(f"{words} {int(whole)}")
        compared.append(_against_usual(str(baseline.get("metricKey") or ""), whole, baseline))
    if not said:
        return None
    day = _day_label(cost.get("calendarDate"))
    label = f"- **Also {f'on {day}' if day else 'yesterday'}:**"
    if any(compared):
        sentences = [
            f"{words[:1].upper()}{words[1:]}{usual}."
            for words, usual in zip(said, compared, strict=True)
        ]
        return f"{label} {' '.join(sentences)}"
    these = "those" if len(said) > 1 else "that"
    return f"{label} {' and '.join(said)}. There's no usual yet to set {these} against."


def in_reading_order(keys: Iterable[str]) -> list[str]:
    """Metric keys in the order he reads them, any the list does not know after them."""

    found = list(keys)
    known = [key for key in _ORDER if key in found]
    return known + [key for key in found if key not in _ORDER]


def metric_lines_by_key(packet: Mapping[str, Any], call: str = "") -> dict[str, str]:
    """Each metric's line by its key, in the order he reads them (Batch 414: a ride's read
    gives the morning's readings in the same words)."""

    rows = packet.get("metricsVsBaselines")
    by_key = {
        str(row.get("metricKey")): row
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, Mapping)
    }
    return {
        key: line
        for key in in_reading_order(by_key)
        if (line := _metric_line(packet, by_key[key], call)) is not None
    }


def metrics_lines(packet: Mapping[str, Any], call: str = "") -> list[str]:
    """The metrics list, one line for each figure the morning holds; empty when it holds none.

    ``call`` is the brief's call as written, which says which usual it set his HRV against.
    """

    lines = list(metric_lines_by_key(packet, call).values())
    if lines and (cost := _cost_line(packet)) is not None:
        lines.append(cost)
    return lines


# -- the call on a day with no session -------------------------------------------------------


def _opening(packet: Mapping[str, Any]) -> str:
    """The call's first line as it is stored; empty when the morning stored no call."""

    stored = _mapping(packet.get("todaysCall"))
    headline = _text(stored.get("headline"))
    # Batch 339: "Easy riding only" shows no reading.
    reading = "" if stored.get("key") == "easy_riding_only" else _text(stored.get("readingWords"))
    return f"{headline} · {reading}" if headline and reading else headline


def _more_to_say(packet: Mapping[str, Any]) -> bool:
    """Does a rule give today's call something Home's words do not say?

    A symptom or a question about one, a follow-up, a very high blood pressure, a note the
    app could not read, a score it would not trust, or a night that did not come through.
    """

    verdict = _mapping(packet.get("verdict"))
    graded = _mapping(verdict.get("graded"))
    acute = _mapping(verdict.get("acutePhysiology"))
    symptoms = _mapping(acute.get("symptoms"))
    notes = _mapping(verdict.get("notesReading"))
    return bool(
        graded.get("ageCreditGuardApplied") is True
        or graded.get("missingDataFloorApplied") is True
        or graded.get("floor")
        or graded.get("easing")
        or symptoms.get("triggered") is True
        or any(symptoms.get(name) for name in ("floor", "easing", "chestFollowUp", "feverFollowUp"))
        or notes.get("askSymptomQuestion") is True
        or notes.get("status") == NOTE_UNREAD
        or _mapping(acute.get("bloodPressure")).get("triggered") is True
        or _mapping(acute.get("dataSufficiency")).get("status") == "insufficient_data"
    )


def _written_tonight(written: str) -> str:
    """The model's own "Tonight:" sentence, which ends its call; empty when it has none, or
    when what follows is too long to be one thing to do."""

    matches = list(_TONIGHT.finditer(written))
    if not matches:
        return ""
    said = " ".join(written[matches[-1].start("said") :].split())
    return said if len(said.split()) <= TONIGHT_MAX_WORDS else ""


def app_call(packet: Mapping[str, Any], written: str = "") -> str | None:
    """The call the app writes on a day with no session, or ``None`` to keep the written one.

    Home's headline, reading, line and reason, then a later day's move while one is on offer
    (Batch 415), then tonight's advice and its evidence: every
    word is one the app already shows him. A morning with nothing off has no advice of the
    app's, so ``written``'s own "Tonight:" is kept. The written call is kept whole when a rule
    gives it something those words do not say.
    """

    stored = _mapping(packet.get("todaysCall"))
    if stored.get("key") not in NO_SESSION_CALLS:
        return None
    graded = _mapping(_mapping(packet.get("verdict")).get("graded"))
    opening, line = _opening(packet), _text(stored.get("line"))
    reason = _text(graded.get("summary"))
    if _more_to_say(packet) or not (opening and line and reason):
        return None
    tonight = tonight_sentence(packet) or _written_tonight(written)
    week_move = _text(stored.get("weekMove"))
    return "\n\n".join(part for part in (opening, f"{line} {reason}", week_move, tonight) if part)


def tonight_sentence(packet: Mapping[str, Any]) -> str:
    """Tonight's advice and its evidence, word for word; empty on a morning with none.

    The call on a day with no session has ended with it since Batch 396; since Batch 407
    every call does, placed by the app (:func:`place_tonight`).
    """

    advice = _mapping(packet.get("tonightAdvice"))
    line = _text(advice.get("line"))
    if not line:
        return ""
    return " ".join(part for part in (line, _text(advice.get("evidence"))) if part)


def _without_tonight(body: str) -> str:
    """A call section with each "Tonight:" sentence in it taken out (Batch 407)."""

    while (match := _TONIGHT.search(body)) is not None:
        start = match.start("said")
        after = _AFTER_TONIGHT.search(body, start)
        end = after.start() if after is not None else len(body)
        body = body[:start].rstrip(" \t") + body[end:]
    return re.sub(r"\n{3,}", "\n\n", body)


#: Batch 415: the section the brief is asked for only when he asked something. Some briefs
#: still gave it, with only a sentence saying he had not.
QUESTION_HEADING: Final = "Your question"
QUESTION_EMPTY_MAX_WORDS: Final = 40
_NO_QUESTION: Final = re.compile(
    r"\b(?:did|does|do|was|is)(?:n['’]t| not)\b[^.!?\n]{0,40}?\bquestions?\b"
    r"|\bno\s+(?:\w+\s+){0,2}?questions?\s+(?:was|were|is|has|have|in|from|today|this|asked|logged)\b"
    r"|\b(?:nothing|no question)\s+to\s+answer\b",
    re.IGNORECASE,
)


def strip_empty_question(markdown: str) -> str:
    """The brief less a "Your question" section that only says he asked nothing (Batch 415).

    Only a short one, whose first sentence says so: an answer that happens to hold those
    words is longer, or opens with the answer.
    """

    span = _span(markdown, QUESTION_HEADING)
    if span is None:
        return markdown
    body = " ".join(markdown[span[1] : span[2]].split())
    first = re.split(r"(?<=[.!?])\s+", body, maxsplit=1)[0]
    if len(body.split()) > QUESTION_EMPTY_MAX_WORDS or _NO_QUESTION.search(first) is None:
        return markdown
    return f"{markdown[: span[0]].rstrip()}\n\n{markdown[span[2] :].lstrip()}".strip() + "\n"


def call_without_tonight(packet: Mapping[str, Any], call: str) -> str:
    """A call section as the model was asked to write it: on a morning with tonight's advice,
    without its "Tonight:" sentence, which is the app's (Batch 407)."""

    return _without_tonight(call) if tonight_sentence(packet) else call


def strip_written_tonight(packet: Mapping[str, Any], markdown: str) -> str:
    """The brief less the call's "Tonight:" sentence, on a morning with advice (Batch 407).

    On those mornings the sentence is the app's, placed after the repair, so the model's
    own is taken out first: the repair never trims it, and the check never counts it. A
    morning with no advice keeps the model's sentence, its own words.
    """

    span = _span(markdown, TODAYS_CALL_HEADING)
    if not tonight_sentence(packet) or span is None:
        return markdown
    body = markdown[span[1] : span[2]]
    kept = _without_tonight(body)
    return markdown if kept == body else markdown[: span[1]] + kept + markdown[span[2] :]


def place_tonight(packet: Mapping[str, Any], markdown: str) -> str:
    """The brief with the call ending in tonight's advice and its evidence (Batch 407).

    The loop's reviewer found the model swapping the advice for one the packet did not hold,
    with a cause it did not draw, and dropping its evidence. On a morning with advice, any
    "Tonight:" sentence in the call is replaced by the app's, as its last paragraph. The
    call the app writes itself already ends with it. Placing twice is placing once.
    """

    own = tonight_sentence(packet)
    span = _span(markdown, TODAYS_CALL_HEADING)
    if not own or span is None:
        return markdown
    body = markdown[span[1] : span[2]]
    if is_app_call(packet, body):
        return markdown
    kept = _without_tonight(body).strip()
    return _with_body(markdown, span, f"{kept}\n\n{own}" if kept else own)


def is_app_call(packet: Mapping[str, Any], call: str) -> bool:
    """Is this call section the one the app wrote? Its words are the app's, so the check on
    the model's (a "Because…", a length) does not apply to it."""

    own = app_call(packet, call)
    return own is not None and " ".join(call.split()) == " ".join(own.split())


# -- placing them ------------------------------------------------------------------------------


def _normalized(heading: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", heading.casefold().replace("’", "'")))


def _span(markdown: str, heading: str) -> tuple[int, int, int] | None:
    """``(start, end of the heading line, end of the section)``, its sub-headings included."""

    matches = list(_HEADING.finditer(markdown))
    wanted = _normalized(heading)
    for index, match in enumerate(matches):
        if not _normalized(match.group("heading")).startswith(wanted):
            continue
        level = len(match.group("level"))
        end = next(
            (
                later.start()
                for later in matches[index + 1 :]
                if len(later.group("level")) <= level
                or _normalized(later.group("heading")).startswith(_SECTIONS)
            ),
            len(markdown),
        )
        return match.start(), match.end(), end
    return None


def section_span(markdown: str, heading: str) -> tuple[int, int, int] | None:
    """:func:`_span` for the other modules that place a line in a section (Batch 407)."""

    return _span(markdown, heading)


def _with_body(markdown: str, span: tuple[int, int, int], body: str) -> str:
    _, heading_end, end = span
    rest = markdown[end:]
    return f"{markdown[:heading_end]}\n{body}\n" + (f"\n{rest}" if rest else "")


def _place_metrics(packet: Mapping[str, Any], markdown: str) -> str:
    call = _span(markdown, TODAYS_CALL_HEADING)
    lines = metrics_lines(packet, markdown[call[1] : call[2]] if call is not None else "")
    if not lines:
        return markdown
    body = "\n".join(lines)
    span = _span(markdown, METRICS_HEADING)
    if span is not None:
        return _with_body(markdown, span, body)
    section = f"## {METRICS_HEADING}\n{body}\n"
    for match in _HEADING.finditer(markdown):
        if _normalized(match.group("heading")).startswith(_AFTER_METRICS):
            return f"{markdown[: match.start()]}{section}\n{markdown[match.start() :]}"
    return f"{markdown.rstrip()}\n\n{section}"


def _with_opening(packet: Mapping[str, Any], call: str) -> str:
    """The written call with the stored first line, when it lost it.

    A bare headline, or the headline and the same reading in other words, becomes the stored
    line; a call that starts straight into prose gets it above. Another call's headline or
    another reading is the model writing a different call: it stays as written, for the
    check to report.
    """

    expected = _opening(packet)
    stored = _mapping(packet.get("todaysCall"))
    headline = _text(stored.get("headline"))
    reading = expected.removeprefix(headline).removeprefix(" · ")
    lines = call.strip().splitlines()
    if not expected or not lines:
        return call
    first = " ".join(re.sub(r"[*_`>]", "", lines[0]).replace("’", "'").split())
    if headline in first and reading in first:
        return call
    readings = [words.casefold() for words in READING_WORDS.values() if words != reading]
    if any(words in first.casefold() for words in readings) and len(first.split()) <= 12:
        return call
    after = first.casefold().removeprefix(headline.casefold()).strip(" .,:;·–—-")
    bare = first.casefold().startswith(headline.casefold()) and (
        not after or (bool(reading) and reading.casefold() in after and len(after.split()) <= 6)
    )
    rest = "\n".join(lines[1:]).strip() if bare else call.strip()
    return f"{expected}\n\n{rest}".rstrip()


def _place_call(packet: Mapping[str, Any], markdown: str) -> str:
    span = _span(markdown, TODAYS_CALL_HEADING)
    own = app_call(packet, markdown[span[1] : span[2]] if span is not None else "")
    if own is not None:
        if span is None:
            return f"## {TODAYS_CALL_HEADING}\n{own}\n\n{markdown.lstrip()}"
        return _with_body(markdown, span, own)
    if span is None:
        return markdown
    written = markdown[span[1] : span[2]]
    opened = _with_opening(packet, written)
    return markdown if opened == written else _with_body(markdown, span, opened)


def place_app_sections(packet: Mapping[str, Any], markdown: str) -> str:
    """The brief with the app's own parts in their places. Placing twice is placing once."""

    return _place_metrics(packet, _place_call(packet, markdown))
