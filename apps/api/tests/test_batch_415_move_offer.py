"""Batch 415: when a move is on offer, on real rows, and what Home and the week's box get.

Home hid a later day's move: it asked for the session in today's list. One rule now
decides for every screen (``services.move_offer``), and today's call, its plan lines and the
week's box follow it. Also here, because they read real rows: Reviews' two strength counts,
and the Sunday email's list of points nobody is on. Every row is invented.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import Activity, Analysis, PlannedWorkout
from src.models.operations import ImprovementItem
from src.models.profile import Profile
from src.routers.reviews import _data
from src.services import improvement_items, weekly_digest
from src.services.daily_loop import DailyLoopService
from src.services.daily_loop_envelope import _serialize_analysis, _with_live_offers
from src.services.executable_coaching import ExecutableCoachingService
from src.services.live_ride import LIVE_RIDE_CHANGED
from src.services.morning_analysis import build_today_actions
from src.services.morning_verdict import (
    RED_SUBSTITUTE_PLAN_LINE,
    SECOND_CHOICE_PLAN_LINES,
)
from src.services.move_offer import open_move_offer
from src.services.reviews import PERIOD_WEEKLY, ReviewService
from src.services.todays_call import lines_with_move, todays_call
from src.services.weekly_digest import compose
from src.services.weekly_restructure import (
    PROTECTED_WEEKDAYS,
    SwapSuggestion,
    WeeklyRestructureService,
)
from tests.test_batch_335_swap_replay import SAT, THU, _easy_z2, _seed, _sweet_spot
from tests.test_batch_391_weekly_digest import NOW, _healthy
from tests.test_executable_coaching import _FakeIntervalsClient, _seed_profile

WED = date(2032, 6, 9)
OTHER_LINE = "Keep today's stretching as planned."


def _suggestion(hard: PlannedWorkout, easy: PlannedWorkout) -> SwapSuggestion:
    return SwapSuggestion(
        subject_date=hard.workout_date,
        hard_workout_id=hard.id,
        hard_title=hard.title,
        hard_category="sweet_spot",
        move_to_date=easy.workout_date,
        bring_forward_workout_id=easy.id,
        bring_forward_title=easy.title,
        bring_forward_category="endurance",
    )


def _morning(
    day: date, hard: PlannedWorkout, easy: PlannedWorkout, *, holiday: bool = False
) -> Analysis:
    """A stored Red morning on ``day`` that offers to swap ``hard`` with ``easy``.

    Built as the morning builds it: the call, then the plan lines, from the packet."""

    today = hard.workout_date == day
    swap = _suggestion(hard, easy)
    actions = [{"plannedWorkoutId": str(hard.id), "action": "recovery"}] if today else []
    packet: dict[str, Any] = {
        "subjectDate": day.isoformat(),
        "restDay": {
            "isRestDay": not today,
            "reason": "holiday" if holiday else None if today else "planned_rest",
            "insidePlanWeek": True,
            "insideHolidayWindow": holiday,
        },
        "plannedWorkouts": (
            [{"id": str(hard.id), "status": "planned", "workoutType": hard.workout_type}]
            if today
            else []
        ),
        "verdict": {
            "engine": "graded",
            "status": "Red",
            "acutePhysiology": {},
            "graded": {
                "floor": None,
                "domains": [],
                "references": {},
                "actions": [{**item, "isHard": True} for item in actions],
            },
            "swapSuggestion": swap.to_packet(),
            "verdictAdjustment": {} if today else None,
            "planAdjustments": [RED_SUBSTITUTE_PLAN_LINE, OTHER_LINE],
            "weeklyMix": {"weekStart": date(2032, 6, 7).isoformat(), "shortfall": None},
        },
    }
    packet["verdict"]["todayActions"] = build_today_actions(
        verdict=packet["verdict"],
        planned_workouts=[hard] if today else [],
        thermal_review={},
        recommend_breathwork=False,
    )
    call = todays_call(packet)
    packet["todaysCall"] = call.to_packet()
    packet["verdict"]["planAdjustments"] = lines_with_move(
        packet["verdict"]["planAdjustments"], call, instead=SECOND_CHOICE_PLAN_LINES
    )
    return Analysis(
        user_id=hard.user_id,
        analysis_type="morning",
        subject_date=day,
        generated_at_utc=datetime(day.year, day.month, day.day, 8, 15),
        prompt_version="morning-analysis-test",
        verdict="Red",
        context_packet=packet,
        output_markdown="Red verdict",
        raw_response={},
    )


async def _home(session: AsyncSession, user: Profile, morning: Analysis, *, today: date) -> Any:
    """What Home is sent on ``today`` with this stored morning."""
    workouts = list(
        await session.scalars(
            select(PlannedWorkout).where(
                PlannedWorkout.user_id == user.id,
                PlannedWorkout.workout_date == today,
                PlannedWorkout.is_active.is_(True),
            )
        )
    )
    snapshot = SimpleNamespace(
        morning_analysis=morning,
        planned_workouts=workouts,
        deliveries=await DailyLoopService(session)._deliveries(user.id, workouts),
    )
    served = await _with_live_offers(
        session, user, snapshot, _serialize_analysis(morning), today=today
    )
    assert served is not None
    return served


def _kinds(served: Any) -> list[str]:
    return [action["kind"] for action in served.todayActions]


# -- a later day's move reaches Home ---------------------------------------------------------


@pytest.mark.asyncio
async def test_a_rest_day_offers_tomorrows_move_until_he_takes_it(
    db_conn: AsyncConnection,
) -> None:
    user_id = uuid.uuid4()
    thursday, saturday = _sweet_spot(user_id, THU), _easy_z2(user_id, SAT)
    await _seed(db_conn, thursday, saturday)
    fake = _FakeIntervalsClient()
    sentence = "One for the week: swap tomorrow's hard session with Saturday's easy ride."

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        service = ExecutableCoachingService(session, intervals_client=fake)
        await service.reconcile_deliveries(user, start_date=THU, end_date=SAT)
        morning = _morning(WED, thursday, saturday)
        session.add(morning)
        await session.commit()

        offered = await _home(session, user, morning, today=WED)
        assert offered.swapSuggestion["hardWorkoutId"] == str(thursday.id)
        assert _kinds(offered) == ["apply_swap"]
        assert offered.todayActions[0]["plannedWorkoutId"] == str(thursday.id)
        assert offered.todaysCall["headline"] == "Rest day"
        assert offered.todaysCall["weekMove"] == sentence
        # The move has its own button, so its sentence is not in the box over the ride's.
        assert morning.context_packet["verdict"]["planAdjustments"][0] == sentence
        assert offered.planAdjustments == [RED_SUBSTITUTE_PLAN_LINE, OTHER_LINE]
        assert offered.weeklyMix["move"]["workoutId"] == str(thursday.id)
        assert offered.weeklyMix["move"]["message"].startswith(
            "Not moved yet: your Sweet Spot session is still on Thursday."
        )

        await service.swap_day(user, planned_workout_id=thursday.id, target_date=SAT)

        taken = await _home(session, user, morning, today=WED)
        assert taken.swapSuggestion is None and _kinds(taken) == []
        assert taken.todaysCall == {
            key: value for key, value in offered.todaysCall.items() if key != "weekMove"
        }
        assert taken.planAdjustments == [RED_SUBSTITUTE_PLAN_LINE, OTHER_LINE]
        assert "move" not in taken.weeklyMix and taken.weeklyMix["shortfall"] is None


# -- today's move, and the easier ride taken instead ------------------------------------------


@pytest.mark.asyncio
async def test_taking_the_easy_spin_gives_the_morning_its_own_words_back(
    db_conn: AsyncConnection,
) -> None:
    user_id = uuid.uuid4()
    thursday, saturday = _sweet_spot(user_id, THU), _easy_z2(user_id, SAT)
    await _seed(db_conn, thursday, saturday)
    fake = _FakeIntervalsClient()

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        service = ExecutableCoachingService(session, intervals_client=fake)
        await service.reconcile_deliveries(user, start_date=THU, end_date=SAT)
        morning = _morning(THU, thursday, saturday)
        session.add(morning)
        await session.commit()

        offered = await _home(session, user, morning, today=THU)
        assert offered.todaysCall["headline"] == "Swap recommended"
        assert _kinds(offered) == ["apply_swap", "approve_ride"]
        # The brief is told the move first. Home's box leaves it out: "Approve & upload"
        # under that box approves the easier ride, and the move has its own button.
        assert morning.context_packet["verdict"]["planAdjustments"] == [
            "Swap today's hard session with Saturday's easy ride and you keep both this week.",
            "If you'd rather not, make today rest or an easy spin.",
            OTHER_LINE,
        ]
        assert offered.planAdjustments == [
            "If you'd rather not, make today rest or an easy spin.",
            OTHER_LINE,
        ]
        assert offered.weeklyMix["move"]["moveToWeekday"] == "Saturday"

        await service.regenerate_for_verdict(user, THU, analysis=morning)
        await service.approve_adjustment(user, planned_workout_id=thursday.id)

        spun = await _home(session, user, morning, today=THU)
        assert (spun.todaysCall["key"], spun.todaysCall["headline"]) == (
            "recovery_day",
            "Recovery day",
        )
        assert spun.swapSuggestion is None and _kinds(spun) == ["approve_ride"]
        assert spun.planAdjustments == [RED_SUBSTITUTE_PLAN_LINE, OTHER_LINE]
        assert "move" not in spun.weeklyMix
        assert spun.weeklyMix["shortfall"]["message"] == (
            "No Sweet Spot session this week. That's the right call while you're recovering, "
            "not a gap to make up."
        )
        # The stored morning is the record of what he was told; only what is served changes.
        assert morning.context_packet["todaysCall"]["headline"] == "Swap recommended"


@pytest.mark.asyncio
async def test_an_earlier_days_record_keeps_the_words_it_was_given(
    db_conn: AsyncConnection,
) -> None:
    user_id = uuid.uuid4()
    thursday, saturday = _sweet_spot(user_id, THU), _easy_z2(user_id, SAT)
    await _seed(db_conn, thursday, saturday)

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        morning = _morning(THU, thursday, saturday)
        session.add(morning)
        await session.commit()

        next_day = await _home(session, user, morning, today=THU + timedelta(days=1))
        assert next_day.todaysCall == morning.context_packet["todaysCall"]
        assert next_day.planAdjustments == morning.context_packet["verdict"]["planAdjustments"]
        # But there is nothing left to tap.
        assert next_day.swapSuggestion is None and _kinds(next_day) == ["approve_ride"]


# -- the one rule --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "still_open"),
    [
        (lambda hard, easy: None, True),
        (lambda hard, easy: setattr(hard, "status", "completed"), False),
        (lambda hard, easy: setattr(hard, "status", "skipped"), False),
        (lambda hard, easy: setattr(hard, "is_active", False), False),
        (lambda hard, easy: setattr(hard, "workout_date", date(2032, 6, 11)), False),
        (lambda hard, easy: setattr(easy, "status", "completed"), False),
        (lambda hard, easy: setattr(easy, "workout_date", date(2032, 6, 13)), False),
    ],
    ids=["untouched", "done", "skipped", "replaced", "moved", "easy done", "easy moved"],
)
async def test_a_move_is_on_offer_while_both_sessions_are_where_it_found_them(
    db_conn: AsyncConnection,
    change: Callable[[PlannedWorkout, PlannedWorkout], None],
    still_open: bool,
) -> None:
    user_id = uuid.uuid4()
    thursday, saturday = _sweet_spot(user_id, THU), _easy_z2(user_id, SAT)
    await _seed_profile(db_conn, user_id)
    morning = _morning(THU, thursday, saturday)
    change(thursday, saturday)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        session.add_all([thursday, saturday])
        await session.commit()
        offer = await open_move_offer(session, user_id, morning, today=THU)
        assert (offer is not None) is still_open
        if offer is not None:
            assert (offer.hard.id, offer.hard_date) == (thursday.id, THU)
            assert (offer.brought_forward.id, offer.move_to_date) == (saturday.id, SAT)


@pytest.mark.asyncio
async def test_nothing_is_offered_on_another_day_on_holiday_or_to_anyone_else(
    db_conn: AsyncConnection,
) -> None:
    user_id = uuid.uuid4()
    thursday, saturday = _sweet_spot(user_id, THU), _easy_z2(user_id, SAT)
    await _seed(db_conn, thursday, saturday)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        ask = open_move_offer
        morning = _morning(THU, thursday, saturday)
        assert await ask(session, user_id, morning, today=THU) is not None
        assert await ask(session, user_id, morning, today=THU + timedelta(days=1)) is None
        assert await ask(session, uuid.uuid4(), morning, today=THU) is None
        assert await ask(session, user_id, None, today=THU) is None
        away = _morning(WED, thursday, saturday, holiday=True)
        assert await ask(session, user_id, away, today=WED) is None
        # The easier ride was taken: Zwift holds a ride changed for this day.
        changed: Any = SimpleNamespace(state=LIVE_RIDE_CHANGED)
        assert (
            await ask(session, user_id, morning, today=THU, live_rides={thursday.id: changed})
            is None
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "swap",
    [
        None,
        "tomorrow",
        {},
        {"hardWorkoutId": "not-an-id", "bringForwardWorkoutId": "x", "moveToDate": "2032-06-12"},
        {"hardWorkoutId": str(uuid.uuid4()), "moveToDate": "2032-06-12"},
        {
            "hardWorkoutId": str(uuid.uuid4()),
            "bringForwardWorkoutId": str(uuid.uuid4()),
            "moveToDate": "Saturday",
        },
        {
            "hardWorkoutId": str(uuid.uuid4()),
            "bringForwardWorkoutId": str(uuid.uuid4()),
            "moveToDate": "2032-06-12",
        },
    ],
    ids=["none", "text", "empty", "no ids", "one id", "no date", "sessions that are gone"],
)
async def test_a_stored_move_that_cannot_be_read_offers_nothing(
    db_conn: AsyncConnection, swap: Any
) -> None:
    user_id = uuid.uuid4()
    morning = _morning(THU, _sweet_spot(user_id, THU), _easy_z2(user_id, SAT))
    morning.context_packet["verdict"]["swapSuggestion"] = swap
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        assert await open_move_offer(session, user_id, morning, today=THU) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("settled", "status"), [("hard", "completed"), ("easy", "skipped")])
async def test_a_session_already_done_or_skipped_is_never_suggested(
    db_conn: AsyncConnection, settled: str, status: str
) -> None:
    user_id = uuid.uuid4()
    thursday, saturday = _sweet_spot(user_id, THU), _easy_z2(user_id, SAT)
    {"hard": thursday, "easy": saturday}[settled].status = status
    await _seed(db_conn, thursday, saturday)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        service = WeeklyRestructureService(session)
        assert (
            await service.swap_suggestion_for_day(user, THU, protected_weekdays=PROTECTED_WEEKDAYS)
            is None
        )


# -- Reviews: dumbbells and circuits apart ---------------------------------------------------


@pytest.mark.asyncio
async def test_reviews_counts_his_dumbbells_and_his_circuits_apart(
    db_conn: AsyncConnection,
) -> None:
    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    as_of = date(2032, 6, 13)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        for back, name in ((2, "Dumbbells"), (5, "Dumbbells"), (9, "Dumbbells"), (4, "Circuit")):
            session.add(
                Activity(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    garmin_activity_id=900_000_000 + back,
                    activity_name=name,
                    activity_type="strength_training",
                    start_utc=datetime(2032, 6, 13, 9, 0) - timedelta(days=back),
                    duration_sec=1800,
                    exclude_from_recovery=True,
                    raw_summary={},
                )
            )
        await session.commit()
        user = await session.get(Profile, user_id)
        assert user is not None
        preview = await ReviewService(session).preview(user, PERIOD_WEEKLY, as_of=as_of)
        strength = _data(preview, None).strength
    assert (strength.loadedSessions4w, strength.circuitSessions4w) == (3, 1)
    assert strength.sessions4w == 4


# -- the Sunday email: points nobody is on -----------------------------------------------------


async def _point(
    session: AsyncSession,
    *,
    source: str = "review",
    kind: str = "app_words",
    state: str = "triaged",
    days: int = 20,
    lane: str | None = "fix_alone",
) -> str:
    item_id = await improvement_items.record(
        session,
        source=source,
        kind=kind,
        summary="A sentence that must never be sent",
        fingerprint=f"{kind}:{uuid.uuid4()}",
        words={"mark": "words of his that must never be sent"},
        now=NOW - timedelta(days=days),
    )
    item = await session.get(ImprovementItem, item_id)
    assert item is not None
    item.state, item.lane = state, lane
    if state in improvement_items.CLOSED_STATES:
        item.closed_utc = NOW
    await session.flush()
    return str(item_id)


@pytest.mark.asyncio
async def test_the_email_lists_every_open_point_nobody_is_on_by_code_only(
    db_conn: AsyncConnection,
) -> None:
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        await session.execute(text("DELETE FROM improvement_items"))
        oldest = await _point(session, days=24, state="escalated", lane="craig")
        waiting = await _point(session, days=20)
        his = await _point(session, source="correction", kind="feedback_summary", days=12)
        this_week = await _point(session, days=2)
        # With somebody, or finished: none of these is nobody's.
        for state in ("with_mark", "building", "shipped", "dismissed"):
            await _point(session, state=state)
        data = await weekly_digest.collect(session, now=NOW)

    assert [item["id"] for item in data.waiting] == [oldest, waiting, his]
    assert [finding["id"] for finding in data.findings] == [this_week]
    report = replace(_healthy(), findings=data.findings, waiting=data.waiting)
    body = compose(report)[1]
    listed = body[body.index("NOBODY IS ON THESE") : body.index("CHANGES SHIPPED")]
    lines = [line for line in listed.splitlines() if line.startswith("  • ")]
    assert len(lines) == 3
    assert all(code[:8] in line for code, line in zip([oldest, waiting, his], lines, strict=True))
    assert "waiting since 5 Nov" in lines[0]
    assert "A correction Mark wrote" in lines[2]
    assert "must never be sent" not in body
    # Older points alone are something to look at; one that came in this week is not yet.
    assert compose(replace(_healthy(), waiting=data.waiting))[0].endswith("1 thing to look at")
    new = [{**item, "first_seen_utc": NOW - timedelta(days=1)} for item in data.waiting]
    subject, body = compose(replace(_healthy(), waiting=new))
    assert subject.endswith("all clear") and "waiting since 28 Nov" in body


def test_with_every_point_in_hand_the_list_says_so() -> None:
    subject, body = compose(_healthy())
    listed = body[body.index("NOBODY IS ON THESE") : body.index("CHANGES SHIPPED")]
    assert "- None." in listed
    assert subject == "[Garmin Coach] Weekly digest: all clear"
