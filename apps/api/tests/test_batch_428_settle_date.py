"""Batch 428: nothing is called past its settle date early, and a walking trend needs 12 weeks.

Every date, record, sentence and walk here is invented.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any
from unittest.mock import Mock

import pytest

from src.services.brief_fact_check import check_brief_facts
from src.services.chat_answer_check import put_answer_right
from src.services.walking_brief import WalkingBriefResult, WalkingSession, compute_walking_rollup

DAY = date(2033, 6, 14)


def _item(reason: str, start: date, first: date, last: date) -> dict[str, str]:
    return {
        "reason": reason,
        "startDate": start.isoformat(),
        "endDate": last.isoformat(),
        "firstMorning": first.isoformat(),
        "lastMorning": last.isoformat(),
        "settleBy": (last + timedelta(days=7)).isoformat(),
    }


#: A cold that has settled, and two drinks that have not.
COLD = _item("illness", date(2033, 5, 25), date(2033, 5, 25), date(2033, 5, 28))
FIRST = _item("alcohol", date(2033, 6, 8), date(2033, 6, 9), date(2033, 6, 9))
SECOND = _item("alcohol", date(2033, 6, 12), date(2033, 6, 13), date(2033, 6, 13))


def _packet(*items: dict[str, str]) -> dict[str, Any]:
    return {"recordedDisruptions": {"asOf": DAY.isoformat(), "items": list(items)}}


def _brief(said: str, *items: dict[str, str]) -> str:
    text = f"## Sleep\n\nYou slept well. {said}\n"
    now, _ = check_brief_facts(text, _packet(*(items or (COLD, FIRST, SECOND))))
    return now.removeprefix("## Sleep\n\nYou slept well.").strip()


@pytest.mark.parametrize(
    ("said", "now"),
    [
        (
            "Your virus and the last two drinks are past their settling windows, which means "
            "training is to blame.",
            "Your virus is past its settling window.",
        ),
        ("The drinks are past their settle date.", ""),
        ("Your HRV is low, and the drinks should have cleared by now.", "Your HRV is low."),
        ("The drinks are past their settle date, but HRV is low.", "HRV is low."),
        (
            "The drinks on 8 June (now past their settle date) explain little of this.",
            "The drinks on 8 June explain little of this.",
        ),
        ("You're now past the settle date for the first alcohol night.", ""),
    ],
)
def test_a_settle_date_still_to_come_is_not_called_past(said: str, now: str) -> None:
    assert _brief(said) == now


@pytest.mark.parametrize(
    "said",
    [
        "The cold is past its settle date.",
        "The drinks on 10 May are past their settle date.",
        "Once the drinks are past their settle date, your HRV should lift.",
        "The drinks are not past their settle date.",
        "By Monday the drinks will be past their settle date.",
        "The drinks should have cleared your system by now.",
        "The drinks should have cleared by 20 June.",
        "Your cold has cleared.",
        "The earlier drinks are past their settle date.",
        "The trip is past its settle date.",
    ],
)
def test_a_sentence_that_is_true_or_unsure_is_left_alone(said: str) -> None:
    assert _brief(said) == said


def test_one_drink_settled_and_one_not_could_mean_either() -> None:
    old = _item("alcohol", date(2033, 5, 25), date(2033, 5, 26), date(2033, 5, 26))
    said = "The drinks are past their settle date."
    assert _brief(said, old, SECOND) == said


def test_the_settle_date_itself_is_not_early() -> None:
    today = _item("alcohol", date(2033, 6, 6), date(2033, 6, 7), date(2033, 6, 7))
    said = "The drinks are past their settle date."
    assert _brief(said, today) == said


def test_the_coach_s_answer_gets_the_same_check() -> None:
    morning = Mock(packet=_packet(FIRST), off=())
    now, record = put_answer_right(
        "Keep the ride as planned. The drinks are past their settle date.", morning
    )
    assert now == "Keep the ride as planned."
    assert [change["check"] for change in record] == ["settleDate"]


BEFORE = [*range(29, 84, 3)]


def _walks(days_ago: Sequence[int]) -> WalkingBriefResult:
    return compute_walking_rollup(
        [
            WalkingSession(
                activity_id=uuid.uuid4(),
                activity_name="Walk",
                activity_type="walking",
                session_date=DAY - timedelta(days=days),
                duration_min=30,
                distance_m=2500.0,
            )
            for days in days_ago
        ],
        as_of_date=DAY,
    )


def test_two_ordinary_weeks_of_walks_after_a_quiet_fortnight_are_not_a_rise() -> None:
    result = _walks([1, 4, 8, 11, 20, *BEFORE])
    assert result.trend == "mixed"
    assert result.trend_reason == (
        "Recent 2-week rate (2.0/wk) up from prior 2-week rate (0.5/wk). The 4-week rate "
        "(1.3/wk) is still below the 12-week rate (2.0/wk), so this is not a rise overall."
    )


def test_two_ordinary_weeks_of_walks_after_a_burst_are_not_a_fall() -> None:
    result = _walks([2, 9, 15, 17, 19, 21, 23, 40, 60])
    assert result.trend == "mixed"
    assert result.trend_reason.endswith(
        "The 4-week rate (1.8/wk) is still above the 12-week rate (0.8/wk), so this is not a "
        "fall overall."
    )


@pytest.mark.parametrize(
    ("days", "trend"),
    [
        ([1, 3, 5, 8, 10, 12, 16, 20, 40, 60], "increasing"),
        ([10, 16, 19, 22, 25, *BEFORE], "decreasing"),
        ([5, 20, 22, 24], "decreasing"),
        ([3, *BEFORE], "insufficient_data"),
    ],
)
def test_a_walking_trend_the_twelve_weeks_bear_out_stands(days: list[int], trend: str) -> None:
    result = _walks(days)
    assert result.trend == trend
    assert "12-week" not in result.trend_reason


def test_a_half_rounds_up_in_the_walking_sentence() -> None:
    result = _walks([1, 3, 5, 7, 16, 18, 20, 22, 24, *BEFORE])
    assert result.trend_reason == "Frequency holding at ~2.3/wk over 28 days."
