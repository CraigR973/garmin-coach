"""The written morning brief, checked against the morning it was written from (Batch 318).

After the paid call the only check was a logged warning for a missing heading
(``morning_output_contract.missing_morning_output_sections``). Nothing noticed a brief
whose call drifted from the stored one, named a colour Mark is never shown, or quoted an
HRV, sleep or resting-heart-rate figure the morning never held. This module checks each,
deterministically, over the stored packet and the written markdown. A miss is raised to
Craig through ``admin_alert`` and stored beside the brief; it never blocks the brief,
because Mark is waiting for it and the call itself was already shown, from the packet.

The checks (318.3):

* ``call_not_first``: the brief's first section is not "Today's call";
* ``call_opening``: the call section does not open with the stored headline and reading;
* ``call_too_long``: the call section is over
  :data:`~src.services.morning_output_contract.CALL_SECTION_MAX_WORDS` words;
* ``colour_words``: Green, Amber, Red or verdict appear outside the stored headline;
* ``unknown_figures``: an HRV (ms), resting-heart-rate (bpm) or sleep-score figure the
  packet does not hold;
* ``statistics_words``: median, quartile, percentile, standard deviation or a sample count
  (Batch 369.2, ST363-08b, UX362-04: "median" reached 4 of 6 briefs after the plain-words
  rule shipped, and the rule's own detector only logged);
* ``readiness_in_call``: the call restates the six-week readiness trend, which the app
  places under the next heading itself (Batch 377.1);
* ``engine_words``: "domain" or "autonomic", the graded engine's words (Batch 377.2: both
  survived v67's two rules against them);
* ``call_shape``: the call has no sentence opening "Because" or "This would change it:"
  (Batch 377.3: 3 of the 4 repairs kept in 369's replays dropped one);
* ``call_sentence``: the call's "Because…" sentence has no main clause, so it says why and
  never what that means for today (Batch 386: 2 of the 13 briefs since 30 Oct, 1 and 11
  Nov, read "Because … usual ranges, with nothing marked off." and stopped);
* ``engine_words`` also carries the app's phrases for what it was given and did (Batch 386:
  "credited" cooling, "not a miss", "targets held", "the gate", "marked off"): as phrases,
  never bare words, because "miss" and "gate" are ordinary English;
* and the app's words for what it decides by (Batch 415: "floor" and "signal" for the
  readings and the limits, "human-approved", what "the app treats" or "flags") and the brief
  speaking about him by name, as patterns that leave ordinary English alone;
* ``internal_words``: the app's own words for what it was given — "packet", a field name, a
  raw source label, an ``r=`` figure (Batch 382: the 7 Nov brief said "the packet only gives
  me today's planned sessions"; ``services.internal_words`` holds the rule);
* ``stage_age_band``: a sleep stage set against an age band (Batch 396: 369.3 forbids it, and
  nothing looked; 14 of 21 briefs from 11 Nov to 1 Dec 2026 did it);
* ``stage_total``: a sentence about measured sleep that gives, as the total the stage
  percentages are shares of, a number of minutes more than two from it (Batch 399: 4 of the
  39 sentences that gave one from 1 Aug to 2 Dec 2026 gave the time asleep, which leaves the
  awake minutes out). The one repair call keeps every figure, so it is not asked to mend
  this; the alert names the miss and the figures stay with the brief.

Pure: no database, no model call. The brief's eval (``services.brief_eval``) scores its
recorded answers with the same function.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from src.services.brief_app_sections import (
    METRICS_HEADING,
    call_without_tonight,
    is_app_call,
    metric_position,
    section_span,
)
from src.services.coach_policy import statistics_wording_leaks
from src.services.disruption_cause import strip_cause_line
from src.services.dumbbell_line import strip_dumbbell_line
from src.services.holiday_return import strip_return_line
from src.services.internal_words import internal_words
from src.services.morning_output_contract import CALL_SECTION_MAX_WORDS, TODAYS_CALL_HEADING
from src.services.return_floor_line import strip_floor_line

MISS_CALL_NOT_FIRST: Final = "call_not_first"
MISS_CALL_OPENING: Final = "call_opening"
MISS_CALL_TOO_LONG: Final = "call_too_long"
MISS_COLOUR_WORDS: Final = "colour_words"
MISS_UNKNOWN_FIGURES: Final = "unknown_figures"
MISS_STATISTICS_WORDS: Final = "statistics_words"
MISS_READINESS_IN_CALL: Final = "readiness_in_call"
MISS_ENGINE_WORDS: Final = "engine_words"
MISS_CALL_SHAPE: Final = "call_shape"
MISS_INTERNAL_WORDS: Final = "internal_words"
MISS_CALL_SENTENCE: Final = "call_sentence"
MISS_STAGE_AGE_BAND: Final = "stage_age_band"
MISS_STAGE_TOTAL: Final = "stage_total"
#: Batch 407: his check-in word with a word before it that changes it ("well below Meh").
MISS_CHECKIN_WORD: Final = "checkin_word"
#: Batch 407: a reading outside his usual range said to be inside it.
MISS_RANGE_CLAIM: Final = "range_claim"
#: Batch 407: the morning's suggested move, which Home offers in one tap, left out of the call.
MISS_SWAP_UNNAMED: Final = "swap_unnamed"
MISSES: Final = (
    MISS_CALL_NOT_FIRST,
    MISS_CALL_OPENING,
    MISS_CALL_TOO_LONG,
    MISS_COLOUR_WORDS,
    MISS_UNKNOWN_FIGURES,
    MISS_STATISTICS_WORDS,
    MISS_READINESS_IN_CALL,
    MISS_ENGINE_WORDS,
    MISS_CALL_SHAPE,
    MISS_INTERNAL_WORDS,
    MISS_CALL_SENTENCE,
    MISS_STAGE_AGE_BAND,
    MISS_STAGE_TOTAL,
    MISS_CHECKIN_WORD,
    MISS_RANGE_CLAIM,
    MISS_SWAP_UNNAMED,
)

_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(?P<heading>.+?)\s*#*\s*$", re.MULTILINE)
#: The engine's words Mark is never shown (Batch 313). Capitalised colours only: "red"
#: in running prose ("a red-letter day") is not the engine's word.
_COLOUR_CASED = re.compile(r"\b(?:Green|Amber|Red)\b")
_VERDICT = re.compile(r"\bverdicts?\b", re.IGNORECASE)
_HRV = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s?ms\b")
_BPM = re.compile(r"(?<![\d.])(\d{2,3}(?:\.\d+)?)\s?bpm\b", re.IGNORECASE)
_SCORE = re.compile(r"\bscore(?:\s+(?:of|was|is|at))?\s+(\d{1,3})\b", re.IGNORECASE)
#: Batch 377.2: the graded engine's own words for what it rates.
_ENGINE_WORDS = re.compile(r"\b(?:domains?|autonomic)\b", re.IGNORECASE)
#: Batch 386: the app's own phrases for what it was given and did, taken from the prompt's
#: own rules and the experiment evaluation's reasons. Phrases only: "miss", "credit" and
#: "gate" alone are ordinary English (REM "missed its age norm" is not the app's word).
#: Measured over every stored morning brief and post-ride read before adoption
#: (docs/phase-batches.md, Batch 386).
_APP_PHRASE_PATTERNS: Final = (
    # The thermal rule's "credit that cooling, do not call the pre-cool a miss".
    r"\b(?:pre-?cool(?:ing)?|pre-bed cool(?:ing|-down)|cool-?down|cooling)\b"
    r"[^.!?\n]{0,60}?\bcredit(?:ed|s)?\b",
    r"\bcredit(?:ed|s)?\b[^.!?\n]{0,40}?\b(?:pre-?cool|cool-?down|cooling)",
    r"\b(?:not|than|called|calling|as|being|be|isn't|wasn't)\s+an?\s+(?:pre-?cool\s+)?miss\b",
    r"\bpre-?cool miss\b",
    # The held-morning rule's "ride it as planned with its targets held".
    # Plural only: "power target held at NP" (a 20 Jun post-ride read) is a ride.
    r"\btargets\s+(?:are\s+)?held\b",
    # The severity words ("one marked or two mild") meeting the engine's sentences.
    r"\bmarked off\b",
    # The collagen experiment's kind and its reasons ("gate not yet met").
    r"\b(?:the|a|your|this|that|retry|readiness)\s+gate\b",
    r"\bgate\s+(?:is|isn't|hasn't|stays|needs|not|met)\b",
    r"\b(?:still|is|are|remains?)\s+gated\b",
    # Batch 384's replay, and the 7 Nov post-ride read.
    r"\brearrange proposal\b",
    r"\bin this read\b",
    r"\btargets-held\b",
)
_APP_PHRASES = re.compile("|".join(_APP_PHRASE_PATTERNS), re.IGNORECASE)
#: Batch 415 (approved by Craig, 28 Dec 2026): the words the app decides by, which reached the
#: brief as if they were his. Looked for in the brief only, not in the loop's own replies
#: (``suggestion_dispatch``). "On the floor", a floor press and a figure taken "as a floor"
#: are ordinary English, and so are a mixed or a useful signal. "The app hasn't measured them
#: for you" is the app's own line and stays.
_BRIEF_WORD_PATTERNS: Final = (
    r"(?<!\bon the )(?<!\boff the )(?<!\bto the )(?<!\bfrom the )(?<!\bpelvic )(?<!\bas a )"
    r"\bfloors?\b(?!\s+(?:press|bridge|exercise|mat|work|stretch|slide))",
    r"(?<!\bmixed )(?<!\buseful )(?<!\bGPS )\bsignals?\b",
    r"\bhuman[- ](?:approv\w+|gated)\b",
    # Batch 419: what the app is, not what it says. "Your aerobic engine" and "builds the
    # engine" are a cyclist's own words.
    r"\bdeterministic(?:ally)?\b",
    r"(?<!\baerobic )(?<!\bdiesel )(?<!\bendurance )(?<!\byour )(?<!\bbig )(?<!\bbigger )"
    r"(?<!\bbuild the )(?<!\bbuilds the )(?<!\bbuilding the )(?<!\bbuild an )\bengines?\b",
    r"\bthe app\s+(?:(?:also|has|is|now|still)\s+)?(?:treats?|flags?|flagged|watch(?:es|ing))\b",
)
_BRIEF_WORDS = re.compile("|".join(_BRIEF_WORD_PATTERNS), re.IGNORECASE)
#: The brief speaks to him, so his name in it is about him ("Mark slept well").
#: Cased, and only where a verb follows: "mark" and "marked" are ordinary words.
_ABOUT_HIM = re.compile(
    r"\bMark(?:'s\b|(?=\s+(?:did|does|has|had|is|was|will|can|could|should|said|asked|"
    r"reported|needs|wants|feels|felt|rode|slept)(?:n't)?\b))"
)
#: Batch 396: the words an age band is given in, and the stages it may not be given for. "Age"
#: on its own is neither: "age-adjusted sleep score" is the app's own name for a figure. The
#: first set is only ever said of a band, so a stage anywhere in the same paragraph or bullet
#: is enough ("REM was 10%. That's below the healthy range…"); "for your age" is said of his
#: VO2max and resting heart rate too, so it needs the stage in its own sentence.
_AGE_BAND = re.compile(r"\bage[- ](?:band|norm)s?\b|\bhealthy range\b", re.IGNORECASE)
_FOR_HIS_AGE = re.compile(
    r"\b(?:for|against|at)\s+(?:your|his|someone\s+your)\s+(?:age|years)\b", re.IGNORECASE
)
_SLEEP_STAGE = re.compile(
    r"\bREM\b|\b(?:deep|light)\s+sleep\b|\bawake\b|\bsleep\s+stages?\b"
    r"|\*\*(?:deep|light|awake)\b",
    re.IGNORECASE,
)
#: Batch 399: a number of minutes given as a total ("the same 420-minute total", "a total of
#: 460 minutes", "460 minutes in total", "460 minutes of measured sleep"), looked for only in
#: a sentence about measured sleep.
_STAGE_TOTAL = re.compile(
    r"(?<![\d.])(\d{2,4})[- ]minute total\b"
    r"|\btotal of (?:about |around |roughly )?(\d{2,4}) min(?:ute)?s?\b"
    r"|(?<![\d.])(\d{2,4}) min(?:ute)?s? (?:in )?total\b"
    r"|(?<![\d.])(\d{2,4}) min(?:ute)?s? of measured sleep\b",
    re.IGNORECASE,
)
_MEASURED_SLEEP = re.compile(
    r"\bmeasured sleep\b|\bdeep\s*\+\s*light\s*\+\s*REM\s*\+\s*awake\b", re.IGNORECASE
)
_STAGE_MINUTES: Final = ("deepSleepMin", "lightSleepMin", "remSleepMin", "awakeSleepMin")
#: Four stages each rounded to the minute sum to within two minutes of their seconds' total.
STAGE_TOTAL_TOLERANCE_MIN: Final = 2
_READINESS = re.compile(r"\breadiness\b", re.IGNORECASE)
_SIX_WEEKS = re.compile(r"\b(?:six|6)[- ]weeks?\b", re.IGNORECASE)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")
#: Batch 318's call says why in a sentence opening "Because" and what would move it in one
#: opening "This would change it:" (TODAYS_CALL_INSTRUCTION); "Tonight:" may be left out.
#: Batch 407: a sentence may end in a closing quote or bracket (his quoted note, '… in
#: the legs."'), so the full stop need not sit straight before the space.
CALL_OPENINGS: Final = ("Because", "This would change it:")
_OPENING_PATTERNS: Final = tuple(
    re.compile(
        r"(?:^|[.!?][\"'\u201d\u2019)\]]*\s+)(?:[-*+>]\s+)?"
        + r"\s+".join(re.escape(word) for word in opening.split())
        + r"(?!\w)",
        re.MULTILINE,
    )
    for opening in CALL_OPENINGS
)


#: Batch 386: where a sentence's clauses break, for the call's "Because…" sentence.
_CLAUSE_BREAK = re.compile(r"\s*(?:[,;:]|[–—]|\s-\s)\s*")
#: A segment that opens with one of these continues the clause before it (a participle, a
#: preposition, a relative, a list item); it is not a new main clause.
_DEPENDENT_OPENERS: Final = frozenset(
    {
        "with", "without", "and", "or", "plus", "including", "which", "while", "as",
        "although", "though", "since", "because", "given", "so", "but", "not", "nor",
        "like", "than", "if", "when", "where", "after", "before", "once", "until",
        "confirmed", "leaving", "showing", "meaning", "making", "being", "having",
        "against", "from", "to", "of", "in", "on", "at", "by", "for", "per",
    }
)  # fmt: skip
#: A finite verb, as a coach writes one in a call: an auxiliary, a contraction, or the verb
#: of "the ride stands as planned". Not a parser: a sentence whose only main verb is outside
#: this list is flagged, and one repair call (kept only when it passes) mends it.
_FINITE_VERB = re.compile(
    r"\b(?:is|are|was|were|am|be|been|has|have|had|do|does|did|will|would|can|could|should|"
    r"may|might|must|isn't|aren't|wasn't|weren't|doesn't|don't|won't|can't|"
    r"stands?|goes|go|holds?|stays?|means?|needs?|counts?|reads?|makes?|looks?|sits?|"
    r"remains?|fits?|works?|keeps?|lets?|leaves?|turns?|comes?|gets?|gives?|takes?|calls?|"
    r"says?|tells?|shows?|suggests?|points?|moves?|lifts?|drops?|lands?|rates?|reflects?|"
    r"matters?|helps?|allows?|asks?|favours?|supports?|carries|carry|runs?|ride|rides|"
    r"swap|swaps|ease|eases|skip|skips|drop|move|hold|keep|stay|go|take|do|"
    # Batch 407: "the hard intervals become an easy spin" (15 Dec) is a whole sentence, and
    # "Because you said you felt flat" ends its clause at "said": the common past tenses
    # that are not "-ed", less those that are also nouns ("a set", "the fatigue left").
    r"become|becomes|became|said|felt|told|wrote|slept|kept|got|rode|ran|made|took|gave|"
    r"came|went|held|sat|stood|fell|rose|woke|meant|found|saw|thought|knew|began|lost|"
    r"spent|brought)\b"
    r"|\b\w{3,}ed\b"
    r"|\b(?:it|that|there|what|here|who|he|she|this|everything|nothing|one)['’]s\b"
    r"|\b\w+['’](?:re|ve|ll|d)\b",
    re.IGNORECASE,
)


#: Batch 407: a word before his check-in word that changes it: "well below Meh", "around a
#: Meh", "about Meh". His word is quoted as he chose it.
_CHECKIN_QUALIFIER: Final = (
    r"(?i:(?:(?:well|just|a bit|a little|a touch|slightly|somewhat|one notch)\s+)?"
    r"(?:below|above|under|over|around|about|near|beneath|short of|close to|better than|"
    r"worse than))\s+(?i:an?\s+)?[\"']?"
)
#: Batch 407: a sentence saying readings sit inside his usual (one brief: "both comfortably
#: within what your recent nights look like", of a reading just above its range).
_RANGE_CLAIM: Final = re.compile(
    r"\b(?:within|inside)\b[^.!?\n]{0,40}?\b(?:usual|normal|typical|recent nights)\b"
    # "Nothing in your HRV, resting heart rate, sleep or training load is out of the
    # ordinary" says the same of the measures it names.
    r"|\bnothing\b[^.!?\n]{0,80}?\b(?:out of the ordinary|unusual|outside (?:your |his )?"
    r"(?:usual|normal))",
    re.IGNORECASE,
)
#: Batch 407: a claim about all his readings at once ("your numbers are all within your usual
#: range"), which covers every row of the metrics list.
_RANGE_BLANKET: Final = re.compile(
    r"\b(?:numbers|readings|figures|signals|everything)\b", re.IGNORECASE
)
#: The measures such a sentence names, as the metrics list holds them. His HRV is left out:
#: a sentence can mean last night's reading or his 7-day average, which have different usuals.
_RANGE_MEASURES: Final = (
    (r"\bresting heart rate\b", "resting_heart_rate_bpm", "resting heart rate"),
    (r"\bage-adjusted sleep score\b", "age_adjusted_sleep_score", "age-adjusted sleep score"),
    # "sleep" alone is his sleep score inside a claim, never his sleep window or stages.
    (
        r"(?<!adjusted )\bsleep\b(?!\s+(?:window|stress|onset|stage|stages|period|times?)\b)",
        "sleep_score",
        "sleep score",
    ),
    (r"\bbreathing rate\b|\brespiration\b", "average_respiration", "breathing rate"),
    (r"\bblood oxygen\b|\bSpO2\b", "average_spo2_pct", "blood oxygen"),
    (r"\breadiness\b", "readiness_score", "readiness"),
    (r"\bBody Battery\b", "body_battery_charge", "Body Battery"),
)
_CONTRAST: Final = re.compile(r"[,;]|\s(?:while|but|whereas|though|although)\s", re.IGNORECASE)


def _checkin_labels(packet: Mapping[str, Any]) -> list[str]:
    verdict = _mapping(packet.get("verdict"))
    labels = [verdict.get("subjectiveLabel")]
    entries = packet.get("manualEntries")
    for entry in entries if isinstance(entries, list) else []:
        labels.append(_mapping(entry).get("subjectiveLabel"))
    return sorted({label for label in labels if isinstance(label, str) and label})


def qualified_checkin_words(packet: Mapping[str, Any], markdown: str) -> tuple[str, ...]:
    """Each place his check-in word is given with a word before it that changes it."""

    labels = _checkin_labels(packet)
    if not labels:
        return ()
    pattern = re.compile(
        _CHECKIN_QUALIFIER + "(?:" + "|".join(re.escape(label) for label in labels) + r")\b"
    )
    found = (" ".join(match.group(0).split()) for match in pattern.finditer(_normalise(markdown)))
    return tuple(dict.fromkeys(found))


def _without_metrics_list(markdown: str) -> str:
    span = section_span(markdown, METRICS_HEADING)
    return markdown if span is None else markdown[: span[0]] + markdown[span[2] :]


def range_claims(packet: Mapping[str, Any], markdown: str) -> tuple[tuple[str, str, str], ...]:
    """``(sentence, measure, where it sits)`` for each reading said to be inside his usual
    that the metrics list puts outside his usual range (Batch 407)."""

    found: list[tuple[str, str, str]] = []
    text = _without_metrics_list(markdown)
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        claim = _RANGE_CLAIM.search(sentence)
        if claim is None:
            continue
        before = sentence[: claim.start()]
        breaks = [match.end() for match in _CONTRAST.finditer(before)]
        clause_start = breaks[-1] if breaks else 0
        clause = sentence[clause_start : claim.end()]
        # "both"/"all" reach back to the measures named before them in the sentence.
        if re.search(r"\b(?:both|all|each)\b", clause, re.IGNORECASE):
            clause = sentence[: claim.end()]
        named = [
            (key, label)
            for pattern, key, label in _RANGE_MEASURES
            if re.search(pattern, clause, re.IGNORECASE)
        ]
        if not named and _RANGE_BLANKET.search(clause):
            named = _list_measures(packet)
        for key, label in named:
            position = metric_position(packet, key)
            if position is not None and position != "inside":
                found.append((" ".join(sentence.split()), label, position))
    return tuple(dict.fromkeys(found))


def _list_measures(packet: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Every row of the metrics list as ``(key, label)``, in the list's order (Batch 407)."""

    rows = packet.get("metricsVsBaselines")
    measures: list[tuple[str, str]] = []
    for row in rows if isinstance(rows, list) else []:
        row = _mapping(row)
        key, label = row.get("metricKey"), row.get("label")
        if not isinstance(key, str) or not key:
            continue
        said = label if isinstance(label, str) and label else key
        words = said.split()
        # "Resting heart rate" reads "resting heart rate" mid-sentence; "Body Battery" stays.
        if len(words) > 1 and words[0][1:].islower() and not words[1][:1].isupper():
            said = said[:1].lower() + said[1:]
        measures.append((key, said))
    return measures


def unnamed_swap(packet: Mapping[str, Any], call: str) -> tuple[str, str] | None:
    """``(the hard session's day, the day it moves to)`` when the morning suggests a move the
    call never names, else ``None`` (Batch 407)."""

    swap = _mapping(_mapping(packet.get("verdict")).get("swapSuggestion"))
    move_to = swap.get("moveToWeekday")
    if not swap.get("hardWorkoutId") or not isinstance(move_to, str) or not move_to:
        return None
    if re.search(rf"\b{re.escape(move_to)}\b", call, re.IGNORECASE):
        return None
    return str(swap.get("hardWeekday") or ""), move_to


def because_without_main_clause(call: str) -> str | None:
    """The call's "Because…" sentence when it has no main clause, else ``None`` (Batch 386).

    "Because your HRV and sleep sit inside your usual ranges, with nothing marked off." says
    why and stops: nothing in it says what happens to his session. A whole sentence has,
    after the "Because" clause, a segment that is a clause of its own ("…, the ride stands
    as planned"). The "Because" clause ends at the first segment holding a finite verb (its
    subject can be a list: "Because your HRV, heart rate and sleep all sit …"); the sentence
    is flagged when no later segment opens as a clause and holds a finite verb.
    """

    # Quotes only: the dashes stay, they are where a clause breaks.
    plain = re.sub(r"\*\*|__|`", "", call).replace("’", "'").replace("‘", "'")
    match = _OPENING_PATTERNS[0].search(plain)
    if match is None:
        return None
    start = match.end() - len("Because")
    rest = plain[start:]
    # The sentence ends at the first stop that is followed by a space and a capital or the
    # end; "19.7°C" and "Zone 2." inside a figure never end it.
    end = re.search(r"[.!?](?=\s+[A-Z*>#-]|\s*$)", rest)
    sentence = rest[: end.start() + 1] if end else rest
    segments = [part.strip() for part in _CLAUSE_BREAK.split(sentence.rstrip(".!? ")) if part]
    subordinate_end = next(
        (index for index, segment in enumerate(segments) if _FINITE_VERB.search(segment)),
        len(segments),
    )
    for segment in segments[subordinate_end + 1 :]:
        first = re.match(r"[A-Za-z']+", segment)
        if first is None or first.group(0).lower() in _DEPENDENT_OPENERS:
            continue
        if _FINITE_VERB.search(segment):
            return None
    return " ".join(sentence.split())


@dataclass(frozen=True, slots=True)
class BriefCheck:
    """What the check found: the misses, and the evidence for each."""

    misses: tuple[str, ...]
    call_words: int | None = None
    colour_words: tuple[str, ...] = ()
    unknown_figures: tuple[str, ...] = ()
    statistics_words: tuple[str, ...] = ()
    engine_words: tuple[str, ...] = ()
    missing_openings: tuple[str, ...] = ()
    internal_words: tuple[str, ...] = ()
    incomplete_call_sentence: str | None = None
    stage_age_lines: tuple[str, ...] = ()
    stage_totals: tuple[str, ...] = ()
    checkin_words: tuple[str, ...] = ()
    range_claims: tuple[tuple[str, str, str], ...] = ()
    unnamed_swap: tuple[str, str] | None = None
    details: Mapping[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not self.misses

    def to_packet(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "misses": list(self.misses),
            "callWords": self.call_words,
            "colourWords": list(self.colour_words),
            "unknownFigures": list(self.unknown_figures),
            "statisticsWords": list(self.statistics_words),
            "engineWords": list(self.engine_words),
            "missingOpenings": list(self.missing_openings),
            "internalWords": list(self.internal_words),
            "incompleteCallSentence": self.incomplete_call_sentence,
            "stageAgeLines": list(self.stage_age_lines),
            "stageTotals": list(self.stage_totals),
            "checkinWords": list(self.checkin_words),
            "rangeClaims": [
                {"sentence": sentence, "measure": measure, "position": position}
                for sentence, measure, position in self.range_claims
            ],
            "unnamedSwap": list(self.unnamed_swap) if self.unnamed_swap else None,
        }


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _normalise(text: str) -> str:
    return text.replace("’", "'").replace("‘", "'").replace("—", "-")


def _sections(markdown: str) -> list[tuple[str, str]]:
    """``(heading, body)`` for every heading, in order."""

    matches = list(_HEADING.finditer(markdown))
    sections: list[tuple[str, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        sections.append((match.group("heading").strip(), markdown[match.end() : end]))
    return sections


def _is_call(heading: str) -> bool:
    words = re.findall(r"[a-z0-9']+", _normalise(heading).casefold())
    return " ".join(words).startswith("today's call")


def _numbers(value: Any) -> Iterator[float]:
    if isinstance(value, bool):
        return
    if isinstance(value, int | float):
        yield float(value)
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _numbers(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _numbers(item)


def _held(packet: Mapping[str, Any]) -> set[str]:
    """Every number the packet holds, as it might be quoted: whole, and to one place."""

    held: set[str] = set()
    for number in _numbers(packet):
        held.add(f"{number:.1f}")
        # A figure quoted as a whole number from a fractional reading (46.5: 46 or 47).
        held.add(str(math.floor(number)))
        held.add(str(math.ceil(number)))
    return held


def _quoted(figure: str) -> set[str]:
    value = float(figure)
    return {f"{value:.1f}", str(round(value))} if "." in figure else {str(int(value))}


def _morning_prompt_text() -> str:
    """The morning prompt's own text, for the field names it uses (imported late: the
    morning service imports this module)."""

    from src.services import morning_analysis

    return morning_analysis.SYSTEM_PROMPT


def _stage_age_lines(markdown: str) -> tuple[str, ...]:
    """The lines that set a sleep stage against an age band (Batch 396).

    369.3: in the daily brief a stage is judged against his own usual range only.
    """

    found: list[str] = []
    for line in markdown.splitlines():
        if not _SLEEP_STAGE.search(line):
            continue
        if _AGE_BAND.search(line) or any(
            _FOR_HIS_AGE.search(sentence) and _SLEEP_STAGE.search(sentence)
            for sentence in _SENTENCE_BREAK.split(line)
        ):
            found.append(" ".join(line.split()))
    return tuple(found)


def _stage_total(packet: Mapping[str, Any]) -> int | None:
    """The total the stage percentages are shares of, in minutes (Batch 399).

    The stored ``sleep.measuredSleepMin``; for a morning stored before it, the sum of the
    stage minutes the sleep block holds, which is how it is made.
    """

    sleep = _mapping(packet.get("sleep"))
    total = sleep.get("measuredSleepMin")
    if isinstance(total, int) and not isinstance(total, bool):
        return total if total > 0 else None
    minutes = [
        value
        for value in (sleep.get(key) for key in _STAGE_MINUTES)
        if isinstance(value, int | float) and not isinstance(value, bool)
    ]
    return round(sum(minutes)) if minutes else None


def _stage_totals(packet: Mapping[str, Any], markdown: str) -> tuple[str, ...]:
    """Each total given for the stage percentages that is not theirs: "420 against 460"."""

    total = _stage_total(packet)
    if total is None:
        return ()
    found: list[str] = []
    for line in markdown.splitlines():
        for sentence in _SENTENCE_BREAK.split(line):
            if not _MEASURED_SLEEP.search(sentence):
                continue
            for match in _STAGE_TOTAL.finditer(sentence):
                said = int(next(group for group in match.groups() if group))
                wrong = f"{said} against {total}"
                if abs(said - total) > STAGE_TOTAL_TOLERANCE_MIN and wrong not in found:
                    found.append(wrong)
    return tuple(found)


def _restates_readiness_trend(call: str, packet: Mapping[str, Any]) -> bool:
    """Does the call say the six-week readiness trend itself (Batch 377.1)?

    The app takes out a copy of its own sentence and places it after the call; a sentence
    left in the call that names readiness with six weeks, or with both of the trend's
    figures, is the brief saying it again in its own words.
    """

    trend = _mapping(_mapping(packet.get("verdict")).get("readinessBaselineTrend"))
    if not trend.get("triggered"):
        return False
    figures = {
        str(round(value))
        for value in (trend.get("usualBefore"), trend.get("usualRecent"))
        if isinstance(value, int | float) and not isinstance(value, bool)
    }
    for sentence in _SENTENCE_BREAK.split(" ".join(call.split())):
        if not _READINESS.search(sentence):
            continue
        numbers = set(re.findall(r"\d+", sentence))
        if _SIX_WEEKS.search(sentence) or (len(figures) == 2 and figures <= numbers):
            return True
    return False


def check_brief(packet: Mapping[str, Any], markdown: str) -> BriefCheck:
    """Check one written brief against the stored morning it was written from."""

    misses: list[str] = []
    sections = _sections(markdown)
    call = next((body for heading, body in sections if _is_call(heading)), None)
    # Batch 404: the line naming a holiday as the likely cause is the app's, placed after the
    # repair, so the call is checked as the model wrote it. Batch 405: so is the line on
    # the day's dumbbell session. Batch 406: and the line on his first mornings home.
    # Batch 408: and the line on a hard session that repeats his last one.
    call = (
        strip_dumbbell_line(strip_floor_line(strip_return_line(strip_cause_line(call))))
        if call is not None
        else None
    )
    if not sections or not _is_call(sections[0][0]):
        misses.append(MISS_CALL_NOT_FIRST)

    stored = _mapping(packet.get("todaysCall"))
    headline = str(stored.get("headline") or "")
    # Batch 339: "Easy riding only" shows no reading (Craig, 29 Oct), so none is required.
    reading = (
        "" if stored.get("key") == "easy_riding_only" else str(stored.get("readingWords") or "")
    )
    call_words: int | None = None
    readiness_in_call = False
    missing_openings: tuple[str, ...] = ()
    incomplete_sentence: str | None = None
    swap: tuple[str, str] | None = None
    if call is not None:
        lines = [line.strip() for line in call.strip().splitlines() if line.strip()]
        opening = _normalise(re.sub(r"[*_`>]", "", lines[0])) if lines else ""
        if headline and (
            _normalise(headline) not in opening or (reading and _normalise(reading) not in opening)
        ):
            misses.append(MISS_CALL_OPENING)
        # Batch 396: on a day with no session the app writes the call itself, in words he
        # already reads on Home: the shape asked of the model's call is not asked of it.
        app_written = is_app_call(packet, call)
        # Batch 407: on a morning with tonight's advice the call's "Tonight:" sentence is the
        # app's too, so the call is checked without it, as the model was asked to write it.
        if not app_written:
            call = call_without_tonight(packet, call)
        # Batch 377.1: every word under the call's heading counts, as Mark reads it there.
        call_words = len(re.findall(r"\S+", call))
        readiness_in_call = _restates_readiness_trend(call, packet)
        if not app_written:
            if call_words > CALL_SECTION_MAX_WORDS:
                misses.append(MISS_CALL_TOO_LONG)
            plain_call = _normalise(re.sub(r"\*\*|__|`", "", call))
            missing_openings = tuple(
                opening
                for opening, pattern in zip(CALL_OPENINGS, _OPENING_PATTERNS, strict=True)
                if not pattern.search(plain_call)
            )
            incomplete_sentence = because_without_main_clause(call)
            swap = unnamed_swap(packet, call)
    elif headline:
        misses.append(MISS_CALL_OPENING)

    # The stored headline may itself carry a colour ("Green light"): it is the app's own
    # signed-off words, so it is taken out before looking.
    scrubbed = _normalise(markdown)
    for words in (headline, reading):
        if words:
            scrubbed = scrubbed.replace(_normalise(words), " ")
    colours = tuple(
        sorted(
            {match.group(0) for match in _COLOUR_CASED.finditer(scrubbed)}
            | {match.group(0).lower() for match in _VERDICT.finditer(scrubbed)}
        )
    )
    if colours:
        misses.append(MISS_COLOUR_WORDS)

    held = _held(packet)
    unknown: list[str] = []
    for pattern, unit in ((_HRV, "ms"), (_BPM, "bpm"), (_SCORE, "score")):
        for match in pattern.finditer(markdown):
            figure = match.group(1)
            if not (_quoted(figure) & held):
                label = f"score {figure}" if unit == "score" else f"{figure} {unit}"
                if label not in unknown:
                    unknown.append(label)
    if unknown:
        misses.append(MISS_UNKNOWN_FIGURES)

    statistics = statistics_wording_leaks(markdown)
    if statistics:
        misses.append(MISS_STATISTICS_WORDS)
    if readiness_in_call:
        misses.append(MISS_READINESS_IN_CALL)
    engine = tuple(
        sorted(
            {match.group(0).lower() for match in _ENGINE_WORDS.finditer(scrubbed)}
            | {
                " ".join(match.group(0).lower().split())
                for pattern in (_APP_PHRASES, _BRIEF_WORDS)
                for match in pattern.finditer(scrubbed)
            }
            | {match.group(0) for match in _ABOUT_HIM.finditer(scrubbed)}
        )
    )
    if engine:
        misses.append(MISS_ENGINE_WORDS)
    if missing_openings:
        misses.append(MISS_CALL_SHAPE)
    if incomplete_sentence is not None:
        misses.append(MISS_CALL_SENTENCE)
    # Batch 382: the app's own words. Taken from the text as Mark reads it, less the stored
    # headline and reading, which are the app's own signed-off words.
    internal = internal_words(scrubbed, packet, prompt_text=_morning_prompt_text()).words
    if internal:
        misses.append(MISS_INTERNAL_WORDS)
    stage_age = _stage_age_lines(markdown)
    if stage_age:
        misses.append(MISS_STAGE_AGE_BAND)
    stage_totals = _stage_totals(packet, markdown)
    if stage_totals:
        misses.append(MISS_STAGE_TOTAL)
    checkin = qualified_checkin_words(packet, markdown)
    if checkin:
        misses.append(MISS_CHECKIN_WORD)
    claims = range_claims(packet, markdown)
    if claims:
        misses.append(MISS_RANGE_CLAIM)
    if swap is not None:
        misses.append(MISS_SWAP_UNNAMED)

    return BriefCheck(
        misses=tuple(misses),
        call_words=call_words,
        colour_words=colours,
        unknown_figures=tuple(unknown),
        statistics_words=statistics,
        engine_words=engine,
        missing_openings=missing_openings,
        internal_words=internal,
        incomplete_call_sentence=incomplete_sentence,
        stage_age_lines=stage_age,
        stage_totals=stage_totals,
        checkin_words=checkin,
        range_claims=claims,
        unnamed_swap=swap,
        details={"heading": TODAYS_CALL_HEADING},
    )
