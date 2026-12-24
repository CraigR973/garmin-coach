"""Batch 407.12: the strength read gives his dumbbell rate from his dumbbell sessions.

15 and 21 Dec: the read set his loaded-dumbbell sessions beside a weekly rate (and a trend)
that counts every strength session, his bodyweight circuits included, and called it the
dumbbell pace to get back to. The packet now carries the loaded sessions' own weekly rate,
and the read is told which figure counts what. Every figure here is invented.
"""

from __future__ import annotations

from datetime import date

from src.services.post_strength_analysis import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    _consistency_packet,
)
from src.services.strength_brief import StrengthBriefResult, WindowStats


def _rollup() -> StrengthBriefResult:
    return StrengthBriefResult(
        as_of_date=date(2026, 1, 20),
        window_4w=WindowStats(
            session_count=14,
            total_duration_min=280,
            total_load_proxy=0.0,
            sessions_per_week=3.5,
            loaded_sessions=3,
            circuit_sessions=11,
        ),
        window_12w=WindowStats(
            session_count=40, total_duration_min=800, total_load_proxy=0.0, sessions_per_week=3.33
        ),
        recent_sessions=[],
        trend="increasing",
        trend_reason="Sessions picking up (4.0/wk recent vs 3.0/wk prior).",
    )


def test_the_packet_carries_the_loaded_sessions_own_weekly_rate() -> None:
    consistency = _consistency_packet(_rollup())

    assert consistency["loadedSessionsPerWeek4w"] == 0.75
    # The all-sessions figures stay, for what they are.
    assert consistency["sessionsPerWeek4w"] == 3.5


def test_the_read_is_told_which_rate_counts_what() -> None:
    prompt = " ".join(SYSTEM_PROMPT.split())

    assert (
        "sessionsPerWeek4w, sessionsPerWeek12w, trend and trendReason count every strength "
        "session, his circuits included: never give one of them as his dumbbell rate or the "
        "pace to get back to; his loaded-dumbbell rate is loadedSessionsPerWeek4w." in prompt
    )


def test_the_strength_prompt_is_bumped_once() -> None:
    assert PROMPT_VERSION.startswith("post-strength-analysis-v13-")
