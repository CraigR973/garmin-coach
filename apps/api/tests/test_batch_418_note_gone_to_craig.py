"""Batch 418 — the read says so when his note about the plan has gone to Craig.

One sentence, in Craig's words, written by the app and never by the model: at the end of the
part about his check-in, and only when the queue holds that very note.

Every date, name, note and figure here is invented.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from src.models.operations import ImprovementItem
from src.services import improvement_items, plan_worry
from src.services.daily_loop import DailyLoopService
from src.services.plan_worry import GONE_TO_CRAIG, say_it_has_gone
from src.services.post_workout_analysis import PROMPT_VERSION as RIDE_VERSION
from src.services.post_workout_analysis import PostWorkoutAnalysisService
from tests.test_batch_414_day_sessions import _ride, _row, _seed
from tests.test_batch_414_ride_read import _morning as _stored_morning
from tests.test_batch_417_read_facts import DAY, _Client

WORRY = "I'm worried the plan is too easy for me now. Otherwise a good ride."
READ = "# Tuesday\n\n## Your check-in\nRPE 4.\n\nA fair point.\n\n## Tomorrow\nRest."
TOLD = READ.replace("A fair point.", f"A fair point.\n\n{GONE_TO_CRAIG}")


def test_the_words_are_the_ones_craig_signed_off() -> None:
    assert GONE_TO_CRAIG == "Your note about the plan has gone to Craig."


@pytest.mark.parametrize(
    ("read", "after"),
    [
        # A section about his check-in: after all of it, whatever its heading calls it.
        (READ, "A fair point."),
        ("# Ride\n\n## 💬 Addressing Your Notes\n\nOne.\n\nTwo.\n\n---\n\n## Food\n\nEat.", "Two."),
        ("## Rating\nGood.\n\n### Your question\n- One.\n- Two.\n## Food\nEat.", "- Two."),
        # The paragraph that opens on it, over one that only mentions it in passing.
        (
            "## Read\n\nPulse was low, as your note says.\n\n**On your question:** yes.\n\n"
            "## Tomorrow\n\nNothing in your check-in changes it.",
            "**On your question:** yes.",
        ),
        # A note of the read's own is not his.
        ("Good.\n\n**Check-in:** RPE 4.\n\n## Heart rate note\n\nLow.", "**Check-in:** RPE 4."),
        # No heading and no opening: the first place that takes up his note.
        (
            "Good ride.\n\nPower held. You raised a fair concern here.\n\nRest now.",
            "Power held. You raised a fair concern here.",
        ),
        # A list is never cut in two.
        ("Good.\n\n- Your note: a fair point.\n\n- Rest.\n\nBye.", "- Rest."),
        # A read whose title is all that names it, or that never takes it up: at the end.
        ("## Monday Check-In\n\nAll done.\n\nRest now.", "Rest now."),
        ("Good ride.\n\nRest now.\n", "Rest now."),
    ],
)
def test_it_goes_at_the_end_of_the_check_in_part(read: str, after: str) -> None:
    told = say_it_has_gone(read)
    assert told.count(GONE_TO_CRAIG) == 1
    assert f"{after}\n\n{GONE_TO_CRAIG}" in told
    # A paragraph of its own, and nothing else in the read moves.
    before, _, rest = told.partition(GONE_TO_CRAIG)
    assert rest == "" or rest.startswith("\n\n")
    assert (before + rest).split() == read.split()


def test_it_is_never_said_twice() -> None:
    assert say_it_has_gone(TOLD) == TOLD


def _nested(db_conn: AsyncConnection) -> AsyncSession:
    return AsyncSession(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )


async def _read_after(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch, note: str, *, filing: bool = True
) -> Any:
    """The stored read of a ride whose note was saved the way the app saves it."""

    session = _nested(db_conn)
    profile = await _seed(session)
    ride = _ride(user_id=profile.id)
    session.add_all([_row(user_id=profile.id), ride, _stored_morning(profile)])
    await session.flush()
    monkeypatch.setattr(improvement_items, "RECORDING_ENABLED", filing)
    monkeypatch.setattr(
        improvement_items,
        "_session_factory",
        async_sessionmaker(
            bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ),
    )
    await DailyLoopService(session).upsert_post_ride_checkin(
        profile,
        subject_date=DAY,
        activity_id=ride.id,
        subjective_score=None,
        rpe=4,
        feel=None,
        notes=note,
    )
    result = await PostWorkoutAnalysisService(session).generate_and_store(
        profile, ride, client=_Client(READ), commit=False
    )
    return result.analysis


async def test_a_filed_note_is_said_to_have_gone(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = await _read_after(db_conn, monkeypatch, WORRY)
    assert stored.output_markdown == TOLD
    assert stored.raw_response["noteGoneToCraig"] is True
    items = await _nested(db_conn).scalars(select(ImprovementItem))
    assert [item.kind for item in items] == ["plan_worry"]


async def test_an_ordinary_note_says_nothing_of_it(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = await _read_after(db_conn, monkeypatch, "Steady, legs fine.")
    assert stored.output_markdown == READ
    assert "noteGoneToCraig" not in stored.raw_response


async def test_a_note_that_failed_to_file_is_never_said_to_have_gone(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = await _read_after(db_conn, monkeypatch, WORRY, filing=False)
    assert stored.output_markdown == READ


async def test_a_look_up_that_fails_never_costs_him_the_read(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("no")

    # The note is filed first; only the read's look at the queue breaks.
    monkeypatch.setattr(plan_worry, "_is_filed", broken)
    stored = await _read_after(db_conn, monkeypatch, WORRY)
    assert stored.output_markdown == READ


def test_no_prompt_was_changed() -> None:
    assert RIDE_VERSION == "post-workout-analysis-v25-2026-12-29"
    assert "gone to Craig" not in PostWorkoutAnalysisService.system_prompt
