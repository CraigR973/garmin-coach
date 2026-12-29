"""Batch 415: the brief's own lines, in his terms.

* What yesterday cost is set against his usual range: Body Battery at the end of the day and
  all-day stress had none stored, so the brief said "there's no usual yet" every morning.
* The 7-day HRV figure in the reason is Garmin's, the one he sees everywhere else.
* The word check looks for the words the app decides by, and leaves ordinary English alone.
* A "Your question" section that only says he asked nothing is removed in code.

The words were signed off by Craig on 28 Dec 2026
(``docs/drafts/2026-12-28-batch-415-wording.md``). Every figure and sentence is invented.
"""

from __future__ import annotations

import re
import uuid
from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from src.models.coaching import DAILY_METRIC_PHASE_SETTLED, DailyMetric, MetricBaseline
from src.services.brief_app_sections import app_call, metrics_lines, strip_empty_question
from src.services.brief_check import MISS_ENGINE_WORDS, check_brief
from src.services.daily_metric_coverage import DayAggregates
from src.services.metric_baselines import DB_HISTORY_SOURCE, sample_values
from src.services.morning_analysis import _metrics_vs_baselines, _whole_day_cost_baselines
from src.services.plain_words_repair import OUTCOME_REPAIRED, finish_brief, repair_brief
from src.services.sleep_history import BaselineSample, compute_metric_baselines
from src.services.verdict_grading import DOMAIN_AUTONOMIC, SignalReading, grade, mark_facing_phrase
from tests.test_batch_295_verdict_grading import _inputs
from tests.test_batch_318_brief_leads import GOOD, PACKET
from tests.test_batch_369_plain_words import _call
from tests.test_batch_396_app_sections import COST, HOLIDAY_BRIEF, ROWS, SUMMARY, TONIGHT, _packet
from tests.test_morning_analysis import _daily_aggregate_raw

REPO = Path(__file__).resolve().parents[3]
DRAFT = REPO / "docs" / "drafts" / "2026-12-28-batch-415-wording.md"
DAY = date(2032, 6, 8)


# -- what yesterday cost -------------------------------------------------------------------


def _usual(key: str, median: float, low: float, high: float) -> dict[str, Any]:
    return {
        "metricKey": key,
        "baselineMedian": median,
        "lowerQuartile": low,
        "upperQuartile": high,
        "sampleCount": 60,
    }


BATTERY = _usual("body_battery_end", 22, 18, 27)
STRESS = _usual("stress_avg", 24, 21, 28)


def _cost(**over: Any) -> str:
    cost = {**deepcopy(COST), "baselines": {"bodyBatteryEnd": BATTERY, "allDayStressAvg": STRESS}}
    cost.update(over)
    lines = metrics_lines(
        _packet(metricsVsBaselines=[ROWS[6]], yesterdayLoad={"wholeDayCost": cost})
    )
    return lines[-1]


def test_what_yesterday_cost_is_set_against_his_usual_range() -> None:
    said = _cost()
    assert said == (
        "- **Also on 2 Mar:** Body Battery ended the day at 19, against your usual 22 and inside "
        "your usual range of 18–27. Stress averaged 27, against your usual 24 and inside your "
        "usual range of 21–28."
    )
    draft = " ".join(re.sub(r"\n>", " ", DRAFT.read_text(encoding="utf-8")).split())
    assert said.removeprefix("- ") in draft


def test_a_day_outside_his_range_says_which_side() -> None:
    said = _cost(bodyBatteryEnd=11, allDayStressAvg=33.6)
    assert "at 11, against your usual 22 and below your usual range of 18–27." in said
    # Printed whole, and placed by the figure as printed.
    assert "averaged 34, against your usual 24 and above your usual range of 21–28." in said


def test_a_figure_with_too_little_history_claims_no_usual() -> None:
    one = _cost(baselines={"bodyBatteryEnd": BATTERY, "allDayStressAvg": {"metricKey": "x"}})
    assert one.endswith("inside your usual range of 18–27. Stress averaged 27.")
    assert "no usual" not in one
    none = _cost(baselines={})
    assert none == (
        "- **Also on 2 Mar:** Body Battery ended the day at 19 and stress averaged 27. There's "
        "no usual yet to set those against."
    )


def _finished_day(day: date, *, end: int, stress: float, until: str | None = None) -> DayAggregates:
    """One day as Garmin closes it; ``until`` stops it short of midnight."""
    closed = until or f"{(day + timedelta(days=1)).isoformat()}T00:00:00.0"
    return DayAggregates.from_metric(
        DailyMetric(
            user_id=uuid.uuid4(),
            calendar_date=day,
            phase=DAILY_METRIC_PHASE_SETTLED,
            body_battery_end=end,
            stress_avg=stress,
            raw_payload=_daily_aggregate_raw(day, closed),
        )
    )


def test_the_two_usuals_come_from_finished_days_only() -> None:
    finished = _finished_day(DAY, end=21, stress=26.0)
    values = sample_values(None, None, day_aggregates=finished)
    assert (values["body_battery_end"], values["stress_avg"]) == (21, 26.0)

    short = _finished_day(DAY, end=64, stress=15.0, until=f"{DAY.isoformat()}T09:30:00.0")
    values = sample_values(None, None, day_aggregates=short)
    assert (values["body_battery_end"], values["stress_avg"]) == (None, None)
    values = sample_values(None, None)
    assert (values["body_battery_end"], values["stress_avg"]) == (None, None)


def _stored_usuals() -> list[MetricBaseline]:
    samples = [
        BaselineSample(
            DAY - timedelta(days=back),
            sample_values(
                None,
                None,
                day_aggregates=_finished_day(
                    DAY - timedelta(days=back), end=16 + back, stress=20.0 + back
                ),
            ),
        )
        for back in range(9)
    ]
    computed = compute_metric_baselines(samples, source=DB_HISTORY_SOURCE)
    assert [row["metric_key"] for row in computed] == ["body_battery_end", "stress_avg"]
    assert [row["sample_count"] for row in computed] == [9, 9]
    return [MetricBaseline(user_id=uuid.uuid4(), **row) for row in computed]


def test_the_usuals_reach_the_cost_line_and_not_the_metrics_table() -> None:
    """Neither is a figure of last night, which is what the table holds."""
    usuals = _stored_usuals()
    compared = _whole_day_cost_baselines(
        {"bodyBatteryEnd": 19, "allDayStressAvg": 27.0, "bodyBatteryDrained": None}, usuals
    )
    assert compared["bodyBatteryEnd"]["baselineMedian"] == 20
    assert compared["allDayStressAvg"]["baselineMedian"] == 24
    assert _metrics_vs_baselines(None, None, usuals, None) == []
    said = _cost(baselines=compared)
    assert "at 19, against your usual 20 and inside your usual range of" in said
    assert "averaged 27, against your usual 24 and" in said


# -- one figure for his week's HRV ---------------------------------------------------------


def _week(value: float, usual: float, garmin: float | None) -> SignalReading:
    return SignalReading(
        domain=DOMAIN_AUTONOMIC,
        signal="hrv_7_day",
        rating="mild",
        value=value,
        reference="",
        reason="",
        usual=usual,
        garmin_week_ms=garmin,
    )


@pytest.mark.parametrize(
    ("value", "garmin", "said"),
    [
        # The app's own mean of the nights rounds a point away from Garmin's average.
        (51.6, 51.0, "51 ms against 55"),
        (51.6, None, "52 ms against 55"),
        # Garmin's is not below the usual these words say it is below.
        (54.2, 55.0, "54 ms against 55"),
    ],
    ids=["Garmin's", "Garmin sent none", "Garmin's is not below"],
)
def test_the_reason_gives_garmins_own_7_day_figure(
    value: float, garmin: float | None, said: str
) -> None:
    assert f"({said})" in mark_facing_phrase(_week(value, 55.0, garmin))


def test_garmins_figure_changes_the_words_and_no_rating() -> None:
    inputs = _inputs(week=44.5)
    ours, with_garmin = grade(inputs), grade(replace(inputs, garmin_hrv_weekly_ms=43.0))
    assert with_garmin.status == ours.status
    assert [d.to_packet()["rating"] for d in with_garmin.domains] == [
        d.to_packet()["rating"] for d in ours.domains
    ]
    assert "(43 ms against" in with_garmin.summary and "(43 ms against" not in ours.summary


# -- the words the app decides by ----------------------------------------------------------

APP_WORDS = [
    "Your HRV is one of the signals counted this morning.",
    "One counted signal is off, so the targets hold.",
    "The floor is set by your check-in today.",
    "That puts today under a recovery floor.",
    "The move is human-approved, so nothing changes until you tap.",
    "The app treats this as a tired morning.",
    "The app has flagged your sleep.",
    "Mark didn't sleep well, so the ride is easier.",
    "Mark's HRV sits inside its range.",
]
ORDINARY = [
    "Do your stretches on the floor before bed.",
    "Then get up off the floor slowly.",
    "The floor press stays at the weight you used last time.",
    "Your pelvic floor work can go after the ride.",
    "Take 60 W as a floor for the warm-up.",
    "Your numbers give a mixed signal today.",
    "It was a useful signal that the new pillow helps.",
    "The GPS signal dropped for a mile.",
    "The app hasn't measured them for you.",
    "Mark the day in your calendar.",
    "A marked change in your sleep would be the reason to stop.",
]


def _saying(text: str) -> str:
    return GOOD.replace("## Sleep and recovery\n", f"## Sleep and recovery\n{text}\n")


@pytest.mark.parametrize("text", APP_WORDS)
def test_an_app_word_in_the_brief_is_found(text: str) -> None:
    result = check_brief(PACKET, _saying(text))
    assert MISS_ENGINE_WORDS in result.misses, text


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_english_is_left_alone(text: str) -> None:
    result = check_brief(PACKET, _saying(text))
    assert MISS_ENGINE_WORDS not in result.misses, (text, result.engine_words)


async def test_the_existing_repair_is_asked_for_them_by_name() -> None:
    """No new instruction: the repair's prompt already asks for the words to be removed."""
    seen, call = _call(GOOD)
    text, record = await repair_brief(PACKET, _saying(APP_WORDS[1]), call=call)
    assert record["misses"] == [MISS_ENGINE_WORDS]
    assert "Remove the words: signal." in seen[0]
    assert (text, record["outcome"]) == (GOOD.strip(), OUTCOME_REPAIRED)


# -- an empty question section -------------------------------------------------------------


def _asking(answer: str) -> str:
    return (
        GOOD.replace("## Sleep and recovery\n", f"## Your question\n{answer}\n\n## Sleep\n")
        + "\n## Fuel\nEat as usual.\n"
    )


@pytest.mark.parametrize(
    "answer",
    [
        "You didn't ask a question this morning.",
        "No question was logged today, so there is nothing to answer here.",
        "There's no question from you this morning.",
        "Nothing to answer today.",
        "He did not leave a specific question. Ask in the chat if one comes up.",
    ],
)
def test_a_question_section_that_only_says_he_asked_nothing_goes(answer: str) -> None:
    kept = strip_empty_question(_asking(answer))
    assert "Your question" not in kept and answer not in kept
    # The sections either side are untouched, one blank line apart.
    assert "lights out by 22:30.\n\n## Sleep\n" in kept
    assert kept.endswith("## Fuel\nEat as usual.\n")
    assert strip_empty_question(kept) == kept


@pytest.mark.parametrize(
    "answer",
    [
        "Yes: swap the two rides, and keep Sunday easy.",
        "No question about it: the easier ride is the better one today.",
        "Your heart rate was 52, so there is no reason to skip. You did not ask a question "
        "about sleep, but it was fine.",
        "You didn't ask a question about the weights, but the one you did ask, whether to ride "
        "outside, has a clear answer: yes. The wind drops by ten, the road is dry, and the "
        "session is an easy one, so take the longer loop and stop for a coffee.",
    ],
    ids=["an answer", "an idiom", "opens with the answer", "a long answer"],
)
def test_a_real_answer_is_never_removed(answer: str) -> None:
    assert strip_empty_question(_asking(answer)) == _asking(answer)


def test_a_brief_with_no_question_section_is_unchanged() -> None:
    assert strip_empty_question(GOOD) == GOOD


async def test_the_empty_section_goes_before_the_repair_is_paid_for() -> None:
    """Its own words ("a question") would otherwise be a fault to mend."""
    seen, call = _call("never used")
    finished = await finish_brief(
        PACKET, _asking("Mark didn't ask a question this morning."), call=call
    )
    assert seen == [] and "Your question" not in finished[0]
    assert finished[1] == {"attempted": False}


# -- the call on a day with no session -----------------------------------------------------


def test_a_rest_days_call_carries_the_weeks_move() -> None:
    sentence = "One for the week: swap tomorrow's hard session with Saturday's easy ride."
    packet = _packet("rest_day")
    packet["todaysCall"]["weekMove"] = sentence
    said = app_call(packet, HOLIDAY_BRIEF)
    assert said is not None
    assert said.split("\n\n") == [
        "Rest day · Some fatigue",
        f"{packet['todaysCall']['line']} {SUMMARY}",
        sentence,
        f"{TONIGHT['line']} {TONIGHT['evidence']}",
    ]
    # The button is on the page, not in the written brief.
    assert "button" not in said
