"""A drink, trip or illness said to be past its settle date before that date has come (Batch 428).

The record gives each thing on it a ``settleBy``, a week after its last morning. A brief said
one was past that date too early, with the date in front of it, and drew from it that the
thing could no longer be what was wrong with his numbers.

:func:`settle_date_rule` gives the rule for one record, for ``read_fact_check.apply_rule``. It
takes the claim out, with what the sentence draws from it ("so ...", "which means ..."). Where
the sentence names two things and is right about one, that one keeps its claim and the other
goes; "are past their settle dates" then becomes "is past its settle date", and that is the
only word it ever puts in. It acts only where all of this holds:

* the text says so in the present: "past its settle date", "no longer in its settling window",
  "should have cleared by now". "Your cold has cleared" can be how he feels, so it stays;
* every word of who it is said of is understood, and every drink (or trip, or illness) on
  record has its settle date still to come. With one past and one not, it could mean either.
  A date beside it has to be one the record holds for it: an older drink is not on it;
* nothing makes it a condition, a denial or about another day.

The reverse, said to be settling still when the date has passed, is left alone: his numbers can
be settling after the date, and no stored brief or answer had said it wrongly.

Pure: no database, no model call.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Final

from src.services.drink_day_check import ONE_DATE, day_named
from src.services.read_fact_check import LEAD
from src.services.ride_read_facts import iso_day

#: How a sentence names each thing on record. A trip and a holiday go by the same words.
_NAMES: Final[Mapping[str, str]] = {
    "drink": r"alcohol|drinks?|drinking|wine|beers?",
    "away": r"holidays?|trips?|travel(?:ling)?|journey",
    "illness": r"illness|cold|fever|virus|flu",
}
_ANY_NAME: Final = "|".join(_NAMES.values())
_KINDS: Final[Mapping[str, str]] = {
    "alcohol": "drink",
    "holiday": "away",
    "travel": "away",
    "illness": "illness",
}

_MONTH: Final = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
    r"|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_WEEKDAY: Final = r"(?:(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day)"
_DATE: Final = (
    rf"(?:{_WEEKDAY},?\s+)?(?:the\s+)?\d{{1,2}}(?:st|nd|rd|th)?"
    rf"(?:\s*(?:[-–]|to)\s*\d{{1,2}}(?:st|nd|rd|th)?)?\s+(?:of\s+)?{_MONTH}"
)
_ADVERB: Final = r"(?:\s+(?:now|already|well|just|long|comfortably|safely|by\s+now))*"

#: One thing in the list a claim is made of, every word of it known: "the first alcohol night
#: (4 June)", "your head cold". "The earlier trip" is not, since the record may not hold it.
_ITEM: Final = re.compile(
    r"(?:(?:the|your|that|this|those|these)\s+)?"
    r"(?:(?:first|second|last|latest|recent|most\s+recent|two|head|recorded|logged"
    rf"|{_WEEKDAY}(?:['’]s)?|{_DATE})\s+)*"
    rf"(?P<name>{_ANY_NAME})"
    r"(?P<noun>(?:\s+(?:nights?|evenings?|units?|days?|home|disruptions?))*)"
    r"(?:\s+(?:you\s+(?:had|reported|logged)|on\s+record))?"
    rf"(?:\s+(?:on|from|of)\s+(?:{_DATE}|{_WEEKDAY}))?"
    r"(?:\s*\([^()\n]*\))?",
    re.IGNORECASE,
)
#: A noun that takes "are". Not any "s": an illness and a virus are one thing.
_SEVERAL: Final = re.compile(
    r"\b(?:drinks|beers|holidays|trips|nights|evenings|units|days|disruptions)\Z", re.IGNORECASE
)
#: Between two things in a list, never inside brackets.
_BETWEEN: Final = re.compile(r"(?:\s*,\s+(?:and\s+)?|\s+and\s+)(?![^()]*\))", re.IGNORECASE)

_SETTLED: Final = (
    rf"(?:past|beyond|outside|out\s+of|no\s+longer\s+(?:in|inside|within)){_ADVERB}\s+"
    r"(?:its|their|the)\s+(?:own\s+)?(?:settl(?:e|ing)(?:[- ]by)?)\s+"
    r"(?:date|window|period|point|time)(?P<plural>s?)\b"
)
_PAST_IT: Final = rf"(?:is|are){_ADVERB}\s+{_SETTLED}"
#: Not "passed" or "behind you": a trip is that as soon as he is home.
_SHOULD_HAVE: Final = (
    rf"should{_ADVERB}\s+have{_ADVERB}\s+(?:cleared|settled|faded|worn\s+off|washed\s+out"
    r"|run\s+(?:its|their)\s+course|worked\s+(?:its|their)\s+way\s+(?:out|through))"
    r"|should\s+(?:now|already|by\s+now)\s+be\s+(?:clear|settled)"
    r"|should\s+be\s+(?:clear|settled)\s+by\s+now"
)
_CLAIM: Final = re.compile(
    rf"\s+(?:{_PAST_IT}|{_SHOULD_HAVE})(?:\s+(?:now|already|too|today|by\s+now))*"
    rf"(?:\s*\({_DATE}\))?(?=\s*(?:[,;.!?]|[–—]|\s-\s|\Z)|\s+(?P<on>and\s+(?:no\s+longer"
    r"|(?:should|can|could|do|does|wo|are|is)(?:not|n['’]t)?)\b))",
    re.IGNORECASE,
)
#: Said beside the name: "the drinks (now past their settle date)", "..., now past it, ...".
_ASIDE: Final = re.compile(
    rf"\s*(?P<open>[,(])\s*(?:(?:which|that)\s+(?:is|are)\s+)?(?:(?:now|already|well)\s+)*{_SETTLED}"
    r"(?:\s+(?:now|already))?(?P<close>\s*[,)]|(?=\s*(?:[.;!?]|\Z)))",
    re.IGNORECASE,
)
#: Said of him: "you're now past the settle date for the drinks".
_FOR_IT: Final = re.compile(
    rf"(?:you|it)(?:['’](?:re|s)|\s+(?:are|is)){_ADVERB}\s+past\s+the\s+settl(?:e|ing)"
    r"(?:[- ]by)?\s+date\s+for\s+(?P<of>[^,;.!?–—]+?)(?:\s+now)?(?=\s*(?:[,;.!?–—]|\Z))",
    re.IGNORECASE,
)

#: Where the clause that makes the claim can start: for certain, and only after a whole clause.
_HARD_START: Final = re.compile(
    r"[;:.!?]\s+|\s+[–—-]\s+|\s*—\s*|,\s+(?:but|so|while|though|although)\s+", re.IGNORECASE
)
_SOFT_START: Final = re.compile(r",\s+(?:and\s+)?|\s+and\s+", re.IGNORECASE)
_A_VERB: Final = re.compile(
    r"\b(?:is|are|was|were|has|have|had|came|looks?|sits?|stayed|reads?)\b|['’](?:s|re)\s",
    re.IGNORECASE,
)
_ON_A_CONDITION: Final = re.compile(
    r"\b(?:if|whether|unless|once|when|until|till|assuming|provided)\b", re.IGNORECASE
)
#: Nothing is claimed, or it is another day's.
_NOT_CLAIMED: Final = re.compile(
    r"\b(?:if|whether|unless|once|when|until|till|before|by|not|never|nearly|almost|assuming"
    rf"|provided|tomorrow|yesterday|next|neither|both|all|{_WEEKDAY})\b|n['’]t\b",
    re.IGNORECASE,
)
#: Straight after it: what the sentence draws from the claim, which goes with it.
_DRAWN: Final = re.compile(
    r"\A\s*(?:(?:,|[–—]|;|-\s)\s*(?:so|which|meaning|hence|therefore|that\s+means|leaving)\b"
    r"|and\s)",
    re.IGNORECASE,
)
_DRAWN_TO: Final = re.compile(r"\s*[;–—]|\s-\s|,\s+but\s", re.IGNORECASE)
#: The join left at the end of what stood before a claim.
_JOIN: Final = re.compile(
    r"(?:\s*[,;:–—]|\s+-)?\s*(?:\b(?:but|so|while|though|although|and)\s+)?\Z", re.IGNORECASE
)
#: Straight after it: a new clause that stands by itself.
_NEW_CLAUSE: Final = re.compile(
    r"\A(?:\s*[;–—]\s*|\s+-\s+|,\s+(?:and|but|though|although|while|yet)\s+)", re.IGNORECASE
)
_LEANS: Final = re.compile(
    r"\b(?:it|they|them|that|this|these|those|both|neither|either|which)\b", re.IGNORECASE
)


@dataclass(frozen=True, slots=True)
class _OnRecord:
    """What is on record by kind: the days each thing covers, and which are past or early."""

    as_of: date
    spans: Mapping[str, tuple[tuple[date, date], ...]]
    early: frozenset[str]
    past: frozenset[str]

    def kind(self, item: str) -> str | None:
        """What one item names, where the record holds it; ``None`` when that is not sure."""

        match = _ITEM.fullmatch(item.strip())
        if match is None:
            return None
        named = match["name"].lower()
        kind = next(k for k, names in _NAMES.items() if re.fullmatch(names, named))
        days = [day_named(part, self.as_of) for part in ONE_DATE.finditer(item)]
        spans = self.spans.get(kind, ())
        if not all(
            day is not None and any(first <= day <= last for first, last in spans) for day in days
        ):
            return None
        return kind if kind in self.early or kind in self.past else None


def settle_date_rule(record: Any) -> Callable[[str], str | None] | None:
    """The rule for one ``recordedDisruptions``; ``None`` when nothing on it is still settling."""

    known = _on_record(record)
    if known is None or not known.early:
        return None

    def rule(said: str) -> str | None:
        lead = LEAD.match(said)
        opening = lead.group() if lead is not None else ""
        body = said[len(opening) :]
        now = _checked(body, known)
        if now is None:
            return None
        # A bold mark or a bracket cut in half is worse than the claim.
        if now == body or now.count("**") % 2 or now.count("(") != now.count(")"):
            return said
        return f"{opening}{now}"

    return rule


def _on_record(record: Any) -> _OnRecord | None:
    record = record if isinstance(record, Mapping) else {}
    as_of, items = iso_day(record.get("asOf")), record.get("items")
    if as_of is None:
        return None
    spans: dict[str, list[tuple[date, date]]] = {}
    settle: dict[str, list[date]] = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, Mapping) or item.get("reason") not in _KINDS:
            continue
        first, last = iso_day(item.get("firstMorning")), iso_day(item.get("lastMorning"))
        by = iso_day(item.get("settleBy"))
        if first is None or last is None or by is None:
            return None
        began = iso_day(item.get("startDate")) or first - timedelta(days=1)
        kind = _KINDS[str(item["reason"])]
        spans.setdefault(kind, []).append((min(began, first), last))
        settle.setdefault(kind, []).append(by)
    return _OnRecord(
        as_of=as_of,
        spans={kind: tuple(days) for kind, days in spans.items()},
        early=frozenset(kind for kind, days in settle.items() if min(days) > as_of),
        past=frozenset(kind for kind, days in settle.items() if max(days) < as_of),
    )


def _checked(body: str, known: _OnRecord) -> str | None:
    for claim in _CLAIM.finditer(body):
        if (found := _said_of(body[: claim.start()])) is None:
            continue
        start, items = found
        kinds = [known.kind(item) for item in items]
        if None in kinds or not known.early.intersection(kinds):
            continue
        right = [item for item, kind in zip(items, kinds, strict=True) if kind in known.past]
        if not right:
            return _without(body, start, claim.end())
        return _less(body, start, right, claim)
    for claim in _FOR_IT.finditer(body):
        start = max((m.end() for m in _HARD_START.finditer(body, 0, claim.start())), default=0)
        if start == claim.start() and known.kind(claim["of"]) in known.early:
            return _without(body, start, claim.end())
    for claim in _ASIDE.finditer(body):
        if (claim["open"] == "(") != (claim["close"].strip() == ")"):
            continue
        before = body[: claim.start()]
        if _last_named(before, known) in known.early:
            return f"{before}{body[claim.end() :]}"
    return body


def _said_of(before: str) -> tuple[int, list[str]] | None:
    """Where the claim's clause starts and the things it is made of, when all are understood."""

    hard = max((mark.end() for mark in _HARD_START.finditer(before)), default=0)
    soft = [mark.end() for mark in _SOFT_START.finditer(before, hard)]
    for start in (hard, *soft):
        if start != hard and not _A_VERB.search(before[hard:start]):
            continue
        items = _BETWEEN.split(before[start:])
        if all(_ITEM.fullmatch(item) for item in items):
            if _ON_A_CONDITION.search(before[:start]) or _NOT_CLAIMED.search(before[hard:start]):
                return None
            return start, items
    return None


def _last_named(before: str, known: _OnRecord) -> str | None:
    """The one thing named straight before an aside; ``None`` for a list, or a condition."""

    hard = max((mark.end() for mark in _HARD_START.finditer(before)), default=0)
    clause = before[hard:]
    for mark in re.finditer(r"(?<!\S)\S", clause):
        if _ITEM.fullmatch(clause[mark.start() :]) is None:
            continue
        leads = clause[: mark.start()]
        if re.search(r"(?:,|\band)\s*\Z", leads, re.IGNORECASE) or _NOT_CLAIMED.search(leads):
            return None
        return known.kind(clause[mark.start() :])
    return None


def _without(body: str, start: int, end: int) -> str | None:
    """The sentence less the whole claim, and less what it draws from it."""

    full_stop = body[len(body.rstrip(".!?")) :]
    before = _JOIN.sub("", body[:start])
    # "Worth noting: ..." says nothing by itself.
    if not _A_VERB.search(before):
        before = ""
    after = _less_drawn(body[end:].rstrip(".!?"))
    if after:
        new = _NEW_CLAUSE.match(after)
        if new is None:
            return body
        rest = after[new.end() :]
        # "..., but they ..." has lost what "they" were.
        if not rest or _LEANS.match(rest):
            after = ""
        elif not before:
            return f"{rest[0].upper()}{rest[1:]}{full_stop}"
    if not before:
        return None
    return f"{before}{after}{'' if before[-1] in '.!?' and not after else full_stop}"


def _less_drawn(after: str) -> str:
    """What follows a claim, without what the sentence draws from it."""

    if not _DRAWN.match(after):
        return after
    stop = _DRAWN_TO.search(after, 2)
    return after[stop.start() :] if stop is not None else ""


def _less(body: str, start: int, right: list[str], claim: re.Match[str]) -> str:
    """The sentence with the claim made only of the things it is right about."""

    full_stop = body[len(body.rstrip(".!?")) :]
    after = _less_drawn(body[claim.end() :].rstrip(".!?"))
    if _LEANS.search(after):
        return body
    said = claim.group()
    if len(right) == 1 and not _SEVERAL.search(_head(right[0])):
        said = _made_one(said, claim)
    of = ", ".join(right[:-1]) + " and " + right[-1] if len(right) > 1 else right[0]
    if body[start].isupper():
        of = of[0].upper() + of[1:]
    return f"{body[:start]}{of}{said}{after}{full_stop}"


def _head(item: str) -> str:
    """The noun an item's verb agrees with: "nights" of "alcohol nights (4 and 15 June)"."""

    match = _ITEM.fullmatch(item)
    return f"{match['name']}{match['noun']}" if match is not None else item


def _made_one(said: str, claim: re.Match[str]) -> str:
    """ "are past their settle dates", said of one thing."""

    said = re.sub(r"\bare\b", "is", said, count=1, flags=re.IGNORECASE)
    said = re.sub(r"\btheir\b", "its", said, count=1, flags=re.IGNORECASE)
    if claim["plural"]:
        said = re.sub(r"\b(date|window|period|point|time)s\b", r"\1", said, count=1)
    return said
