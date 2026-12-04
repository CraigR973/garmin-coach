"""Batch 399: the brief is given the total its sleep-stage shares are of, and checked for it.

The prompt asks the brief to say what total a stage percentage is a share of (measured
sleep: deep + light + REM + awake), but the morning held no such figure, so the model added
it up or picked one. Since 1 Aug 2026, 4 of the 39 brief sentences that gave the total gave
the time asleep instead, which leaves the awake minutes out; the latest was 2 Dec, Batch
396's first real brief. The one repair call cannot mend it: it keeps every figure. Every
figure here is invented.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from typing import Any

import pytest

from src.models.coaching import Sleep
from src.services.age_norms import SLEEP_STAGE_PCT_BASIS, SLEEP_STAGE_PCT_BASIS_NOTE
from src.services.brief_check import MISS_STAGE_TOTAL, MISSES, check_brief
from src.services.brief_eval import HARD_MISSES
from src.services.morning_analysis import _sleep_packet, build_morning_user_prompt
from src.services.morning_model_view import morning_model_view, stage_basis
from src.services.plain_words_repair import finish_brief
from tests.test_batch_318_brief_leads import GOOD, PACKET

#: An invented night: 70 deep, 300 light, 50 REM and 40 awake add to 460 minutes of
#: measured sleep; 420 asleep (the awake minutes left out); 465 in bed.
SLEEP: dict[str, Any] = {
    "deepSleepMin": 70,
    "lightSleepMin": 300,
    "remSleepMin": 50,
    "awakeSleepMin": 40,
    "measuredSleepMin": 460,
    "timeAsleepMin": 420,
    "durationMin": 420,
    "timeInBedMin": 465,
}
TOTAL_SENTENCE = "Last night that total was 460 minutes."


def _packet(**sleep: Any) -> dict[str, Any]:
    packet = deepcopy(PACKET)
    packet["sleep"] = {**packet.get("sleep", {}), **SLEEP, **sleep}
    return packet


def _brief(sentence: str) -> str:
    return GOOD + f"\n\n## Sleep and recovery\n\n{sentence}\n"


# -- the figure ------------------------------------------------------------------------------


def _night(**seconds: int | None) -> Sleep:
    return Sleep(
        calendar_date=date(2027, 1, 12),
        sleep_start_utc=datetime(2027, 1, 12, 0, 10),
        sleep_end_utc=datetime(2027, 1, 12, 7, 55),
        duration_sec=25_200,
        **seconds,
    )


def test_the_sleep_block_carries_the_total_its_stage_minutes_add_to() -> None:
    """Each stage rounds on its own (70.4, 300.4, 50.4, 40.4 minutes): the total is the sum of
    the minutes the brief lists, 460, so they add up for him, not the seconds' 462."""

    night = _night(
        deep_sleep_sec=4_224, light_sleep_sec=18_024, rem_sleep_sec=3_024, awake_sleep_sec=2_424
    )
    block = _sleep_packet(night, None, "Europe/London")
    assert block is not None
    stages = ("deepSleepMin", "lightSleepMin", "remSleepMin", "awakeSleepMin")
    assert [block[key] for key in stages] == [70, 300, 50, 40]
    assert block["measuredSleepMin"] == 460
    # The other totals are as they were.
    assert block["timeAsleepMin"] == block["durationMin"] == 420
    assert block["timeInBedMin"] == 465


def test_a_night_without_stages_has_no_total() -> None:
    block = _sleep_packet(_night(), None, "Europe/London")
    assert block is not None and block["measuredSleepMin"] is None
    # Stages are summed as the percentages' own denominator sums them: what is there.
    partial = _sleep_packet(_night(deep_sleep_sec=3_600, awake_sleep_sec=600), None, "UTC")
    assert partial is not None and partial["measuredSleepMin"] == 70


# -- the model's view ------------------------------------------------------------------------


def _with_basis(**sleep: Any) -> dict[str, Any]:
    packet = _packet(**sleep)
    packet["ageComparison"] = {"sleepRows": [], "sleepStagePctBasis": SLEEP_STAGE_PCT_BASIS_NOTE}
    packet["metricsVsBaselines"] = [
        {"metricKey": "rem_sleep_pct", "currentValue": 10.9, "basis": SLEEP_STAGE_PCT_BASIS},
        {"metricKey": "sleep_score", "currentValue": 71, "basis": "Garmin's score."},
    ]
    return packet


def test_the_model_is_told_last_nights_total_where_it_reads_the_basis() -> None:
    packet = _with_basis()
    stored = deepcopy(packet)
    view = morning_model_view(packet)
    said = f"{SLEEP_STAGE_PCT_BASIS_NOTE} {TOTAL_SENTENCE}"
    assert stage_basis(packet) == said
    assert view["ageComparison"]["sleepStagePctBasis"] == said
    rows = {row["metricKey"]: row for row in view["metricsVsBaselines"]}
    # One string for the stage group, as Batch 253 made it.
    assert rows["rem_sleep_pct"]["basis"] == said
    assert rows["sleep_score"]["basis"] == "Garmin's score."
    assert view["sleep"]["measuredSleepMin"] == 460
    # The stored morning is untouched: Home's table and Trends read it.
    assert packet == stored


@pytest.mark.parametrize("total", [None, 0, True, "460", 46.5])
def test_no_usable_total_leaves_the_basis_as_it_was(total: Any) -> None:
    packet = _with_basis(measuredSleepMin=total)
    view = morning_model_view(packet)
    assert stage_basis(packet) is None
    assert view["ageComparison"]["sleepStagePctBasis"] == SLEEP_STAGE_PCT_BASIS_NOTE
    assert view["metricsVsBaselines"][0]["basis"] == SLEEP_STAGE_PCT_BASIS


def test_the_total_is_said_once_however_often_the_view_is_taken() -> None:
    twice = morning_model_view(morning_model_view(_with_basis()))
    assert twice["ageComparison"]["sleepStagePctBasis"].count(TOTAL_SENTENCE) == 1


def test_the_prompt_the_model_reads_names_the_total() -> None:
    prompt = build_morning_user_prompt(_with_basis())
    assert TOTAL_SENTENCE in prompt
    assert '"measuredSleepMin": 460' in prompt


# -- the check -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    [
        # 2 Dec's shape: the time asleep given as the stages' total.
        "Within that: 70 minutes deep, 300 minutes light, 50 minutes REM, and 40 minutes "
        "awake — each of those is a share of the same 420-minute total of measured sleep "
        "(deep + light + REM + awake).",
        "REM was 50 minutes, 11.9% of 420 minutes of measured sleep.",
        "Those percentages are of a total of 420 minutes (deep + light + REM + awake).",
        "Deep was 70 minutes of 420 minutes in total, measured sleep including time awake.",
        "Measured sleep (deep+light+REM+awake) came to a 463 minute total.",
    ],
)
def test_a_total_that_is_not_the_stages_sum_is_a_miss(sentence: str) -> None:
    check = check_brief(_packet(), _brief(sentence))
    assert MISS_STAGE_TOTAL in check.misses
    assert check.stage_totals
    assert all(item.endswith("against 460") for item in check.stage_totals)
    assert check.to_packet()["stageTotals"] == list(check.stage_totals)


@pytest.mark.parametrize(
    "sentence",
    [
        "Each of those is a share of the same 460-minute total of measured sleep "
        "(deep + light + REM + awake).",
        "REM was 50 minutes, 10.9% of 460 minutes of measured sleep.",
        # Within two minutes: four stages rounded on their own.
        "Those percentages are of a total of 462 minutes (deep + light + REM + awake).",
        # Not about measured sleep: time asleep and time in bed as the packet gives them.
        "You slept 420 minutes out of 465 minutes in bed, 420 minutes in total.",
        "REM sleep: 10.9% of measured sleep (deep + light + REM + awake), against your usual "
        "9.7% and inside your usual range of 6.6–13.1%.",
        "Within that: 70 minutes deep, 300 minutes light, 50 minutes REM and 40 minutes awake.",
    ],
)
def test_the_right_total_or_none_is_not_a_miss(sentence: str) -> None:
    check = check_brief(_packet(), _brief(sentence))
    assert MISS_STAGE_TOTAL not in check.misses
    assert check.stage_totals == ()


def test_a_morning_stored_before_the_total_is_checked_from_its_stage_minutes() -> None:
    old = _packet()
    del old["sleep"]["measuredSleepMin"]
    wrong = _brief("Each is a share of the same 420-minute total of measured sleep.")
    assert MISS_STAGE_TOTAL in check_brief(old, wrong).misses
    no_stages = _packet(deepSleepMin=None, lightSleepMin=None, remSleepMin=None)
    del no_stages["sleep"]["measuredSleepMin"]
    del no_stages["sleep"]["awakeSleepMin"]
    assert MISS_STAGE_TOTAL not in check_brief(no_stages, wrong).misses
    no_sleep = deepcopy(PACKET)
    no_sleep.pop("sleep", None)
    assert MISS_STAGE_TOTAL not in check_brief(no_sleep, wrong).misses


def test_the_miss_is_named_and_counted_hard_by_the_eval() -> None:
    assert MISS_STAGE_TOTAL == "stage_total"
    assert MISS_STAGE_TOTAL in MISSES
    # A wrong figure told to him as a fact, like a figure the morning does not hold.
    assert MISS_STAGE_TOTAL in HARD_MISSES


async def test_the_repair_is_not_paid_to_mend_a_figure_it_must_keep() -> None:
    """The one repair call keeps every figure (Batch 369.2), so it cannot fix this."""

    packet = _packet()
    wrong = _brief("Each is a share of the same 420-minute total of measured sleep.")
    assert check_brief(packet, wrong).misses == (MISS_STAGE_TOTAL,)
    seen: list[str] = []

    async def call(_system: str, user: str) -> str:
        seen.append(user)
        return wrong

    text, record = await finish_brief(packet, wrong, call=call)
    assert (seen, record) == ([], {"attempted": False})
    assert "420-minute total" in text
