"""A worry about the plan, in a note beside a session, filed for Craig (Batch 417).

A correction, a disputed figure and a message for Craig in the chat are each filed in the
improvement queue as they are saved. What he writes beside a session was not: it reached the
queue only if the nightly review picked it out. A serious worry about the plan is not left to
that. It goes in by the route a written correction takes, for triage like any other.

The read of that session then says so (Batch 418), in the one sentence Craig signed off. The
app writes it, not the model, and only when the queue holds that very note: a note that was
not filed is never said to have gone.

:func:`worries_about_plan` wants a word for the plan or his training and a word of worry in the
same sentence, with no "not" or "no" just before it. A false alarm costs a line in the queue.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import date
from typing import Final

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import ManualEntry
from src.models.operations import ImprovementItem
from src.services import improvement_items

log = structlog.get_logger(__name__)

KIND: Final = "plan_worry"
#: Craig's words, signed off 30 Dec 2026. Changing them needs his sign-off again.
GONE_TO_CRAIG: Final = "Your note about the plan has gone to Craig."

_PLAN: Final = re.compile(
    r"\b(?:plan(?:s|ned|ning)?|coach(?:es|ing|['’]s)?|programme|training|fitness|taper"
    r"|recommend(?:s|ed|ations?)?|prescri(?:bed|ption)|progress(?:ion)?|consolidation"
    r"|(?:build|recovery|rest|easy|hard) (?:weeks?|blocks?)|workouts?|sessions?|blocks?"
    r"|vo2|vo₂|sweet ?spot|threshold)\b",
    re.IGNORECASE,
)
_WORRY: Final = re.compile(
    r"\b(?:concern(?:s|ed|ing)?|worr(?:y|ied|ies|ying)|flaw(?:s|ed)?"
    r"|damag(?:e|es|ed|ing)|harm(?:s|ed|ing|ful)?|set(?:s|ting)? me back|setbacks?"
    r"|los(?:e|ing) (?:my |any |some )?fitness"
    r"|too (?:hard|easy|much|little|light|intense|cautious|soft|aggressive|conservative)"
    r"|over-?training|under-?training|not (?:hard|challenging|testing) enough"
    r"|disagree|mistake|wrong|makes? no sense"
    r"|(?:doesn|don|didn)['’]?t (?:make sense|agree|understand)"
    r"|frustrat(?:ed|ing)|disappoint(?:ed|ing)|unhappy)\b",
    re.IGNORECASE,
)
_NOT: Final = re.compile(
    r"(?:\b(?:no|not|never|without|nothing|hardly|any)\b|n['’]t\b)[^.!?;,]{0,20}\Z", re.IGNORECASE
)
_SENTENCES: Final = re.compile(r"(?<=[.!?])\s+|\n+")


def worries_about_plan(note: str | None) -> bool:
    """Does the note worry about the plan, his coaching or his fitness? Pure."""

    return any(
        _PLAN.search(sentence) is not None
        and any(
            _NOT.search(sentence[: match.start()]) is None for match in _WORRY.finditer(sentence)
        )
        for sentence in _SENTENCES.split(note or "")
    )


def _fingerprint(user_id: uuid.UUID, subject_date: date, note: str) -> str:
    told = hashlib.sha256(" ".join(note.split()).encode()).hexdigest()[:16]
    return f"{KIND}:{user_id}:{subject_date.isoformat()}:{told}"


async def file_plan_worry(user_id: uuid.UUID, *, subject_date: date, note: str | None) -> None:
    """File the note when it worries about the plan. Its own transaction; never raises.

    The app saves one note beside the activity and again beside the planned session, so the
    day and the note itself are what fold the two into one item.
    """

    if note is None or not worries_about_plan(note):
        return
    await improvement_items.record_item(
        source="correction",
        kind=KIND,
        summary="Mark's note beside a session worries about his plan",
        fingerprint=_fingerprint(user_id, subject_date, note),
        user_id=user_id,
        detail={"subject_date": subject_date, "source": "session_note"},
        words={"mark": note},
    )


async def told_it_has_gone(
    session: AsyncSession, checkin: ManualEntry | None, markdown: str
) -> tuple[str, bool]:
    """``(the read, whether it now says his note has gone)``. Never raises.

    ``checkin`` is the one the read was written from, so a note he has since changed is
    looked for as it stands now.
    """

    if checkin is None or checkin.notes is None:
        return markdown, False
    try:
        # A savepoint: a failed look must not take the read's own transaction with it.
        async with session.begin_nested():
            if not await _is_filed(session, checkin.user_id, checkin.entry_date, checkin.notes):
                return markdown, False
        return say_it_has_gone(markdown), True
    except Exception:  # noqa: BLE001 - the sentence never costs him the read
        log.warning("plan_worry_look_up_failed", exc_info=True)
        return markdown, False


async def _is_filed(
    session: AsyncSession, user_id: uuid.UUID, subject_date: date, note: str
) -> bool:
    found = await session.scalar(
        select(ImprovementItem.id)
        .where(ImprovementItem.fingerprint == _fingerprint(user_id, subject_date, note))
        .limit(1)
    )
    return found is not None


# -- where the sentence goes ---------------------------------------------------------------------

_HEADING: Final = re.compile(r"#{1,6}\s")
_RULE: Final = re.compile(r"\s*(?:-{3,}|\*{3,}|_{3,})\s*\Z")
_LIST_ITEM: Final = re.compile(r"\s*(?:[-*+]|\d+[.)])\s")
#: A paragraph that takes up what he wrote.
_HIS_NOTE: Final = re.compile(
    r"\byour (?:\w+ )?(?:check-?in|notes?|questions?|concerns?|points?|worry)\b"
    r"|\byou(?:['’]ve)? (?:asked|flagged|noted|raised?|wrote)\b",
    re.IGNORECASE,
)
#: A heading or a bold label over the part about his check-in. A bare "note" is the read's own.
_ABOUT_IT: Final = re.compile(rf"\bcheck-?in\b|{_HIS_NOTE.pattern}", re.IGNORECASE)
#: What it opens on, past a bullet: a bold label, or "On your question", "Your note", "You asked".
_LABEL: Final = re.compile(r"\W*\*\*(?P<label>[^*\n]+)\*\*")
_OPENS_ON_IT: Final = re.compile(
    rf"\W*(?:(?:on|about|answering|regarding|as for|to)\s+)?(?:{_HIS_NOTE.pattern})", re.IGNORECASE
)


def say_it_has_gone(markdown: str) -> str:
    """The read with the sentence, in a paragraph of its own, at the end of the check-in part.

    The model names that part as it likes, so it is looked for in turn: the section whose
    heading names it; the last paragraph that opens on his note; the first that takes it up.
    A read that never does has it at the end. Pure.
    """

    if GONE_TO_CRAIG in markdown:
        return markdown
    blocks = _blocks(markdown)
    at = _check_in_part(blocks)
    if at is None:
        return f"{markdown.rstrip()}\n\n{GONE_TO_CRAIG}"
    # A list is not cut in two.
    while at + 1 < len(blocks) and all(_LIST_ITEM.match(blocks[n][0]) for n in (at, at + 1)):
        at += 1
    end = blocks[at][1]
    rest = markdown[end:].lstrip("\n")
    return f"{markdown[:end]}\n\n{GONE_TO_CRAIG}" + (f"\n\n{rest}" if rest.strip() else "")


def _blocks(markdown: str) -> list[tuple[str, int]]:
    """Each heading, rule and paragraph (a table or tight list is one), with where it ends."""

    blocks: list[tuple[str, int]] = []
    end = 0
    joins = False
    for line in markdown.splitlines(keepends=True):
        end += len(line)
        said = line.rstrip()
        stop = end - (len(line) - len(said))
        alone = _HEADING.match(said) is not None or _RULE.match(said) is not None
        if not said:
            joins = False
        elif joins and not alone:
            blocks[-1] = (f"{blocks[-1][0]}\n{said}", stop)
        else:
            blocks.append((said, stop))
            joins = not alone
    return blocks


def _check_in_part(blocks: list[tuple[str, int]]) -> int | None:
    """The last block of the part about his check-in, if there is one."""

    heads = [n for n, (said, _) in enumerate(blocks) if _HEADING.match(said) or _RULE.match(said)]
    for n in reversed(heads):
        # The read's own title is not a part of it, and a heading over nothing is not one either.
        if n == 0 or _RULE.match(blocks[n][0]) or not _ABOUT_IT.search(blocks[n][0]):
            continue
        last = next((other for other in heads if other > n), len(blocks)) - 1
        if last > n:
            return last
    said = [(n, text) for n, (text, _) in enumerate(blocks) if n not in heads]
    opens = [n for n, text in said if _opens_on_it(text)]
    if opens:
        return opens[-1]
    return next((n for n, text in said if _HIS_NOTE.search(text)), None)


def _opens_on_it(said: str) -> bool:
    label = _LABEL.match(said)
    return (label is not None and _ABOUT_IT.search(label["label"]) is not None) or (
        _OPENS_ON_IT.match(said) is not None
    )
