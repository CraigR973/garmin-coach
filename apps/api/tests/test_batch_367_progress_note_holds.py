"""Batch 367.1 — the progress note holds in light weeks and near a test, and counts key
sessions only.

The note's first live firing counted a VO₂ session, a sweet spot and a Zone 2 ride with
sprints, and offered "a ramp test, or one small step up" into a recovery week the same review
said needed no changes, soon after a ramp test (CI359-02). The next week's review could offer
it again. These tests replay that shape on invented days.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import Activity, Analysis, PlanBlock, PlannedWorkout
from src.models.profile import Profile, UserRole
from src.services.progress_signal import (
    HOLD_LIGHT_WEEK,
    HOLD_NEAR_TEST,
    KEY_SESSION_TYPES,
    READY_NOTE,
    TEST_QUIET_DAYS,
    hard_sessions_from_packets,
    last_ramp_test,
    progress_hold,
    progress_signal,
)
from src.services.reviews import ReviewService

REVIEW_DAY = date(2032, 6, 13)  # Sunday; the week ahead, 14–20 Jun, is a recovery week
RAMP_TEST = date(2032, 5, 31)


def _interval(target: float, adherence: str = "on", label: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "durationSec": 30,
        "avgPowerWatts": 300,
        "avgHeartRateBpm": 130,
        "pctFtp": target,
        "targetPctFtpLow": target,
        "targetPctFtpHigh": target,
        "adherence": adherence,
    }
    if label is not None:
        item["label"] = label
    return item


#: The rides before it: (day, intervals, the session's planned workout type).
RIDES: list[tuple[date, Any, str | None]] = [
    (date(2032, 5, 31), [_interval(106, "under", "Ramp step 9 @101%")], "bike_threshold"),
    (date(2032, 6, 3), [_interval(90), _interval(90)], "bike_sweet_spot"),
    (date(2032, 6, 8), [_interval(128)] * 18, "bike_vo2"),
    (date(2032, 6, 10), [_interval(90)] * 3, "bike_sweet_spot"),
    (date(2032, 6, 12), [_interval(180)] * 5, "bike_endurance"),  # Z2 + sprints
]
#: Every morning Green except the one after the first sweet spot.
MORNINGS = {date(2032, 6, 2) + timedelta(days=offset): "Green" for offset in range(12)} | {
    date(2032, 6, 4): "Amber"
}


def test_a_zone_2_ride_with_sprints_is_not_a_key_session() -> None:
    assert {"bike_vo2", "bike_threshold", "bike_sweet_spot"} == KEY_SESSION_TYPES
    sessions = hard_sessions_from_packets(RIDES, MORNINGS)
    assert [s.day for s in sessions] == [
        date(2032, 6, 3),
        date(2032, 6, 8),
        date(2032, 6, 10),
    ]
    # A ride whose type the read did not record is not counted either.
    assert hard_sessions_from_packets([(REVIEW_DAY, [_interval(130)], None)], {}) == []


def test_key_sessions_alone_bring_no_note() -> None:
    """CI359-02, proved: without the sprint ride the third session back had an Amber."""
    signal = progress_signal([], hard_sessions_from_packets(RIDES, MORNINGS), as_of=REVIEW_DAY)
    assert (signal["readyToProgress"], signal["note"]) == (False, None)


def test_the_note_holds_in_a_light_week_and_within_four_weeks_of_a_test() -> None:
    assert TEST_QUIET_DAYS == 28
    clear = progress_hold(as_of=REVIEW_DAY, light_week=False)
    assert clear is None
    assert progress_hold(as_of=REVIEW_DAY, light_week=True) == HOLD_LIGHT_WEEK
    assert progress_hold(as_of=REVIEW_DAY, light_week=False, last_test=RAMP_TEST) == (
        HOLD_NEAR_TEST
    )
    # Sun 20 Jun: 20 days after the test, still held; Sun 4 Jul: 34 days, not by the test.
    assert progress_hold(as_of=date(2032, 6, 20), light_week=False, last_test=RAMP_TEST) == (
        HOLD_NEAR_TEST
    )
    assert progress_hold(as_of=date(2032, 7, 4), light_week=False, last_test=RAMP_TEST) is None
    # A test planned within four weeks holds it too.
    assert (
        progress_hold(as_of=REVIEW_DAY, light_week=False, next_test=REVIEW_DAY + timedelta(20))
        == HOLD_NEAR_TEST
    )
    assert last_ramp_test(RIDES) == RAMP_TEST


def test_a_held_note_says_why_for_the_record_and_never_reaches_mark() -> None:
    sessions = hard_sessions_from_packets(
        [
            (date(2032, 6, 8), [_interval(128)] * 18, "bike_vo2"),
            (date(2032, 6, 10), [_interval(90)] * 3, "bike_sweet_spot"),
            (date(2032, 6, 11), [_interval(90)] * 3, "bike_sweet_spot"),
        ],
        {date(2032, 6, 9): "Green", date(2032, 6, 11): "Green", date(2032, 6, 12): "Green"},
        # Batch 367.2: his efforts.
        {date(2032, 6, 8): 6, date(2032, 6, 10): 6, date(2032, 6, 11): 6},
    )
    ready = progress_signal([], sessions, as_of=REVIEW_DAY)
    assert (ready["readyToProgress"], ready["note"], ready["heldBecause"]) == (
        True,
        READY_NOTE,
        None,
    )
    held = progress_signal([], sessions, as_of=REVIEW_DAY, hold=HOLD_LIGHT_WEEK)
    assert (held["readyToProgress"], held["note"], held["heldBecause"]) == (
        False,
        None,
        HOLD_LIGHT_WEEK,
    )


# -- on Postgres: the review's own read of that shape -----------------------------------------


async def _ride(
    session: AsyncSession, user_id: uuid.UUID, day: date, intervals: Any, workout_type: str
) -> Analysis:
    """A stored post-ride read, with the ride it reads (the review keeps one per ride)."""
    activity = Activity(
        user_id=user_id,
        garmin_activity_id=int(day.strftime("%Y%m%d")),
        activity_name="Zwift ride",
        activity_type="virtual_ride",
        start_utc=datetime.combine(day, datetime.min.time()) + timedelta(hours=10),
        duration_sec=3600,
        exclude_from_recovery=False,
        raw_summary={},
    )
    session.add(activity)
    await session.flush()
    return Analysis(
        user_id=user_id,
        activity_id=activity.id,
        analysis_type="post_workout",
        subject_date=day,
        generated_at_utc=datetime.combine(day, datetime.min.time()) + timedelta(hours=18),
        prompt_version="test",
        verdict=None,
        context_packet={
            "intervals": intervals,
            "plannedWorkoutIr": {"workoutType": workout_type},
            "postRideCheckIn": {"rpe": 6},
        },
        output_markdown="read",
        raw_response={},
    )


def _morning(user_id: uuid.UUID, day: date, colour: str) -> Analysis:
    return Analysis(
        user_id=user_id,
        activity_id=None,
        analysis_type="morning",
        subject_date=day,
        generated_at_utc=datetime.combine(day, datetime.min.time()) + timedelta(hours=7),
        prompt_version="test",
        verdict=colour,
        context_packet={"verdict": {"status": colour, "engine": "graded"}},
        output_markdown="brief",
        raw_response={},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("recovery_week_ahead", [True, False])
async def test_on_postgres_the_review_holds_the_note(
    db_conn: AsyncConnection, recovery_week_ahead: bool
) -> None:
    async with AsyncSession(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    ) as session:
        player = Profile(
            id=uuid.uuid4(),
            display_name=f"Progress Hold {uuid.uuid4().hex[:6]}",
            role=UserRole.admin,
            timezone="Europe/London",
            is_active=True,
        )
        session.add(player)
        await session.flush()
        # Three clean key sessions with Green mornings after, as the note asks for.
        for day, intervals, kind in (
            (date(2032, 6, 8), [_interval(128)] * 18, "bike_vo2"),
            (date(2032, 6, 10), [_interval(90)] * 3, "bike_sweet_spot"),
            (date(2032, 6, 11), [_interval(90)] * 3, "bike_sweet_spot"),
            (date(2032, 6, 12), [_interval(180)] * 5, "bike_endurance"),
        ):
            session.add(await _ride(session, player.id, day, intervals, kind))
        for offset in range(5):
            session.add(_morning(player.id, date(2032, 6, 9) + timedelta(offset), "Green"))
        session.add(
            PlanBlock(
                user_id=player.id,
                name="Week 4",
                block_type="recovery" if recovery_week_ahead else "build",
                start_date=date(2032, 6, 14),
                end_date=date(2032, 6, 20),
                goals_json={},
            )
        )
        await session.flush()
        signal = await ReviewService(session)._progress_signal(player.id, REVIEW_DAY)

    assert [s["date"] for s in signal["hardWork"]["sessions"]] == [
        "2032-06-08",
        "2032-06-10",
        "2032-06-11",
    ]
    if recovery_week_ahead:
        assert (signal["readyToProgress"], signal["note"], signal["heldBecause"]) == (
            False,
            None,
            HOLD_LIGHT_WEEK,
        )
    else:
        # A build week ahead, no test near: the note is due.
        assert (signal["readyToProgress"], signal["note"]) == (True, READY_NOTE)


@pytest.mark.asyncio
async def test_on_postgres_a_planned_test_within_four_weeks_holds_the_note(
    db_conn: AsyncConnection,
) -> None:
    async with AsyncSession(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    ) as session:
        player = Profile(
            id=uuid.uuid4(),
            display_name=f"Progress Test {uuid.uuid4().hex[:6]}",
            role=UserRole.admin,
            timezone="Europe/London",
            is_active=True,
        )
        session.add(player)
        await session.flush()
        session.add(
            PlannedWorkout(
                user_id=player.id,
                workout_date=REVIEW_DAY + timedelta(days=15),
                version=1,
                title="FTP Ramp Test",
                workout_type="bike_threshold",
                status="planned",
                is_active=True,
                planned_duration_min=30,
                structured_workout={"test": "ramp"},
                source="test",
            )
        )
        await session.flush()
        assert await ReviewService(session)._next_test(player.id, REVIEW_DAY) == (
            REVIEW_DAY + timedelta(days=15)
        )
