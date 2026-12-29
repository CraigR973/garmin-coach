"""Batch 414 — the day as it turned out, in the other reads and on Home.

The strength, walk and stretching reads listed the day's plan by its rows alone, and a row
turns completed only when its own read is written, so a session done an hour earlier could
still be "to do". Home gave every waiting ride the day's first planned ride. And the
strength read was given his lifts in grams, in the watch's order, and named the wrong ones
as his heaviest.

Every date, name and figure here is invented.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import Activity, Analysis
from src.models.profile import Profile
from src.services import post_strength_analysis
from src.services.daily_loop import DailyLoopService
from src.services.daily_loop_envelope import build_envelope
from src.services.post_flexibility_analysis import PostFlexibilityAnalysisService
from src.services.post_strength_analysis import PostStrengthAnalysisService, session_load
from src.services.post_walk_analysis import PostWalkAnalysisService
from src.services.strength_heart_rate import StrengthHeartRateSample, usual_range_review
from src.services.strength_watch import watch_name_for
from tests.test_batch_414_day_sessions import (
    DAY,
    DUMBBELLS,
    SATURDAY,
    VO2,
    _delivered,
    _easy_spin,
    _moved,
    _ride,
    _row,
    _seed,
    _strength,
)

B_TITLE = "Dumbbells B (upper body)"
CIRCUIT = "Daily Bodyweight Workout"


def _other(profile: Profile, name: str, activity_type: str, *, hour: int) -> Activity:
    ride = _ride(name, minutes=30, np=None, hour=hour, user_id=profile.id)
    ride.activity_type = activity_type
    return ride


async def _done_day(session: AsyncSession, profile: Profile) -> None:
    """A ride and the dumbbells, both done, neither with a read of its own yet."""

    session.add_all(
        [
            _row(version=1, user_id=profile.id),
            _row(B_TITLE, "strength", DUMBBELLS, minutes=40, version=2, user_id=profile.id),
            _ride(hour=11, user_id=profile.id),
            _strength(B_TITLE, hour=9, user_id=profile.id),
        ]
    )
    await session.flush()


def _told(packet: dict[str, Any]) -> list[tuple[str, str, str | None]]:
    return sorted(
        (row["title"], row["status"], row.get("whatHappened")) for row in packet["plannedWorkouts"]
    )


DONE = [
    (B_TITLE, "completed", "Done 10:30 to 11:08 (38 min)."),
    ("Z2", "completed", "Done 12:25 to 13:25 (60 min)."),
]


# -- the walk's and the stretching's reads ------------------------------------------------


async def test_a_walk_s_read_knows_what_is_already_done(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    await _done_day(session, profile)
    walk = _other(profile, "Town Walking", "walking", hour=16)
    session.add(walk)
    await session.flush()
    packet = await PostWalkAnalysisService(session).assemble_walk_packet(profile, walk)
    assert _told(packet) == DONE


async def test_a_walk_s_read_never_takes_an_easy_spin_for_the_hard_session(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row("VO₂ (5 × 3:00 @ 116%)", "bike_vo2", VO2, minutes=50, user_id=profile.id)
    spin = _ride(minutes=20, np=140, hour=11, user_id=profile.id)
    walk = _other(profile, "Town Walking", "walking", hour=16)
    session.add_all([row, spin, walk])
    await session.flush()
    session.add(_delivered(row, _easy_spin(row)))
    await session.flush()
    packet = await PostWalkAnalysisService(session).assemble_walk_packet(profile, walk)
    [told] = packet["plannedWorkouts"]
    assert told["whatHappened"] == (
        "Done for the day, in an easier version you were sent: 12:25 to 12:45 (20 min)."
    )


async def test_the_stretching_read_knows_what_is_already_done(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    await _done_day(session, profile)
    stretch = _other(profile, "Yoga", "yoga", hour=18)
    session.add(stretch)
    await session.flush()
    packet = await PostFlexibilityAnalysisService(session).assemble_flexibility_packet(
        profile, stretch
    )
    assert _told(packet) == DONE
    assert all(row["isLive"] for row in packet["plannedWorkouts"])


# -- the strength read ----------------------------------------------------------------------


async def test_dumbbells_done_this_morning_are_not_still_to_do_after_his_circuit(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    await _done_day(session, profile)
    circuit = _strength(CIRCUIT, minutes=18, hour=17, user_id=profile.id)
    session.add(circuit)
    await session.flush()
    packet = await PostStrengthAnalysisService(session).assemble_strength_packet(profile, circuit)
    assert _told(packet) == DONE
    [dumbbells] = packet["dumbbellSessions"]
    assert dumbbells["stillToDo"] is False
    # The dumbbells went with their own activity, so the circuit is compared with nothing.
    assert packet["plannedMatch"] == {"materiallyDifferent": False, "plannedWorkoutId": None}


async def test_his_circuit_alone_leaves_the_dumbbells_to_do(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row(B_TITLE, "strength", DUMBBELLS, minutes=40, user_id=profile.id)
    circuit = _strength(CIRCUIT, minutes=18, hour=9, user_id=profile.id)
    session.add_all([row, circuit])
    await session.flush()
    session.add(_moved(profile, row, source=SATURDAY))
    await session.flush()
    packet = await PostStrengthAnalysisService(session).assemble_strength_packet(profile, circuit)
    assert packet["dumbbellSessions"][0]["stillToDo"] is True
    assert packet["plannedMatch"]["materiallyDifferent"] is True
    [told] = packet["plannedWorkouts"]
    assert (told["status"], told["moved"]) == ("planned", "Moved here from Saturday 19 Jun.")
    assert "whatHappened" not in told


def _set(category: str, grams: int | None, *, sets: int = 3, reps: int = 24) -> dict[str, Any]:
    return {"category": category, "sets": sets, "reps": reps, "maxWeight": grams}


def test_his_lifts_are_listed_heaviest_first_in_kilos() -> None:
    load = session_load(
        "Dumbbell Workout",
        [
            _set("BENCH_PRESS", 11_360),
            _set("CORE", 0),
            _set("CURL", 14_240),
            _set("PLANK", None),
            _set("ROW", 17_780),
            _set("TRICEPS_EXTENSION", 11_360, sets=2, reps=18),
        ],
    )
    assert load["weightsRecorded"] is True
    assert [
        (item["exercise"], item["heaviestKg"], item["sets"], item["repsInAll"])
        for item in load["exercises"]
    ] == [
        ("ROW", 17.8, 3, 24),
        ("CURL", 14.2, 3, 24),
        ("BENCH_PRESS", 11.4, 3, 24),
        ("TRICEPS_EXTENSION", 11.4, 2, 18),
        ("CORE", None, 3, 24),
        ("PLANK", None, 3, 24),
    ]
    assert "maxWeight" not in load["exercises"][0]


def _dumbbells(name: str, *, days_ago: int, average: int, peak: int) -> StrengthHeartRateSample:
    return StrengthHeartRateSample(
        activity_id=uuid.uuid4(),
        activity_name=name,
        start_utc=datetime(2032, 6, 15, 9) - timedelta(days=days_ago),
        avg_heart_rate_bpm=average,
        max_heart_rate_bpm=peak,
    )


def test_his_watch_s_dated_names_are_one_workout() -> None:
    """The app names the session on his watch for its day (``watch_name_for``), so every
    week's was a workout of its own and none ever had an earlier one to compare with."""

    earlier = [
        _dumbbells(
            watch_name_for(B_TITLE, DAY - timedelta(days=days)),
            days_ago=days,
            average=80 + index,
            peak=110 + index,
        )
        for index, days in enumerate((35, 28, 21, 14, 7))
    ]
    other = _dumbbells(
        watch_name_for("Dumbbells A (legs and back)", DAY - timedelta(days=3)),
        days_ago=3,
        average=60,
        peak=150,
    )
    today = _dumbbells(watch_name_for(B_TITLE, DAY), days_ago=0, average=82, peak=118)
    review = usual_range_review(today, [*earlier, other, today])
    assert review["sessionsInRange"] == 5
    assert review["averageHeartRate"]["classification"] == "within_usual"
    peak = review["peakHeartRate"]
    assert (peak["classification"], peak["bpmOutsideUsual"]) == ("above_usual", 4)
    assert (peak["usualLowBpm"], peak["usualHighBpm"]) == (110, 114)


def test_the_read_names_his_heaviest_only_from_that_order() -> None:
    rule = " ".join(post_strength_analysis.SESSION_LOAD_RULE.split())
    assert "heaviest first" in rule
    assert "heaviestKg" in rule and "repsInAll" in rule
    assert post_strength_analysis.PROMPT_VERSION.startswith("post-strength-analysis-v15-")


# -- Home ---------------------------------------------------------------------------------------


async def test_a_second_ride_waits_on_home_on_its_own(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row(user_id=profile.id)
    did_it = _ride(minutes=62, hour=11, user_id=profile.id)
    extra = _ride(
        "Town Cycling", minutes=24, np=None, hour=15, user_id=profile.id, activity_type="cycling"
    )
    walk = _other(profile, "Town Walking", "walking", hour=17)
    session.add_all([row, did_it, extra, walk])
    await session.flush()

    async def _waiting() -> dict[str, str | None]:
        snapshot = await DailyLoopService(session).get_snapshot(profile, subject_date=DAY)
        envelope = await build_envelope(profile, snapshot, session)
        return {
            item.activityId: item.plannedWorkoutId
            for item in envelope.data.pendingPostWorkoutActivities
        }

    assert await _waiting() == {
        str(did_it.id): str(row.id),
        str(extra.id): None,
        str(walk.id): None,
    }
    # Once the first ride has its read, the second still does not take the session.
    session.add(
        Analysis(
            user_id=profile.id,
            activity_id=did_it.id,
            planned_workout_id=row.id,
            analysis_type="post_workout",
            subject_date=DAY,
            generated_at_utc=datetime(2032, 6, 15, 13),
            prompt_version="test",
            context_packet={},
            output_markdown="Read.",
            raw_response={},
        )
    )
    await session.flush()
    assert await _waiting() == {str(extra.id): None, str(walk.id): None}


async def test_a_ride_in_place_of_a_session_he_skipped_waits_on_its_own(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row(status="skipped", user_id=profile.id)
    ride = _ride(user_id=profile.id)
    session.add_all([row, ride])
    await session.flush()
    snapshot = await DailyLoopService(session).get_snapshot(profile, subject_date=DAY)
    envelope = await build_envelope(profile, snapshot, session)
    [item] = envelope.data.pendingPostWorkoutActivities
    assert item.plannedWorkoutId is None
