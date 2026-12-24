"""Batch 408: the five wording faults and the repeat rule, one version per prompt."""

from __future__ import annotations

from src.services import (
    brief_chat,
    morning_analysis,
    post_strength_analysis,
    post_walk_analysis,
    post_workout_analysis,
)
from src.services.prompt_artifacts import PROMPT_ARTIFACTS


def test_each_prompt_is_bumped_once() -> None:
    assert morning_analysis.PROMPT_VERSION == "morning-analysis-v73-2026-12-24"
    assert brief_chat.PROMPT_VERSION == "coach-chat-v35-2026-12-24"
    assert post_workout_analysis.PROMPT_VERSION == "post-workout-analysis-v24-2026-12-24"
    assert post_walk_analysis.PROMPT_VERSION == "post-walk-analysis-v9-2026-12-24"
    assert post_strength_analysis.PROMPT_VERSION == "post-strength-analysis-v14-2026-12-24"


def test_the_brief_says_the_repeat_as_the_app_does_and_the_days_own_stress() -> None:
    prompt = morning_analysis.SYSTEM_PROMPT
    assert prompt.count(morning_analysis.RETURN_FLOOR_RULE) == 1
    assert "never argue the session back up" in morning_analysis.RETURN_FLOOR_RULE
    assert "never count\nthem yourself" in morning_analysis.RETURN_FLOOR_RULE
    assert prompt.count(morning_analysis.DAY_STRESS_RULE) == 1
    assert "allDayStressAvg" in morning_analysis.DAY_STRESS_RULE
    assert "avgSleepStress" in morning_analysis.DAY_STRESS_RULE


def test_the_chat_names_every_range_and_keeps_the_repeat() -> None:
    prompt = brief_chat.SYSTEM_PROMPT
    assert prompt.count(brief_chat.PERSONAL_RANGES_RULE) == 1
    assert "personalBaselines" in brief_chat.PERSONAL_RANGES_RULE
    assert prompt.count(brief_chat.RETURN_REPEAT_RULE) == 1


def test_the_ride_read_times_recovery_from_when_it_is_written() -> None:
    rule = post_workout_analysis.RECOVERY_FROM_NOW_RULE
    assert post_workout_analysis.SYSTEM_PROMPT.count(rule) == 1
    assert "generatedAtLocal" in rule and "activity.endLocal" in rule


def test_the_walk_read_names_the_zone_its_samples_sat_in() -> None:
    rule = post_walk_analysis.WALK_ZONE_RULE
    assert post_walk_analysis.SYSTEM_PROMPT.count(rule) == 1
    assert "Zone 1" in rule


def test_the_strength_read_advises_only_on_what_is_still_to_do() -> None:
    rule = post_strength_analysis.NEXT_STEP_FROM_PACKET_RULE
    assert post_strength_analysis.SYSTEM_PROMPT.count(rule) == 1
    assert "stillToDo" in rule


def test_the_restructure_audit_is_not_a_prompt() -> None:
    assert "return_restructure" not in PROMPT_ARTIFACTS


def test_the_eval_gives_a_stored_morning_todays_graded_line() -> None:
    from src.services.brief_eval import CURRENT_SUMMARY, RETIRED_SUMMARY, with_current_summary
    from src.services.verdict_grading import mark_facing_summary

    assert mark_facing_summary([], rough=False) == CURRENT_SUMMARY
    stored = {
        "verdict": {
            "graded": {"summary": RETIRED_SUMMARY, "actions": []},
            "reasons": ["Invented reason.", RETIRED_SUMMARY],
        },
        "todaysCall": {"key": "green_light"},
    }
    fresh = with_current_summary(stored)
    assert fresh["verdict"]["graded"] == {"summary": CURRENT_SUMMARY, "actions": []}
    assert fresh["verdict"]["reasons"] == ["Invented reason.", CURRENT_SUMMARY]
    assert stored["verdict"]["graded"]["summary"] == RETIRED_SUMMARY  # never changed
    assert with_current_summary({"todaysCall": {}}) == {"todaysCall": {}}
