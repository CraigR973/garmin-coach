"""A worry about the plan, in a note beside a session, filed for Craig (Batch 417).

A correction, a disputed figure and a message for Craig in the chat are each filed in the
improvement queue as they are saved. What he writes beside a session was not: it reached the
queue only if the nightly review picked it out. A serious worry about the plan is not left to
that. It goes in by the route a written correction takes, for triage like any other, and
nothing tells him it was passed on.

:func:`worries_about_plan` wants a word for the plan or his training and a word of worry in the
same sentence, with no "not" or "no" just before it. A false alarm costs a line in the queue.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import date
from typing import Final

from src.services import improvement_items

KIND: Final = "plan_worry"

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


async def file_plan_worry(user_id: uuid.UUID, *, subject_date: date, note: str | None) -> None:
    """File the note when it worries about the plan. Its own transaction; never raises.

    The app saves one note beside the activity and again beside the planned session, so the
    day and the note itself are what fold the two into one item.
    """

    if note is None or not worries_about_plan(note):
        return
    told = hashlib.sha256(" ".join(note.split()).encode()).hexdigest()[:16]
    await improvement_items.record_item(
        source="correction",
        kind=KIND,
        summary="Mark's note beside a session worries about his plan",
        fingerprint=f"{KIND}:{user_id}:{subject_date.isoformat()}:{told}",
        user_id=user_id,
        detail={"subject_date": subject_date, "source": "session_note"},
        words={"mark": note},
    )
