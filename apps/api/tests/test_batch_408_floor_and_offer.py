"""Batch 408: the floor reaches the brief, Home and Zwift; the offer is applied in one tap.

Every date, dose and session here is invented.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import Analysis, PlanBlock, PlannedWorkout
from src.models.profile import Profile
from src.services.brief_check import check_brief
from src.services.disruption_cause import cause_line
from src.services.dumbbell_line import dumbbell_lines
from src.services.executable_coaching import MorningContext, morning_ir, stored_repeats
from src.services.holiday_return import return_line
from src.services.plain_words_repair import finish_brief
from src.services.return_after_break import RETURN_SOURCE, floor_line
from src.services.return_floor_line import (
    PACKET_KEY,
    due_repeats,
    floor_lines,
    place_floor_line,
    strip_floor_line,
)
from src.services.return_restructure import (
    AUDIT_TYPE_APPLIED,
    ReturnRestructureService,
    load_floor_repeats,
)
from src.services.verdict_grading import ACTION_EASE_HARD
from src.services.verdict_scaling import ease_graded_amber_power_pct
from src.services.workout_delivery import build_structured_workout_ir
from tests.test_batch_404_holiday_cause import BRIEF
from tests.test_batch_405_dumbbells_said_plainly import HARD_RIDE
from tests.test_batch_406_eased_return import _all_three
from tests.test_batch_408_return_after_break import DOSES, START, TYPES, _week_start
from tests.test_executable_coaching import _seed_profile

LINE = floor_line("sweet_spot", date(2026, 3, 26), 2)


def _repeat(planned_id: str = "r2", line: str = LINE) -> dict[str, Any]:
    return {
        "plannedWorkoutId": planned_id,
        "kind": "sweet_spot",
        "sessionTitle": "Invented sweet spot",
        "repeatOfId": str(uuid.uuid4()),
        "repeatOfDate": "2026-03-26",
        "repeatOfTitle": "Sweet Spot (2 × 35 min @ 85%)",
        "missedBuildWeeks": 2,
        "line": line,
    }


def _due_packet(action: str = ACTION_EASE_HARD) -> dict[str, Any]:
    """404's morning with the holiday line, 406's first-days-back line and 405's dumbbell
    line all due, a hard sweet spot eased, and that sweet spot repeating his last one."""
    packet = _all_three()
    graded = dict(packet["verdict"]["graded"])
    graded["actions"] = [{**HARD_RIDE, "action": action}, *graded["actions"][1:]]
    packet["verdict"] = {**packet["verdict"], "graded": graded}
    packet[PACKET_KEY] = [_repeat()]
    return packet


# -- the line ------------------------------------------------------------------------------


def test_the_line_is_due_only_where_the_ride_is_still_ridden_hard() -> None:
    assert floor_lines(_due_packet()) == [LINE]
    assert floor_lines(_due_packet("as_planned")) == [LINE]
    assert floor_lines(_due_packet("move_or_hold")) == [LINE]
    for action in ("recovery", "pick_zone2_or_tempo", "off_the_bike", "move_test"):
        assert floor_lines(_due_packet(action)) == []
    before = _due_packet()
    del before[PACKET_KEY]
    assert floor_lines(before) == []


@pytest.mark.asyncio
async def test_holiday_line_then_return_line_then_this_one_then_the_dumbbell_line() -> None:
    packet = _due_packet()
    holiday, back, dumbbells = cause_line(packet), return_line(packet), dumbbell_lines(packet)
    assert holiday is not None and back is not None and len(dumbbells) == 1

    finished, _ = await finish_brief(packet, BRIEF, call=None)

    expected = f"{holiday}\n\n{back}\n\n{LINE}\n\n{dumbbells[0]}\n\n"
    assert f"Take the edge off · Some fatigue\n\n{expected}" in finished
    again, _ = await finish_brief(packet, finished, call=None)
    assert again == finished


def test_placing_twice_is_placing_once_and_strip_takes_it_out() -> None:
    packet = _due_packet()
    placed = place_floor_line(packet, BRIEF)
    assert placed.count(LINE) == 1
    assert place_floor_line(packet, placed) == placed
    assert strip_floor_line(placed) == BRIEF


def test_the_check_reads_the_call_without_it() -> None:
    packet = _due_packet()
    plain = check_brief(packet, BRIEF)
    placed = check_brief(packet, place_floor_line(packet, BRIEF))
    assert placed.call_words == plain.call_words
    assert placed.misses == plain.misses


# -- the ride sent to Zwift ----------------------------------------------------------------


def _ride(structured: dict[str, Any], title: str, day: date) -> PlannedWorkout:
    return PlannedWorkout(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        workout_date=day,
        version=1,
        title=title,
        workout_type="bike_sweet_spot",
        status="planned",
        is_active=True,
        planned_duration_min=100,
        intensity_target=None,
        structured_workout=structured,
        source="block_generator_lock",
    )


def _context(ride: PlannedWorkout, status: str, action: str) -> MorningContext:
    packet = {
        "verdict": {"graded": {"actions": [{"plannedWorkoutId": str(ride.id), "action": action}]}},
        PACKET_KEY: [_repeat(str(ride.id))],
    }
    return MorningContext(
        status=status,
        graded=True,
        actions={str(ride.id): action},
        seen=frozenset({str(ride.id)}),
        repeats=stored_repeats(packet),
    )


def test_a_green_morning_sends_the_repeat_with_todays_identity() -> None:
    today = _ride(DOSES[7][1], "Sweet Spot (2 × 40 min @ 86%)", date(2026, 4, 16))
    last = _ride(DOSES[4][1], "Sweet Spot (2 × 35 min @ 85%)", date(2026, 3, 26))
    base, source = build_structured_workout_ir(today), build_structured_workout_ir(last)

    ir = morning_ir(
        base,
        _context(today, "Green", "as_planned"),
        today,
        companion_session=False,
        repeat_source_ir=source,
    )

    assert ir["origin"] == "return_floor"
    assert ir["steps"] == source["steps"]
    assert ir["plannedWorkoutId"] == str(today.id)
    assert ir["workoutDate"] == "2026-04-16"
    assert ir["adjustment"]["changed"] is True
    assert ir["adjustment"]["repeatLine"] == LINE


def test_an_amber_morning_eases_the_repeat_and_keeps_its_note() -> None:
    today = _ride(DOSES[7][1], "Sweet Spot (2 × 40 min @ 86%)", date(2026, 4, 16))
    last = _ride(DOSES[4][1], "Sweet Spot (2 × 35 min @ 85%)", date(2026, 3, 26))
    source = build_structured_workout_ir(last)

    ir = morning_ir(
        build_structured_workout_ir(today),
        _context(today, "Amber", ACTION_EASE_HARD),
        today,
        companion_session=False,
        repeat_source_ir=source,
    )

    assert ir["origin"] == "graded_amber_ease"
    assert ir["totalDurationSec"] == source["totalDurationSec"]  # the repeat's length
    powers = [int(step["powerEndPct"]) for step in ir["steps"]]
    assert 85 not in powers  # the repeat's own work steps are eased...
    assert ease_graded_amber_power_pct(85) in powers  # ...a zone down, as on any Amber
    assert ir["adjustment"]["repeatLine"] == LINE
    assert ir["adjustment"]["changed"] is True


def test_no_repeat_on_a_morning_that_does_something_else_with_the_ride() -> None:
    packet = _due_packet("recovery")
    assert due_repeats(packet) == []
    assert stored_repeats(packet) == {}


# -- on Postgres: the block, the floor, and the offer ---------------------------------------


async def _seed_block(
    db_conn: AsyncConnection, user_id: uuid.UUID, done_weeks: set[int]
) -> dict[str, uuid.UUID]:
    """The invented 2121 block as plan rows: each build week's VO₂ and sweet spot."""
    ids: dict[str, uuid.UUID] = {}
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        for index, kind in enumerate(TYPES):
            block = PlanBlock(
                id=uuid.uuid4(),
                user_id=user_id,
                name=f"Invented W{index + 1:02d}",
                version=1,
                sequence_index=index + 1,
                block_type=kind,
                start_date=START + timedelta(weeks=index),
                end_date=START + timedelta(weeks=index, days=6),
                goals_json={},
                raw_plan={},
            )
            session.add(block)
            week = index + 1
            if week not in DOSES:
                continue
            for offset, (key, structured, workout_type) in enumerate(
                [("v", DOSES[week][0], "bike_vo2"), ("s", DOSES[week][1], "bike_sweet_spot")]
            ):
                row_id = uuid.uuid4()
                ids[f"{key}{week}"] = row_id
                session.add(
                    PlannedWorkout(
                        id=row_id,
                        user_id=user_id,
                        plan_block_id=block.id,
                        workout_date=_week_start(week) + timedelta(days=1 + 2 * offset),
                        version=1,
                        title=f"Invented {key}{week}",
                        workout_type=workout_type,
                        status="completed" if week in done_weeks else "planned",
                        is_active=True,
                        planned_duration_min=90,
                        intensity_target=None,
                        structured_workout=structured,
                        source="block_generator_lock",
                    )
                )
        await session.commit()
    return ids


@pytest.mark.asyncio
async def test_on_postgres_the_floor_reads_the_block(db_conn: AsyncConnection) -> None:
    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    ids = await _seed_block(db_conn, user_id, {1, 2, 4})
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        [repeat] = await load_floor_repeats(session, user_id, _week_start(7) + timedelta(days=3))
    assert repeat.session.id == str(ids["s7"])
    assert repeat.repeat_of.id == str(ids["s4"])
    assert repeat.missed_weeks == 1


@pytest.mark.asyncio
async def test_on_postgres_the_offer_applies_what_he_saw(db_conn: AsyncConnection) -> None:
    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    ids = await _seed_block(db_conn, user_id, {1, 2, 4})
    today = _week_start(6) + timedelta(days=2)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        service = ReturnRestructureService(session)
        offer = await service.offer(user, today)
        assert offer is not None
        with pytest.raises(HTTPException) as refused:
            await service.apply(user, today, "not-what-he-saw", deliver=False)
        assert refused.value.status_code == 409

        result = await service.apply(user, today, offer.fingerprint, deliver=False)

        assert len(result.versioned) == 4
        active = {
            row.workout_date: row
            for row in (
                await session.execute(
                    select(PlannedWorkout).where(
                        PlannedWorkout.user_id == user_id, PlannedWorkout.is_active.is_(True)
                    )
                )
            ).scalars()
        }
        w7_vo2 = active[_week_start(7) + timedelta(days=1)]
        assert (w7_vo2.title, w7_vo2.source, w7_vo2.version) == ("Invented v4", RETURN_SOURCE, 2)
        assert w7_vo2.structured_workout == DOSES[4][0]
        assert active[_week_start(8) + timedelta(days=3)].title == "Invented s5"
        old = await session.get(PlannedWorkout, ids["v7"])
        assert old is not None and old.is_active is False
        [audit] = (
            (
                await session.execute(
                    select(Analysis).where(Analysis.analysis_type == AUDIT_TYPE_APPLIED)
                )
            )
            .scalars()
            .all()
        )
        assert audit.context_packet["lastHardWeekStart"] == _week_start(4).isoformat()
        # Applied: no break is left to offer for, and the floor has nothing above to repeat.
        assert await service.offer(user, today) is None


@pytest.mark.asyncio
async def test_on_postgres_not_now_and_a_symptom_floor_hide_it(db_conn: AsyncConnection) -> None:
    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    await _seed_block(db_conn, user_id, {1, 2, 4})
    today = _week_start(6) + timedelta(days=2)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        service = ReturnRestructureService(session)
        session.add(
            Analysis(
                user_id=user_id,
                analysis_type="morning",
                subject_date=today,
                generated_at_utc=datetime(2026, 4, 8, 6, 30, tzinfo=UTC).replace(tzinfo=None),
                prompt_version="test",
                verdict="Red",
                context_packet={"verdict": {"graded": {"floor": "no_training"}}},
                output_markdown="",
                raw_response={},
            )
        )
        await session.commit()
        assert await service.offer(user, today) is None
        tomorrow = today + timedelta(days=1)
        offer = await service.offer(user, tomorrow)
        assert offer is not None
        await service.dismiss(user, tomorrow, offer.last_done.start)
        assert await service.offer(user, tomorrow) is None
