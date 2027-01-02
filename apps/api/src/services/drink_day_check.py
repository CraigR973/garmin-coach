"""A drink given the day his numbers could first show it, put on the day he had it (Batch 427).

A drink one evening shows the next morning, so the record carries both: ``startDate``, the day
it happened, and ``firstMorning``, the first morning it covers. The brief and the coach chat
went on naming the morning as the day he drank, although the record they are given says which
is which. Both dates have a job (a disruption's days are counted from the first morning), so
the finished text is put right instead.

:func:`drink_day_rule` gives the rule for one record, for ``read_fact_check.apply_rule``. It
changes a date only where all of this holds:

* the record has one day for the drink, and the date is a morning it covers and no day he drank;
* the text says the drink was on that date: "alcohol nights (4 Jun, 15 Jun)", "the drinks on
  4 June", "on 4 June you had some wine";
* nothing beside it says it means the morning ("the morning after the drinks, 4 June"), a
  stretch of days ("alcohol (4 to 11 June)") or advice ("no alcohol on 4 June");
* the sentence does not give the right day as well.

Only drinks. A trip's last morning can be the day he travelled, so a date beside one is not
plainly wrong. A weekday with no date is left alone too: "on Monday" can be a day to come.

Pure: no database, no model call.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import date, timedelta
from typing import Any, Final

from src.services.ride_read_facts import iso_day

_MONTH: Final = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
    r"|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b"
)
_MONTHS: Final = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_WEEKDAY: Final = (
    r"(?:Mon(?:day)?|Tue(?:s(?:day)?)?|Wed(?:nesday)?|Thu(?:rs(?:day)?)?|Fri(?:day)?"
    r"|Sat(?:urday)?|Sun(?:day)?)\b"
)
#: "4 Jun", "Friday 4 June", "the 4th of June", "June 4th".
_DATE: Final = (
    rf"(?:{_WEEKDAY},?\s+)?(?:the\s+)?"
    rf"(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?\b)"
)
_DATES: Final = rf"(?P<dates>{_DATE}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*){_DATE})*)"
#: The same date, taken apart.
ONE_DATE: Final = re.compile(
    rf"(?:(?P<weekday>{_WEEKDAY})(?P<gap>,?\s+))?(?P<the>the\s+)?"
    rf"(?:(?P<number>\d{{1,2}})(?P<suffix>st|nd|rd|th)?(?P<of>\s+(?:of\s+)?)(?P<month>{_MONTH})"
    rf"|(?P<month_first>{_MONTH})\s+(?P<number_last>\d{{1,2}})(?P<suffix_last>st|nd|rd|th)?)",
    re.IGNORECASE,
)

_DRINK: Final = (
    r"\b(?:alcohol(?![- ]free)|drinks?|drinking|drank|wine|beers?"
    r"|(?:had|having)\s+(?:(?:about|around|roughly)\s+)?[\d.]+\s+units)\b"
)
#: What can stand between the drink and its date, and still leave the date the drink's.
_FILLER: Final = (
    r"(?:\s+(?:nights?|evenings?|days?|units?|drinks?|of|you|had|have|having|drank|both"
    r"|too|again|out|you['’]?(?:d|ve)|last\s+(?:week|month)|this\s+(?:week|month)))*?"
)
_IN_BRACKETS: Final = (
    r"\s*\(\s*(?:[\d.]+\s+(?:units?|drinks?)(?:\s+of\s+\w+)?,?\s+)?(?:both\s+)?(?:on\s+)?"
)
_THE_DRINK: Final = (
    r"(?:alcohol(?![- ]free)|drinks?|drinking)\b"
    r"(?!\s+(?:notes?|entry|entries|check|recovery|effects?|dip|impact|disruption)\b)"
)
_FORMS: Final = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        # "alcohol nights (4 Jun, 15 Jun)", "alcohol (4 units, 4 Jun)"
        rf"{_DRINK}{_FILLER}(?:\s+on\s+record)?{_IN_BRACKETS}{_DATES}",
        # "the drinks on 4 Jun", "alcohol (4 units) you had on Friday 4 June"
        rf"{_DRINK}{_FILLER}(?:\s*\([^()\n]{{0,40}}\))?{_FILLER},?\s+(?:both\s+)?(?:on|of)\s+{_DATES}",
        # "two alcohol nights: 4 Jun and 15 Jun"
        rf"{_DRINK}\s+(?:nights?|evenings?)\s*[,:–—-]\s*(?:on\s+)?{_DATES}",
        # "the 4 June drinks", "4 June's alcohol"
        rf"\b(?:the|your|those|both)\s+{_DATES}\s+{_THE_DRINK}",
        rf"{_DATES}['’]s\s+{_THE_DRINK}",
        # "on 4 June you had some wine"
        rf"\bon\s+{_DATES},?\s+(?:when\s+)?you(?:['’]d)?\s+(?:drank\b|had\s+"
        r"(?:(?!after\b|from\b|because\b|following\b|with\b)[\w.]+\s+){0,3}?"
        r"(?:alcohol(?![- ]free)|drinks?|wine|beers?)\b)",
    )
)
#: The clause it stands in: a comma alone does not end one.
_BREAK: Final = re.compile(
    r"[;:.!?]\s|\s[–—-]\s|—|,\s+(?:and|but|so)\s|\b(?:but|while)\b", re.IGNORECASE
)
#: Before the drink, in its clause: the date is a morning's, or it is advice.
_NOT_THE_DAY: Final = re.compile(
    r"\bmornings?\b|\bwoke\b|\bwaking\b|\breadings?\b|\bno\b|\bnot\b|n['’]t\b|\bwithout\b"
    r"|\bavoid\w*\b|\bskip\w*\b|\b(?:effects?|impact)\s+of\b"
    r"|\b(?:dips?|lows?|scores?|nights?|days?)\s+(?:after|following|from)\b",
    re.IGNORECASE,
)
#: Straight after the dates: a year, a stretch of days, or the morning said in so many words.
_GOES_ON: Final = re.compile(
    r",?\s+\d{4}\b|['’]s\s+(?!alcohol|drink)|\s*(?:(?:to|until|till|through|onwards?)\b|[-–—]\s*(?:\d|(?:the\s+)?"
    rf"(?:{_WEEKDAY}|{_MONTH}))"
    r"|[,)]*\s*(?:(?:which|that)\s+(?:is|was)\s+)?[–—-]?\s*(?:the\s+|a\s+)?"
    r"(?:mornings?|next\s+day|day\s+after)\b)",
    re.IGNORECASE,
)


def drink_day_rule(record: Any) -> Callable[[str], str] | None:
    """The rule for one ``recordedDisruptions``; ``None`` when it holds no such drink."""

    wrong, as_of = _mornings(record)
    if not wrong or as_of is None:
        return None

    def rule(said: str) -> str:
        for form in _FORMS:
            said = form.sub(lambda match: _put_right(match, said, wrong, as_of), said)
        return said

    return rule


def _mornings(record: Any) -> tuple[dict[date, date], date | None]:
    """Each morning that can be taken for the day he drank, with that day."""

    record = record if isinstance(record, Mapping) else {}
    items = record.get("items")
    wrong: dict[date, date] = {}
    drank_on: set[date] = set()
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, Mapping) or item.get("reason") != "alcohol":
            continue
        start, end = iso_day(item.get("startDate")), iso_day(item.get("endDate"))
        first, last = iso_day(item.get("firstMorning")), iso_day(item.get("lastMorning"))
        if start is None or end is None or first is None or last is None:
            continue
        drank_on |= {start, end}
        # Two evenings or more: a date inside the run can be either, so it is left alone.
        if start == end:
            wrong |= {first + timedelta(days=n): start for n in range((last - first).days + 1)}
    return (
        {morning: day for morning, day in wrong.items() if morning not in drank_on},
        iso_day(record.get("asOf")),
    )


def _put_right(match: re.Match[str], said: str, wrong: Mapping[date, date], as_of: date) -> str:
    whole = match.group()
    before = said[: match.start()]
    starts = [mark.end() for mark in _BREAK.finditer(before)]
    clause = before[starts[-1] :] if starts else before
    lead = said[match.start() : match.start("dates")]
    if (
        _NOT_THE_DAY.search(clause)
        or _NOT_THE_DAY.search(lead)
        or _GOES_ON.match(said[match.end("dates") :])
    ):
        return whole
    # The right day is there already, so the other date is there for a reason.
    named = {day_named(part, as_of) for part in ONE_DATE.finditer(said)}

    def right(part: re.Match[str]) -> str:
        day = day_named(part, as_of)
        drank = wrong.get(day) if day is not None else None
        return part.group() if drank is None or drank in named else _written_like(part, drank)

    at = match.start("dates") - match.start()
    now = ONE_DATE.sub(right, match["dates"])
    return f"{whole[:at]}{now}{whole[at + len(match['dates']) :]}"


def day_named(part: re.Match[str], as_of: date) -> date | None:
    """The date it names: the latest up to ``as_of``."""

    month = _MONTHS.index((part["month"] or part["month_first"])[:3].lower()) + 1
    for year in (as_of.year, as_of.year - 1):
        try:
            day = date(year, month, int(part["number"] or part["number_last"]))
        except ValueError:
            continue
        if day <= as_of:
            return day
    return None


def _written_like(part: re.Match[str], day: date) -> str:
    """``day``, in the shape the wrong one was written in."""

    opening = part["the"] or ""
    if weekday := part["weekday"]:
        name = f"{day:%A}" if weekday.lower().endswith("day") else f"{day:%a}"
        opening = f"{name}{part['gap']}{opening}"
    said = part["month"] or part["month_first"]
    full = len(said) > 4 or said.lower() in ("may", "june", "july")
    month = f"{day:%B}" if full else f"{day:%b}"
    number = f"{day.day}{_suffix(day.day) if part['suffix'] or part['suffix_last'] else ''}"
    if part["month_first"]:
        return f"{opening}{month} {number}"
    return f"{opening}{number}{part['of']}{month}"


def _suffix(number: int) -> str:
    return "th" if 11 <= number <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
