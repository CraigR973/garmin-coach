"""Batch 396: what the brief's model is not shown, and the check that it stayed out.

Craig's decision of 3 Nov (369.3) is that a sleep stage is judged against his own usual
range and nothing else. 14 of the 21 briefs from 11 Nov to 1 Dec 2026 still set a stage
against an age band: the prompt forbids it in one rule and asks for "both of its halves" in
another, and the packet carried the band in four places. The mean beside every median is
what a usual was rounded from on 29 Nov. Neither is sent to the model any more. The stored
morning is unchanged. Every figure here is invented.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from src.services.brief_check import MISS_STAGE_AGE_BAND, MISSES, check_brief
from src.services.metric_statements import personal_statement, sleep_stage_statement
from src.services.morning_analysis import build_morning_user_prompt
from src.services.morning_model_view import morning_model_view
from tests.test_batch_282_metric_statements import _rem_baseline
from tests.test_batch_318_brief_leads import GOOD, PACKET

STATEMENT: dict[str, Any] = {
    "metricKey": "rem_sleep_pct",
    "label": "REM",
    "value": 17.04,
    "unit": "%",
    "ageBand": "70–79",
    "bandLow": 33,
    "bandHigh": 44,
    "bandPosition": "below",
    "bandClaim": "Below the healthy range for your age",
    "personalLow": 16.21,
    "personalHigh": 21.44,
    "personalPosition": "within",
    "statement": (
        "REM 17.0% is below the healthy range for your age (70–79 band: 33–44%), but within "
        "your own usual range (16.2–21.4%)."
    ),
}

VIEWED: dict[str, Any] = {
    "subjectDate": "2027-03-03",
    "metricsVsBaselines": [
        {
            "metricKey": "body_battery_charge",
            "currentValue": 58,
            "baselineMedian": 52,
            "baselineMean": 52.8317,
            "lowerQuartile": 48,
            "upperQuartile": 60,
        },
        {
            "metricKey": "hrv_7_day_avg_ms",
            "currentValue": 51,
            "baselineMedian": None,
            "baselineMean": 55.3141,
        },
        {
            "metricKey": "rem_sleep_pct",
            "currentValue": 17.04,
            "baselineMedian": 18.96,
            "baselineMean": 18.5217,
            "ageFrame": {
                "ageBand": "70–79",
                "bandLow": 33,
                "bandHigh": 44,
                "descriptor": "Below the healthy range for your age",
            },
        },
    ],
    "yesterdayLoad": {
        "status": "easy",
        "wholeDayCost": {
            "bodyBatteryDrained": 40,
            "baselines": {
                "bodyBatteryDrained": {"baselineMedian": 52, "baselineMean": 52.6193},
                "allDayStressAvg": {"unavailableReason": "No baseline."},
            },
        },
    },
    "personalBaselines": {
        "sleep_score": {"median": 75, "mean": 73.1729, "lowerQuartile": 68},
        "hrv_7_day_avg_ms": {
            "median": 56,
            "mean": 55.4443,
            "lowerQuartile": 54,
            "upperQuartile": 58,
        },
    },
    "ageComparison": {
        "age": 57,
        "rows": [{"metricKey": "vo2max", "value": 48, "ageAverage": 30, "descriptor": "Better"}],
        "sleepRows": [
            {
                "metricKey": "sleep_duration_hours",
                "label": "Duration",
                "value": 7.1,
                "unit": " h",
                "bandLow": 6.5,
                "bandHigh": 8,
                "descriptor": "Healthy for your age",
            },
            *(
                {
                    "metricKey": key,
                    "label": label,
                    "value": value,
                    "unit": "%",
                    "ageBand": "70–79",
                    "ageAverage": 38.7,
                    "bandLow": 33,
                    "bandHigh": 44,
                    "descriptor": "Below the healthy range for your age",
                    "tone": "warn",
                    "garminTargetLow": 31,
                    "garminTargetHigh": 46,
                    "betterDirection": "higher",
                }
                for key, label, value in (
                    ("deep_sleep_pct", "Deep", 15.2),
                    ("light_sleep_pct", "Light", 60.1),
                    ("rem_sleep_pct", "REM", 17.0),
                    ("awake_sleep_pct", "Awake", 7.7),
                )
            ),
            {"metricKey": "restless_moments_count", "label": "Restless", "value": 40, "unit": ""},
        ],
        "sleepBandBasis": "The age bands are percentages of total sleep time.",
        "sleepStagePctBasis": "Stage percentages are shares of measured sleep.",
        "remMeasurementBasis": "A wrist-device estimate.",
    },
    "metricStatements": [deepcopy(STATEMENT)],
    "verdict": {"status": "Green", "graded": {"summary": "Your numbers are all usual."}},
}


def test_a_usual_is_sent_once_and_never_as_a_mean_beside_a_median() -> None:
    view = morning_model_view(VIEWED)
    charge, hrv, rem = view["metricsVsBaselines"]
    assert "baselineMean" not in charge and charge["baselineMedian"] == 52
    assert "baselineMean" not in rem
    # The HRV row has no median: its one usual (Batch 317) is the mean, and stays.
    assert hrv["baselineMean"] == 55.3141
    drained = view["yesterdayLoad"]["wholeDayCost"]["baselines"]["bodyBatteryDrained"]
    assert drained == {"baselineMedian": 52}
    assert view["personalBaselines"]["sleep_score"] == {"median": 75, "lowerQuartile": 68}
    # HRV_USUAL_RULE: these two are working, never his usual HRV.
    assert view["personalBaselines"]["hrv_7_day_avg_ms"] == {
        "lowerQuartile": 54,
        "upperQuartile": 58,
    }


def test_a_sleep_stage_is_sent_with_nothing_but_its_own_figure() -> None:
    view = morning_model_view(VIEWED)
    stages = {row["metricKey"]: row for row in view["ageComparison"]["sleepRows"]}
    for key, value in (
        ("deep_sleep_pct", 15.2),
        ("light_sleep_pct", 60.1),
        ("rem_sleep_pct", 17.0),
        ("awake_sleep_pct", 7.7),
    ):
        assert set(stages[key]) == {"metricKey", "label", "value", "unit"}
        assert stages[key]["value"] == value
    assert "ageFrame" not in view["metricsVsBaselines"][2]
    assert "sleepBandBasis" not in view["ageComparison"]
    # What he needs to reconcile a percentage stays (Batch 230), as does the measurement's limit.
    assert view["ageComparison"]["sleepStagePctBasis"]
    assert view["ageComparison"]["remMeasurementBasis"]


def test_only_stages_lose_their_age_frame() -> None:
    """369.3 is about stages: sleep length, VO2max and resting heart rate keep theirs."""

    view = morning_model_view(VIEWED)
    assert view["ageComparison"]["rows"] == VIEWED["ageComparison"]["rows"]
    assert view["ageComparison"]["sleepRows"][0] == VIEWED["ageComparison"]["sleepRows"][0]
    assert view["ageComparison"]["sleepRows"][-1] == VIEWED["ageComparison"]["sleepRows"][-1]


def test_the_stage_statement_has_one_half_his_own() -> None:
    [statement] = morning_model_view(VIEWED)["metricStatements"]
    assert statement["statement"] == "REM 17.0% is within your own usual range (16.2–21.4%)."
    assert set(statement) == {
        "metricKey",
        "label",
        "value",
        "unit",
        "personalLow",
        "personalHigh",
        "personalPosition",
        "statement",
    }


def test_a_statement_with_no_personal_half_is_not_sent() -> None:
    bare = {**STATEMENT, "personalLow": None, "personalHigh": None, "personalPosition": None}
    assert personal_statement(bare) is None
    assert morning_model_view({**VIEWED, "metricStatements": [bare]})["metricStatements"] == []


def test_the_personal_half_is_the_shared_functions_own_words() -> None:
    """Trends still states both halves; the brief's half is the same half, in the same words."""

    full = sleep_stage_statement(
        "rem_sleep_pct", value=9.9, age=57, sex="male", baseline=_rem_baseline()
    )
    assert full is not None
    half = personal_statement(full)
    assert half is not None
    assert "healthy range for your age" in full["statement"]
    assert half["statement"] == "REM 9.9% is within your own usual range (8.2–13.4%)."
    assert full["statement"].endswith(half["statement"].removeprefix("REM 9.9% is "))


def test_the_stored_morning_is_untouched() -> None:
    before = deepcopy(VIEWED)
    morning_model_view(VIEWED)
    assert VIEWED == before


def test_the_prompt_the_model_reads_holds_no_band_and_no_mean() -> None:
    prompt = build_morning_user_prompt(VIEWED)
    for absent in (
        "healthy range",
        "age band",
        '"bandLow": 33',
        '"bandHigh": 44',
        '"ageAverage": 38.7',
        "ageFrame",
        "70\\u201379",
        "garminTarget",
        "52.8317",
        "52.6193",
        "73.1729",
        "55.4443",
        "18.5217",
    ):
        assert absent not in prompt, absent
    for present in ("55.3141", "16.21", "sleepStagePctBasis", "Duration", "vo2max"):
        assert present in prompt, present


@pytest.mark.parametrize(
    "packet",
    [
        {},
        {"metricsVsBaselines": None, "personalBaselines": [], "ageComparison": "x"},
        {"metricsVsBaselines": ["x", {}], "ageComparison": {"sleepRows": None}},
        {"yesterdayLoad": {"wholeDayCost": {"baselines": {"x": None}}}},
        {"metricStatements": [None, "x"], "personalBaselines": {"x": None}},
    ],
)
def test_a_packet_of_an_unexpected_shape_is_sent_as_it_is(packet: dict[str, Any]) -> None:
    view = morning_model_view(packet)
    assert set(view) == set(packet)
    build_morning_user_prompt(packet)


# -- the check -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "REM was 10%, below the healthy range for your age band (33–44%).",
        "- **REM sleep:** 17.0%. Against the healthy range for your age, this sits below it.",
        "Deep sleep was 15%, healthy for your age.",
        "REM sits under the age-band figure of 33–44%.",
        "Light sleep was above the range typical for someone your age.",
        "This is also healthy against the age band for your years, though REM is approximate.",
        "REM: 17%, below its age norm.",
    ],
)
def test_a_stage_against_an_age_band_is_a_miss(line: str) -> None:
    check = check_brief(PACKET, f"{GOOD}\n{line}\n")
    assert MISS_STAGE_AGE_BAND in check.misses, line
    assert check.stage_age_lines and check.to_packet()["stageAgeLines"] == [line.strip()]
    assert MISS_STAGE_AGE_BAND in MISSES


@pytest.mark.parametrize(
    "line",
    [
        "Your age-adjusted sleep score was 71, below your usual 80.",
        "REM was 17.0%, inside your own usual range of 16.2–21.4%, and your age-adjusted "
        "sleep score was 71.",
        "Your VO2max of 48 is much better than average for your age.",
        "Your resting heart rate is healthy for your age.",
        "You slept 7.1 hours, healthy for your age.",
        "Deep sleep was 15.2% of measured sleep.",
    ],
)
def test_his_own_range_and_other_age_comparisons_are_not(line: str) -> None:
    assert MISS_STAGE_AGE_BAND not in check_brief(PACKET, f"{GOOD}\n{line}\n").misses, line
