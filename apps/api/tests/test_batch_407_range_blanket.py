"""Batch 407 (folded in 23 Dec): a blanket claim that his numbers sit inside his usual.

After 16 Dec the reviewer kept finding the same fault in a wider shape: "your numbers are
all within your usual range" (no measure named) and "nothing in your HRV, resting heart rate
or sleep is out of the ordinary", on mornings whose own metrics list put some of them
outside. Every figure here is invented.
"""

from __future__ import annotations

from typing import Any

from src.services.brief_check import MISS_RANGE_CLAIM, check_brief
from tests.test_batch_407_brief_facts import HRV_ROW, RHR_ROW, SLEEP_ROW, _brief

DRAIN_ROW = {
    "metricKey": "body_battery_drain",
    "label": "Body Battery drain",
    "currentValue": 90,
    "baselineMedian": 70,
    "lowerQuartile": 62,
    "upperQuartile": 76,
}
INSIDE_RHR = {**RHR_ROW, "currentValue": 50}
ABOVE_SLEEP = {**SLEEP_ROW, "currentValue": 90}


def _morning(*rows: dict[str, Any]) -> dict[str, Any]:
    return {
        "todaysCall": {"key": "as_planned", "headline": "As planned", "readingWords": "Ready"},
        "verdict": {"subjectiveLabel": "Good", "graded": {"domains": []}},
        "metricsVsBaselines": list(rows),
    }


def test_all_your_numbers_inside_is_checked_against_every_row_of_the_list() -> None:
    claim = "Your numbers are all within your usual range."
    check = check_brief(_morning(INSIDE_RHR, SLEEP_ROW, DRAIN_ROW), _brief("Fine.", claim))

    assert MISS_RANGE_CLAIM in check.misses
    assert check.range_claims == ((claim, "Body Battery drain", "above"),)
    # The list's labels read mid-sentence: "Resting heart rate" becomes "resting heart rate".
    above_rhr = check_brief(_morning(RHR_ROW), _brief("Fine.", claim)).range_claims
    assert above_rhr == ((claim, "resting heart rate", "just above"),)


def test_a_blanket_claim_on_a_morning_with_everything_inside_passes() -> None:
    claim = "Your numbers are all within your usual range."
    rows = (INSIDE_RHR, SLEEP_ROW, {**DRAIN_ROW, "currentValue": 70})

    assert MISS_RANGE_CLAIM not in check_brief(_morning(*rows), _brief("Fine.", claim)).misses


def test_nothing_out_of_the_ordinary_is_a_claim_about_the_measures_it_names() -> None:
    claim = (
        "Because nothing in your HRV, resting heart rate or sleep is out of the ordinary, "
        "the ride stands as planned."
    )
    check = check_brief(_morning(INSIDE_RHR, ABOVE_SLEEP, DRAIN_ROW), _brief(claim, "Fine."))

    assert MISS_RANGE_CLAIM in check.misses
    # Sleep is named and sits above; the drain is not named, so it is not claimed.
    assert [(measure, where) for _, measure, where in check.range_claims] == [
        ("sleep score", "above")
    ]


def test_a_blanket_claim_covers_his_7_day_hrv_too() -> None:
    claim = "Everything is inside your normal range this morning."
    above_hrv = {**HRV_ROW, "currentValue": 60}
    check = check_brief(_morning(INSIDE_RHR, SLEEP_ROW, above_hrv), _brief("Fine.", claim))

    assert [(measure, where) for _, measure, where in check.range_claims] == [
        ("7-day average HRV", "above")
    ]


def test_sleep_named_in_passing_is_not_a_claim() -> None:
    fine = "Your bedroom stayed inside the band through your usual sleep window."

    assert (
        MISS_RANGE_CLAIM
        not in check_brief(_morning(INSIDE_RHR, ABOVE_SLEEP), _brief("Fine.", fine)).misses
    )


def test_a_label_that_opens_with_an_acronym_keeps_it() -> None:
    claim = "Your numbers are all within your usual range."
    rem = {
        "metricKey": "rem_sleep_pct",
        "label": "REM sleep",
        "currentValue": 25,
        "baselineMedian": 18,
        "lowerQuartile": 15,
        "upperQuartile": 21,
    }

    assert [
        measure for _, measure, _ in check_brief(_morning(rem), _brief("Fine.", claim)).range_claims
    ] == ["REM sleep"]


# -- the app's own line (found by the 23 Dec eval; words signed off by Craig 24 Dec) ---------


def test_the_apps_summary_with_nothing_off_makes_no_range_claim() -> None:
    """With nothing rated off, the app's line says only what the grading knows.

    "Your numbers are all within your usual range" was the app's own line on every morning
    with nothing rated off, though the metrics list could still put a reading just outside
    its range; 12 of the 13 range faults to 23 Dec came on such mornings. The repair may not
    change the app's words, so the app says only that nothing is far enough off to count.
    """

    from src.services.verdict_grading import mark_facing_summary

    summary = mark_facing_summary([], rough=False)
    assert summary == "Nothing is far enough from your usual to change today."
    packet = _morning(HRV_ROW, DRAIN_ROW, ABOVE_SLEEP)
    assert MISS_RANGE_CLAIM not in check_brief(packet, _brief(summary)).misses
