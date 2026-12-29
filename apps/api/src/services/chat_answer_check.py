"""What the app checks in a coach answer before Mark reads it (Batch 416).

Two faults the reviewer found can be seen from the words alone, against what the app holds:

* **an answer that ends on a promise.** An answer may look things up twice. Some used both
  goes, wanted a third, and closed on what they would check next, the question unanswered. He
  reads one reply, so nothing after it was ever going to come;
* **an all clear that isn't.** The morning's signals were called all clear when the app's own
  record had some of them outside his usual range. The call was clear; the readings were not.

A third costs him the answer today: a word he must never be shown (``brief_chat``'s list) has
the whole answer refused. It is sent back first, and a second answer with one is not used.

A fault sends the answer back once, with what was wrong, and the second answer is used only
if it passes (``anthropic_text.generate_anthropic_text_with_tools``). Nothing here writes a
word to Mark, moves the call or reads the database.

It errs towards saying nothing. A claim about another day, a claim with a condition on it
("if your readings are clear tomorrow"), a claim the answer goes on to qualify by naming the
reading, and the app's own "Nothing is far enough from your usual to change today" are all
left alone.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from src.services.brief_check import range_claims
from src.services.chat_this_morning import OffReading, ThisMorning

FAULT_WORDS: Final = "refused_words"
FAULT_UNFINISHED: Final = "unfinished"
FAULT_ALL_CLEAR: Final = "all_clear"

#: What the coach is told when its answer holds a word that would have it refused.
WORDS_NOTE: Final = (
    "This is the app, not Mark, and he has not seen your reply. It uses {words}, which he "
    "must never be shown. Write the whole reply again in plain words without it, keeping its "
    "answer and any change you offered him, marker included. Your next reply is the only one "
    "he will see."
)

#: What the coach is told when its answer ends on a lookup it cannot make.
UNFINISHED_NOTE: Final = (
    "This is the app, not Mark, and he has not seen your reply. It ends on something you are "
    "going to look up, and there are no lookups left for this question, so nothing would "
    "follow it. Write the whole reply again: answer his question in the first sentence from "
    "what you already have, say in a few words what you could not check, and do not say you "
    "will look anything up. Your next reply is the only one he will see."
)

#: What the coach is told when it calls the morning's readings clear and they are not.
ALL_CLEAR_NOTE: Final = (
    "This is the app, not Mark, and he has not seen your reply. It says his readings are "
    "clear or in their usual range, and these of this morning's are not:\n{readings}\n"
    "Write the whole reply again with the same answer, today's call as it stands and any "
    "change you offered him, marker included, but name what sits outside his usual range and "
    "which way in place of calling it clear. If what you said was about another day, send "
    "the same reply again. Your next reply is the only one he will see."
)

_SENTENCES: Final = re.compile(r"(?<=[.!?])\s+|\n+")

# -- an answer that ends on a promise --------------------------------------------------------

_WILL: Final = r"(?:I['’]ll|I will|I['’]m going to|I am going to|let me)"
_LOOKUP: Final = re.compile(
    rf"\b{_WILL}\s+(?:(?:just|now|first|also|then|quickly)\s+)*"
    r"(?:check(?! in\b)|pull|look(?! (?:forward|out)\b)|fetch|dig|go (?:and|back|through)"
    r"|compare|search|see(?! you\b))\b",
    re.IGNORECASE,
)
#: The lookup waits on him, or on a later day: an offer, not an answer left unfinished.
_WAITS_BEFORE: Final = re.compile(
    r"\b(?:if|once|when|whenever|unless|after)\b|\b(?:tell|ask|send|give) me\b|\bsay the word\b",
    re.IGNORECASE,
)
_WAITS_AFTER: Final = re.compile(
    r"\b(?:if|once|when|whenever|after|as soon as)\b|\btomorrow\b"
    r"|\bnext (?:time|week|month|morning)\b",
    re.IGNORECASE,
)
#: "I'll check if your HRV dips": the "if" of a question, not of a condition.
_WHETHER: Final = re.compile(r"\s*(?:if|whether|when|how)\b", re.IGNORECASE)
#: "I'll pass that on to Craig", with nothing sent yet.
_PASS_ON_PROMISE: Final = re.compile(
    rf"\b{_WILL}\s+(?:(?:just|now|also|then)\s+)*"
    r"(?:pass|flag|send|raise|report|put|take|get)\b[^.!?\n]{0,90}?"
    r"\b(?:to|with) (?P<who>Craig|him)\b",
    re.IGNORECASE,
)

# -- an all clear that isn't -----------------------------------------------------------------

#: The side of his usual range that counts against him, for each of the morning's readings
#: that says how recovered he is. Yesterday's Body Battery drain is load, not recovery.
_WORSE: Final[Mapping[str, str]] = {
    "age_adjusted_sleep_score": "below",
    "sleep_score": "below",
    "hrv_7_day_avg_ms": "below",
    "resting_heart_rate_bpm": "above",
    "readiness_score": "below",
    "average_respiration": "above",
    "average_spo2_pct": "below",
    "body_battery_charge": "below",
    "rem_sleep_pct": "below",
}
#: How each reading is named in a sentence to him.
_NAMED: Final[Mapping[str, re.Pattern[str]]] = {
    key: re.compile(pattern, re.IGNORECASE)
    for key, pattern in {
        "age_adjusted_sleep_score": r"\bsleep\b|\bslept\b",
        "sleep_score": r"\bsleep\b|\bslept\b",
        "hrv_7_day_avg_ms": r"\bHRV\b",
        "resting_heart_rate_bpm": r"\bresting (?:heart rate|HR|pulse)\b",
        "readiness_score": r"\breadiness\b",
        "average_respiration": r"\bbreathing\b|\brespiration\b",
        "average_spo2_pct": r"\bblood oxygen\b|\bSpO2\b|\bPulse Ox\b",
        "body_battery_charge": r"\bBody Battery\b",
        "body_battery_drain": r"\bBody Battery\b|\bdrain\b",
        "rem_sleep_pct": r"\bREM\b",
    }.items()
}
_READINGS: Final = (
    r"(?:signals?|readings?|numbers|markers?|metrics?|figures|vitals|everything(?: else)?)"
)
#: "good" only where it ends what is said of them: "a good idea" is not about a reading.
_FINE: Final = (
    r"(?:(?:all[- ]clear|clear|normal|fine|healthy|solid|in order|in range)\b|strong\b(?! enough)"
    r"|good\b(?=\s*(?:[,.;:!?()]|[-–—]|$|(?:today|this|overall|too|again|now|and|so|but)\b))"
    r"|where (?:they|it|you)\b[^.!?\n]{0,20}\bbe\b)"
)
#: "Your recovery signals are all clear", "everything else looks normal".
_ALL_CLEAR: Final = re.compile(
    rf"\b{_READINGS}\b[^.!?;–—\n]{{0,60}}?"
    r"(?:\b(?:is|are|look|looks|looking|read|reads|sit|sits|come back|came back)\b|['’](?:s|re)\b)"
    rf"[^.!?;–—\n]{{0,30}}?\b{_FINE}",
    re.IGNORECASE,
)
#: "HRV, resting heart rate and sleep all normal": the measures it names are the claim.
_NAMED_CLEAR: Final = re.compile(rf"\b(?:all|both)\s+(?:look\w*\s+|read\w*\s+)?{_FINE}", re.I)
#: "Nothing is off", but not "nothing is far enough from your usual to change today".
_NOTHING_OFF: Final = re.compile(
    r"\bnothing(?:['’]s| is| looks| reads| sits)?(?: at all)? "
    r"(?:off|out of (?:range|line)|outside|unusual|abnormal)\b"
    r"|\b(?:no|none of (?:your|the|these)) (?:readings?|signals?|numbers|markers?|metrics?)\b"
    r"[^.!?\n]{0,40}\b(?:off|outside|out of range|unusual)\b",
    re.IGNORECASE,
)
#: Before the claim: not claimed, or claimed only on a condition.
_NOT_CLAIMED: Final = re.compile(
    r"\b(?:not|never|hardly|nor|without|rather than|than)\b|n['’]t\b"
    r"|\b(?:if|once|when|whenever|until|unless|whether|while|provided|assuming|as long as)\b",
    re.IGNORECASE,
)
#: Where a condition or a "not" stops reaching.
_CLAUSE_BREAK: Final = re.compile(r"[;:]|,\s+(?:but|so|though|and yet)\b|\bbut\b", re.IGNORECASE)
#: Where the measures a claim names begin: "sleep is a little off, with HRV and readiness
#: both normal" says nothing good of his sleep.
_NEW_SUBJECT: Final = re.compile(
    r"[;:()]|\s[-–—]\s|—|,\s+(?:but|so|though|with|while|whereas|and yet)\b|\bbut\b", re.IGNORECASE
)
_THIS_MORNING: Final = re.compile(
    r"\btoday\b|\bthis morning\b|\blast night\b|\bovernight\b|\bright now\b|\bcurrent(?:ly)?\b",
    re.IGNORECASE,
)
_MONTHS: Final = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_ANOTHER_DAY: Final = re.compile(
    r"\byesterday\b|\btomorrow\b|\b(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day\b"
    rf"|\b\d{{1,2}}(?:st|nd|rd|th)? {_MONTHS}\b|\b{_MONTHS} \d{{1,2}}\b"
    r"|\b(?:last|that|those|these|each|every|most|both|previous|earlier|past|next)\b"
    r"[^.!?\n]{0,20}\b(?:day|morning|night|week|month|block|ride|session|read)s?\b"
    r"|\b(?:days|mornings|nights|weeks|months)\b|\bthis (?:week|month|block|year)\b"
    r"|\b(?:across|since|throughout|over the|back then|at the time)\b",
    re.IGNORECASE,
)
_PAST: Final = re.compile(r"\b(?:was|were|had been)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class AnswerFault:
    """One fault, and what the coach is told so that it can put it right."""

    kind: str
    note: str


def words_fault(refused: Sequence[str]) -> AnswerFault | None:
    """The fault of an answer that holds words he must never be shown, or ``None``."""

    if not refused:
        return None
    named = " and ".join(f'"{word}"' for word in refused)
    return AnswerFault(FAULT_WORDS, WORDS_NOTE.format(words=named))


def answer_fault(answer: str, this_morning: ThisMorning | None) -> AnswerFault | None:
    """The first fault in what he would read of an answer, or ``None``."""

    if ends_on_a_lookup(answer):
        return AnswerFault(FAULT_UNFINISHED, UNFINISHED_NOTE)
    wrong = readings_wrongly_cleared(answer, this_morning)
    if wrong:
        readings = "\n".join(f"- {reading.line}" for reading in wrong)
        return AnswerFault(FAULT_ALL_CLEAR, ALL_CLEAR_NOTE.format(readings=readings))
    return None


def ends_on_a_lookup(answer: str) -> bool:
    """Does the reply close on something the coach is about to look up?"""

    said = _sentences(answer)
    if not said:
        return False
    last = said[-1]
    promise = _LOOKUP.search(last)
    if promise is None:
        return False
    return not (_WAITS_BEFORE.search(last[: promise.start()]) or _waits(last[promise.end() :]))


def promises_a_pass_on(answer: str) -> bool:
    """Does the reply say the coach is about to pass something to Craig?

    "him" counts only in a reply that names Craig, whose nearest reading it then is.
    """

    promise = _PASS_ON_PROMISE.search(answer)
    if promise is None:
        return False
    if _WAITS_BEFORE.search(_clause_before(answer, promise.start())):
        return False
    if _waits(_SENTENCES.split(answer[promise.end() :])[0]):
        return False
    return promise["who"].lower() == "craig" or re.search(r"\bCraig\b", answer) is not None


def readings_wrongly_cleared(
    answer: str, this_morning: ThisMorning | None
) -> tuple[OffReading, ...]:
    """The readings outside his usual range that the reply says, or implies, are fine.

    Three ways of saying it, each held to what it says:

    * "inside your usual range" is exact, so any reading outside the range contradicts it;
    * "HRV and readiness are both normal" is held to the measures it names, and
    * "your signals are all clear" to every reading the reply does not mention,

    and the last two only where a reading sits clearly on the wrong side for him.
    """

    if this_morning is None or not this_morning.off:
        return ()
    by_key = {reading.key: reading for reading in this_morning.off}
    clearly = [
        reading for reading in this_morning.off if reading.position == _WORSE.get(reading.key)
    ]
    wrong: dict[str, OffReading] = {}
    for sentence, label, _ in range_claims(this_morning.packet, answer):
        if _about_this_morning(sentence) and not _in_the_past(sentence, sentence):
            for reading in this_morning.off:
                if reading.label.lower() == label.lower() or _names(reading.key, label):
                    wrong[reading.key] = reading
    for sentence in _sentences(answer):
        if not _about_this_morning(sentence):
            continue
        for claim in _claims(sentence):
            named = [key for key in by_key if _names(key, claim)]
            if named:
                wrong.update({r.key: r for r in clearly if r.key in named})
            elif _speaks_of_all(claim):
                wrong.update({r.key: r for r in clearly if not _names(r.key, answer)})
    return tuple(reading for reading in this_morning.off if reading.key in wrong)


def _waits(rest: str) -> bool:
    """Does what follows a promise put it off: on him, or to a later day?"""

    whether = _WHETHER.match(rest)
    return _WAITS_AFTER.search(rest[whether.end() :] if whether else rest) is not None


def _claims(sentence: str) -> Sequence[str]:
    """The clauses of a sentence that call something clear, normal or not off."""

    found: list[str] = []
    for pattern in (_ALL_CLEAR, _NAMED_CLEAR, _NOTHING_OFF):
        for match in pattern.finditer(sentence):
            before = _clause_before(sentence, match.start())
            if _NOT_CLAIMED.search(before) or _NOT_CLAIMED.search(match.group()):
                continue
            starts = [mark.end() for mark in _NEW_SUBJECT.finditer(before)]
            claim = (before[starts[-1] :] if starts else before) + match.group()
            # "Both normal" has its verb in front of it; the others hold their own.
            if _in_the_past(sentence, claim if pattern is _NAMED_CLEAR else match.group()):
                continue
            found.append(claim)
    return found


def _speaks_of_all(claim: str) -> bool:
    """A claim about his readings as a whole, not about the call or one measure."""

    return re.search(rf"\b{_READINGS}\b|\bnothing\b|\bnone\b", claim, re.IGNORECASE) is not None


def _names(key: str, words: str) -> bool:
    pattern = _NAMED.get(key)
    return pattern is not None and pattern.search(words) is not None


def _about_this_morning(sentence: str) -> bool:
    return _THIS_MORNING.search(sentence) is not None or _ANOTHER_DAY.search(sentence) is None


def _in_the_past(sentence: str, claim: str) -> bool:
    """A claim in the past tense, unless its sentence says it is about last night or today."""

    return _PAST.search(claim) is not None and _THIS_MORNING.search(sentence) is None


def _clause_before(text: str, end: int) -> str:
    """The words before ``end`` in the same clause of the same sentence."""

    sentence = _SENTENCES.split(text[:end])[-1]
    breaks = [match.end() for match in _CLAUSE_BREAK.finditer(sentence)]
    return sentence[breaks[-1] :] if breaks else sentence


def _sentences(text: str) -> list[str]:
    return [part for part in _SENTENCES.split(text.strip()) if part.strip()]
