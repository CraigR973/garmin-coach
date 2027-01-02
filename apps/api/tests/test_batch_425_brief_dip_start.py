"""Batch 425 — the brief says a later drink, trip or illness adds to a dip it did not start.

His 7-day HRV had been low for days when something else went on record, and the brief could
put the whole dip down to the later thing. Its rule has one line more, in Craig's words, and
the record it is given says which came first. The weekly review and the chat are as they were.

Every date and figure here is invented.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

import pytest

from src.services import brief_chat, morning_analysis, reviews
from src.services.brief_chat import _packet_json
from src.services.brief_eval import with_low_mornings
from src.services.coach_policy import (
    BRIEF_DISRUPTION_RULE,
    EARLIER_DIP_LINE,
    KNOWN_DISRUPTION_RULE,
)
from src.services.morning_analysis import build_morning_user_prompt
from src.services.morning_model_view import HRV_LOW_MORNINGS, morning_model_view

SUBJECT = date(2032, 6, 15)
#: Craig's words, 1 Jan 2027.
SIGNED_OFF = (
    "If his 7-day HRV was already low before it (its cameAfter line then says so), say it is "
    "probably adding to the dip, not that it started it."
)
NOTE = (
    "Your 7-day average HRV was already below your usual from Thursday 10 Jun, before this, so "
    "this did not start that dip."
)
#: The prompts as they stood before this batch.
V74_SHA256 = "802a5057ebaa0ee49e7278b016092b28e828190661650ebaca5333b2882888ff"
REVIEW_V18_SHA256 = "ae0c23ddfedabf27a821671fde0da6b770987891138cfe1a92b5da14f67cc3e9"
CHAT_V36_SHA256 = "8d8a6e166476b1d8490bcc0375313fefe09a170a8e6af5beb2a1aedfdd234abf"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _item(reason: str, first: str) -> dict[str, Any]:
    return {"reason": reason, "firstMorning": first, "lastMorning": first, "settleBy": "2032-06-20"}


DRINK = _item("alcohol", "2032-06-13")


def _morning(
    low: int | None, *items: dict[str, Any], signal: dict[str, Any] | None = None
) -> dict[str, Any]:
    references: dict[str, Any] = {"hrvPersistence": True}
    if low is not None:
        references[HRV_LOW_MORNINGS] = low
    reading = signal or {"signal": "hrv_7_day", "rating": "marked"}
    return {
        "subjectDate": SUBJECT.isoformat(),
        "recordedDisruptions": {"items": list(items)},
        "verdict": {
            "graded": {
                "domains": [{"domain": "autonomic", "signals": [reading]}],
                "references": references,
            }
        },
    }


def _notes(packet: dict[str, Any]) -> list[str | None]:
    return [item.get("cameAfter") for item in _sent(packet)["recordedDisruptions"]["items"]]


def _sent(packet: dict[str, Any]) -> dict[str, Any]:
    """The morning as it is written into the prompt the model is sent."""

    sent: dict[str, Any] = json.loads(build_morning_user_prompt(packet).split("JSON:\n", 1)[1])
    return sent


# -- the line -----------------------------------------------------------------------------


def test_the_line_is_craigs_word_for_word_and_in_the_brief_once() -> None:
    prompt = " ".join(morning_analysis.SYSTEM_PROMPT.split())
    assert " ".join(EARLIER_DIP_LINE.split()) == SIGNED_OFF
    assert prompt.count(SIGNED_OFF) == 1
    assert f"{SIGNED_OFF} If only part of a dip falls in those days" in prompt
    assert morning_analysis.SYSTEM_PROMPT.count(BRIEF_DISRUPTION_RULE) == 1
    assert morning_analysis.PROMPT_VERSION == "morning-analysis-v75-2027-01-02"


def test_nothing_else_in_the_briefs_prompt_moved() -> None:
    assert _sha(morning_analysis.SYSTEM_PROMPT.replace(f"{EARLIER_DIP_LINE} ", "", 1)) == V74_SHA256


def test_the_weekly_review_and_the_chat_have_not_moved_by_a_character() -> None:
    assert _sha(reviews.SYSTEM_PROMPT) == REVIEW_V18_SHA256
    assert reviews.PROMPT_VERSION == "reviews-v18-2026-12-28"
    assert reviews.SYSTEM_PROMPT.count(KNOWN_DISRUPTION_RULE) == 1
    assert _sha(brief_chat.SYSTEM_PROMPT) == CHAT_V36_SHA256
    for prompt in (reviews.SYSTEM_PROMPT, brief_chat.SYSTEM_PROMPT):
        assert "cameAfter" not in prompt


# -- the note -----------------------------------------------------------------------------


def test_only_what_came_after_the_dip_began_says_so() -> None:
    before, same_day = _item("holiday", "2032-06-08"), _item("travel", "2032-06-10")
    assert _notes(_morning(6, before, same_day, DRINK)) == [None, None, NOTE]


def test_a_morning_stored_before_the_count_is_read_from_its_streak() -> None:
    streak = {"signal": "hrv_7_day_persistent", "rating": "marked", "streak": 6}
    assert _notes(_morning(None, DRINK, signal=streak)) == [NOTE]


@pytest.mark.parametrize(
    "packet",
    [
        _morning(None, DRINK),  # no first day on file
        _morning(0, DRINK),  # no dip
        _morning(3, DRINK),  # the dip began with it
        _morning(6, _item("holiday", "2032-06-08")),  # it came first
        _morning(6),  # nothing on record
    ],
)
def test_with_nothing_to_say_the_brief_is_sent_what_it_was(packet: dict[str, Any]) -> None:
    uncounted = json.loads(json.dumps(packet))
    uncounted["verdict"]["graded"]["references"].pop(HRV_LOW_MORNINGS, None)
    # Compared as it was stored, not as the view makes it.
    assert _sent(packet) == uncounted


def test_a_morning_with_no_record_is_given_none() -> None:
    packet = _morning(6)
    del packet["recordedDisruptions"]
    assert "recordedDisruptions" not in morning_model_view(packet)


def test_the_count_and_the_stored_morning_stay_as_they_were() -> None:
    packet = _morning(6, DRINK)
    stored = json.dumps(packet)
    assert HRV_LOW_MORNINGS not in build_morning_user_prompt(packet)
    assert json.dumps(packet) == stored


def test_the_chat_is_given_neither_the_note_nor_the_count() -> None:
    with_it, without = _morning(6, DRINK), _morning(None, DRINK)
    assert _packet_json(with_it) == _packet_json(without)
    assert "cameAfter" not in _packet_json(with_it)


# -- the eval's older mornings ------------------------------------------------------------


def test_an_older_morning_is_given_its_count_for_the_eval() -> None:
    old = _morning(None, DRINK)
    stored = json.dumps(old)
    assert _notes(with_low_mornings(old, 6)) == [NOTE]
    assert json.dumps(old) == stored


@pytest.mark.parametrize("mornings", [None, 2])
def test_the_eval_leaves_a_count_that_was_stored(mornings: int | None) -> None:
    assert with_low_mornings(_morning(6, DRINK), mornings) == _morning(6, DRINK)


def test_the_eval_adds_no_count_it_does_not_have_or_cannot_place() -> None:
    assert with_low_mornings(_morning(None, DRINK), None) == _morning(None, DRINK)
    assert with_low_mornings({"verdict": {}}, 6) == {"verdict": {}}
