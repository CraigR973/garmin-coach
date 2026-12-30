"""The day something in a check-in note happened, read from what the note says (Batch 419).

The notes reader says that he drank or was away, and whether that was "last night"; it does
not say on which day. The app then gave the morning he wrote the note as the day itself, so a
brief named the day after. Taking one off would be wrong as often: a note can mean last night,
yesterday, an earlier day or this morning.

So the day comes from his own words, and only when they settle it. They are looked for in the
words the reader quoted, then in the sentence they came from. One day found is the day; none,
two different ones, a span ("since Sunday", "over the weekend", "the last three nights") or a
day more than a week back is no day, and nothing is said of when.

Pure: no database, no model call.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Final

#: A day further back than this is not one a morning's numbers still show.
MAX_DAYS_BACK: Final = 7

_WEEKDAYS: Final = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
_MONTHS: Final = (
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)
_COUNTS: Final = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
_COUNT: Final = r"\d{1,2}|" + "|".join(_COUNTS)
_WEEKDAY: Final = "|".join(_WEEKDAYS)

_TWO_BACK: Final = re.compile(r"\b(?:the\s+)?(?:day before yesterday|night before last)\b")
_ONE_BACK: Final = re.compile(r"\byesterday\b|\blast night\b|\bthe night before\b")
_DAYS_AGO: Final = re.compile(rf"\b({_COUNT})\s+(?:days|nights)\s+ago\b")
_ON_WEEKDAY: Final = re.compile(rf"\b({_WEEKDAY})\b")
_DAY_AND_MONTH: Final = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?"
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b"
)
_IN_FIGURES: Final = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/\d{2,4})?(?![\d/])")
#: More than one day, or a start with no end: no one day to give.
_SPAN: Final = re.compile(
    r"\bsince\b|\bweekend\b|\bweeks?\b|\b(?:every|each|most|both)\s+(?:day|night|evening)s?\b"
    rf"|\b(?:{_COUNT}|few|couple of|several|many|all|past|last|these|recent)\s+(?:days|nights)\b"
    rf"|\bfrom\s+(?:yesterday|last night|\d|(?:{_WEEKDAY})\b)|\b(?:until|till)\b"
)
#: Said of now: a day only for something still going on.
_NOW: Final = re.compile(
    r"\bstill\b|\btoday\b|\bthis morning\b|\bcurrently\b|\bnow\b|\bat the moment\b"
)
_SENTENCE: Final = re.compile(r"[^.!?\n;]*(?:[.!?](?!\s|$)[^.!?\n;]*)*(?:[.!?;\n]+|$)")


def _plain(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text.replace("’", "'").replace("‘", "'")).casefold()


def _dated(day: int, month: int, written_on: date) -> date | None:
    """The latest such date up to the day he wrote."""

    for year in (written_on.year, written_on.year - 1):
        try:
            found = date(year, month, day)
        except ValueError:
            return None
        if found <= written_on:
            return found
    return None


def _days_named(text: str, written_on: date) -> set[date | None]:
    """Each day the words name; ``None`` stands for one that cannot be placed."""

    found: set[date | None] = set()

    def back(days: int) -> str:
        found.add(written_on - timedelta(days=days))
        return " "

    def ago(match: re.Match[str]) -> str:
        said = match.group(1)
        return back(_COUNTS[said] if said in _COUNTS else int(said))

    # Taken out as they are read, so "the day before yesterday" is not also yesterday.
    text = _TWO_BACK.sub(lambda _: back(2), text)
    text = _DAYS_AGO.sub(ago, text)
    text = _ONE_BACK.sub(lambda _: back(1), text)
    for match in _ON_WEEKDAY.finditer(text):
        gap = (written_on.weekday() - _WEEKDAYS.index(match.group(1))) % 7
        # The weekday he is writing on could be today or a week ago.
        found.add(written_on - timedelta(days=gap) if gap else None)
    for match in _DAY_AND_MONTH.finditer(text):
        found.add(_dated(int(match.group(1)), _MONTHS.index(match.group(2)[:3]) + 1, written_on))
    for match in _IN_FIGURES.finditer(text):
        # "4/10" is a score far more often than a day in October, so it is never a day.
        if match.group(2) not in ("5", "10"):
            found.add(_dated(int(match.group(1)), int(match.group(2)), written_on))
    return found


def _settled(text: str, written_on: date, *, still: bool) -> tuple[bool, date | None]:
    """``(do these words speak of when, the one day they settle on)``."""

    spans = _SPAN.search(_DAYS_AGO.sub(" ", text)) is not None
    days = _days_named(text, written_on)
    if spans or days:
        day = next(iter(days)) if len(days) == 1 and not spans else None
        in_reach = day is not None and written_on - day <= timedelta(days=MAX_DAYS_BACK)
        return True, day if in_reach else None
    if still and _NOW.search(text):
        return True, written_on
    return False, None


def day_it_happened(
    note: str | None, words: str, written_on: date, *, still: bool = False
) -> date | None:
    """The day his note puts ``words`` on, or ``None`` when it does not settle one.

    ``still``: it was going on as he wrote, so "today" and "still" place it on that day. For
    anything else they say how he is this morning, not when it happened.
    """

    if not note or not words.strip():
        return None
    text, quoted = _plain(note), _plain(words).strip()
    at = text.find(quoted)
    if at < 0:
        return None
    # "Stayed away overnight" is the night just gone; elsewhere in the note "overnight" is most
    # often how he slept, so it counts only in the words themselves.
    said, day = _settled(quoted.replace("overnight", "last night"), written_on, still=still)
    if said:
        return day
    around = "".join(
        match.group()
        for match in _SENTENCE.finditer(text)
        if match.start() < at + len(quoted) and match.end() > at
    )
    return _settled(around, written_on, still=still)[1]
