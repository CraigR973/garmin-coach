"""Batch 420: the return rule covers long rides, and compares VO₂ by minutes of hard work.

On the morning, a planned long ride more than 15 minutes above the longest ride he has
actually ridden in the last four weeks is shortened to that. And 120–130% is one level of
VO₂, so 30/15s after a break are no longer read as easier than 30/30s because their power
is five points lower. Every date, dose and session here is invented.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import Activity, Analysis, PlanBlock, PlannedWorkout
from src.models.profile import Profile
from src.services.executable_coaching import ExecutableCoachingService, MorningContext, morning_ir
from src.services.live_ride import LIVE_RIDE_CHANGED, LiveRideReader
from src.services.long_ride_return import (
    LONG_PACKET_KEY,
    capped_workout,
    long_ride_cap,
    settle_caps,
    stored_long_rides,
)
from src.services.morning_analysis import MorningAnalysisService
from src.services.morning_model_view import morning_model_view
from src.services.next_plan import long_zone2, micro_vo2
from src.services.plain_words_repair import finish_brief
from src.services.return_after_break import (
    Session,
    Week,
    above,
    dose,
    fits_inside,
    floor_repeats,
    step_caps,
)
from src.services.return_floor_line import floor_lines, place_floor_line, strip_floor_line
from src.services.return_restructure import load_longest_ride
from src.services.verdict_grading import (
    ACTION_AS_PLANNED,
    ACTION_HOLD_TARGETS,
    ACTION_NO_TRAINING,
    ACTION_OFFER_SHORTER,
    ACTION_SHORTENED_Z2,
)
from src.services.workout_delivery import build_structured_workout_ir
from tests.test_batch_404_holiday_cause import BRIEF
from tests.test_executable_coaching import _seed_profile

SUNDAY = date(2032, 5, 16)
LINE = (
    "Today's long ride is 1 hour 45, not 2 hours 15: the longest you've ridden in the last "
    "four weeks is 1½ hours."
)


def _long(minutes: int = 135, **overrides: Any) -> PlannedWorkout:
    session = long_zone2(minutes)
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "user_id": uuid.uuid4(),
        "workout_date": SUNDAY,
        "version": 1,
        "title": session.title,
        "workout_type": session.workout_type,
        "status": "planned",
        "is_active": True,
        "planned_duration_min": minutes,
        "intensity_target": session.intensity_target,
        "structured_workout": session.structured_workout,
        "source": "block_generator_lock",
    }
    values.update(overrides)
    return PlannedWorkout(**values)


# -- the rule --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("planned", "longest", "minutes"),
    [
        (135, 90, 105),
        (135, 0, 60),
        (120, 30, 60),
        (135, 120, None),  # 15 above the longest is the plan's
        (135, 200, None),
        (135, 115, None),  # five minutes off is not worth a change
        (60, 0, None),  # never below an hour
        (135, None, None),  # nothing to read: the plan stands
    ],
)
def test_the_long_ride_is_at_most_fifteen_minutes_above_the_longest(
    planned: int, longest: int | None, minutes: int | None
) -> None:
    cap = long_ride_cap(_long(planned), longest)
    assert (cap.minutes if cap is not None else None) == minutes


def test_the_words_are_the_signed_off_ones() -> None:
    cap = long_ride_cap(_long(135), 90)
    assert cap is not None and cap.line == LINE
    none = long_ride_cap(_long(120), 0)
    assert none is not None and none.line == (
        "Today's long ride is 1 hour, not 2 hours: you haven't ridden in the last four weeks."
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"source": "operator_edit"},
        {"source": "interval_editor"},
        {"status": "completed"},
        {"status": "skipped"},
        {
            "title": "Z2",
            "planned_duration_min": 60,
            "structured_workout": long_zone2(60).structured_workout,
        },
        {
            "workout_type": "bike_vo2",
            "structured_workout": micro_vo2(8, sets=3, reps=12, pct=125).structured_workout,
        },
    ],
)
def test_a_ride_he_or_craig_set_and_any_other_ride_is_kept(overrides: dict[str, Any]) -> None:
    assert long_ride_cap(_long(135, **overrides), 0) is None


def test_the_shorter_ride_only_loses_steady_riding() -> None:
    row = _long(135)
    capped = capped_workout(row, 105)
    before, after = build_structured_workout_ir(row), build_structured_workout_ir(capped)
    assert after["totalDurationSec"] == 105 * 60
    assert (after["steps"][0], after["steps"][2]) == (before["steps"][0], before["steps"][2])
    assert after["steps"][1]["powerStartPct"] == before["steps"][1]["powerStartPct"]
    assert (after["plannedWorkoutId"], capped.planned_duration_min) == (str(row.id), 105)
    assert "85 min @" in capped.structured_workout["summary"]
    # The plan's own row is never touched.
    assert (row.planned_duration_min, row.structured_workout["steps"][1]["minutes"]) == (135, 115)


# -- which mornings --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("longest", "action", "kept", "settled"),
    [
        (90, ACTION_AS_PLANNED, True, ACTION_AS_PLANNED),
        (90, ACTION_HOLD_TARGETS, True, ACTION_HOLD_TARGETS),
        # Three quarters of 135 is inside the cap: the tired morning's own offer stands.
        (90, ACTION_OFFER_SHORTER, False, ACTION_OFFER_SHORTER),
        # An hour is shorter than the offer: the hour is the ride, with nothing to pick.
        (30, ACTION_OFFER_SHORTER, True, ACTION_AS_PLANNED),
        (90, ACTION_SHORTENED_Z2, False, ACTION_SHORTENED_Z2),
        (30, ACTION_SHORTENED_Z2, True, ACTION_SHORTENED_Z2),
        (30, ACTION_NO_TRAINING, False, ACTION_NO_TRAINING),
    ],
)
def test_the_shorter_of_the_morning_and_the_cap_wins(
    longest: int, action: str, kept: bool, settled: str
) -> None:
    row = _long(135)
    cap = long_ride_cap(row, longest)
    assert cap is not None
    caps, actions = settle_caps([cap], {str(row.id): action})
    assert bool(caps) is kept
    assert actions.get(str(row.id), action) == settled


def _packet(row: PlannedWorkout, action: str = ACTION_AS_PLANNED) -> dict[str, Any]:
    cap = long_ride_cap(row, 90)
    assert cap is not None
    return {
        "verdict": {"graded": {"actions": [{"plannedWorkoutId": str(row.id), "action": action}]}},
        LONG_PACKET_KEY: [cap.to_packet()],
    }


def test_the_line_goes_where_a_repeats_line_goes() -> None:
    packet = _packet(_long())
    assert floor_lines(packet) == [LINE]
    assert floor_lines(_packet(_long(), ACTION_SHORTENED_Z2)) == []
    placed = place_floor_line(packet, BRIEF)
    assert placed.count(LINE) == 1
    assert place_floor_line(packet, placed) == placed
    assert LINE not in strip_floor_line(placed)
    none = long_ride_cap(_long(120), 0)
    assert none is not None
    assert none.line not in strip_floor_line(f"## Today's call\n\nRide.\n\n{none.line}\n\nMore.")


def test_the_model_never_sees_the_apps_line() -> None:
    assert LONG_PACKET_KEY not in morning_model_view({**_packet(_long()), "plannedWorkouts": []})


# -- the ride sent ---------------------------------------------------------------------------


def _context(row: PlannedWorkout, status: str, action: str, longest: int = 90) -> MorningContext:
    cap = long_ride_cap(row, longest)
    assert cap is not None
    return MorningContext(
        status=status,
        graded=True,
        actions={str(row.id): action},
        seen=frozenset({str(row.id)}),
        long_rides=stored_long_rides({LONG_PACKET_KEY: [cap.to_packet()]}),
    )


@pytest.mark.parametrize("status", ["Green", "Amber"])
def test_the_ride_sent_is_the_shorter_one(status: str) -> None:
    row = _long()
    ir = morning_ir(
        build_structured_workout_ir(row),
        _context(row, status, ACTION_AS_PLANNED),
        row,
        companion_session=False,
    )
    assert (ir["origin"], ir["totalDurationSec"]) == ("return_long", 105 * 60)
    assert ir["adjustment"]["changed"] is True
    assert ir["adjustment"]["repeatLine"] == LINE
    assert (ir["plannedWorkoutId"], ir["name"]) == (str(row.id), "Long Z2")


def test_a_red_morning_shortens_the_shorter_ride() -> None:
    row = _long()
    ir = morning_ir(
        build_structured_workout_ir(row),
        _context(row, "Red", ACTION_SHORTENED_Z2, longest=30),
        row,
        companion_session=False,
    )
    assert ir["origin"] == "red_endurance_hold"
    assert ir["totalDurationSec"] < 60 * 60


def test_a_rest_day_and_a_finished_ride_send_nothing() -> None:
    row = _long()
    context = _context(row, "Green", ACTION_AS_PLANNED)
    assert context.long_for(row) is not None
    assert replace(context, rest_day=True).long_for(row) is None
    row.status = "completed"
    assert context.long_for(row) is None


# -- on Postgres -----------------------------------------------------------------------------


def _ride(
    user_id: uuid.UUID, days_ago: int, minutes: float, kind: str = "virtual_ride"
) -> Activity:
    return Activity(
        user_id=user_id,
        garmin_activity_id=8_000_000 + days_ago,
        activity_name="Invented",
        activity_type=kind,
        start_utc=datetime(2032, 5, 16, 10, 0) - timedelta(days=days_ago),
        duration_sec=minutes * 60,
        raw_summary={},
    )


async def _seed(
    db_conn: AsyncConnection, user_id: uuid.UUID, rides: list[Activity], planned: int = 135
) -> PlannedWorkout:
    row = _long(planned, user_id=user_id)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        session.add(
            PlanBlock(
                id=uuid.uuid4(),
                user_id=user_id,
                name="Invented W01",
                version=1,
                sequence_index=1,
                block_type="build",
                start_date=SUNDAY - timedelta(days=6),
                end_date=SUNDAY,
                goals_json={},
                raw_plan={},
            )
        )
        session.add_all([row, *rides])
        await session.commit()
    return row


@pytest.mark.asyncio
async def test_on_postgres_only_rides_of_the_last_four_weeks_count(
    db_conn: AsyncConnection,
) -> None:
    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    await _seed(
        db_conn,
        user_id,
        [
            _ride(user_id, 0, 170),  # today's own ride is not what he last rode
            _ride(user_id, 6, 89),
            _ride(user_id, 28, 98),
            _ride(user_id, 29, 160),
            _ride(user_id, 2, 190, "walking"),
        ],
    )
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        assert await load_longest_ride(session, user_id, SUNDAY) == 100
        assert await load_longest_ride(session, user_id, SUNDAY - timedelta(days=60)) == 0


@pytest.mark.asyncio
async def test_on_postgres_a_ride_ticked_off_with_no_recording_is_not_a_gap(
    db_conn: AsyncConnection,
) -> None:
    """No recorded ride but a completed session: the recording is missing, so the app
    cannot say he hasn't ridden, and the plan stands."""

    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    await _seed(db_conn, user_id, [])
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        session.add(
            _long(user_id=user_id, workout_date=SUNDAY - timedelta(days=7), status="completed")
        )
        await session.commit()
        assert await load_longest_ride(session, user_id, SUNDAY) is None


@pytest.mark.asyncio
async def test_on_postgres_the_morning_reads_and_offers_the_shorter_ride(
    db_conn: AsyncConnection,
) -> None:
    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    row = await _seed(db_conn, user_id, [_ride(user_id, 6, 90)])
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        packet = await MorningAnalysisService(session).assemble_context_packet(user, SUNDAY)
        assert floor_lines(packet) == [LINE]
        [planned] = packet["plannedWorkouts"]
        assert (planned["id"], planned["plannedDurationMin"]) == (str(row.id), 105)
        week = [
            item
            for day in packet["trainingWeekSoFar"]["days"]
            for item in day["planned"]
            if item["id"] == str(row.id)
        ]
        assert [item["plannedDurationMin"] for item in week] == [105]
        # Nothing the model reads still gives the plan's length.
        # Less the ids, which are random and can hold any three figures.
        shown = morning_model_view(packet)["plannedWorkouts"]
        said = [{k: v for k, v in item.items() if "id" not in k.lower()} for item in shown]
        assert said and "135" not in str(said)
        brief, _repair = await finish_brief(packet, BRIEF, call=None)
        assert brief.count(LINE) == 1

        # The plan's own row is untouched by reading the morning.
        await session.commit()
        stored = await session.get(PlannedWorkout, row.id)
        assert stored is not None and stored.planned_duration_min == 135

        morning = Analysis(
            user_id=user_id,
            analysis_type="morning",
            subject_date=SUNDAY,
            generated_at_utc=datetime(2032, 5, 16, 7, 0),
            prompt_version="morning-analysis-test",
            verdict=packet["verdict"]["status"],
            context_packet=packet,
            output_markdown="x",
            raw_response={},
        )
        session.add(morning)
        await session.commit()
        service = ExecutableCoachingService(session)
        [proposal] = await service.regenerate_for_verdict(user, SUNDAY, analysis=morning)
        await session.commit()
        assert proposal.structured_workout_ir["origin"] == "return_long"
        assert proposal.structured_workout_ir["totalDurationSec"] == 105 * 60
        assert proposal.structured_workout_ir["adjustment"]["repeatLine"] == LINE
        # Asked again, it proposes nothing more.
        assert await service.regenerate_for_verdict(user, SUNDAY, analysis=morning) == []

        # Once on Zwift it is this day's ride, not another day's left behind.
        live = SimpleNamespace(structured_workout_ir=proposal.structured_workout_ir)
        ride = await LiveRideReader(session).read(user_id, stored, live=live)  # type: ignore[arg-type]
        assert ride is not None and ride.state == LIVE_RIDE_CHANGED


# -- VO₂: 120–130% is one level --------------------------------------------------------------

MONDAY = date(2032, 3, 1)
TYPES = ["build", "build", "recovery", "build", "build", "recovery", "build", "build"]
TYPES += ["recovery", "build", "build", "consolidation", "taper"]
VO2 = {
    2: micro_vo2(2, sets=2, reps=10, pct=130),
    4: micro_vo2(4, sets=2, reps=12, pct=130),
    5: micro_vo2(5, sets=3, reps=10, pct=130),
    7: micro_vo2(7, sets=2, reps=16, pct=125),
    8: micro_vo2(8, sets=3, reps=12, pct=125),
    10: micro_vo2(10, sets=4, reps=10, pct=125),
    11: micro_vo2(11, sets=4, reps=10, pct=128),
}


def _weeks() -> list[Week]:
    return [
        Week(
            start=MONDAY + timedelta(weeks=i),
            end=MONDAY + timedelta(weeks=i, days=6),
            block_type=kind,
            sequence_index=i + 1,
            name=f"W{i + 1:02d}",
        )
        for i, kind in enumerate(TYPES)
    ]


def _vo2(week: int, status: str) -> Session:
    built = VO2[week]
    return Session(
        id=f"v{week}",
        workout_date=MONDAY + timedelta(weeks=week - 1, days=1),
        workout_type="bike_vo2",
        status=status,
        title=built.title,
        structured=built.structured_workout,
        intensity_target=built.intensity_target,
        source="block_generator_lock",
    )


def _sessions(missed: set[int], today_week: int) -> list[Session]:
    return [
        _vo2(
            week,
            "planned" if week >= today_week else "skipped" if week in missed else "completed",
        )
        for week in VO2
    ]


def test_more_minutes_at_125_is_above_fewer_at_130() -> None:
    older, newer = dose(_vo2(5, "planned")), dose(_vo2(10, "planned"))
    assert older is not None and newer is not None
    assert above(newer, older) and not above(older, newer)
    assert fits_inside(older, newer) and not fits_inside(newer, older)
    # Outside the band, power still decides, as it did.
    assert above(replace(older, power_pct=140), older)
    assert not above(replace(newer, power_pct=115), older)


def test_after_two_missed_weeks_vo2_repeats_the_last_one() -> None:
    today = MONDAY + timedelta(weeks=9, days=1)  # week 10's VO₂, weeks 7 and 8 missed
    [repeat] = floor_repeats(_weeks(), _sessions({7, 8}, 10), today)
    assert (repeat.repeat_of.id, repeat.missed_weeks) == ("v5", 2)


def test_and_the_next_one_is_the_plans_next_step() -> None:
    sessions = [
        replace(s, structured=VO2[5].structured_workout) if s.id == "v10" else s
        for s in _sessions({7, 8}, 11)
    ]
    today = MONDAY + timedelta(weeks=10, days=1)
    [cap] = step_caps(_weeks(), sessions, _sessions(set(), 1), today, {})
    assert (cap.step.id, cap.last.id) == ("v7", "v10")


def test_no_break_no_change() -> None:
    for week in VO2:
        today = MONDAY + timedelta(weeks=week - 1, days=1)
        sessions = _sessions(set(), week)
        assert floor_repeats(_weeks(), sessions, today) == []
        assert step_caps(_weeks(), sessions, _sessions(set(), 1), today, {}) == []
