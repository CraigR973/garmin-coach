"""Batch 405 — his dumbbell sessions said plainly.

Mark's points of 5 Dec 2026: the brief rarely said anything about the day's dumbbell session;
the read of his daily routine compared it at length with the dumbbell session still to do; a
read of the app's own watch workout questioned moves he had done, under Garmin's names for
them; a read said it could not put a session on his watch when it was already there; and
nothing said whether the dumbbells go before or after a ride on the same day.

405.2 the brief's own line on the session; 405.3 the app's move names; 405.4 his routine is
not the dumbbell session; 405.5 the same-day order; 405.6 the read knows what is on his
watch; 405.8 a copy put back on his watch after a swap comes off again when it moves. Every
date, title and figure here is invented.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from src.models.coaching import Activity, Analysis, DailyMetric, PlannedWorkout, Sleep
from src.models.profile import Profile, UserRole
from src.services import brief_chat, post_strength_analysis, post_workout_analysis
from src.services.brief_check import check_brief
from src.services.coach_policy import DUMBBELL_WATCH_RULE, SAME_DAY_ORDER_RULE
from src.services.disruption_cause import cause_line, place_cause_line
from src.services.dumbbell_line import (
    AFTER_RIDE,
    HARD_RIDE_LEGS,
    NOT_ON_WATCH,
    OLD_VERSION,
    ON_WATCH,
    PACKET_KEY,
    STANDS,
    dumbbell_lines,
    place_dumbbell_line,
    strip_dumbbell_line,
)
from src.services.garmin_strength_export import (
    LEGACY_MOVES_A,
    LEGACY_MOVES_B,
    MOVES_A,
    MOVES_B,
    app_move,
    app_workout_session,
    build_garmin_strength_workout,
    every_move,
    plan_moves_text,
    planned_moves,
)
from src.services.morning_analysis import MorningAnalysisService
from src.services.morning_model_view import morning_model_view
from src.services.next_plan import WEEKS, strength
from src.services.plain_words_repair import finish_brief
from src.services.post_strength_analysis import (
    DUMBBELL_SESSION_RULE,
    PostStrengthAnalysisService,
    session_load,
)
from src.services.strength_watch import (
    AUDIT_TYPE,
    STATUS_FAILED,
    STATUS_PLACED,
    STATUS_REMOVED,
    WATCH_BUTTON,
    WATCH_NOT_ON,
    WATCH_OLD_VERSION,
    WATCH_ON,
    StrengthWatchService,
    watch_name_for,
    watch_states,
)
from tests.test_batch_368_strength_as_done import _FakeWatch
from tests.test_batch_404_holiday_cause import BRIEF
from tests.test_batch_404_holiday_cause import DUE as CAUSE_DUE
from tests.test_batch_404_holiday_cause import _packet as _stored_morning

REPO = Path(__file__).resolve().parents[3]
DRAFT = REPO / "docs" / "drafts" / "2026-12-07-batch-405-wording.md"

A_TITLE = "Dumbbells A (legs and back)"
B_TITLE = "Dumbbells B (upper body)"
#: Each session's list of moves as the plan wrote it before Batch 402.
OLD_A = (
    "goblet squat, Romanian deadlift, reverse lunge (each leg), one-arm row (each arm), "
    "calf raise, side plank (30 s each side), low hops (2 × 10, soft landings)"
)
OLD_B = (
    "shoulder press, reverse-grip row, floor press, pullover, curl, triceps extension, "
    "step-up (each leg), dead bug"
)


def _structured(moves: str) -> dict[str, Any]:
    return {
        "format": "strength",
        "summary": f"{moves[0].upper()}{moves[1:]}. 3 × 10, invented effort.",
        "steps": [{"label": f"Dumbbell sets: {moves}", "target": "3 × 10", "minutes": 25}],
    }


def _recorded(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """What his watch records of the app's workout: the categories it was sent, each once."""

    steps = payload["workoutSegments"][0]["workoutSteps"]
    return [
        {
            "category": group["workoutSteps"][0]["category"],
            "subCategory": group["workoutSteps"][0]["exerciseName"],
            "sets": group["numberOfIterations"],
            "reps": group["workoutSteps"][0]["endConditionValue"],
            "maxWeight": 0,
        }
        for group in steps
    ]


# -- 405.3: the app's move names -----------------------------------------------------------------


def test_only_the_apps_own_watch_workout_is_named_back() -> None:
    assert app_workout_session("Dumbbells A · Mon 02 Mar") == "A"
    assert app_workout_session(watch_name_for(B_TITLE, date(2026, 3, 7))) == "B"
    for name in ("Dumbbell Workout", "Daily Bodyweight Workout", A_TITLE, None, ""):
        assert app_workout_session(name) is None


def test_each_session_uses_a_category_once_across_its_old_and_new_moves() -> None:
    for session, current, legacy in (
        ("A", MOVES_A, LEGACY_MOVES_A),
        ("B", MOVES_B, LEGACY_MOVES_B),
    ):
        moves = every_move(session)
        assert moves == current + legacy
        categories = [move.category for move in moves]
        assert len(categories) == len(set(categories)), session


def test_garmins_names_go_back_to_the_apps() -> None:
    assert app_move("B", "BENCH_PRESS").label == "Floor press"  # type: ignore[union-attr]
    assert app_move("B", "FLYE").label == "Pullover"  # type: ignore[union-attr]
    assert app_move("B", "CORE").label == "Dead bug"  # type: ignore[union-attr]
    assert app_move("A", "SQUAT").label == "Goblet squat"  # type: ignore[union-attr]
    # Before Batch 402 both sessions sent a lunge: A's reverse lunge, B's step-up.
    assert app_move("A", "LUNGE").label == "Reverse lunge (each leg)"  # type: ignore[union-attr]
    assert app_move("B", "LUNGE").label == "Step-up (each leg)"  # type: ignore[union-attr]
    assert app_move("A", "BENCH_PRESS") is None


def test_a_plan_rows_moves_are_read_from_its_own_words() -> None:
    for week in WEEKS:
        for session, table in (("A", MOVES_A), ("B", MOVES_B)):
            row = strength(week.strength, session=session)
            text = plan_moves_text(row.structured_workout)
            assert text is not None
            assert planned_moves(session, text) == table, (week.label, session)
    assert [move.label for move in planned_moves("A", OLD_A)][2] == "Reverse lunge (each leg)"
    assert [move.label for move in planned_moves("B", OLD_B)][6] == "Step-up (each leg)"
    # A row that names no hops asks for none, as on his watch (Batch 340.3).
    no_hops = OLD_A.split(", low hops")[0]
    assert all(move.category != "PLYO" for move in planned_moves("A", no_hops))
    # The summary is the fallback for a row without the step.
    assert plan_moves_text({"summary": f"{OLD_B}. 3 × 10, invented."}) == OLD_B
    assert plan_moves_text(None) is None


@pytest.mark.parametrize("session", ["A", "B"])
def test_the_watch_workout_the_app_sends_comes_back_whole(session: str) -> None:
    row = strength(WEEKS[0].strength, session=session)
    moves = MOVES_A if session == "A" else MOVES_B
    payload = build_garmin_strength_workout(
        name=watch_name_for(row.title, date(2026, 3, 2)),
        moves=moves,
        intensity_target=row.intensity_target,
    )
    load = session_load(
        payload["workoutName"],
        _recorded(payload),
        moves_text=plan_moves_text(row.structured_workout),
        current_moves_text=plan_moves_text(row.structured_workout),
    )

    assert [item["exercise"] for item in load["exercises"]] == [move.label for move in moves]
    assert all("category" not in item for item in load["exercises"])
    assert load["appWorkout"] == {
        "session": f"Dumbbells {session}",
        "plannedMoves": [move.label for move in moves],
        "movesMissing": [],
        "movesNotPlanned": [],
        "olderVersion": False,
    }
    shown = str(load)
    for garmin in ("BENCH_PRESS", "FLYE", "CORE", "GOBLET_SQUAT", "HIP_RAISE", "PLYO"):
        assert garmin not in shown


def test_a_move_he_skipped_is_missing_and_one_not_in_the_plan_is_named() -> None:
    sets = [
        {"category": "SHOULDER_PRESS", "sets": 3, "reps": 10},
        {"category": "BENCH_PRESS", "sets": 3, "reps": 10},
        {"category": "LATERAL_RAISE", "sets": 2, "reps": 12},
    ]
    load = session_load("Dumbbells B · Sat 07 Mar", sets, moves_text=OLD_B)
    app = load["appWorkout"]

    assert app["movesMissing"] == [
        "Reverse-grip row",
        "Pullover",
        "Curl",
        "Triceps extension",
        "Step-up (each leg)",
        "Dead bug",
    ]
    assert app["movesNotPlanned"] == ["LATERAL_RAISE"]
    assert app["olderVersion"] is False


def test_the_old_version_done_whole_is_not_a_missing_move() -> None:
    old = build_garmin_strength_workout(
        name="Dumbbells B · Sat 07 Mar",
        moves=tuple(move for move in planned_moves("B", OLD_B)),
        intensity_target="Dumbbells 3 × 10",
    )
    new_b = plan_moves_text(strength(WEEKS[0].strength, session="B").structured_workout)
    load = session_load(
        old["workoutName"], _recorded(old), moves_text=OLD_B, current_moves_text=new_b
    )

    assert load["appWorkout"]["movesMissing"] == []
    assert load["appWorkout"]["olderVersion"] is True
    assert "Step-up (each leg)" in [item["exercise"] for item in load["exercises"]]


def test_any_other_session_keeps_garmins_names_and_no_app_workout() -> None:
    sets = [{"category": "SHOULDER_PRESS", "subCategory": "DUMBBELL_SHOULDER_PRESS", "sets": 3}]
    load = session_load("Dumbbell Workout", sets)

    assert load["exercises"][0]["exercise"] == "DUMBBELL_SHOULDER_PRESS"
    assert load["exercises"][0]["category"] == "SHOULDER_PRESS"
    assert "appWorkout" not in load


# -- 405.4 / 405.6 / 405.5: the read's rules -------------------------------------------------------


def test_the_strength_read_is_told_each_rule_and_its_version_moved() -> None:
    prompt = post_strength_analysis.SYSTEM_PROMPT
    for rule in (DUMBBELL_SESSION_RULE, DUMBBELL_WATCH_RULE, SAME_DAY_ORDER_RULE):
        assert rule in prompt
    assert post_strength_analysis.PROMPT_VERSION == "post-strength-analysis-v15-2026-12-29"
    assert SAME_DAY_ORDER_RULE in post_workout_analysis.SYSTEM_PROMPT
    assert post_workout_analysis.PROMPT_VERSION == "post-workout-analysis-v25-2026-12-29"
    for rule in (SAME_DAY_ORDER_RULE, DUMBBELL_WATCH_RULE):
        assert rule in brief_chat.SYSTEM_PROMPT
    assert brief_chat.PROMPT_VERSION == "coach-chat-v35-2026-12-24"


def _words(text: str) -> str:
    return " ".join(text.split())


def test_the_rules_keep_their_substance() -> None:
    session = _words(DUMBBELL_SESSION_RULE)
    assert "his daily bodyweight routine and never his dumbbell session" in session
    assert "do not compare it with a dumbbell session" in session
    assert "say in one line that it is still to do today" in session
    assert "only when appWorkout.movesMissing names it" in session
    assert "never call a move by another name" in session
    order = _words(SAME_DAY_ORDER_RULE)
    assert "the ride comes first and the dumbbells after it" in order
    assert "Dumbbells A (legs and back) goes after the ride or on another day" in order
    watch = _words(DUMBBELL_WATCH_RULE)
    assert "Never say that you or the app cannot put a session on his watch" in watch
    assert f'"{WATCH_BUTTON}"' in watch


def test_the_button_is_named_as_home_names_it() -> None:
    web = (REPO / "apps" / "web" / "src" / "lib" / "strengthOnWatch.ts").read_text("utf-8")
    assert f'STRENGTH_ON_WATCH_BUTTON = "{WATCH_BUTTON}";' in web


# -- the watch: what is on it (405.6) and what comes off it (405.8) -------------------------------


async def _player(session: AsyncSession) -> Profile:
    player = Profile(
        id=uuid.uuid4(),
        display_name=f"Dumbbells {uuid.uuid4().hex[:6]}",
        role=UserRole.admin,
        timezone="Europe/London",
        is_active=True,
    )
    session.add(player)
    await session.flush()
    return player


def _plan_row(
    player: Profile,
    day: date,
    title: str,
    moves: str,
    *,
    version: int = 1,
    active: bool = True,
    status: str = "planned",
    target: str = "Dumbbells 3 × 10",
) -> PlannedWorkout:
    return PlannedWorkout(
        user_id=player.id,
        workout_date=day,
        version=version,
        title=title,
        workout_type="strength_maintenance",
        status=status,
        is_active=active,
        planned_duration_min=25,
        intensity_target=target,
        structured_workout=_structured(moves),
        source="test",
    )


_CLOCK = iter(datetime(2026, 3, 1, 8, 0) + timedelta(minutes=minute) for minute in range(10_000))


def _event(player: Profile, row: PlannedWorkout, status: str, **fields: Any) -> Analysis:
    return Analysis(
        user_id=player.id,
        activity_id=None,
        analysis_type=AUDIT_TYPE,
        subject_date=row.workout_date,
        generated_at_utc=next(_CLOCK),
        prompt_version="strength-watch:v1",
        verdict=None,
        context_packet={
            "status": status,
            "name": watch_name_for(row.title, row.workout_date),
            "plannedWorkoutId": str(row.id),
            **fields,
        },
        output_markdown="",
        raw_response={},
    )


def _savepoint(db_conn: AsyncConnection) -> AsyncSession:
    return AsyncSession(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )


async def test_on_postgres_what_is_on_his_watch_is_the_latest_event(
    db_conn: AsyncConnection,
) -> None:
    day = date(2026, 3, 2)
    new_b = plan_moves_text(strength(WEEKS[0].strength, session="B").structured_workout) or ""
    async with _savepoint(db_conn) as session:
        player = await _player(session)
        placed = _plan_row(player, day, A_TITLE, OLD_A)
        failed = _plan_row(player, day + timedelta(days=1), A_TITLE, OLD_A)
        removed = _plan_row(player, day + timedelta(days=2), A_TITLE, OLD_A)
        back = _plan_row(player, day + timedelta(days=3), A_TITLE, OLD_A)
        never = _plan_row(player, day + timedelta(days=4), A_TITLE, OLD_A)
        old_b = _plan_row(player, day + timedelta(days=5), B_TITLE, OLD_B, active=False)
        swapped_b = _plan_row(player, day + timedelta(days=5), B_TITLE, new_b, version=2)
        paused = _plan_row(player, day + timedelta(days=6), A_TITLE, OLD_A, active=False)
        resumed = _plan_row(player, day + timedelta(days=6), A_TITLE, OLD_A, version=2)
        session.add_all([placed, failed, removed, back, never, old_b, swapped_b, paused, resumed])
        await session.flush()
        session.add_all(
            [
                _event(player, placed, STATUS_PLACED),
                _event(player, failed, STATUS_FAILED),
                _event(player, removed, STATUS_PLACED),
                _event(player, removed, STATUS_REMOVED),
                _event(player, back, STATUS_PLACED),
                _event(player, back, STATUS_REMOVED),
                _event(player, back, STATUS_PLACED),
                _event(player, old_b, STATUS_PLACED),
                _event(player, paused, STATUS_PLACED),
            ]
        )
        await session.flush()
        rows = [placed, failed, removed, back, never, swapped_b, resumed]
        states = await watch_states(session, player.id, rows)

    assert states == {
        placed.id: WATCH_ON,
        failed.id: WATCH_NOT_ON,
        removed.id: WATCH_NOT_ON,
        back.id: WATCH_ON,
        never.id: WATCH_NOT_ON,
        # The copy is of the version Batch 402 replaced: other moves.
        swapped_b.id: WATCH_OLD_VERSION,
        # The copy is of a version replaced with the same moves and dose: the session itself.
        resumed.id: WATCH_ON,
    }


class _Watch(_FakeWatch):
    def __init__(self) -> None:
        super().__init__()
        self.by_id: dict[str, str] = {}

    def upload_and_schedule_workout(
        self, workout_json: dict[str, object], calendar_date: date
    ) -> Any:
        scheduled = super().upload_and_schedule_workout(workout_json, calendar_date)
        self.by_id[str(scheduled.workout_id)] = str(workout_json["workoutName"])
        return scheduled

    def delete_scheduled_workout(self, workout_id: str | None, schedule_id: str | None) -> None:
        super().delete_scheduled_workout(workout_id, schedule_id)
        self.names.discard(self.by_id.get(str(workout_id), ""))


async def test_on_postgres_a_copy_put_back_after_a_swap_comes_off_when_it_moves(
    db_conn: AsyncConnection,
) -> None:
    monday = date(2026, 3, 2)
    new_b = plan_moves_text(strength(WEEKS[0].strength, session="B").structured_workout) or ""
    async with _savepoint(db_conn) as session:
        player = await _player(session)
        old = _plan_row(player, monday, B_TITLE, OLD_B)
        session.add(old)
        await session.commit()
        watch = _Watch()
        service = StrengthWatchService(session)
        name = watch_name_for(B_TITLE, monday)

        first = await service.put_on_watch(player, today=monday, client=watch)
        assert first.placed == [name]
        # Batch 402's swap: a new version of the same day's session, with other moves.
        old.is_active = False
        swapped = _plan_row(player, monday, B_TITLE, new_b, version=2)
        session.add(swapped)
        await session.commit()
        second = await service.put_on_watch(player, today=monday, client=watch)
        assert (second.removed, second.placed) == ([name], [name])
        assert (await watch_states(session, player.id, [swapped]))[swapped.id] == WATCH_ON
        # Then the swapped session moves to Thursday: the copy put back comes off.
        swapped.is_active = False
        thursday = monday + timedelta(days=3)
        session.add(_plan_row(player, thursday, B_TITLE, new_b, version=1))
        await session.commit()
        third = await service.put_on_watch(player, today=monday, client=watch)

    assert third.removed == [name]
    assert third.placed == [watch_name_for(B_TITLE, thursday)]
    assert watch.deleted == [("w-1", "s-1"), ("w-2", "s-2")]


# -- the strength read's packet (405.3, 405.4, 405.6) ---------------------------------------------


def _strength_activity(
    player: Profile, name: str, day: date, sets: list[dict[str, Any]]
) -> Activity:
    return Activity(
        user_id=player.id,
        garmin_activity_id=int(uuid.uuid4().int % 10**9),
        activity_name=name,
        activity_type="strength_training",
        start_utc=datetime(day.year, day.month, day.day, 10, 0),
        duration_sec=1800,
        avg_heart_rate_bpm=95,
        max_heart_rate_bpm=120,
        exclude_from_recovery=True,
        raw_summary={
            "activityType": {"typeKey": "strength_training"},
            "summarizedExerciseSets": sets,
        },
    )


async def test_on_postgres_the_old_version_done_reads_as_done_and_names_the_old_version(
    db_conn: AsyncConnection,
) -> None:
    day = date(2026, 3, 7)
    new_b = plan_moves_text(strength(WEEKS[0].strength, session="B").structured_workout) or ""
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with session_factory() as session:
        player = await _player(session)
        old = _plan_row(player, day, B_TITLE, OLD_B, active=False)
        current = _plan_row(player, day, B_TITLE, new_b, version=2)
        session.add_all([old, current])
        await session.flush()
        session.add(_event(player, old, STATUS_PLACED, workoutId="w", scheduleId="s"))
        copy = build_garmin_strength_workout(
            name=watch_name_for(B_TITLE, day),
            moves=planned_moves("B", OLD_B),
            intensity_target="Dumbbells 3 × 10",
        )
        activity = _strength_activity(player, copy["workoutName"], day, _recorded(copy))
        session.add(activity)
        await session.commit()

        packet = await PostStrengthAnalysisService(session).assemble_strength_packet(
            player, activity
        )

    load = packet["sessionLoad"]
    assert [item["exercise"] for item in load["exercises"]] == [
        move.label for move in planned_moves("B", OLD_B)
    ]
    assert load["appWorkout"]["movesMissing"] == []
    assert load["appWorkout"]["olderVersion"] is True
    # Batch 414: this is the session he has just done, whether or not its row says so yet.
    assert packet["dumbbellSessions"] == [
        {"title": B_TITLE, "stillToDo": False, "onWatch": WATCH_OLD_VERSION}
    ]


async def test_on_postgres_his_routine_on_a_dumbbell_day_is_told_the_session_is_still_to_do(
    db_conn: AsyncConnection,
) -> None:
    day = date(2026, 3, 9)
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with session_factory() as session:
        player = await _player(session)
        row = _plan_row(player, day, A_TITLE, OLD_A)
        session.add(row)
        await session.flush()
        circuit = _strength_activity(
            player,
            "Daily Bodyweight Workout",
            day,
            [
                {"category": "SQUAT", "sets": 2, "reps": 15, "maxWeight": 0},
                {"category": "PUSH_UP", "sets": 2, "reps": 12, "maxWeight": 0},
            ],
        )
        session.add(circuit)
        await session.commit()

        packet = await PostStrengthAnalysisService(session).assemble_strength_packet(
            player, circuit
        )

    assert packet["sessionLoad"]["kind"] == "circuit"
    assert "appWorkout" not in packet["sessionLoad"]
    assert packet["dumbbellSessions"] == [
        {"title": A_TITLE, "stillToDo": True, "onWatch": WATCH_NOT_ON}
    ]


# -- 405.2: the brief's line -----------------------------------------------------------------------


def _action(
    plan_id: str, title: str, workout_type: str, *, action: str = "as_planned", hard: bool = False
) -> dict[str, Any]:
    return {
        "plannedWorkoutId": plan_id,
        "title": title,
        "workoutType": workout_type,
        "isKey": hard,
        "isHard": hard,
        "action": action,
        "detail": "invented",
    }


def _morning(*actions: dict[str, Any], on_watch: str | None = WATCH_ON) -> dict[str, Any]:
    # 404's stored morning, weeks after its invented holiday: no holiday line is due.
    packet = _stored_morning(date(2026, 4, 20))
    packet["verdict"]["graded"]["actions"] = list(actions)
    if on_watch is not None:
        packet[PACKET_KEY] = [
            {"plannedWorkoutId": item["plannedWorkoutId"], "onWatch": on_watch}
            for item in actions
            if str(item["title"]).startswith("Dumbbells")
        ]
    return packet


A = _action("a1", A_TITLE, "strength_maintenance")
B = _action("b1", B_TITLE, "strength_maintenance")
EASY_RIDE = _action("r1", "Invented Zone 2", "bike_endurance")
HARD_RIDE = _action("r2", "Invented sweet spot", "bike_sweet_spot", hard=True)


def test_the_line_says_it_stands_and_is_on_his_watch() -> None:
    assert dumbbell_lines(_morning(B)) == [
        "Your Dumbbells B (upper body) session stands as planned, and it's on your watch."
    ]


def test_not_on_his_watch_or_an_older_version_says_which_button_to_tap() -> None:
    assert dumbbell_lines(_morning(B, on_watch=WATCH_NOT_ON)) == [
        "Your Dumbbells B (upper body) session stands as planned. It isn't on your watch "
        'yet: tap "Put this week\'s dumbbells on your watch" on Home.'
    ]
    assert dumbbell_lines(_morning(A, on_watch=WATCH_OLD_VERSION)) == [
        "Your Dumbbells A (legs and back) session stands as planned. Your watch has an older "
        'version of it: tap "Put this week\'s dumbbells on your watch" on Home to update it.'
    ]


def test_with_a_ride_to_do_it_goes_after_and_legs_after_hard_efforts_or_another_day() -> None:
    assert dumbbell_lines(_morning(EASY_RIDE, A))[0].endswith(" Do it after your ride.")
    assert dumbbell_lines(_morning(HARD_RIDE, B))[0].endswith(" Do it after your ride.")
    assert dumbbell_lines(_morning(HARD_RIDE, A))[0].endswith(
        " Today's ride has hard efforts, so do it after the ride or on another day."
    )
    # A hard ride eased to an easy one has no hard efforts left in it.
    eased = _action("r3", "Invented VO2", "bike_vo2", action="ease_hard", hard=True)
    assert dumbbell_lines(_morning(eased, A))[0].endswith(" Do it after your ride.")
    # No ride to do today: no order.
    off = _action("r4", "Invented sweet spot", "bike_sweet_spot", action="off_the_bike", hard=True)
    assert dumbbell_lines(_morning(off, B)) == [
        "Your Dumbbells B (upper body) session stands as planned, and it's on your watch."
    ]


def test_no_line_where_the_plans_own_lines_already_say_it_or_the_app_cannot_say() -> None:
    swapped = _action("a2", A_TITLE, "strength_maintenance", action="mobility_instead")
    assert dumbbell_lines(_morning(swapped)) == []
    resting = _action("a3", A_TITLE, "strength_maintenance", action="no_training")
    assert dumbbell_lines(_morning(resting)) == []
    assert dumbbell_lines(_morning(B, on_watch=None)) == []  # stored before Batch 405
    unjudged = _morning(B)
    unjudged["verdict"]["acutePhysiology"] = {"dataSufficiency": {"status": "insufficient_data"}}
    assert dumbbell_lines(unjudged) == []
    other = _action("s1", "Strength maintenance", "strength")
    assert dumbbell_lines(_morning(other)) == []
    assert dumbbell_lines(_morning(B, on_watch="somewhere")) == []


def test_every_line_the_app_writes_is_in_the_draft_and_its_own_pattern() -> None:
    draft = DRAFT.read_text("utf-8")
    for part in (ON_WATCH, OLD_VERSION, NOT_ON_WATCH, AFTER_RIDE, HARD_RIDE_LEGS):
        assert part.strip(" .,") in draft, part
    assert STANDS in draft
    for packet in (
        _morning(B),
        _morning(A, on_watch=WATCH_NOT_ON),
        _morning(HARD_RIDE, A, on_watch=WATCH_OLD_VERSION),
        _morning(EASY_RIDE, B, on_watch=WATCH_OLD_VERSION),
    ):
        for line in dumbbell_lines(packet):
            assert strip_dumbbell_line(f"before\n\n{line}\n\nafter") == "before\n\nafter", line


DUMBBELL_DAY = _morning(EASY_RIDE, B)
LINE = dumbbell_lines(DUMBBELL_DAY)[0]


def test_it_goes_after_the_calls_first_line_and_placing_twice_is_once() -> None:
    placed = place_dumbbell_line(DUMBBELL_DAY, BRIEF)
    first = BRIEF.split("## Today's call\n\n")[1].split("\n")[0]

    assert f"{first}\n\n{LINE}\n\n" in placed
    assert place_dumbbell_line(DUMBBELL_DAY, placed) == placed
    # A morning it is not due takes any copy out, leaving the brief as it was.
    assert place_dumbbell_line(_morning(), placed) == BRIEF


def test_it_follows_the_holiday_line_when_both_are_due() -> None:
    both = {**CAUSE_DUE, PACKET_KEY: DUMBBELL_DAY[PACKET_KEY]}
    graded = {**CAUSE_DUE["verdict"]["graded"], "actions": [EASY_RIDE, B]}
    both["verdict"] = {**CAUSE_DUE["verdict"], "graded": graded}
    holiday = cause_line(both)
    assert holiday is not None

    placed = place_dumbbell_line(both, place_cause_line(both, BRIEF))

    assert f"{holiday}\n\n{LINE}\n\n" in placed
    assert place_dumbbell_line(both, placed) == placed


def test_a_brief_with_no_call_heading_is_left_alone() -> None:
    text = "## Sleep and recovery\n\nFine.\n"
    assert place_dumbbell_line(DUMBBELL_DAY, text) == text


async def test_finishing_the_brief_places_it_and_the_repair_never_sees_it() -> None:
    seen: list[str] = []

    async def call(system: str, user: str) -> str:
        seen.append(user)
        return BRIEF

    long_call = BRIEF.replace(
        "Tonight: keep the last hour quiet.",
        "Tonight: keep the last hour quiet. " + "More words here. " * 40,
    )
    finished, _ = await finish_brief(
        DUMBBELL_DAY, place_dumbbell_line(DUMBBELL_DAY, long_call), call=call
    )

    assert seen, "the long call should have been sent for repair"
    assert all(LINE not in text for text in seen)
    assert finished.count(LINE) == 1
    plain, repaired = await finish_brief(DUMBBELL_DAY, BRIEF, call=None)
    assert repaired == {"attempted": False}
    assert plain.count(LINE) == 1


def test_the_check_reads_the_call_without_it() -> None:
    plain = check_brief(DUMBBELL_DAY, BRIEF)
    placed = check_brief(DUMBBELL_DAY, place_dumbbell_line(DUMBBELL_DAY, BRIEF))

    assert placed.call_words == plain.call_words
    assert placed.misses == plain.misses


def test_the_model_never_sees_whether_his_dumbbells_are_on_his_watch() -> None:
    assert PACKET_KEY in DUMBBELL_DAY
    assert PACKET_KEY not in morning_model_view(DUMBBELL_DAY)


async def test_on_postgres_a_real_morning_carries_it_and_the_engine_leaves_the_session_as_planned(
    db_conn: AsyncConnection,
) -> None:
    day = date(2026, 3, 4)
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with session_factory() as session:
        player = Profile(
            id=uuid.uuid4(),
            display_name=f"Morning {uuid.uuid4().hex[:6]}",
            role=UserRole.admin,
            timezone="Europe/London",
            latitude=55.61,
            longitude=-4.5,
            is_active=True,
        )
        session.add(player)
        await session.flush()
        row = _plan_row(player, day, B_TITLE, OLD_B)
        session.add_all(
            [
                DailyMetric(
                    user_id=player.id,
                    calendar_date=day,
                    recorded_at_utc=datetime(2026, 3, 4, 6, 20),
                    readiness_score=70,
                    readiness_level="Good",
                    hrv_weekly_avg_ms=50,
                    hrv_status="Balanced",
                    hrv_baseline_low_ms=43,
                    hrv_baseline_high_ms=57,
                    resting_heart_rate_bpm=45,
                    raw_payload={},
                ),
                Sleep(
                    user_id=player.id,
                    calendar_date=day,
                    score=80,
                    raw_payload={},
                    factors_json={},
                ),
                row,
            ]
        )
        await session.flush()
        session.add(_event(player, row, STATUS_PLACED, workoutId="w", scheduleId="s"))
        await session.commit()

        packet = await MorningAnalysisService(session).assemble_context_packet(player, day)

    assert packet[PACKET_KEY] == [{"plannedWorkoutId": str(row.id), "onWatch": WATCH_ON}]
    actions = packet["verdict"]["graded"]["actions"]
    assert [(item["title"], item["action"]) for item in actions] == [(B_TITLE, "as_planned")]
    assert dumbbell_lines(packet) == [
        "Your Dumbbells B (upper body) session stands as planned, and it's on your watch."
    ]


# -- the words -------------------------------------------------------------------------------------


def test_the_draft_holds_the_order_and_the_watch_rules_mark_will_hear() -> None:
    draft = _words(DRAFT.read_text("utf-8"))
    for rule in (SAME_DAY_ORDER_RULE, DUMBBELL_WATCH_RULE):
        assert _words(rule) in draft


def test_no_line_or_rule_carries_a_date_in_figures_or_an_internal_word() -> None:
    for text in (
        LINE,
        OLD_VERSION,
        NOT_ON_WATCH,
        HARD_RIDE_LEGS,
        SAME_DAY_ORDER_RULE,
        DUMBBELL_WATCH_RULE,
    ):
        assert not re.search(r"\d{4}-\d{2}-\d{2}", text)
        for word in ("verdict", "Amber", "Red", "Green", "packet", "UTC"):
            assert word not in text, (word, text)
