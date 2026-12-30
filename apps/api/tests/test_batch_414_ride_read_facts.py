"""Batch 414 — what a ride's read is told, in plain words.

The ride's read was handed the app's own marking (a "deviation", an "override call", a
"sanctioned" change, a colour) and asked for a verdict on it, and those words came out in it.
It was also left to work out for itself what he had been set, how much of it he rode, which
morning figure covered which night, and whether a hard session could be moved. The app
knows all four, so it says them.

Every date, name and figure here is invented.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Any

import pytest

from src.models.coaching import Activity, PlannedWorkout
from src.services.day_sessions import DaySessions, SessionMatch
from src.services.internal_words import marking_words
from src.services.ride_read_facts import (
    next_hard_ride,
    planned_rides_taken,
    ride_plan,
    ride_prompt_view,
    this_morning,
)
from src.services.weekly_restructure import SwapSuggestion

DAY = date(2032, 6, 15)


def _row(title: str = "Long Z2", *, minutes: int | None = 90) -> PlannedWorkout:
    return PlannedWorkout(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        workout_date=DAY,
        version=1,
        title=title,
        workout_type="bike_endurance",
        status="planned",
        is_active=True,
        planned_duration_min=minutes,
        structured_workout={},
    )


def _ride(minutes: float = 90, name: str = "Indoor Cycling") -> Activity:
    return Activity(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        garmin_activity_id=1,
        activity_name=name,
        activity_type="indoor_cycling",
        start_utc=datetime(2032, 6, 15, 11, 25),
        duration_sec=minutes * 60,
        raw_summary={},
    )


def _step(label: str, minutes: float, pct: int, phase: str = "interval") -> dict[str, Any]:
    return {
        "label": label,
        "phase": phase,
        "durationSec": int(minutes * 60),
        "powerStartPct": pct,
        "powerEndPct": pct,
    }


def _ir(
    *steps: dict[str, Any], origin: str = "as_planned", changed: bool = False, **adjustment: Any
) -> dict[str, Any]:
    return {
        "name": "A ride",
        "origin": origin,
        "adjustment": {"changed": changed, **adjustment},
        "steps": list(steps),
        "totalDurationSec": sum(step["durationSec"] for step in steps),
    }


PLAN = _ir(_step("Warm-up", 10, 50, "warmup"), _step("Z2", 70, 66), _step("Cool-down", 10, 45))
EASED = _ir(
    _step("Warm-up", 10, 50, "warmup"),
    _step("Z2", 40, 58),
    _step("Cool-down", 10, 45, "cooldown"),
    origin="red_endurance_hold",
    changed=True,
    verdict="Red",
)


def _ridden(label: str, planned_min: float, recorded_min: float, role: str) -> dict[str, Any]:
    return {
        "label": label,
        "role": role,
        "durationSec": int(planned_min * 60),
        "plannedSec": int(planned_min * 60),
        "recordedSec": int(recorded_min * 60),
    }


def _plan(kind: str = "on_plan", **overrides: Any) -> dict[str, Any]:
    options: dict[str, Any] = {
        "kind": kind,
        "activity": _ride(),
        "workout": _row(),
        "ir": PLAN,
        "plan_ir": PLAN,
        "accepted": False,
        "intervals": [],
        "different": False,
        "other_rides": [],
        "moved": None,
        "original": None,
        "original_ir": None,
    }
    options.update(overrides)
    return ride_plan(**options)


# -- what he was set, and what he rode ----------------------------------------


def test_a_ride_done_as_planned_has_nothing_to_judge() -> None:
    assert _plan(activity=_ride(91)) == {
        "whatWasSet": "The day's planned session, Long Z2, 90 min.",
        "whatWasRidden": "91 min, all of it.",
    }


def test_the_change_he_accepted_is_told_by_its_figures_and_never_as_a_choice() -> None:
    plan = _plan(
        "approved_adjustment",
        ir=EASED,
        accepted=True,
        activity=_ride(50),
        intervals=[
            _ridden("Warm-up", 10, 10, "warmup"),
            _ridden("Z2", 40, 40, "work"),
            _ridden("Cool-down", 10, 0, "cooldown"),
        ],
    )
    assert plan == {
        "whatWasSet": (
            "The day's planned session, Long Z2, in an easier version you accepted in the app: "
            "60 min instead of 90, its hardest steady work at 58% of FTP instead of 66%."
        ),
        "whatWasRidden": "50 of the 60 min. Not ridden: Cool-down (10 min).",
    }


def test_a_change_with_no_record_of_his_tap_is_only_said_to_have_been_sent() -> None:
    plan = _plan("approved_adjustment", ir=EASED, accepted=False, activity=_ride(60))
    assert plan["whatWasSet"].startswith(
        "The day's planned session, Long Z2, in an easier version you were sent for the day: 60 min"
    )
    assert plan["whatWasRidden"] == "60 min, all of that version."
    assert "accepted" not in json.dumps(plan)


@pytest.mark.parametrize("origin", ["interval_editor", "manual_override"])
def test_a_session_he_changed_himself_is_his(origin: str) -> None:
    ir = _ir(*PLAN["steps"], origin=origin, changed=True)
    plan = _plan("approved_adjustment", ir=ir)
    assert plan["whatWasSet"] == (
        "The day's planned session, Long Z2, 90 min, as you set it in the app before the ride."
    )
    assert "choice" not in plan


#: Two short efforts in the warm-up, harder than the work they get him ready for.
PRIMER = _step("Primer 2×30s @100% / 55% work 1/2", 0.5, 100)
HARD = _ir(PRIMER, _step("Warm-up", 9.5, 50, "warmup"), _step("Effort", 70, 90))


def test_a_session_he_cut_back_in_the_editor_is_told_with_what_it_was() -> None:
    """The editor writes a new plan row over the old one, so the plan's own row already said
    what he chose, and a trial read told him he had ridden the session at its full target."""

    edited = _ir(
        PRIMER,
        _step("Warm-up", 9.5, 50, "warmup"),
        _step("Effort", 45, 85),
        origin="interval_editor",
        changed=True,
    )
    plan = _plan(
        "approved_adjustment",
        workout=_row("Sweet Spot (2 × 20 min @ 85%)", minutes=55),
        ir=edited,
        plan_ir=edited,
        original=_row("Sweet Spot (2 × 35 min @ 90%)", minutes=80),
        original_ir=HARD,
        activity=_ride(55),
    )
    assert plan == {
        "whatWasSet": (
            "The day's planned session, Sweet Spot (2 × 35 min @ 90%), which you cut back "
            "yourself in the app before the ride, to Sweet Spot (2 × 20 min @ 85%): 55 min "
            "instead of 80, its hardest steady work at 85% of FTP instead of 90%. That was your "
            "own change; what the morning suggested was separate."
        ),
        "whatWasRidden": "55 min, all of that version.",
    }


def test_an_edit_that_changed_neither_length_nor_effort_is_not_called_easier() -> None:
    ir = _ir(*PLAN["steps"], origin="interval_editor", changed=True)
    plan = _plan(
        "approved_adjustment",
        workout=_row("Z2 (1 × 70 min)"),
        ir=ir,
        plan_ir=ir,
        original=_row(),
        original_ir=PLAN,
    )
    assert plan["whatWasSet"] == (
        "The day's planned session, Z2 (1 × 70 min), 90 min, as you set it in the app before "
        "the ride."
    )


def test_an_override_he_set_on_the_plan_s_own_row_gives_its_figures() -> None:
    ir = _ir(*EASED["steps"], origin="manual_override", changed=True)
    assert _plan("approved_adjustment", ir=ir)["whatWasSet"] == (
        "The day's planned session, Long Z2, which you cut back yourself in the app before the "
        "ride: 60 min instead of 90, its hardest steady work at 58% of FTP instead of 66%. That "
        "was your own change; what the morning suggested was separate."
    )


def test_a_session_he_made_harder_or_only_changed_is_not_called_cut_back() -> None:
    def _said(minutes: int, pct: int) -> str:
        ir = _ir(_step("Z2", minutes, pct), origin="manual_override", changed=True)
        return str(_plan("approved_adjustment", ir=ir)["whatWasSet"])

    assert "which you made harder yourself in the app before the ride: 110 min" in _said(110, 75)
    assert "which you changed yourself in the app before the ride: 60 min" in _said(60, 75)


def test_a_change_with_the_same_length_and_effort_says_only_that_it_was_sent() -> None:
    ir = _ir(*PLAN["steps"], origin="return_step", changed=True)
    plan = _plan("approved_adjustment", ir=ir)
    assert plan["whatWasSet"] == (
        "The day's planned session, Long Z2, 90 min, in the version you were sent for the day."
    )


def test_sprints_taken_out_of_an_easy_ride_are_said() -> None:
    steps = [_step("Z2", 40, 65), _step("Sprint", 0.2, 180), _step("Easy", 3, 50)]
    eased = [_step("Z2", 40, 65), _step("Sprint", 0.2, 67), _step("Easy", 3, 50)]
    plan = _plan(
        "approved_adjustment",
        workout=_row("Z2 + sprints", minutes=43),
        plan_ir=_ir(*steps),
        ir=_ir(*eased, origin="graded_amber_ease", changed=True),
        activity=_ride(43),
    )
    assert plan["whatWasSet"].endswith(
        "its short hard efforts at 67% of FTP at most instead of 180%."
    )


def test_an_extra_ride_is_never_read_against_the_plan() -> None:
    plan = _plan(
        "extra_ride",
        activity=_ride(24, "Town Cycling"),
        workout=None,
        ir=None,
        plan_ir=None,
        other_rides=["The day's planned session, Long Z2, was another ride, 12:25 to 13:55."],
    )
    assert plan == {
        "whatWasSet": (
            "Nothing: this was an extra ride. The day's planned session, Long Z2, was another "
            "ride, 12:25 to 13:55."
        ),
        "whatWasRidden": "24 min.",
    }


def test_what_became_of_the_planned_ride_is_said_for_an_extra_one() -> None:
    row, did_it = _row(), _ride(90)

    def _day(difference: dict[str, Any] | None) -> DaySessions:
        return DaySessions(
            subject_date=DAY,
            timezone_name="Europe/London",
            workouts=(row,),
            matches={row.id: SessionMatch(workout=row, activity=did_it, difference=difference)},
        )

    assert planned_rides_taken(_day(None)) == [
        "The day's planned session, Long Z2, was another ride, 12:25 to 13:55 (90 min)."
    ]
    assert planned_rides_taken(_day({"kind": "intensity_mismatch"})) == [
        "In place of the day's planned session, Long Z2, you rode something else, 12:25 to "
        "13:55 (90 min)."
    ]


def test_a_ride_on_a_day_with_none_planned() -> None:
    plan = _plan("free_ride", workout=None, ir=None, plan_ir=None, activity=_ride(40))
    assert plan == {
        "whatWasSet": "Nothing: no ride was planned for the day.",
        "whatWasRidden": "40 min.",
    }


def test_the_day_a_session_was_moved_from_comes_with_it() -> None:
    plan = _plan(moved="Moved here from Saturday 19 Jun, trading days with Sweet Spot.")
    assert plan["whatWasSet"] == (
        "The day's planned session, Long Z2, 90 min. Moved here from Saturday 19 Jun, trading "
        "days with Sweet Spot."
    )


def test_only_a_ride_he_chose_in_place_of_the_plan_is_a_choice() -> None:
    skipped = _plan("skipped_and_rode", activity=_ride(50))
    assert skipped["choice"] == (
        "You skipped the planned session in the app and rode this instead of it."
    )
    different = _plan(
        "easier_than_planned", workout=_row("VO₂ (5 × 3:00 @ 116%)", minutes=60), different=True
    )
    assert different["choice"] == (
        "The planned session was a hard one, and this ride stayed an easy endurance effort."
    )
    assert "all of it" not in different["whatWasRidden"]
    efforts = [{"role": "work", "adherence": "under"} for _ in range(3)]
    easier = _plan("easier_than_planned", intervals=efforts)
    assert easier["choice"] == (
        "You rode the planned session easier than it was set: all 3 efforts came in under target."
    )
    harder = _plan("harder_than_planned", intervals=[{"role": "work", "adherence": "over"}])
    assert harder["choice"] == (
        "You rode the planned session harder than it was set: its one effort came in over target."
    )


def test_a_step_is_called_not_ridden_only_when_the_ride_was_short_too() -> None:
    """The trace's clock leaves pauses out, so on its own it can come up short."""

    plan = _plan(activity=_ride(90), intervals=[_ridden("Cool-down", 10, 0, "cooldown")])
    assert plan["whatWasRidden"] == "90 min, all of it."


def test_what_was_cut_short_and_what_was_left_out() -> None:
    efforts = [_ridden("Effort", 8, 8, "work") for _ in range(2)]
    efforts += [_ridden("Effort", 8, 5, "work")]
    efforts += [_ridden("Easy", 4, 0, "recovery"), _ridden("Effort", 8, 0, "work")]
    efforts += [_ridden("Effort", 8, 0, "work"), _ridden("Cool-down", 10, 0, "cooldown")]
    plan = _plan(activity=_ride(40), intervals=efforts)
    assert plan["whatWasRidden"] == (
        "40 of the 90 min. Cut short: Effort (5 of 8 min). "
        "Not ridden: Effort (2 × 8 min), Cool-down (10 min)."
    )


def test_a_longer_ride_than_it_was_set() -> None:
    assert _plan(activity=_ride(110))["whatWasRidden"] == "110 min, longer than the 90 it was set."


def test_a_session_with_no_length_on_file() -> None:
    plan = _plan(workout=_row(minutes=None), ir=None, plan_ir=None, activity=_ride(47))
    assert plan == {
        "whatWasSet": "The day's planned session, Long Z2.",
        "whatWasRidden": "47 min.",
    }


# -- this morning ---------------------------------------------------------------


def _reading(metric: str, label: str, value: float, **usual: float) -> dict[str, Any]:
    return {"metricKey": metric, "label": label, "currentValue": value, **usual}


def _morning() -> dict[str, Any]:
    return {
        "todaysCall": {
            "key": "short_and_easy",
            "state": 9,
            "headline": "Short and easy",
            "readingWords": "Still recovering",
            "line": "Your body's still recovering. Keep today's Zone 2 ride, just shorter.",
        },
        "verdict": {
            "status": "Red",
            "reasons": [
                "Two things are clearly off: a short night (6.1 hours), your training load is "
                "climbing fast (ratio 1.6), and your HRV has been below your usual this week "
                '(51 ms against 55); you wrote "Legs heavy (3 ms of nothing)".'
            ],
            "planAdjustments": [
                "Substitute recovery, mobility, or rest.",
                "Add a short breathwork session today to help you wind down. "
                "Age-adjusted sleep is 71.",
            ],
        },
        "metricsVsBaselines": [
            _reading(
                "age_adjusted_sleep_score",
                "Age-adjusted sleep score",
                71,
                baselineMedian=82,
                lowerQuartile=78,
                upperQuartile=88,
            ),
            _reading(
                "hrv_7_day_avg_ms",
                "7-day average HRV",
                50.4,
                baselineMean=55.2,
                lowerQuartile=51.2,
                upperQuartile=59,
            ),
            _reading(
                "resting_heart_rate_bpm",
                "Resting heart rate",
                49,
                baselineMedian=47,
                lowerQuartile=46,
                upperQuartile=48,
            ),
            _reading("body_battery_drain", "Body Battery drain", 60, baselineMedian=55),
        ],
    }


def test_the_morning_is_given_as_he_read_it_with_no_colour() -> None:
    morning = this_morning(_morning())
    assert morning is not None
    assert morning["call"] == (
        "Short and easy. Still recovering. Your body's still recovering. Keep today's Zone 2 "
        "ride, just shorter."
    )
    assert "Red" not in json.dumps(morning)


def test_a_figure_the_readings_give_is_not_given_again_another_way() -> None:
    morning = this_morning(_morning())
    assert morning is not None
    assert morning["why"] == [
        "Two things are clearly off: a short night (6.1 hours), your training load is climbing "
        "fast (ratio 1.6), and your HRV has been below your usual this week; you wrote "
        '"Legs heavy (3 ms of nothing)".'
    ]
    assert morning["suggested"][1] == (
        "Add a short breathwork session today to help you wind down."
    )


def test_each_reading_says_what_it_covers_and_where_it_sits() -> None:
    morning = this_morning(_morning())
    assert morning is not None
    assert morning["outsideHisUsualRange"] == [
        "Last night. Age-adjusted sleep score: 71, against your usual 82 and below your usual "
        "range of 78–88.",
        "The last 7 nights. 7-day average HRV: 50 ms, against your usual 55 ms and just below "
        "your usual range of 51–59 ms.",
        "This morning. Resting heart rate: 49 bpm, against your usual 47 bpm and just above your "
        "usual range of 46–48 bpm.",
    ]
    assert morning["notCompared"] == ["Yesterday. Body Battery drain: 60, against your usual 55."]
    assert "insideHisUsualRange" not in morning


@pytest.mark.parametrize(
    ("drain", "said"),
    [
        (31, "below your usual range of 50–60: a lighter day than usual."),
        (78, "above your usual range of 50–60: a heavier day than usual."),
        (57, "inside your usual range of 50–60."),
    ],
)
def test_a_body_battery_drain_says_which_way_it_points(drain: int, said: str) -> None:
    """Below his usual is less used up: a trial read called one "unusually heavy"."""

    packet = _morning()
    packet["metricsVsBaselines"] = [
        _reading(
            "body_battery_drain",
            "Body Battery drain",
            drain,
            baselineMedian=55,
            lowerQuartile=50,
            upperQuartile=60,
        )
    ]
    morning = this_morning(packet)
    assert morning is not None
    [reading] = [line for key in morning if key.endswith("UsualRange") for line in morning[key]]
    assert reading == f"Yesterday. Body Battery drain: {drain}, against your usual 55 and {said}"


@pytest.mark.parametrize("packet", [None, {}, {"verdict": None, "todaysCall": None}])
def test_no_morning_on_file_is_nothing(packet: dict[str, Any] | None) -> None:
    assert this_morning(packet) is None


# -- the next hard ride ------------------------------------------------------------


def _hard(day: date = date(2032, 6, 16)) -> PlannedWorkout:
    row = _row("Sweet Spot (3 × 12 min @ 89%)")
    row.workout_date = day
    return row


def test_the_next_hard_ride_is_moved_before_it_is_eased() -> None:
    hard = _hard()
    swap = SwapSuggestion(
        subject_date=hard.workout_date,
        hard_workout_id=hard.id,
        hard_title=hard.title,
        hard_category="sweet_spot",
        move_to_date=date(2032, 6, 19),
        bring_forward_workout_id=uuid.uuid4(),
        bring_forward_title="Long Z2",
    )
    assert next_hard_ride(hard, subject_date=DAY, swap=swap) == {
        "session": "Sweet Spot (3 × 12 min @ 89%)",
        "day": "tomorrow, Wednesday 16 Jun",
        "ifTired": (
            "Move it before easing it: it can trade days with Long Z2 on Saturday 19 Jun, and "
            "both stay in the week."
        ),
    }


def test_with_no_day_to_move_it_to_easing_is_the_way() -> None:
    assert next_hard_ride(_hard(date(2032, 6, 17)), subject_date=DAY, swap=None) == {
        "session": "Sweet Spot (3 × 12 min @ 89%)",
        "day": "Thursday 17 Jun",
        "ifTired": "No later day this week can take it, so ease it.",
    }


# -- what the model is sent ------------------------------------------------------------


def _packet() -> dict[str, Any]:
    return {
        "packetType": "post_workout_analysis",
        "packetVersion": 1,
        "profile": {"timezone": "Europe/London"},
        "subjectDate": "2032-06-15",
        "generatedAtUtc": "2032-06-15T19:30:00Z",
        "activity": {
            "activityName": "Recovery substitution: Long Z2",
            "startUtc": "2032-06-15T11:25:00Z",
        },
        "plannedWorkoutIr": EASED,
        "gradingTarget": {"source": "delivered_proposal", "origin": "red_endurance_hold"},
        "rideDeviation": {"diverged": False, "kind": "approved_adjustment"},
        "callAgainstRide": {"tookTheCall": True},
        "morningVerdict": {"verdict": "Red"},
        "recoveryDecision": {"status": "ready_for_review"},
        "ridePlan": {"whatWasSet": "Nothing: no ride was planned for the day."},
        "thisMorning": {"call": "Short and easy."},
        "intervals": [
            {
                "index": 0,
                "label": "Z2",
                "role": "work",
                "boundarySource": "actual_trace",
                "clockSource": "elapsed_sec",
                "pausedSec": 0,
                "sampleCount": 2400,
                "durationSec": 2400,
                "plannedSec": 2400,
                "recordedSec": 2400,
                "avgPowerWatts": 145,
            },
            {
                "index": 1,
                "label": "Cool-down",
                "role": "cooldown",
                "boundarySource": "actual_trace",
                "clockSource": "elapsed_sec",
                "pausedSec": 0,
                "sampleCount": 0,
                "durationSec": 600,
                "plannedSec": 600,
                "recordedSec": 0,
                "avgPowerWatts": None,
                "targetPctFtpLow": 45,
            },
        ],
        "execution": {
            "hasPlan": True,
            "workIntervalCount": 1,
            "onTargetCount": 1,
            "summary": "1 work interval(s): 1 on target, 0 over, 0 under; no fade.",
            "boundarySource": "actual_trace",
            "boundarySourceNote": "Garmin supplied no useful step laps; …",
            "clockSource": "elapsed_sec",
            "pausedSec": 0,
            "wholeRideContextNote": "It is not the execution verdict …",
            "provenance": {"figures": []},
        },
        "plannedWorkouts": [
            {
                "id": "a",
                "version": 3,
                "source": "weekly_restructure",
                "workoutDate": "2032-06-15",
                "title": "Long Z2",
            }
        ],
        "upcomingWorkouts": [
            {
                "id": "b",
                "version": 1,
                "source": "import",
                "workoutDate": "2032-06-16",
                "title": "Z2",
                "moved": "Moved here.",
            },
            {"workoutDate": "2032-06-17", "title": "Dumbbells A"},
        ],
        "workoutAdherence": {
            "adherenceStatus": "modified",
            "actualWorkoutJson": {
                "source": "accepted_adjustment",
                "changeSummary": "Accepted the coach's recovery substitution.",
            },
            "rpe": None,
            "effort": None,
            "effortOffScale": False,
            "legs": None,
            "feel": None,
            "notes": None,
        },
    }


def test_the_app_s_marking_stays_out_of_what_the_model_is_sent() -> None:
    packet = _packet()
    stored = json.dumps(packet, sort_keys=True)
    view = ride_prompt_view(packet)
    assert json.dumps(packet, sort_keys=True) == stored  # the stored facts are never changed
    for gone in (
        "gradingTarget",
        "rideDeviation",
        "callAgainstRide",
        "morningVerdict",
        "recoveryDecision",
        "plannedWorkoutIr",
        "workoutAdherence",
    ):
        assert gone in packet and gone not in view
    assert view["ridePlan"] == packet["ridePlan"]
    assert view["generatedAtLocal"] == "2032-06-15 20:30"
    assert view["activity"]["activityName"] == "Long Z2"
    assert view["plannedWorkouts"] == [{"day": "today, Tuesday 15 Jun", "title": "Long Z2"}]
    # The day in words: a trial read worked out for itself that a Saturday was a Friday.
    assert view["upcomingWorkouts"] == [
        {"day": "tomorrow, Wednesday 16 Jun", "title": "Z2", "moved": "Moved here."},
        {"day": "Thursday 17 Jun", "title": "Dumbbells A"},
    ]
    assert marking_words(json.dumps(view)) == ()


def test_what_there_is_nothing_to_say_about_is_left_out() -> None:
    """Handed a ``nextHardRide`` of nothing, a trial read told him there was no "nextHardRide"."""

    empty = {**_packet(), "nextHardRide": None, "thisMorning": None}
    assert not {"nextHardRide", "thisMorning"} & set(ride_prompt_view(empty))
    assert ride_prompt_view(_packet())["thisMorning"] == {"call": "Short and easy."}


def test_a_step_with_nothing_recorded_gives_the_model_nothing_to_describe() -> None:
    view = ride_prompt_view(_packet())
    ridden, missing = view["intervals"]
    assert ridden["avgPowerWatts"] == 145
    assert not {"boundarySource", "clockSource", "pausedSec", "sampleCount"} & set(ridden)
    assert missing == {"label": "Cool-down", "role": "cooldown", "ridden": "none of its 10 min"}


def test_how_the_parts_were_timed_is_said_plainly() -> None:
    execution = ride_prompt_view(_packet())["execution"]
    assert execution["timing"] == "Each part is timed by where his power changed."
    assert not {
        "provenance",
        "boundarySource",
        "boundarySourceNote",
        "clockSource",
        "pausedSec",
        "summary",
    } & set(execution)
    assert execution["onTargetCount"] == 1


def test_his_own_words_on_how_it_went_are_kept() -> None:
    packet = _packet()
    packet["workoutAdherence"]["notes"] = "Went well"
    view = ride_prompt_view(packet)
    assert view["workoutAdherence"]["notes"] == "Went well"
    assert "actualWorkoutJson" not in view["workoutAdherence"]
    packet["workoutAdherence"]["actualWorkoutJson"] = {"type": "Outdoor", "source": "manual"}
    assert ride_prompt_view(packet)["workoutAdherence"]["actualWorkoutJson"] == {
        "type": "Outdoor",
        "source": "manual",
    }


def test_with_no_power_there_are_no_counts_to_quote() -> None:
    packet = _packet()
    for interval in packet["intervals"]:
        interval["avgPowerWatts"] = None
    packet["execution"].update({"onTargetCount": 0, "overCount": 0, "underCount": 0})
    execution = ride_prompt_view(packet)["execution"]
    assert not {"onTargetCount", "overCount", "underCount"} & set(execution)
    assert execution["noPower"] == (
        "No power was recorded on this ride, so none of it can be set against a target."
    )
