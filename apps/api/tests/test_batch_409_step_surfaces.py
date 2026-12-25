"""Batch 409: the step reaches every place the repeat does, and is read from what he rode.

The line goes wherever Batch 408's repeat line goes (the brief, Home, the Today card), the
ride sent to Zwift carries the plan's session at the step, and on Postgres the step is read
from the ride delivered to his trainer. Every date, dose and session here is invented.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import Analysis, PlanBlock, PlannedWorkout, WorkoutDeliveryProposal
from src.models.profile import Profile
from src.services.brief_check import check_brief
from src.services.daily_loop_envelope import _serialize_analysis
from src.services.disruption_cause import cause_line
from src.services.dumbbell_line import dumbbell_lines
from src.services.executable_coaching import (
    ExecutableCoachingService,
    MorningContext,
    carried_id,
    morning_ir,
    stored_repeats,
)
from src.services.holiday_return import return_line
from src.services.morning_analysis import MorningAnalysisService
from src.services.morning_verdict import graded_verdict_adjustment_packet
from src.services.plain_words_repair import finish_brief
from src.services.return_after_break import floor_line, step_line
from src.services.return_floor_line import (
    DUE_ACTIONS,
    PACKET_KEY,
    STEP_PACKET_KEY,
    due_steps,
    floor_lines,
    place_floor_line,
    strip_floor_line,
)
from src.services.return_restructure import load_step_caps
from src.services.verdict_grading import ACTION_AS_PLANNED, ACTION_EASE_HARD
from src.services.verdict_scaling import adjust_ir_for_verdict
from src.services.workout_delivery import build_structured_workout_ir
from tests.test_batch_404_holiday_cause import BRIEF
from tests.test_batch_404_holiday_cause import _analysis as _stored
from tests.test_batch_405_dumbbells_said_plainly import HARD_RIDE
from tests.test_batch_406_eased_return import _all_three
from tests.test_batch_409_return_steps import PLAN, START, TYPES, _fri, _wed
from tests.test_executable_coaching import _seed_profile

LINE = step_line("sweet_spot", date(2026, 3, 18))
REPEAT = floor_line("vo2", date(2026, 2, 11), 2)


def _step(planned_id: str = "r2", line: str = LINE, source_id: str | None = None) -> dict[str, Any]:
    return {
        "plannedWorkoutId": planned_id,
        "kind": "sweet_spot",
        "sessionTitle": "Invented sweet spot",
        "stepOfId": source_id or str(uuid.uuid4()),
        "stepOfDate": "2026-02-27",
        "stepOfTitle": "Invented step",
        "lastId": str(uuid.uuid4()),
        "lastDate": "2026-03-18",
        "lastTitle": "Invented last",
        "line": line,
    }


def _due_packet(action: str = ACTION_EASE_HARD) -> dict[str, Any]:
    """404's holiday line, 406's first-days-back line and 405's dumbbell line all due, a
    hard sweet spot eased, and that sweet spot capped one step up from his last one."""
    packet = _all_three()
    graded = dict(packet["verdict"]["graded"])
    graded["actions"] = [{**HARD_RIDE, "action": action}, *graded["actions"][1:]]
    packet["verdict"] = {**packet["verdict"], "graded": graded}
    packet[STEP_PACKET_KEY] = [_step()]
    return packet


# -- the line ------------------------------------------------------------------------------


def test_the_step_line_is_due_where_a_repeat_would_be() -> None:
    assert floor_lines(_due_packet()) == [LINE]
    assert floor_lines(_due_packet(ACTION_AS_PLANNED)) == [LINE]
    assert floor_lines(_due_packet("move_or_hold")) == [LINE]
    for action in ("recovery", "pick_zone2_or_tempo", "off_the_bike", "move_test"):
        assert floor_lines(_due_packet(action)) == []
        assert due_steps(_due_packet(action)) == []
    before = _due_packet()
    del before[STEP_PACKET_KEY]
    assert floor_lines(before) == []


def test_both_kinds_of_line_show_repeats_first() -> None:
    packet = _due_packet()
    packet[PACKET_KEY] = [
        {**_step(), "line": REPEAT, "repeatOfId": "x", "stepOfId": None, "kind": "vo2"}
    ]
    assert floor_lines(packet) == [REPEAT, LINE]


@pytest.mark.asyncio
async def test_holiday_line_then_return_line_then_the_step_then_the_dumbbell_line() -> None:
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


def test_home_is_sent_the_step_line() -> None:
    assert _serialize_analysis(_stored(_due_packet()), in_plan_week=True).verdictRepeats == [LINE]
    quiet = _serialize_analysis(_stored(_due_packet("recovery")), in_plan_week=True)
    assert quiet.verdictRepeats == []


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


def _context(ride: PlannedWorkout, status: str, action: str, source_id: str) -> MorningContext:
    packet = {
        "verdict": {"graded": {"actions": [{"plannedWorkoutId": str(ride.id), "action": action}]}},
        STEP_PACKET_KEY: [_step(str(ride.id), source_id=source_id)],
    }
    return MorningContext(
        status=status,
        graded=True,
        actions={str(ride.id): action},
        seen=frozenset({str(ride.id)}),
        repeats=stored_repeats(packet),
    )


def test_a_green_morning_sends_the_step_under_its_own_name() -> None:
    today = _ride(PLAN[8][1], "Invented sweet spot W8", _fri(8))
    step = _ride(PLAN[4][1], "Invented sweet spot W4", _fri(4))
    base, source = build_structured_workout_ir(today), build_structured_workout_ir(step)
    context = _context(today, "Green", ACTION_AS_PLANNED, str(step.id))
    assert carried_id(context.repeat_for(today)) == str(step.id)

    ir = morning_ir(base, context, today, companion_session=False, repeat_source_ir=source)

    assert ir["origin"] == "return_step"
    assert ir["steps"] == source["steps"]
    assert ir["name"] == "Invented sweet spot W4"  # the plan's own name, no "Repeat:"
    assert ir["plannedWorkoutId"] == str(today.id)
    assert ir["workoutDate"] == _fri(8).isoformat()
    assert ir["adjustment"]["changed"] is True
    assert ir["adjustment"]["repeatLine"] == LINE  # what the Today card shows
    assert ir["adjustment"]["stepOf"]["plannedWorkoutId"] == str(step.id)
    assert "repeatOf" not in ir["adjustment"]


def test_an_amber_morning_eases_the_step_and_keeps_its_note() -> None:
    today = _ride(PLAN[8][1], "Invented sweet spot W8", _fri(8))
    step = _ride(PLAN[4][1], "Invented sweet spot W4", _fri(4))
    source = build_structured_workout_ir(step)

    ir = morning_ir(
        build_structured_workout_ir(today),
        _context(today, "Amber", ACTION_EASE_HARD, str(step.id)),
        today,
        companion_session=False,
        repeat_source_ir=source,
    )

    assert ir["origin"] == "graded_amber_ease"
    assert ir["totalDurationSec"] == source["totalDurationSec"]  # the step's length
    assert ir["adjustment"]["repeatLine"] == LINE
    assert ir["adjustment"]["stepOf"]["plannedWorkoutId"] == str(step.id)


def test_the_figures_the_brief_quotes_ease_the_step() -> None:
    today = _ride(PLAN[8][1], "Invented sweet spot W8", _fri(8))
    step = _ride(PLAN[4][1], "Invented sweet spot W4", _fri(4))
    graded = SimpleNamespace(
        status="Amber", actions=[SimpleNamespace(session_id=str(today.id), action=ACTION_EASE_HARD)]
    )

    plain = graded_verdict_adjustment_packet(graded, [today])
    stepped = graded_verdict_adjustment_packet(graded, [today], steps={str(today.id): step})

    assert plain is not None and stepped is not None
    assert stepped["stepOf"] == {
        "plannedWorkoutId": str(step.id),
        "workoutDate": _fri(4).isoformat(),
        "title": "Invented sweet spot W4",
    }
    assert "stepOf" not in plain
    assert stepped != {**plain, "stepOf": stepped["stepOf"]}  # eased from the step's work


# -- on Postgres: what he rode, and the ride proposed -------------------------------------


async def _seed(
    db_conn: AsyncConnection, user_id: uuid.UUID, *, eased: bool = False
) -> dict[str, uuid.UUID]:
    """409's invented block: W1 W2 done, W4 W5 skipped (a break); W7's VO₂ cut back in
    the interval editor to W2's and ridden as edited (or eased by an Amber morning); W7's
    sweet spot ridden as the plan wrote it; W8 still to come."""

    ids: dict[str, uuid.UUID] = {}
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        for index, block_type in enumerate(TYPES):
            week = index + 1
            block = PlanBlock(
                id=uuid.uuid4(),
                user_id=user_id,
                name=f"Invented W{week:02d}",
                version=1,
                sequence_index=week,
                block_type=block_type,
                start_date=START + timedelta(weeks=index),
                end_date=START + timedelta(weeks=index, days=6),
                goals_json={},
                raw_plan={},
            )
            session.add(block)
            status = (
                "completed" if week in {1, 2, 7} else "skipped" if week in {4, 5} else "planned"
            )
            for key, day, structured, workout_type in (
                ("v", _wed(week), PLAN[week][0], "bike_vo2"),
                ("s", _fri(week), PLAN[week][1], "bike_sweet_spot"),
            ):
                row_id = uuid.uuid4()
                ids[f"{key}{week}"] = row_id
                session.add(
                    PlannedWorkout(
                        id=row_id,
                        user_id=user_id,
                        plan_block_id=block.id,
                        workout_date=day,
                        version=1,
                        title=f"Invented {key}{week}",
                        workout_type=workout_type,
                        status=status,
                        is_active=not (key == "v" and week == 7),
                        planned_duration_min=80,
                        intensity_target=None,
                        structured_workout=structured,
                        source="block_generator_lock",
                    )
                )
        edited = PlannedWorkout(
            id=uuid.uuid4(),
            user_id=user_id,
            workout_date=_wed(7),
            version=2,
            title="Invented v7, cut back",
            workout_type="bike_vo2",
            status="completed",
            is_active=True,
            planned_duration_min=70,
            intensity_target=None,
            structured_workout=PLAN[2][0],
            source="interval_editor",
        )
        session.add(edited)
        ids["v7edit"] = edited.id
        ride = build_structured_workout_ir(edited)
        ride["origin"] = "interval_editor"
        if eased:
            ride = adjust_ir_for_verdict(ride, "Amber", graded=True)
        session.add(
            WorkoutDeliveryProposal(
                user_id=user_id,
                planned_workout_id=edited.id,
                planned_workout_version=2,
                workout_date=_wed(7),
                status="pushed",
                proposed_at_utc=datetime(2026, 3, 18, 6, 0),
                pushed_at_utc=datetime(2026, 3, 18, 6, 1),
                intervals_event_id="evt-invented",
                structured_workout_ir=ride,
                intervals_payload={},
                zwo_xml="",
            )
        )
        # A later proposal for the same ride that never reached his trainer: not read.
        session.add(
            WorkoutDeliveryProposal(
                user_id=user_id,
                planned_workout_id=edited.id,
                planned_workout_version=2,
                workout_date=_wed(7),
                status="proposed",
                proposed_at_utc=datetime(2026, 3, 18, 6, 30),
                structured_workout_ir={
                    **ride,
                    "steps": build_structured_workout_ir(
                        PlannedWorkout(
                            id=uuid.uuid4(),
                            workout_date=_wed(7),
                            version=1,
                            title="x",
                            workout_type="bike_vo2",
                            structured_workout=PLAN[8][0],
                            intensity_target=None,
                        )
                    )["steps"],
                    "origin": "interval_editor",
                },
                intervals_payload={},
                zwo_xml="",
            )
        )
        await session.commit()
    return ids


@pytest.mark.asyncio
@pytest.mark.parametrize("eased", [False, True])
async def test_on_postgres_the_step_is_read_from_what_he_rode(
    db_conn: AsyncConnection, eased: bool
) -> None:
    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    ids = await _seed(db_conn, user_id, eased=eased)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        [cap] = await load_step_caps(session, user_id, _wed(8))
        # W7's sweet spot was ridden as the plan wrote it: back on the plan, no step.
        assert await load_step_caps(session, user_id, _fri(8)) == []
    assert cap.session.id == str(ids["v8"])
    assert cap.last.id == str(ids["v7edit"])
    # The plan's own row one step above what he rode (W2's), whether or not an Amber
    # morning eased that ride: an eased day is not a step back.
    assert cap.step.id == str(ids["v4"])


@pytest.mark.asyncio
async def test_on_postgres_the_morning_stores_the_step(db_conn: AsyncConnection) -> None:
    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    ids = await _seed(db_conn, user_id)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        packet = await MorningAnalysisService(session).assemble_context_packet(user, _wed(8))
    actions = {
        item["plannedWorkoutId"]: item["action"] for item in packet["verdict"]["graded"]["actions"]
    }
    assert actions[str(ids["v8"])] in DUE_ACTIONS
    assert packet[PACKET_KEY] == []
    [step] = packet[STEP_PACKET_KEY]
    assert (step["plannedWorkoutId"], step["stepOfId"], step["lastId"]) == (
        str(ids["v8"]),
        str(ids["v4"]),
        str(ids["v7edit"]),
    )
    assert floor_lines(packet) == [step["line"]]


@pytest.mark.asyncio
async def test_on_postgres_a_green_morning_proposes_the_step(db_conn: AsyncConnection) -> None:
    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    ids = await _seed(db_conn, user_id)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        [cap] = await load_step_caps(session, user_id, _wed(8))
        ride_id = str(ids["v8"])
        morning = Analysis(
            user_id=user_id,
            analysis_type="morning",
            subject_date=_wed(8),
            generated_at_utc=datetime(2026, 3, 25, 7, 0, tzinfo=UTC).replace(tzinfo=None),
            prompt_version="morning-analysis-test",
            verdict="Green",
            context_packet={
                "subjectDate": _wed(8).isoformat(),
                "verdict": {
                    "status": "Green",
                    "engine": "graded",
                    "graded": {
                        "actions": [
                            {
                                "plannedWorkoutId": ride_id,
                                "workoutType": "bike_vo2",
                                "isHard": True,
                                "isKey": True,
                                "action": ACTION_AS_PLANNED,
                            }
                        ]
                    },
                },
                "plannedWorkouts": [{"id": ride_id, "status": "planned"}],
                "restDay": {"isRestDay": False, "insidePlanWeek": True},
                STEP_PACKET_KEY: [cap.to_packet()],
            },
            output_markdown="Green verdict",
            raw_response={},
        )
        session.add(morning)
        await session.commit()

        service = ExecutableCoachingService(session)
        [proposal] = await service.regenerate_for_verdict(user, _wed(8), analysis=morning)
        await session.commit()

        step_row = await session.get(PlannedWorkout, ids["v4"])
        assert step_row is not None
        ir = proposal.structured_workout_ir
        assert proposal.planned_workout_id == ids["v8"]
        assert ir["origin"] == "return_step"
        assert ir["steps"] == build_structured_workout_ir(step_row)["steps"]
        assert ir["name"] == "Invented v4"
        assert ir["adjustment"]["repeatLine"] == cap.line
        assert ir["adjustment"]["stepOf"]["plannedWorkoutId"] == str(ids["v4"])
        # Once proposed, a second run proposes nothing more.
        assert await service.regenerate_for_verdict(user, _wed(8), analysis=morning) == []
        rows = await session.execute(
            select(WorkoutDeliveryProposal).where(WorkoutDeliveryProposal.user_id == user_id)
        )
        count = len(rows.scalars().all())
        assert count == 3  # W7's delivered ride, its unsent proposal, and this one
