"""Batch 424 — an eased sprint is not steady work, and every dip has a first morning.

A ride whose short sprints had been eased was told back as "a harder version": once the
sprints were capped below the line for hard work, they were taken for steady work and set
against the easy riding. And a read put a dip in his HRV down to a later drink, because the
day a dip began was kept only for one kind of dip.

Every date, name and figure here is invented.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import pytest

from src.services.brief_chat import _packet_json
from src.services.morning_model_view import HRV_LOW_MORNINGS, morning_model_view
from src.services.read_fact_check import check_read_facts
from src.services.ride_read_facts import hrv_low_since, ride_prompt_view, this_morning
from src.services.verdict_grading import grade
from src.services.verdict_scaling import ir_sustained_work_pct
from tests.test_batch_295_verdict_grading import _inputs
from tests.test_batch_414_ride_read_facts import _ir, _plan, _ride, _row, _step

SUBJECT = date(2032, 6, 15)


def _sprint_ride(sprint_pct: int, *, rest_sec: int = 170, **marks: Any) -> dict[str, Any]:
    steps = [_step("Warm-up", 6, 50, "warmup"), _step("Z2", 24, 62)]
    for index in range(1, 5):
        steps.append(_step(f"Sprints work {index}/4", 10 / 60, sprint_pct))
        steps.append(_step(f"Sprints recovery {index}/4", rest_sec / 60, 52))
    return _ir(*steps, _step("Cool-down", 6, 45, "cooldown"), **marks)


# -- an eased sprint ----------------------------------------------------------------------


@pytest.mark.parametrize("pct", [190, 120, 105, 92, 80])
def test_a_short_sprint_is_not_steady_work_however_far_it_is_eased(pct: int) -> None:
    assert ir_sustained_work_pct(_sprint_ride(pct)) == 62


def test_short_efforts_without_a_long_rest_are_still_the_work() -> None:
    assert ir_sustained_work_pct(_sprint_ride(92, rest_sec=20)) == 92


def test_a_short_step_inside_steady_work_still_counts() -> None:
    ride = _ir(_step("Effort", 10 / 60, 88), _step("Effort", 20, 88))
    assert ir_sustained_work_pct(ride) == 88


def test_a_ride_with_its_sprints_eased_is_an_easier_version() -> None:
    plan = _plan(
        "approved_adjustment",
        workout=_row("Z2 + Sprints", minutes=48),
        plan_ir=_sprint_ride(190),
        ir=_sprint_ride(92, origin="graded_amber_ease", changed=True),
        accepted=True,
        activity=_ride(48),
    )
    assert plan["whatWasSet"] == (
        "The day's planned session, Z2 + Sprints, 48 min, in an easier version you accepted in "
        "the app: its short hard efforts at 92% of FTP at most instead of 190%."
    )


# -- the morning a dip began --------------------------------------------------------------


def _streaked(week: float) -> int:
    return grade(_inputs(week=week)).references[HRV_LOW_MORNINGS]


def test_every_low_week_keeps_how_long_it_has_lasted() -> None:
    marked = grade(_inputs(week=36.0))
    [week] = [
        signal
        for domain in marked.to_packet()["domains"]
        for signal in domain["signals"]
        if signal["signal"].startswith("hrv_7_day")
    ]
    # The reading that had no count of its own.
    assert (week["signal"], week["rating"], "streak" in week) == ("hrv_7_day", "marked", False)
    assert _streaked(36.0) >= 1


def test_a_week_within_his_usual_has_none() -> None:
    assert _streaked(47.0) == 0


def _morning(low: int | None, signal: dict[str, Any] | None = None) -> dict[str, Any]:
    signal = signal or {"signal": "hrv_7_day", "rating": "marked"}
    references = {"hrvPersistence": True}
    return {
        "subjectDate": SUBJECT.isoformat(),
        "todaysCall": {"headline": "Take the edge off"},
        "verdict": {
            "graded": {
                "domains": [{"domain": "autonomic", "signals": [signal]}],
                "references": references if low is None else {**references, HRV_LOW_MORNINGS: low},
            }
        },
    }


@pytest.mark.parametrize(
    ("low", "since"), [(6, date(2032, 6, 10)), (1, SUBJECT), (0, None), (None, None)]
)
def test_the_first_morning_is_read_from_the_count(low: int | None, since: date | None) -> None:
    assert hrv_low_since(_morning(low)) == since


def test_a_morning_stored_before_the_count_still_reads_its_streak() -> None:
    stored = {"signal": "hrv_7_day_persistent", "rating": "marked", "streak": 4}
    assert hrv_low_since(_morning(None, stored)) == SUBJECT - timedelta(days=3)


def _ride_packet(low: int | None) -> dict[str, Any]:
    drink = {"reason": "alcohol", "firstMorning": "2032-06-13", "lastMorning": "2032-06-13"}
    return {
        "packetType": "post_workout_analysis",
        "subjectDate": SUBJECT.isoformat(),
        "thisMorning": this_morning(_morning(low)),
        "recordedDisruptions": {"items": [{**drink, "settleBy": "2032-06-20"}]},
    }


SAID = (
    "Saturday's drinks are the reason your HRV looks low today, and it should settle soon. "
    "Eat well tonight."
)


def test_a_drink_after_the_dip_began_is_not_its_cause() -> None:
    packet = _ride_packet(6)
    assert "did not start that dip" in json.dumps(ride_prompt_view(packet))
    text, record = check_read_facts(SAID, packet)
    assert text == "Eat well tonight."
    assert [item["check"] for item in record] == ["laterCause"]


@pytest.mark.parametrize("low", [None, 0, 1, 3])
def test_a_drink_the_dip_followed_can_still_be_its_cause(low: int | None) -> None:
    assert check_read_facts(SAID, _ride_packet(low)) == (SAID, [])


@pytest.mark.parametrize(
    "said",
    [
        # The readings are a list, so "and your sleep" goes with the claim.
        "Saturday's drinks are the reason your resting heart rate, HRV, and sleep look poor, and "
        "it will settle. ",
        "The alcohol explains your low HRV, your readiness, and your Body Battery this week. ",
    ],
)
def test_a_list_of_readings_goes_whole(said: str) -> None:
    text, record = check_read_facts(f"Good ride. {said}Eat well tonight.", _ride_packet(6))
    assert text == "Good ride. Eat well tonight."
    assert [item["check"] for item in record] == ["laterCause"]


def test_a_reading_with_a_line_of_its_own_stays() -> None:
    said = "The alcohol explains your low HRV, and your sleep was long and steady."
    text, _ = check_read_facts(said, _ride_packet(6))
    assert text == "Your sleep was long and steady."


# -- the brief and the chat are not given the count -------------------------------------------


def test_the_count_reaches_neither_the_brief_nor_the_chat() -> None:
    with_it, without = _morning(6), _morning(None)
    before = json.dumps(with_it)
    assert morning_model_view(with_it) == morning_model_view(without)
    assert _packet_json(with_it) == _packet_json(without)
    assert json.dumps(with_it) == before
