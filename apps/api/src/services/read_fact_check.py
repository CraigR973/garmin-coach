"""A finished read after exercise, held against the facts it was written from (Batch 417).

The model was given the right fact and wrote another: the week's HRV as the morning's, a
reading inside his usual range as a reason to ease, the power he held as the low end of his
peaks. Or it was left to work something out, and got it wrong: whether a refuel window had
passed, how many nights were left before the next hard ride. Batch 417 gives it the sums
already done; this is what stands behind that.

:func:`check_read_facts` runs on the read just before it is stored. It writes no sentence of
its own. It only

* gives the week's HRV the name the app already has for it;
* takes out of a list of reasons a reading that sits inside his usual range, or a claim about
  the refuel window or the nights left that the facts say is not so;
* puts the lowest peak at the low end of a range of peaks;
* takes out a claim that he took an offer of the morning's he left, and one that puts a dip in
  his HRV down to something that came after it began (Batch 421);
* takes out a claim that a session is still to do when the app cannot know (Batch 422).

A wrong correction is worse than a missed one, so every rule needs the fact itself, matches
the figure, and leaves alone whatever it is not sure of. A claim it could not take out
cleanly stays, and is recorded with ``now`` as ``None``.

Pure: no database, no model call.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

import structlog

from src.services.plain_words_repair import SENTENCE
from src.services.ride_read_facts import (
    INSIDE,
    OUTSIDE,
    WorkGroup,
    came_after,
    iso_day,
    work_groups,
)
from src.services.session_clock import STATUS_NOT_KNOWN, minutes_since_end
from src.services.workout_categories import DAY_CATEGORY_WEIGHTS, category_for_workout_type

log = structlog.get_logger(__name__)

#: From this long after the ride a refuel window counted from its end has passed.
REFUEL_WINDOW_MIN: Final = 60

#: What a rule makes of a sentence: as it was, changed, or ``None`` to take it out.
_Rule = Callable[[str], "str | None"]


def check_read_facts(
    markdown: str, packet: Mapping[str, Any]
) -> tuple[str, list[dict[str, str | None]]]:
    """``(the read to store, what was changed)``. Never raises: the read as written stands."""

    try:
        return _check(markdown, packet)
    except Exception:  # noqa: BLE001 - a check never costs him the read
        log.warning("read_fact_check_failed", exc_info=True)
        return markdown, []


def _check(markdown: str, packet: Mapping[str, Any]) -> tuple[str, list[dict[str, str | None]]]:
    record: list[dict[str, str | None]] = []
    text = markdown
    if (names := _names_not_known(packet)) is not None:
        text = _less_items_on(names, text, record)
    for name, rule in _rules(packet):
        text = apply_rule(name, rule, text, record)
    return text, record


def _rules(packet: Mapping[str, Any]) -> list[tuple[str, _Rule]]:
    morning = packet.get("thisMorning")
    morning = morning if isinstance(morning, Mapping) else {}
    rules: list[tuple[str, _Rule]] = []
    if (figure := _week_hrv(morning)) is not None:
        rules.append(("weekHrv", lambda said: _named_week_hrv(said, figure)))
    inside, outside = _measures(morning, INSIDE), _measures(morning, OUTSIDE)
    rests_on = " ".join([str(morning.get("call") or ""), *_lines(morning, "why")])
    inside = [item for item in inside if not item.named.search(rests_on)]
    if inside and outside:
        rules.append(("insideRangeReason", lambda said: _reasons_only(said, inside, outside)))
    since = minutes_since_end(packet)
    if since is not None and since > REFUEL_WINDOW_MIN:
        rules.append(("refuelWindow", lambda said: without_claim(said, _REFUEL_OPEN)))
    if _nights_before(packet) > 1:
        nearer = _another_day(packet["nextHardRide"])
        rules.append(("onlyNight", lambda said: without_claim(said, _ONLY_NIGHT, nearer)))
    groups = work_groups(packet.get("intervals"))
    if groups:
        rules.append(("peakRange", lambda said: _right_peaks(said, groups)))
    plan = packet.get("ridePlan")
    if isinstance(plan, Mapping) and plan.get("morningOffer"):
        rules.append(("offerNotTaken", _offer_not_taken))
    if (cause := _later_cause(morning, packet)) is not None:
        rules.append(("laterCause", cause))
    if (names := _names_not_known(packet)) is not None:
        rules.append(("notKnownDone", _NotKnownDone(names)))
    return rules


def _less_items_on(
    names: re.Pattern[str], markdown: str, record: list[dict[str, str | None]]
) -> str:
    """The read less each list item whose own label says the session is still to do."""

    kept: list[str] = []
    for line in markdown.splitlines(keepends=True):
        label = _LABEL.match(line)
        if label is not None and _WAITING.search(label.group()) and names.search(line):
            record.append({"check": "notKnownDone", "was": line.strip(), "now": ""})
        else:
            kept.append(line)
    return "".join(kept)


# -- the read, a sentence at a time ------------------------------------------------------------

#: What opens a list item: its bullet or number, and a bold label.
_LEAD: Final = re.compile(r"\A(?:(?:[-*+]|\d+\.)\s+)?(?:\*\*[^*\n]+?\*\*\s*:?\s*(?=\S))?")


def apply_rule(name: str, rule: _Rule, markdown: str, record: list[dict[str, str | None]]) -> str:
    """The read with ``rule`` put to each sentence, its line breaks and headings kept."""

    parts = [[match["said"], match["gap"]] for match in SENTENCE.finditer(markdown)]
    changed = False
    kept: list[list[str]] = []
    for index, (said, gap) in enumerate(parts):
        lead = _LEAD.match(said)
        opening = lead.group() if lead is not None else ""
        now = said if said.startswith("#") else rule(said)
        if now == said:
            kept.append([said, gap])
            continue
        if now is None:
            follows = parts[index + 1][0] if index + 1 < len(parts) else "#"
            if "\n" not in gap and opening and not follows.startswith("#"):
                # The rest of its list item still needs the bullet and its label.
                kept.append([opening.rstrip(), " "])
            elif (not kept or kept[-1][0].startswith("#")) and (
                follows.startswith("#") or not follows
            ):
                # All its section says: an empty section is worse, so it stays and is noted.
                record.append({"check": name, "was": said, "now": None})
                kept.append([said, gap])
                continue
            elif kept and "\n" in gap and "\n" not in kept[-1][1]:
                kept[-1][1] = gap
        else:
            kept.append([now, gap])
        changed = True
        record.append({"check": name, "was": said, "now": now or ""})
    if not changed:
        return markdown
    return (markdown[: len(markdown) - len(markdown.lstrip())]) + "".join(
        said + gap for said, gap in kept
    )


# -- the week's HRV ----------------------------------------------------------------------------

_WEEK_HRV_LINE: Final = re.compile(r"\b7-day average HRV: (?P<figure>\d+(?:\.\d+)?) ms")
#: Said to be the week's already, or another night's or his own watch's figure.
_HRV_PLACED: Final = re.compile(
    r"\b(?:7|seven)[- ](?:day|night)|\bweek|\baverag|\bnights\b|\bovernight\b|\blast night\b",
    re.IGNORECASE,
)
#: Before the figure: it is his own watch's or his own words.
_HIS_OWN: Final = re.compile(r"\byour (?:note|watch)\b|\byou (?:wrote|noted|said)\b", re.IGNORECASE)


def _week_hrv(morning: Mapping[str, Any]) -> str | None:
    for key in (OUTSIDE, INSIDE):
        for line in _lines(morning, key):
            if (match := _WEEK_HRV_LINE.search(line)) is not None:
                return match["figure"]
    return None


def _named_week_hrv(said: str, figure: str) -> str:
    if _HRV_PLACED.search(said):
        return said
    value = rf"{re.escape(figure)}(?:\s?ms\b|(?=\s+(?:vs|against)\b))"
    match = re.search(
        rf"(?<![\w-])HRV\b(?=[^\d.;:\n]{{0,30}}:?[^\d.;:\n]{{0,6}}(?<![\d.]){value})", said
    )
    if match is None:
        return said
    before = said[: match.start()]
    if _HIS_OWN.search(before) or len(re.findall(r"[\"“”]", before)) % 2:
        return said
    return f"{before}7-day average HRV{said[match.end() :]}"


# -- a reading inside his usual range ------------------------------------------------------------


class _Measure:
    """One of the morning's readings: how a read names it, and its figure."""

    def __init__(self, named: re.Pattern[str], figure: str) -> None:
        self.named = named
        self.figure = re.compile(rf"(?<![\d.]){re.escape(figure)}(?![\d]|\.\d)")

    def is_in(self, item: str) -> bool:
        return self.named.search(item) is not None and self.figure.search(item) is not None


#: Each reading by a word of its line, first match first, and how a read names it.
_NAMES: Final[tuple[tuple[re.Pattern[str], re.Pattern[str]], ...]] = tuple(
    (re.compile(label, re.IGNORECASE), re.compile(named, re.IGNORECASE))
    for label, named in (
        (r"\bREM\b", r"\bREM\b"),
        (r"\bHRV\b", r"\bHRV\b"),
        (r"\bresting heart rate\b", r"\bresting (?:heart rate|HR|pulse)\b|\bRHR\b"),
        (r"\breadiness\b", r"\breadiness\b"),
        (r"\brespiration\b", r"\brespiration\b|\bbreathing\b"),
        (r"\bPulse Ox\b", r"\bPulse Ox\b|\bSpO2\b|\bblood oxygen\b"),
        (r"\bBody Battery\b", r"\bBody Battery\b"),
        (r"\bsleep\b", r"\bsleep\b|\bslept\b"),
    )
)
#: ``This morning. Training readiness: 71, against your usual 74 and…``
_READING_LINE: Final = re.compile(
    r"\A[^.]+\. (?P<label>[^:]+?)(?: \([^)]*\))?: (?P<figure>\d+(?:\.\d+)?)"
)
#: The sentence is about taking it easier.
_EASING: Final = re.compile(
    r"\beas(?:e|ed|es|ing|ier)\b|\bcut(?:ting)? back\b|\bshort(?:er|en(?:ed|ing)?)\b"
    r"|\bfatigued?\b|\btired\b|\bcaution\b|\bcautious\b|\bhold(?:ing)? back\b"
    r"|\bstill recovering\b",
    re.IGNORECASE,
)
_BRACKET: Final = re.compile(r"\((?P<items>[^()]+)\)")
_BETWEEN: Final = re.compile(r"[,;]\s+(?:and\s+)?|\s+and\s+")
#: A part that says where the reading before it sits, and is not a reason of its own.
_WHERE_IT_SITS: Final = re.compile(
    r"\A(?:(?:just|well|a (?:little|bit|touch)|slightly|still|also|which is|far)\s+)*"
    r"(?:below|above|under|over|inside|within|outside|against|versus|vs|compared|up|down)\b",
    re.IGNORECASE,
)
_SAID_INSIDE: Final = re.compile(
    r"\b(?:inside|within|in range|normal|usual range|fine|steady)\b", re.IGNORECASE
)


def _measures(morning: Mapping[str, Any], key: str) -> list[_Measure]:
    found: list[_Measure] = []
    for line in _lines(morning, key):
        match = _READING_LINE.match(line)
        if match is None:
            continue
        named = next((names for label, names in _NAMES if label.search(match["label"])), None)
        if named is not None:
            found.append(_Measure(named, match["figure"]))
    return found


def _reasons_only(said: str, inside: Sequence[_Measure], outside: Sequence[_Measure]) -> str:
    """A list of reasons in brackets, less a reading that sits inside his usual range."""

    if not _EASING.search(_BRACKET.sub("", said)):
        return said

    def without(match: re.Match[str]) -> str:
        items: list[str] = []
        joins: list[str] = []
        start = 0
        for gap in [*_BETWEEN.finditer(match["items"]), None]:
            part = match["items"][start : gap.start() if gap is not None else None]
            if items and _WHERE_IT_SITS.match(part):
                items[-1] += joins.pop() + part
            else:
                items.append(part)
            if gap is not None:
                joins.append(gap.group())
                start = gap.end()
        kept = [
            item
            for item in items
            if not any(reading.is_in(item) for reading in inside)
            or any(reading.is_in(item) for reading in outside)
            or _SAID_INSIDE.search(item)
        ]
        if len(kept) == len(items) or not any(
            reading.is_in(item) for item in kept for reading in outside
        ):
            return match.group()
        last = " and " if len(kept) == 2 and "," not in kept[0] else ", and "
        joined = any("and" in join for join in joins)
        if joined and len(kept) > 1:
            return f"({', '.join(kept[:-1])}{last}{kept[-1]})"
        return f"({', '.join(kept)})"

    return _BRACKET.sub(without, said)


# -- a claim the facts say is not so --------------------------------------------------------------

_REFUEL: Final = r"(?:(?:post-ride|usual|normal|first|main)\s+)*re-?fuel(?:l?ing)?\s+window"
#: Said to be open, or not to have passed.
_REFUEL_OPEN: Final = re.compile(
    rf"\bno\s+{_REFUEL}\s+(?:has|had)\s+(?:\w+\s+)?(?:passed|closed|gone|been missed)\b"
    rf"|\b(?:the|your)\s+{_REFUEL}\s+(?:has|is|had)(?:n['’]t|\s+not)\s+(?:\w+\s+)?"
    r"(?:passed|closed|gone|over|shut)\b"
    rf"|\b(?:the|your)\s+{_REFUEL}(?:\s+is|['’]s)\s+(?:still\s+)?open\b"
    rf"|(?:\byou(?:['’]re| are)\s+)?\b(?:still|well)\s+(?:inside|within|in)\s+(?:the|your)\s+"
    rf"{_REFUEL}\b",
    re.IGNORECASE,
)
_NIGHT: Final = r"(?:recovery\s+(?:nights?|windows?|chances?|sleeps?)|nights?|sleeps?)\b(?!\s+of\b)"
#: What the night is said to be before, or for.
_BEFORE_IT: Final = r"(?=[^.;–—\n]*\b(?:before|between|until|till|ahead of|to recover|left)\b)"
#: Tonight as the only night left before it.
_ONLY_NIGHT: Final = re.compile(
    r"\b(?:tonight(?:['’]s\s+sleep)?(?:\s+is|\s+being|['’]s)?)\s+(?:the|your)\s+(?:only|one|last)\s+"
    rf"(?:\w+\s+)?{_NIGHT}{_BEFORE_IT}"
    rf"|\b(?:(?:you\s+have|you['’]ve\s+got|there(?:['’]s|\s+is))\s+)?(?:only|just)\s+(?:the\s+)?one\s+"
    rf"(?:\w+\s+)?{_NIGHT}{_BEFORE_IT}",
    re.IGNORECASE,
)
_WEEKDAYS: Final = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
#: Said only on a condition, so nothing is claimed.
_IF: Final = re.compile(r"\b(?:if|whether|unless|once|when)\b[^.;–—]*\Z", re.IGNORECASE)

#: Where the claim's own words can start, and where they stop.
_CLAUSE_START: Final = re.compile(
    r"\s+[–—-]\s+|\s*—\s*|;\s+|,\s+(?:and|but|so|since|as|because|with|given)\s+(?:that\s+)?"
)
_CLAUSE_END: Final = re.compile(r"\s+[–—-]\s+|\s*—\s*|;\s+|,\s+(?:and|but|so)\s+")
#: A left-over that leans on what was taken out.
_LEANS_BACK: Final = re.compile(
    r"\A(?:\W*\w+){0,4}?\W*\b(?:it|that|this|which|them|then|there)\b", re.IGNORECASE
)
_HANGS: Final = re.compile(
    r"\A(?:since|because|given|although|though|while|as|if|when|with|after|before)\b",
    re.IGNORECASE,
)


def without_claim(
    said: str, claim: re.Pattern[str], unless: re.Pattern[str] | None = None
) -> str | None:
    """The sentence less the clause that makes ``claim``; ``None`` when nothing is left."""

    match = claim.search(said)
    if match is None or _IF.search(said[: match.start()]):
        return said
    lead = _LEAD.match(said)
    opening = lead.group() if lead is not None else ""
    body, at, end = said[len(opening) :], match.start() - len(opening), match.end() - len(opening)
    if at < 0:
        return said
    stop = _CLAUSE_END.search(body, end)
    ends = stop.start() if stop is not None else len(body.rstrip(".!?"))
    if unless is not None and unless.search(body[:ends]):
        return said
    full_stop = body[len(body.rstrip(".!?")) :] or ""
    # In brackets, only what is in them goes.
    if (
        (left := body.rfind("(", 0, at)) >= 0
        and (right := body.find(")", end)) >= 0
        and ")" not in body[left:at]
    ):
        rest = f"{body[:left].rstrip()}{body[right + 1 :]}"
        return f"{opening}{rest}" if rest.strip(" .!?") else None
    starts = [mark for mark in _CLAUSE_START.finditer(body, 0, at)]
    before = body[: starts[-1].start()] if starts else ""
    # "Since legs read high" hangs with its other half gone; "After a ride, eat well" does not.
    if (_HANGS.match(before) and "," not in before) or (
        before and not opening and len(before.split()) < 3
    ):
        before = ""
    after = body[stop.end() :] if stop is not None else ""
    if _LEANS_BACK.match(after):
        after = ""
    if before and after:
        assert stop is not None
        rest = f"{before}{stop.group()}{after}"
    elif before:
        rest = f"{before}{full_stop}"
    elif after:
        rest = after[0].upper() + after[1:]
    else:
        return None
    # A bold or italic mark cut in half is worse than the claim.
    return said if rest.count("**") % 2 else f"{opening}{rest}"


def _nights_before(packet: Mapping[str, Any]) -> int:
    ride = packet.get("nextHardRide")
    said = str(ride.get("nightsBefore") or "") if isinstance(ride, Mapping) else ""
    count = re.match(r"\d+", said)
    return int(count.group()) if count is not None else 0


def _another_day(ride: Mapping[str, Any]) -> re.Pattern[str]:
    """Any day but the next hard ride's: tonight can be the only night before one of those."""

    day = str(ride.get("day") or "")
    others = [name for name in _WEEKDAYS if name not in day]
    return re.compile(rf"\b(?:tomorrow|{'|'.join(others)})\b", re.IGNORECASE)


# -- an offer of the morning's that he left --------------------------------------------------------

_SHORTER: Final = r"(?:short(?:er|ened)?|eased|easier|lighter|trimmed|reduced|cut[- ](?:down|back))"
_A_RIDE: Final = r"(?:\w+\s+){0,2}?(?:ride|session|version|spin|Z2|zone 2)"
_THE_MORNING: Final = r"(?:(?:the|this|your)\s+)?(?:morning|brief|app|coach)(?:['’]s)?"
_SUGGESTED: Final = r"(?:suggested|advised|recommended|offered|asked for|called for|asked|wanted)"
_ADVICE: Final = r"(?:call|advice|suggestion|recommendation|guidance|offer)"
#: He is said to have ridden the easier version, or to have done as the morning said.
_TOOK_IT: Final = re.compile(
    rf"\b(?:rode|riding|did|doing|took|taking|chose|choosing|accept(?:ed|ing))\s+(?:the|that)\s+"
    rf"{_SHORTER}\s+{_A_RIDE}\s+as\s+(?:{_THE_MORNING}\s+)?{_SUGGESTED}\b"
    rf"|\b(?:rode|riding|took|taking|chose|choosing|accept(?:ed|ing))\s+(?:the|that)\s+"
    rf"(?:shorter|shortened|eased|easier|lighter|trimmed|reduced)\s+{_A_RIDE}\b"
    rf"|\b(?:follow(?:ed|ing)|took|taking|stuck (?:to|with)|sticking (?:to|with)|heed(?:ed|ing)|"
    rf"listen(?:ed|ing) to)\s+{_THE_MORNING}\s+{_ADVICE}\b"
    rf"|\b(?:just|exactly|precisely)\s+(?:what|as)\s+{_THE_MORNING}\s+(?:{_ADVICE}\s+)?"
    rf"{_SUGGESTED}\b",
    re.IGNORECASE,
)
_DENIED: Final = re.compile(
    r"(?:\b(?:not|never|without|rather than|instead of|longer than)\b|n['’]t\b)[^.;–—]*\Z",
    re.IGNORECASE,
)
#: It is about a ride still to come.
_AHEAD: Final = re.compile(
    rf"\b(?:tomorrow|next|will|{'|'.join(_WEEKDAYS)})\b|\A\W*(?:take|ride|choose)\b", re.IGNORECASE
)


def _offer_not_taken(said: str) -> str | None:
    match = _TOOK_IT.search(said)
    if match is None or _DENIED.search(said[: match.start()]):
        return said
    return without_claim(said, _TOOK_IT, _AHEAD)


# -- a dip put down to what came after it ----------------------------------------------------------

#: How a read names each thing on record.
_CAUSE_NAMES: Final[Mapping[str, str]] = {
    "alcohol": r"alcohol(?:-related)?|drink(?:s|ing)?|drank|hangover",
    "holiday": r"holiday|trip|travel(?:ling)?|journey",
    "travel": r"holiday|trip|travel(?:ling)?|journey",
    "illness": r"illness|fever|virus|(?:head|your|that|the) cold",
}
_THE_DIP: Final = re.compile(
    r"\bHRV\b|\brecovery\s+(?:metrics|numbers|markers|readings|figures|dip)\b", re.IGNORECASE
)
_PUT_DOWN_TO: Final = re.compile(
    r"\b(?:caus(?:e|ed|es|ing)|because of|due to|down to|thanks to|explain(?:s|ed)?|reason|"
    r"settl(?:e|es|ed|ing)|normali[sz]e[sd]?|fits?|related)\b",
    re.IGNORECASE,
)
#: It says itself that this is not the whole of it.
_NOT_ALL: Final = re.compile(
    r"\b(?:before|already|earlier|cannot|"
    r"not(?!\s+(?:picked|come|recovered|improved|lifted|risen|back|up)\b)|"
    r"unexplained|part(?:ly)?|alone|may|might|could)\b"
    r"|n['’]t (?:explain|account|start|cause)",
    re.IGNORECASE,
)
_CLAUSE: Final = re.compile(
    r"\s+[–—-]\s+|\s*—\s*|;\s+|,\s+(?=which\b)|,\s+(?:and|but|so)\s+"
    r"|,?\s+(?=(?:given|since|because|as)\s+(?:that\s+)?(?:the|your)\b)"
)
#: A reading as a read names it, for telling a list of them from a new clause.
_A_READING: Final = (
    r"(?:your\s+|the\s+)?(?:\w+\s+)?(?:HRV|heart rate|Body Battery|readiness|sleep|stress"
    r"|respiration|Pulse Ox)\b"
)
_LISTED: Final = re.compile(rf"{_A_READING}[^,]*,\s+{_A_READING}[^,]*\Z", re.IGNORECASE)
_NEXT_LISTED: Final = re.compile(rf"\A{_A_READING}", re.IGNORECASE)
_POINTS_BACK: Final = re.compile(r"\A(?:that|this|it|which|these)\b", re.IGNORECASE)


class _LaterCause:
    """Takes out a clause that puts his HRV down to ``later``. One sentence can lean on the
    last ("That fits the low readings"), so it remembers whether the last one named it."""

    def __init__(self, later: Sequence[str], first: Sequence[str]) -> None:
        self.later = re.compile(rf"\b(?:{'|'.join(later)})\b", re.IGNORECASE)
        self.first = re.compile(rf"\b(?:{'|'.join(first)})\b", re.IGNORECASE) if first else None
        self.named = False

    def __call__(self, said: str) -> str | None:
        lead = _LEAD.match(said)
        opening = lead.group() if lead is not None else ""
        body = said[len(opening) :]
        names_it = self.later.search(said) is not None
        about_it = names_it or (self.named and _POINTS_BACK.match(body) is not None)
        self.named = names_it
        if (
            not about_it
            or _THE_DIP.search(body) is None
            or _NOT_ALL.search(body)
            or (self.first is not None and self.first.search(body))
        ):
            return said
        kept: list[tuple[str, str]] = []
        start, join, dropped = 0, "", False
        for gap in [*_CLAUSE.finditer(body), None]:
            if (
                gap is not None
                and _LISTED.search(body[start : gap.start()])
                and _NEXT_LISTED.match(body[gap.end() :])
            ):
                # "your HRV, resting heart rate, and sleep": one list, not a new clause.
                continue
            clause = body[start : gap.start() if gap is not None else None]
            if _PUT_DOWN_TO.search(clause) and not _EASING.search(clause):
                dropped = True
            elif not (dropped and _LEANS_BACK.match(clause)):
                kept.append((join, clause))
            if gap is not None:
                start, join = gap.end(), gap.group()
        if not dropped:
            return said
        if not kept:
            return None
        rest = kept[0][1] + "".join(mark + clause for mark, clause in kept[1:])
        if rest[-1] not in ".!?":
            rest += body[len(body.rstrip(".!?")) :]
        if rest.count("**") % 2 or rest.count("(") != rest.count(")"):
            return said
        return f"{opening}{rest[0].upper()}{rest[1:]}"


def _later_cause(morning: Mapping[str, Any], packet: Mapping[str, Any]) -> _LaterCause | None:
    since = iso_day(morning.get("hrvLowSince"))
    record = packet.get("recordedDisruptions")
    items = record.get("items") if isinstance(record, Mapping) else None
    if not isinstance(items, list):
        return None
    later: list[str] = []
    first: list[str] = []
    for item in items:
        names = _CAUSE_NAMES.get(str(item.get("reason"))) if isinstance(item, Mapping) else None
        if names is not None:
            # A read that is not given the morning carries it on the record (Batch 422).
            after = "cameAfter" in item or (since is not None and came_after(item, since))
            (later if after else first).append(names)
    later = [names for names in later if names not in first]
    return _LaterCause(later, first) if later else None


# -- a session the app cannot know about -----------------------------------------------------------

#: Said to be waiting for him.
_WAITING: Final = re.compile(
    r"\bstill\s+(?:(?:to|left to)\s+(?:do|come|go|be done|complete|finish)|ahead|left|outstanding|"
    r"waiting|planned|due|scheduled|pending|on\s+(?:(?:today['’]s|the|your)\s+)?"
    r"(?:plate|list|plan|schedule|agenda|cards)|(?:have|got|need)\b[^.;\n]{0,60}?\bto "
    r"(?:do|come|finish|complete))\b"
    r"|\byet to (?:do|come|be done|complete)\b|\bto do (?:later )?(?:today|tonight)\b"
    r"|\blater (?:today|on|this (?:afternoon|evening))\b|\b(?:is|are|comes?) (?:up )?next\b"
    r"|\b(?:have|has)(?:n['’]t| not) (?:yet )?(?:done|finished|started|been done|completed)\b"
    r"|\bnot (?:yet )?(?:been )?done\b|\bremains?\b",
    re.IGNORECASE,
)
#: About another day. "Moved here from Saturday" is where it came from, not when it is.
_OTHER_DAY: Final = re.compile(
    rf"\b(?:tomorrow|next week)\b|(?<!from )\b(?:{'|'.join(_WEEKDAYS)})\b", re.IGNORECASE
)
#: A list item's bold label.
_LABEL: Final = re.compile(r"\A\s*(?:[-*+]|\d+\.)\s+\*\*[^*\n]+?\*\*")
#: What to do with it, in the sentence after: "Do it after a meal."
_WITH_IT: Final = re.compile(
    r"\A\W*(?:do|keep|treat|fit|leave|hold|save|get|use|start|make|go)\s+(?:it|them)\b"
    r"(?!\s+(?:easy|simple|light on)\b)"
    r"|\b(?:fine|fresh|ready|good) for (?:it|them)\b|\b(?:get|fit) (?:to |round to )?(?:it|them)\b",
    re.IGNORECASE,
)


def _names_not_known(packet: Mapping[str, Any]) -> re.Pattern[str] | None:
    """How a read names the sessions of the day the app could not tell were done."""

    rows = packet.get("plannedWorkouts")
    names: list[str] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping) or row.get("status") != STATUS_NOT_KNOWN:
            continue
        if category_for_workout_type(str(row.get("workoutType"))) == DAY_CATEGORY_WEIGHTS:
            names.append(r"dumbbells?|strength\s+(?:session|work|training)|weights")
        elif packet.get("packetType") != "post_workout_analysis":
            # In a read of a ride, "your ride" is the one he has done.
            names.append(r"(?:today['’]s|the|your)\s+(?:[\w₂]+\s+){0,3}?ride")
        # Its name less the bracket: "Sweet Spot (2 × 20 min)".
        if title := str(row.get("title") or "").split("(")[0].strip():
            names.append(rf"{re.escape(title)}(?!\w)")
    return re.compile(rf"\b(?:{'|'.join(names)})", re.IGNORECASE) if names else None


class _NotKnownDone:
    """Takes out that a session is still to do, with what follows from it. The next sentence
    can be about it too ("Do it after a meal"), so it remembers when it took one out."""

    def __init__(self, names: re.Pattern[str]) -> None:
        self.names = names
        self.took_out = False

    def __call__(self, said: str) -> str | None:
        took_out, self.took_out = self.took_out, False
        if took_out and _WITH_IT.search(said):
            self.took_out = True
            return None
        claim = _WAITING.search(said)
        if (
            claim is None
            or self.names.search(said) is None
            or _OTHER_DAY.search(said)
            or _IF.search(said[: claim.start()])
        ):
            return said
        lead = _LEAD.match(said)
        opening = lead.group() if lead is not None else ""
        body, at = said[len(opening) :], claim.start() - len(opening)
        if at < 0:
            return said
        left, right = body.rfind("(", 0, at), body.find(")", claim.end() - len(opening))
        if left >= 0 and right >= 0 and ")" not in body[left:at]:
            rest = f"{body[:left].rstrip()}{body[right + 1 :]}"
            return f"{opening}{rest}" if rest.strip(" .!?") else None
        starts = [mark for mark in _CLAUSE_START.finditer(body, 0, at)]
        before = body[: starts[-1].start()] if starts else ""
        # A sentence that opens on the session is about it all through.
        if len(before.split()) < 3 or self.names.search(before) or _HANGS.match(before):
            self.took_out = True
            return None
        rest = before + (body[len(body.rstrip(".!?")) :] or ".")
        return said if rest.count("**") % 2 else f"{opening}{rest}"


# -- the range of the peaks ------------------------------------------------------------------------

_WATTS_RANGE: Final = re.compile(
    r"(?<![\d.])(?P<low>\d{2,4})(?P<dash>\s?[-–—]\s?| to )(?P<high>\d{2,4})(?=\s?(?:W|watts)\b)"
)
#: What a range of watts is of: the last of these before it, or a peak straight after it.
_OF_WHAT: Final = re.compile(
    r"\b(?:(?P<peak>peak(?:s|ed|ing)?)|h[eo]ld(?:ing)?|averag(?:e|es|ed|ing)|NP|normali[sz]ed)\b",
    re.IGNORECASE,
)
_PEAKS_AFTER: Final = re.compile(r"\A\s?(?:W|watts)\s+(?:at\s+)?peaks?\b", re.IGNORECASE)


def _right_peaks(said: str, groups: Sequence[WorkGroup]) -> str:
    """A range of peaks with its low end put right, when its high end is a set's highest peak
    and its low end is a power none of his efforts peaked at."""

    peaks = [peak for group in groups for peak in group.peaks]

    def right(match: re.Match[str]) -> str:
        said_of = [mark["peak"] for mark in _OF_WHAT.finditer(said, 0, match.start())]
        if not (said_of and said_of[-1]) and not _PEAKS_AFTER.match(said[match.end() :]):
            return match.group()
        low, high = int(match["low"]), int(match["high"])
        sets = [group for group in groups if group.peaks and abs(max(group.peaks) - high) <= 1]
        if len(sets) != 1 or any(abs(peak - low) <= 1 for peak in peaks):
            return match.group()
        lowest = min(sets[0].peaks)
        if low >= lowest:
            return match.group()
        return f"{round(lowest)}{match['dash']}{match['high']}"

    return _WATTS_RANGE.sub(right, said)


def _lines(morning: Mapping[str, Any], key: str) -> list[str]:
    value = morning.get(key)
    return [line for line in value if isinstance(line, str)] if isinstance(value, list) else []
