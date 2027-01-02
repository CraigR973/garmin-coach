"""Batch 426: a fortnight's rise or fall is a trend only when the 12 weeks agree.

Batch 417 put this right in the read after a strength session alone. The Trends card and the
handover still called two ordinary weeks after a quiet fortnight "increasing". The sessions
here are invented.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, timedelta

import pytest

from src.services.daily_loop_envelope import _serialize_strength_brief
from src.services.frequency_trend import rate_words
from src.services.handover import _render_strength, _strength_packet
from src.services.post_strength_analysis import _consistency_packet
from src.services.strength_brief import (
    StrengthBriefResult,
    StrengthSession,
    compute_strength_rollup,
)

DAY = date(2026, 6, 23)

#: Days ago: eight weeks at over two a week, a quiet fortnight, then two ordinary weeks.
BEFORE = [*range(29, 84, 3)]
BACK_TO_NORMAL = [1, 4, 8, 11, 20, *BEFORE]
#: A burst of sessions, then two ordinary weeks, over a thin 12 weeks.
AFTER_A_BURST = [2, 9, 15, 17, 19, 21, 23, 40, 60]


def _rollup(days_ago: Sequence[int]) -> StrengthBriefResult:
    return compute_strength_rollup(
        [
            StrengthSession(
                activity_id=uuid.uuid4(),
                activity_name="Dumbbells",
                activity_type="strength_training",
                session_date=DAY - timedelta(days=days),
                duration_min=20,
                training_load=None,
            )
            for days in days_ago
        ],
        as_of_date=DAY,
    )


def test_two_ordinary_weeks_after_a_quiet_fortnight_are_not_a_rise() -> None:
    result = _rollup(BACK_TO_NORMAL)
    assert result.trend == "mixed"
    assert result.trend_reason == (
        "Recent 2-week rate (2.0/wk) up from prior 2-week rate (0.5/wk). Circuits included, "
        "the 4-week rate (1.3/wk) is still below the 12-week rate (2.0/wk), so this is not a "
        "rise overall."
    )


def test_two_ordinary_weeks_after_a_burst_are_not_a_fall() -> None:
    result = _rollup(AFTER_A_BURST)
    assert result.trend == "mixed"
    assert result.trend_reason.endswith(
        "is still above the 12-week rate (0.8/wk), so this is not a fall overall."
    )


@pytest.mark.parametrize(
    ("days", "trend"),
    [
        # A rise that leaves him above his 12 weeks, and a fall that leaves him below them.
        ([1, 3, 5, 8, 10, 12, 16, 20, 40, 60], "increasing"),
        ([10, 16, 19, 22, 25, *BEFORE], "decreasing"),
        ([3, 10, 17, 24, *BEFORE], "stable"),
        # Nothing before the four weeks: there is no longer rate to hold it against.
        ([5, 20, 22, 24], "decreasing"),
        ([3, *BEFORE], "insufficient_data"),
    ],
)
def test_a_trend_the_twelve_weeks_bear_out_is_left_alone(days: list[int], trend: str) -> None:
    result = _rollup(days)
    assert result.trend == trend
    assert "12-week" not in result.trend_reason


def test_every_surface_says_the_same() -> None:
    result = _rollup(BACK_TO_NORMAL)
    card = _serialize_strength_brief(result)
    handover = _strength_packet(result)
    read = _consistency_packet(result)
    assert card.trend == handover["trend"] == read["trend"] == "mixed"
    assert card.trendReason == handover["trendReason"] == read["trendReason"]
    lines: list[str] = []
    _render_strength(lines, handover)
    assert "- **Trend:** mixed" in lines


@pytest.mark.parametrize(
    ("rate", "said"), [(2.25, "2.3"), (1.75, "1.8"), (2.0, "2.0"), (3.42, "3.4"), (0.25, "0.3")]
)
def test_a_half_rounds_up_as_the_card_s_own_figure_does(rate: float, said: str) -> None:
    assert rate_words(rate) == said


def test_the_sentence_and_the_figure_above_it_agree() -> None:
    """Nine sessions in four weeks: the card says 2.3 a week, and the sentence said 2.2."""

    result = _rollup([1, 3, 5, 7, 16, 18, 20, 22, 24, *BEFORE])
    assert result.window_4w.sessions_per_week == 2.25
    assert result.trend_reason == "Frequency holding at ~2.3/wk over 28 days."
