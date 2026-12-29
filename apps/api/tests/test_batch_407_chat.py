"""Batch 407.10: the chat on a swap, and on an easy day back.

* The chat said a move between days needs the week edit (and an
  approval), though Mark had just made one from today's card, and four answers denied the
  morning had offered a move at all, because the chat's record of each morning never
  carried it (and asked from the weekly review or the Week page, it had nothing else).
* On an easy day back, it gave two answers minutes apart about whether an easy ride fitted.

Every title, day and figure here is invented.
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from sqlalchemy.dialects import postgresql

from src.services.brief_chat import PROMPT_VERSION, SYSTEM_PROMPT
from src.services.bulk_history_reads import select_morning_calls
from src.services.recent_mornings import (
    RECENT_MORNINGS_MEANING,
    MorningCall,
    build_recent_mornings,
)

TODAY = date(2026, 1, 13)
HARD_ID = "11111111-1111-1111-1111-111111111111"
SWAP = {
    "hardWorkoutId": HARD_ID,
    "hardTitle": "Hill repeats",
    "hardCategory": "vo2",
    "hardDate": "2026-01-13",
    "hardWeekday": "Tuesday",
    "moveToDate": "2026-01-17",
    "moveToWeekday": "Saturday",
    "bringForwardWorkoutId": "22222222-2222-2222-2222-222222222222",
    "bringForwardTitle": "Easy spin",
}


def _call(**extra: Any) -> MorningCall:
    return MorningCall(
        subject_date=TODAY,
        generated_at_utc=datetime.combine(TODAY, time(9, 0)),
        verdict="Amber",
        reasons=["One thing a little off this morning."],
        verdict_adjustment=None,
        requires_bike_rest=False,
        rest_day={},
        planned_workouts=[{"id": HARD_ID, "title": "Hill repeats", "workoutType": "cycling"}],
        **extra,
    )


def _today(call: MorningCall) -> dict[str, Any]:
    section = build_recent_mornings(today=TODAY, mornings=[call], audits=[])
    return section["days"][0]


def test_the_chats_record_of_a_morning_carries_the_move_it_offered() -> None:
    day = _today(_call(swap_suggestion=SWAP))

    assert day["swapOffered"] == {
        "session": "Hill repeats",
        "from": "Tuesday",
        "to": "Saturday 17 Jan",
        "bringForward": "Easy spin",
    }


def test_a_morning_with_no_move_says_nothing_of_one() -> None:
    assert "swapOffered" not in _today(_call())
    assert "swapOffered" not in _today(_call(swap_suggestion={"hardTitle": "Half a record"}))


def test_the_record_explains_the_move_and_why_it_was_offered() -> None:
    meaning = " ".join(RECENT_MORNINGS_MEANING.split())

    assert "`swapOffered` is the move that morning offered on Home, in one tap" in meaning
    assert "never say that morning offered no move or held no reason for one" in meaning


def test_the_morning_records_query_reads_the_move() -> None:
    query = select_morning_calls()
    column = next(c for c in query.selected_columns if c.name == "swap_suggestion")

    assert "swapSuggestion" in str(column.compile(dialect=postgresql.dialect()).params)


def test_the_chat_knows_where_a_session_is_moved() -> None:
    prompt = " ".join(SYSTEM_PROMPT.split())

    assert (
        "Mark moves a session himself, at once and with no approval, in any of three places: "
        "Swap day on today's card, the Week page (Edit week), or the one-tap move Home offers "
        "when there is one to make (thisMorning's moveOnOffer); all three make the same "
        "move." in prompt
    )
    # Batch 416: what the morning suggested is still said once it can no longer be taken.
    assert "a move this morning suggested (recentMornings' swapOffered)" in prompt
    assert "You cannot move a session from this conversation" in prompt
    assert "never tell him a move needs the week edit or anyone's approval" in prompt


def test_on_an_easy_day_back_the_easy_spin_is_the_most_the_day_allows() -> None:
    prompt = " ".join(SYSTEM_PROMPT.split())

    assert (
        "On his easy days back after a symptom, the riding todaysSymptomAnswer's planLine names "
        "is the most each of those days allows" in prompt
    )
    assert "give the same answer each time he asks" in prompt


def test_the_chat_prompt_is_bumped_once() -> None:
    assert PROMPT_VERSION.startswith("coach-chat-v36-")
