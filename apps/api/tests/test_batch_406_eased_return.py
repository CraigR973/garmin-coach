"""Batch 406: his first mornings home after a holiday, hard rides eased, and the app says so.

Mark, 5 Dec 2026: the app takes no account of a holiday in what it recommends afterwards, so
he came home to his full sessions and moved the hard ones himself. Craig's option (a), 7 Dec:
on his first three mornings home after a holiday of five or more nights, a hard ride is eased
a zone at full length, whatever the colour. Red and every floor outrank it, a test is moved
rather than eased (Batch 336), and a planned light week holds its session (Batch 300). Craig
chose "Build with the line": the app says so in a line of its own on each of those mornings.

Dates and figures here are invented. The holiday is Batch 404's invented one, entered as
2-9 Mar (seven nights), so his plan picks up on 10 Mar: 10, 11 and 12 Mar are his first
three mornings home.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import Analysis, PlannedWorkout, WorkoutDeliveryProposal
from src.models.profile import Profile
from src.services import coach_policy
from src.services.brief_app_sections import app_call
from src.services.brief_check import MISS_CALL_TOO_LONG, check_brief
from src.services.daily_loop_envelope import _serialize_analysis
from src.services.disruption_cause import cause_line, place_cause_line
from src.services.dumbbell_line import PACKET_KEY, dumbbell_lines, place_dumbbell_line
from src.services.executable_coaching import (
    AUDIT_TYPE_PROPOSED,
    ExecutableCoachingService,
    MorningContext,
    morning_ir,
)
from src.services.holiday_pause import HolidayWindow
from src.services.holiday_return import (
    MORNINGS,
    RETURN_LINE_PATTERN,
    place_return_line,
    return_day,
    return_line,
    strip_return_line,
)
from src.services.morning_analysis import build_today_actions
from src.services.morning_verdict import graded_verdict_adjustment_packet
from src.services.plain_words_repair import finish_brief
from src.services.strength_watch import WATCH_ON
from src.services.todays_call import (
    LOOK_ADJUST,
    READING_RECOVERED,
    READING_SOME_FATIGUE,
    TAKE_THE_EDGE_OFF,
    TAKE_THE_EDGE_OFF_LINE,
    TAKE_THE_EDGE_OFF_RETURN_LINE,
    TEST_DAY,
    TEST_DAY_LINE,
    TEST_DAY_RETURN_LINE,
    todays_call,
)
from src.services.verdict_grading import (
    ACTION_AS_PLANNED,
    ACTION_EASE_HARD,
    ACTION_HOLD_TARGETS,
    ACTION_MOVE_OR_HOLD,
    ACTION_MOVE_TEST,
    THRESHOLDS,
    GradingInputs,
    build_grading_inputs,
    classify_planned_workout,
    classify_session,
    grade,
    holiday_return_day,
    ride_transform,
)
from src.services.weekly_mix import MixSession, _kept_eased_bucket
from src.services.workout_delivery import build_structured_workout_ir
from src.tools.verdict_replay import (
    FORCEABLE_RULES,
    RULE_FLAGS,
    _stored_day,
    _with_rules,
    _without_rules,
)
from tests.test_batch_295_verdict_grading import Z2, _inputs
from tests.test_batch_336_test_moved import HARD, TEST
from tests.test_batch_404_holiday_cause import BRIEF, _analysis
from tests.test_batch_404_holiday_cause import DUE as CAUSE_DUE
from tests.test_batch_404_holiday_cause import _packet as _stored_morning
from tests.test_batch_405_dumbbells_said_plainly import EASY_RIDE, B, _action
from tests.test_executable_coaching import VO2_STRUCTURED, _planned_workout, _seed_profile

PAUSED = datetime(2026, 2, 20, 9, 0, tzinfo=UTC)


def _window(start: date, end: date, *, resumed: bool = False) -> HolidayWindow:
    return HolidayWindow(
        start_date=start,
        end_date=end,
        paused_at_utc=PAUSED,
        resumed_at_utc=PAUSED + timedelta(days=14) if resumed else None,
    )


HOLIDAY = _window(date(2026, 3, 2), date(2026, 3, 9))


# -- 406.1: which of his first mornings home this is ---------------------------------------


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 3, 1), None),
        (date(2026, 3, 2), None),
        # The holiday's last day: its sessions are still paused, and he wakes away.
        (date(2026, 3, 9), None),
        (date(2026, 3, 10), 1),
        (date(2026, 3, 11), 2),
        (date(2026, 3, 12), 3),
        (date(2026, 3, 13), None),
    ],
)
def test_his_first_three_mornings_home_count_from_the_day_his_plan_picks_up(
    day: date, expected: int | None
) -> None:
    assert holiday_return_day(day, [HOLIDAY]) == expected


def test_only_a_holiday_of_five_nights_or_more_counts() -> None:
    assert THRESHOLDS["holiday_return_min_nights"].value == 5
    assert THRESHOLDS["holiday_return_mornings"].value == 3 == MORNINGS
    five = _window(date(2026, 3, 4), date(2026, 3, 9))
    four = _window(date(2026, 3, 5), date(2026, 3, 9))

    assert holiday_return_day(date(2026, 3, 10), [five]) == 1
    assert holiday_return_day(date(2026, 3, 10), [four]) is None


def test_a_morning_another_holiday_covers_is_not_one_of_them() -> None:
    weekend_away = _window(date(2026, 3, 11), date(2026, 3, 12))

    assert holiday_return_day(date(2026, 3, 10), [HOLIDAY, weekend_away]) == 1
    assert holiday_return_day(date(2026, 3, 11), [HOLIDAY, weekend_away]) is None
    assert holiday_return_day(date(2026, 3, 12), [HOLIDAY, weekend_away]) is None
    # Home again on 13 Mar, the fourth morning after the long one; the short one never counts.
    assert holiday_return_day(date(2026, 3, 13), [HOLIDAY, weekend_away]) is None


def test_a_holiday_ended_early_counts_from_the_day_resume_set() -> None:
    # Resume on 8 Mar ends the holiday on 7 Mar, so the plan picks up on the 8th.
    resumed = _window(date(2026, 3, 1), date(2026, 3, 7), resumed=True)

    assert holiday_return_day(date(2026, 3, 8), [resumed]) == 1


def test_the_live_morning_and_the_replay_read_it_from_the_holiday_record() -> None:
    inputs = build_grading_inputs(
        subject_date=date(2026, 3, 11),
        acute={},
        last_night_hrv_ms=None,
        hrv_history={},
        sleep_score_raw=None,
        sleep_score_age_adjusted=None,
        sleep_minutes=None,
        sleep_minutes_history={},
        acwr=None,
        recovery_time_min=None,
        yesterday_load=None,
        feel=None,
        feel_history={},
        readiness_level=None,
        readiness_score=None,
        readiness_lower_quartile=None,
        planned_workouts=[],
        rest_day=False,
        blocks=[],
        holiday_windows=[HOLIDAY],
    )

    assert (inputs.holiday_return_day, inputs.eased_return) == (2, True)


# -- 406.2: the engine -----------------------------------------------------------------------

VO2 = classify_session(
    session_id="vo2",
    title="VO2",
    workout_type="bike_vo2",
    planned_minutes=60,
    ir={"steps": [{"durationSec": 180, "powerStartPct": 120, "powerEndPct": 120}]},
)
STRENGTH = classify_session(
    session_id="db",
    title="Dumbbells B (upper body)",
    workout_type="strength_maintenance",
    planned_minutes=30,
    ir=None,
)


def _back(day: int | None = 1, **morning: Any) -> GradingInputs:
    return replace(_inputs(**morning), sessions=(VO2, Z2), holiday_return_day=day)


def _actions(inputs: GradingInputs) -> dict[str | None, str]:
    return {item.session_id: item.action for item in grade(inputs).actions}


@pytest.mark.parametrize("day", [1, 2, 3])
def test_a_recovered_morning_eases_his_hard_ride_on_each_of_them(day: int) -> None:
    graded = grade(_back(day))
    actions = {item.session_id: item for item in graded.actions}

    assert (graded.status, graded.held) == ("Green", False)
    assert actions["vo2"].action == ACTION_EASE_HARD
    assert actions["vo2"].detail == "First days back from a holiday: hard work eased a zone."
    assert actions["z2"].action == ACTION_AS_PLANNED


def test_any_other_morning_and_one_stored_before_the_rule_keep_it_as_planned() -> None:
    planned = {"vo2": ACTION_AS_PLANNED, "z2": ACTION_AS_PLANNED}

    assert _actions(_back(None)) == planned
    assert _actions(replace(_back(1), eased_return=False)) == planned


def test_a_held_morning_eases_it_rather_than_offering_to_move_it() -> None:
    inputs = _back(2, week=44.5)

    assert grade(inputs).held is True
    assert _actions(inputs)["vo2"] == ACTION_EASE_HARD
    assert _actions(replace(inputs, eased_return=False))["vo2"] == ACTION_MOVE_OR_HOLD


def test_a_test_is_moved_not_eased() -> None:
    inputs = replace(_back(2), sessions=(TEST, HARD))

    assert _actions(inputs) == {"test": ACTION_MOVE_TEST, "hard": ACTION_EASE_HARD}
    assert _actions(replace(inputs, eased_return=False)) == {
        "test": ACTION_AS_PLANNED,
        "hard": ACTION_AS_PLANNED,
    }


def test_a_planned_light_week_holds_its_session() -> None:
    inputs = replace(_back(3), recovery_class_block=True, light_week="taper")

    assert _actions(inputs) == {"vo2": ACTION_HOLD_TARGETS, "z2": ACTION_HOLD_TARGETS}
    assert _actions(replace(inputs, eased_return=False)) == {
        "vo2": ACTION_AS_PLANNED,
        "z2": ACTION_AS_PLANNED,
    }


@pytest.mark.parametrize(
    ("morning", "expected"),
    [
        pytest.param({"week": 42.5}, {"vo2": "ease_hard", "z2": "as_planned"}, id="amber"),
        pytest.param(
            {"sleep_score": 55}, {"vo2": "pick_zone2_or_tempo", "z2": "as_planned"}, id="tired"
        ),
        pytest.param(
            {"week": 42.5, "sleep_score": 55, "feel": 3},
            {"vo2": "recovery", "z2": "shortened_zone2"},
            id="red",
        ),
        pytest.param(
            {"overnight": "illness"}, {"vo2": "off_the_bike", "z2": "off_the_bike"}, id="floor"
        ),
    ],
)
def test_amber_a_tired_morning_red_and_the_floors_are_unchanged(
    morning: dict[str, Any], expected: dict[str, str]
) -> None:
    inputs = _back(1, **morning)

    assert _actions(inputs) == expected
    assert _actions(replace(inputs, eased_return=False)) == expected


def test_strength_and_a_rest_day_are_untouched() -> None:
    assert _actions(replace(_back(1), sessions=(STRENGTH, Z2))) == {
        "db": ACTION_AS_PLANNED,
        "z2": ACTION_AS_PLANNED,
    }
    assert grade(replace(_back(1), rest_day=True)).actions == ()


def test_the_morning_stores_the_rule_and_which_morning_home_it_is() -> None:
    stored = grade(_back(2)).references
    before = grade(replace(_back(None), eased_return=False)).references

    assert (stored["easedReturn"], stored["holidayReturnDay"]) == (True, 2)
    assert (before["easedReturn"], before["holidayReturnDay"]) == (False, None)


def test_the_replay_names_the_rule_and_can_force_it_on_a_morning_stored_before_it() -> None:
    assert RULE_FLAGS["eased_return"] == "Batch 406, his first mornings home after a holiday eased"
    assert "eased_return" in FORCEABLE_RULES
    before = replace(_back(1), eased_return=False)

    forced = _with_rules(before, ["eased_return"])

    assert forced.eased_return is True
    assert _actions(forced)["vo2"] == ACTION_EASE_HARD
    assert _without_rules(forced, ["eased_return"]).eased_return is False


@pytest.mark.parametrize(
    ("value", "expected"), [(2, 2), (1, 1), (None, None), (0, None), (True, None), ("2", None)]
)
def test_the_replay_reads_the_stored_morning_home_strictly(value: Any, expected: Any) -> None:
    assert _stored_day(value) == expected


# -- 406.3: the ride, Home's card and the week's mix ------------------------------------------


def test_the_eased_ride_takes_ambers_easing_on_a_recovered_morning() -> None:
    assert ride_transform("Green", graded=True, action=ACTION_EASE_HARD) == "Amber"
    assert ride_transform("Amber", graded=True, action=ACTION_EASE_HARD) == "Amber"
    # Every other recovered ride is as planned, as is a morning the old ladder decided.
    for action in (ACTION_AS_PLANNED, ACTION_HOLD_TARGETS, ACTION_MOVE_TEST, None):
        assert ride_transform("Green", graded=True, action=action) is None
    assert ride_transform("Green", graded=False, action=ACTION_EASE_HARD) is None


def test_the_rail_proposes_the_eased_ride_named_by_what_changed() -> None:
    ride = _planned_workout(VO2_STRUCTURED)
    ride_id = str(ride.id)
    context = MorningContext(
        status="Green",
        graded=True,
        actions={ride_id: ACTION_EASE_HARD},
        seen=frozenset({ride_id}),
    )

    assert context.proposal_for(ride) == "Amber"
    eased = morning_ir(build_structured_workout_ir(ride), context, ride, companion_session=False)
    assert eased["origin"] == "graded_amber_ease"
    assert eased["name"].startswith("Hard work eased: ")
    held = replace(context, actions={ride_id: ACTION_AS_PLANNED})
    assert held.proposal_for(ride) is None


def _graded_morning(subject: date, user_id: Any, ride_id: Any, action: str) -> Analysis:
    return Analysis(
        user_id=user_id,
        analysis_type="morning",
        subject_date=subject,
        generated_at_utc=datetime(2026, 3, 10, 6, 30),
        prompt_version="morning-analysis-test",
        verdict="Green",
        context_packet={
            "subjectDate": subject.isoformat(),
            "verdict": {
                "status": "Green",
                "engine": "graded",
                "graded": {
                    "actions": [
                        {
                            "plannedWorkoutId": str(ride_id),
                            "workoutType": "bike_vo2",
                            "isHard": True,
                            "isKey": True,
                            "action": action,
                        }
                    ],
                    "references": {"easedReturn": True, "holidayReturnDay": 1},
                },
            },
            "plannedWorkouts": [{"id": str(ride_id), "status": "planned"}],
            "restDay": {"isRestDay": False, "insidePlanWeek": True},
        },
        output_markdown="Green verdict",
        raw_response={},
    )


@pytest.mark.asyncio
async def test_on_postgres_a_recovered_morning_home_proposes_the_eased_ride(
    db_conn: AsyncConnection,
) -> None:
    """The proposal Home's "Approve today's eased ride" sends, as on an Amber morning."""
    user_id = uuid.uuid4()
    ride_id = uuid.uuid4()
    subject = date(2026, 3, 10)
    await _seed_profile(db_conn, user_id)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        session.add(
            PlannedWorkout(
                id=ride_id,
                user_id=user_id,
                workout_date=subject,
                version=1,
                title="VO2 Max 30/30",
                workout_type="bike_vo2",
                status="planned",
                is_active=True,
                planned_duration_min=60,
                intensity_target="105-110% FTP",
                structured_workout=VO2_STRUCTURED,
                source="test",
            )
        )
        await session.commit()

    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        service = ExecutableCoachingService(session)

        as_planned = _graded_morning(subject, user_id, ride_id, ACTION_AS_PLANNED)
        assert await service.regenerate_for_verdict(user, subject, analysis=as_planned) == []

        eased = _graded_morning(subject, user_id, ride_id, ACTION_EASE_HARD)
        [proposal] = await service.regenerate_for_verdict(user, subject, analysis=eased)

        assert proposal.status == "proposed"
        assert proposal.planned_workout_id == ride_id
        assert proposal.structured_workout_ir["origin"] == "graded_amber_ease"
        assert proposal.structured_workout_ir["name"].startswith("Hard work eased: ")
        [audit] = (
            (
                await session.execute(
                    select(Analysis).where(Analysis.analysis_type == AUDIT_TYPE_PROPOSED)
                )
            )
            .scalars()
            .all()
        )
        assert audit.verdict == "Green"
        # Once proposed, a second run proposes nothing more.
        assert await service.regenerate_for_verdict(user, subject, analysis=eased) == []
        proposals = (await session.execute(select(WorkoutDeliveryProposal))).scalars().all()
        assert len(proposals) == 1


def test_home_offers_the_eased_ride_to_approve_and_none_before_the_rule() -> None:
    ride = _planned_workout(VO2_STRUCTURED)
    inputs = replace(_back(1), sessions=(classify_planned_workout(ride),))
    adjustment = graded_verdict_adjustment_packet(grade(inputs), [ride])
    assert adjustment is not None

    [card] = build_today_actions(
        verdict={"status": "Green", "engine": "graded", "verdictAdjustment": adjustment},
        planned_workouts=[ride],
        thermal_review={},
        recommend_breathwork=False,
    )

    assert (card["kind"], card["title"]) == ("approve_ride", "Approve today's eased ride")
    assert re.fullmatch(r"Ease the hard intervals to ~\d+% FTP — full length\.", card["detail"])
    assert card["plannedWorkoutId"] == str(ride.id)
    before = graded_verdict_adjustment_packet(grade(replace(inputs, eased_return=False)), [ride])
    assert before is None
    assert (
        build_today_actions(
            verdict={"status": "Green", "engine": "graded", "verdictAdjustment": None},
            planned_workouts=[ride],
            thermal_review={},
            recommend_breathwork=False,
        )
        == []
    )


def test_the_weeks_mix_says_the_session_is_eased_not_lost() -> None:
    today = date(2026, 3, 10)
    sessions = [
        MixSession(workout_date=today, workout_type="bike_vo2", completed=False, workout_id="vo2")
    ]

    assert (
        _kept_eased_bucket(
            sessions, subject_date=today, verdict_status="Green", actions={"vo2": ACTION_EASE_HARD}
        )
        == "vo2"
    )
    assert (
        _kept_eased_bucket(
            sessions, subject_date=today, verdict_status="Green", actions={"vo2": "as_planned"}
        )
        is None
    )


# -- 406.3: today's call -----------------------------------------------------------------------


def _call_packet(action: str, *, status: str = "Green", day: int | None = 1) -> dict[str, Any]:
    references = {"easedReturn": True, "holidayReturnDay": day} if day is not None else {}
    return {
        "verdict": {
            "status": status,
            "engine": "graded",
            "graded": {
                "actions": [
                    {
                        "plannedWorkoutId": "ride",
                        "workoutType": "bike_vo2",
                        "isHard": True,
                        "isKey": True,
                        "action": action,
                    }
                ],
                "references": references,
            },
        },
        "plannedWorkouts": [{"id": "ride", "status": "planned", "workoutType": "bike_vo2"}],
        "restDay": {"isRestDay": False, "insidePlanWeek": True},
    }


def test_a_recovered_morning_that_eases_a_ride_says_he_is_only_just_back() -> None:
    call = todays_call(_call_packet(ACTION_EASE_HARD))

    assert (call.key, call.headline, call.line, call.reading, call.look) == (
        "take_the_edge_off",
        TAKE_THE_EDGE_OFF,
        TAKE_THE_EDGE_OFF_RETURN_LINE,
        READING_RECOVERED,
        LOOK_ADJUST,
    )


def test_an_amber_morning_keeps_its_own_words_on_those_mornings() -> None:
    call = todays_call(_call_packet(ACTION_EASE_HARD, status="Amber"))

    assert (call.line, call.reading) == (TAKE_THE_EDGE_OFF_LINE, READING_SOME_FATIGUE)


def test_a_test_on_a_recovered_morning_says_why_it_moves() -> None:
    back = todays_call(_call_packet(ACTION_MOVE_TEST))
    amber = todays_call(_call_packet(ACTION_MOVE_TEST, status="Amber"))
    held = todays_call(_call_packet(ACTION_MOVE_TEST, day=None))

    assert (back.headline, back.line) == (TEST_DAY, TEST_DAY_RETURN_LINE)
    assert amber.line == TEST_DAY_LINE
    # A Green morning with its targets held moves a test too, and keeps its signed-off words.
    assert held.line == TEST_DAY_LINE


# -- 406.3: the line ---------------------------------------------------------------------------

EASED_RIDE = _action("r5", "Invented VO2", "bike_vo2", action=ACTION_EASE_HARD, hard=True)


def _morning(
    *actions: dict[str, Any],
    status: str = "Green",
    day: int | None = 1,
    references: dict[str, Any] | None = None,
    **graded: Any,
) -> dict[str, Any]:
    # 404's stored morning, weeks after its invented holiday: no holiday line is due.
    packet = _stored_morning(date(2026, 4, 20))
    packet["verdict"]["status"] = status
    packet["verdict"]["graded"] |= {
        "status": status,
        "actions": list(actions),
        "references": (
            {"easedReturn": True, "holidayReturnDay": day} if references is None else references
        ),
        **graded,
    }
    return packet


@pytest.mark.parametrize("day", [1, 2, 3])
def test_the_line_says_which_morning_home_it_is(day: int) -> None:
    assert return_line(_morning(EASED_RIDE, day=day)) == (
        f"Day {day} of 3 back from your holiday: hard efforts are eased a zone on each of these "
        "mornings."
    )


def test_it_stands_on_a_morning_with_no_hard_ride_to_ease_or_nothing_planned() -> None:
    assert return_line(_morning(EASY_RIDE, B)) is not None
    assert return_line(_morning()) is not None
    # On Amber the hard ride is eased all the same.
    assert return_line(_morning(EASED_RIDE, status="Amber")) is not None


@pytest.mark.parametrize(
    "action",
    ["recovery", ACTION_MOVE_TEST, ACTION_HOLD_TARGETS, "pick_zone2_or_tempo", "off_the_bike"],
)
def test_no_line_where_the_call_does_something_else_with_a_hard_ride(action: str) -> None:
    ride = _action("r6", "Invented sweet spot", "bike_sweet_spot", action=action, hard=True)

    assert return_line(_morning(ride)) is None


@pytest.mark.parametrize(
    "graded",
    [{"floor": "hard_work_to_easy"}, {"floor": "easy_riding"}, {"easing": "chest_follow_up"}],
)
def test_no_line_beside_a_health_rule(graded: dict[str, Any]) -> None:
    assert return_line(_morning(EASY_RIDE, **graded)) is None


@pytest.mark.parametrize(
    "references",
    [
        pytest.param({}, id="stored_before_the_rule"),
        pytest.param({"easedReturn": False, "holidayReturnDay": 1}, id="graded_without_it"),
        pytest.param({"easedReturn": True, "holidayReturnDay": None}, id="not_a_return"),
        pytest.param({"easedReturn": True, "holidayReturnDay": 4}, id="fourth_morning"),
        pytest.param({"easedReturn": True, "holidayReturnDay": 0}, id="zero"),
        pytest.param({"easedReturn": True, "holidayReturnDay": True}, id="not_a_number"),
    ],
)
def test_no_line_on_any_other_morning(references: dict[str, Any]) -> None:
    packet = _morning(EASED_RIDE, references=references)

    assert return_day(packet) is None
    assert return_line(packet) is None


DUE = _morning(EASED_RIDE, day=2)
LINE = return_line(DUE)


def test_every_line_it_writes_and_the_new_call_words_are_in_the_draft() -> None:
    draft = (
        coach_policy.__file__.rsplit("/apps/", 1)[0]
        + "/docs/drafts/2026-12-07-batch-406-wording.md"
    )
    with open(draft, encoding="utf-8") as handle:
        quoted = re.findall(r"^> (.+)$", handle.read(), flags=re.MULTILINE)

    lines = [return_line(_morning(EASED_RIDE, day=day)) for day in (1, 2, 3)]
    assert quoted == [*lines, TAKE_THE_EDGE_OFF_RETURN_LINE, TEST_DAY_RETURN_LINE]
    for line in lines:
        assert line is not None and RETURN_LINE_PATTERN.fullmatch(line), line


def test_the_line_goes_straight_after_the_calls_first_line() -> None:
    placed = place_return_line(DUE, BRIEF)

    assert placed == BRIEF.replace(
        "Take the edge off · Some fatigue\n\n",
        f"Take the edge off · Some fatigue\n\n{LINE}\n\n",
    )
    assert place_return_line(DUE, placed) == placed
    assert strip_return_line(placed) == BRIEF


def test_a_morning_it_is_not_due_carries_no_copy() -> None:
    not_due = _morning(EASED_RIDE, references={})
    stale = place_return_line(DUE, BRIEF)

    assert place_return_line(not_due, stale) == BRIEF
    assert place_return_line(not_due, BRIEF) == BRIEF


def test_a_brief_with_no_call_heading_is_left_alone() -> None:
    text = "## Sleep and recovery\n\nYou slept well.\n"

    assert place_return_line(DUE, text) == text


def _all_three() -> dict[str, Any]:
    """404's morning with its holiday line due, and a dumbbell session on his watch."""
    packet = {
        **CAUSE_DUE,
        PACKET_KEY: [{"plannedWorkoutId": B["plannedWorkoutId"], "onWatch": WATCH_ON}],
    }
    graded = {
        **CAUSE_DUE["verdict"]["graded"],
        "actions": [EASY_RIDE, B],
        "references": {"easedReturn": True, "holidayReturnDay": 3},
    }
    packet["verdict"] = {**CAUSE_DUE["verdict"], "graded": graded}
    return packet


@pytest.mark.asyncio
async def test_the_holiday_line_then_this_one_then_the_dumbbell_line() -> None:
    packet = _all_three()
    holiday, back, dumbbells = cause_line(packet), return_line(packet), dumbbell_lines(packet)
    assert holiday is not None and back is not None and len(dumbbells) == 1

    finished, repaired = await finish_brief(packet, BRIEF, call=None)

    assert repaired == {"attempted": False}
    assert (
        f"Take the edge off · Some fatigue\n\n{holiday}\n\n{back}\n\n{dumbbells[0]}\n\n" in finished
    )
    again, _ = await finish_brief(packet, finished, call=None)
    assert again == finished
    # Placed one at a time in the same order, they land the same way.
    by_hand = place_dumbbell_line(
        packet, place_return_line(packet, place_cause_line(packet, BRIEF))
    )
    assert by_hand == finished


@pytest.mark.asyncio
async def test_the_repair_never_sees_the_line() -> None:
    seen: list[str] = []

    async def call(system: str, user: str) -> str:
        seen.append(user)
        return BRIEF

    long_call = BRIEF.replace(
        "Tonight: keep the last hour quiet.",
        "Tonight: keep the last hour quiet. " + "More words here. " * 40,
    )
    finished, _ = await finish_brief(DUE, place_return_line(DUE, long_call), call=call)

    assert seen, "the long call should have been sent for repair"
    assert all(LINE not in text for text in seen)
    assert LINE is not None and finished.count(LINE) == 1


def test_the_check_reads_the_call_without_it() -> None:
    plain = check_brief(DUE, BRIEF)
    placed = check_brief(DUE, place_return_line(DUE, BRIEF))

    assert placed.call_words == plain.call_words
    assert placed.misses == plain.misses


def test_the_apps_own_call_stays_the_apps_with_the_line_in_it() -> None:
    rest = _morning(day=1)
    rest["todaysCall"] |= {"key": "rest_day", "headline": "Rest day", "readingWords": "Recovered"}
    rest["verdict"]["graded"]["summary"] = "Everything is in your usual range."
    own = app_call(rest)
    assert own is not None
    brief = f"## Today's call\n\n{own}\n\n## Sleep and recovery\n\nFine.\n"

    placed = place_return_line(rest, brief)
    check = check_brief(rest, placed)

    assert return_line(rest) in placed
    assert MISS_CALL_TOO_LONG not in check.misses
    assert check.missing_openings == ()


def test_home_is_sent_the_line() -> None:
    due = _serialize_analysis(_analysis(DUE), in_plan_week=True)
    not_due = _serialize_analysis(_analysis(_morning(EASED_RIDE, references={})), in_plan_week=True)

    assert due.verdictReturn == LINE
    assert not_due.verdictReturn is None
