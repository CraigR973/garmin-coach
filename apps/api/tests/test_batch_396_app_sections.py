"""Batch 396: the parts of the brief the app writes itself.

The daily reviewer's first findings (29 and 30 Nov 2026) were figures and reasons the
brief got wrong although the packet held them: a usual taken from the mean beside a gap
taken from the median, two HRV usuals with neither named, "inside your usual range" for a
reading outside it, and a rest day explained by his heart readings when the packet said
holiday. The app now writes the metrics list, the call on a day with no session, and the
call's opening line. Every figure here is invented.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from src.services import morning_analysis
from src.services.brief_app_sections import (
    app_call,
    metrics_lines,
    place_app_sections,
)
from src.services.brief_check import (
    MISS_CALL_OPENING,
    MISS_CALL_SENTENCE,
    MISS_CALL_SHAPE,
    MISS_CALL_TOO_LONG,
    check_brief,
)
from src.services.plain_words_repair import OUTCOME_REPAIRED, finish_brief
from tests.test_batch_302_stored_morning import (
    DAY,
    _profile,
    _RecordingClient,
    _stored,
    _writing_service,
)

REPO = Path(__file__).resolve().parents[3]
DRAFT = REPO / "docs" / "drafts" / "2026-12-01-batch-396-wording.md"

ROWS: list[dict[str, Any]] = [
    {
        "metricKey": "age_adjusted_sleep_score",
        "label": "Age-adjusted sleep score",
        "currentValue": 71,
        "baselineMedian": 80,
        "baselineMean": 78.9,
        "lowerQuartile": 74,
        "upperQuartile": 86,
    },
    {
        "metricKey": "average_respiration",
        "label": "Average respiration",
        "currentValue": 13.0,
        "baselineMedian": 13,
        "baselineMean": 12.6,
        "lowerQuartile": 12,
        "upperQuartile": 13,
    },
    {
        "metricKey": "average_spo2_pct",
        "label": "Average Pulse Ox",
        "currentValue": 96.0,
        "baselineMedian": 96,
        "baselineMean": 95.8,
        "lowerQuartile": 95,
        "upperQuartile": 97,
    },
    {
        "metricKey": "body_battery_charge",
        "label": "Body Battery charge",
        "currentValue": 58,
        "baselineMedian": 52,
        "baselineMean": 52.8,
        "lowerQuartile": 48,
        "upperQuartile": 60,
        "basis": "Garmin's overnight charge accumulated from midnight to this morning's sync.",
    },
    {
        "metricKey": "body_battery_drain",
        "label": "Body Battery drain",
        "currentValue": 40,
        "baselineMedian": 52,
        "baselineMean": 52.6,
        "lowerQuartile": 48,
        "upperQuartile": 60,
        "basis": "Your last finished day (2 Mar) — drain is a whole-day figure, so it is shown "
        "once the day has closed.",
    },
    {
        "metricKey": "hrv_7_day_avg_ms",
        "label": "7-day average HRV",
        "currentValue": 51,
        "baselineMedian": None,
        "baselineMean": 55.31,
        "lowerQuartile": 54,
        "upperQuartile": 58,
    },
    {
        "metricKey": "readiness_score",
        "label": "Training readiness",
        "currentValue": 62,
        "baselineMedian": 62,
        "baselineMean": 61.2,
        "lowerQuartile": 55,
        "upperQuartile": 70,
    },
    {
        "metricKey": "rem_sleep_pct",
        "label": "REM sleep",
        "currentValue": 17.04,
        "baselineMedian": 18.96,
        "baselineMean": 18.5,
        "lowerQuartile": 16.21,
        "upperQuartile": 21.44,
        "ageFrame": {"bandLow": 33, "bandHigh": 44, "descriptor": "Below"},
    },
    {
        "metricKey": "resting_heart_rate_bpm",
        "label": "Resting heart rate",
        "currentValue": 52,
        "baselineMedian": 50,
        "baselineMean": 50.2,
        "lowerQuartile": 49,
        "upperQuartile": 51,
    },
    {
        "metricKey": "sleep_score",
        "label": "Sleep score",
        "currentValue": 64,
        "baselineMedian": 75,
        "baselineMean": 73.1,
        "lowerQuartile": 68,
        "upperQuartile": 81,
    },
]

COST: dict[str, Any] = {
    "calendarDate": "2027-03-02",
    "bodyBatteryEnd": 19,
    "allDayStressAvg": 27,
    "bodyBatteryDrained": 40,
    "baselines": {
        "bodyBatteryEnd": {"unavailableReason": "No baseline."},
        "allDayStressAvg": {"unavailableReason": "No baseline."},
        "bodyBatteryDrained": {"baselineMedian": 52},
    },
}

SUMMARY = (
    "One thing is clearly off: your 7-day HRV average has been below your usual for 4 "
    "mornings running (51 ms against 55)."
)
TONIGHT: dict[str, Any] = {
    "key": "hrv_recovery",
    "line": "Tonight: no alcohol, and a quiet last hour without screens.",
    "evidence": "General advice; the app hasn't measured it for you.",
    "reason": "Your 7-day HRV average is below your usual",
}


def _packet(key: str = "green_light", **over: Any) -> dict[str, Any]:
    calls = {
        "green_light": ("Green light", "Recovered", "You're recovered."),
        "holiday": (
            "Holiday",
            "Some fatigue",
            "Enjoy the break. The plan picks up when you're home.",
        ),
        "rest_day": (
            "Rest day",
            "Some fatigue",
            "Good timing — there's some fatigue about, and today lets it clear.",
        ),
        "no_session_planned": (
            "No plan loaded",
            "Recovered",
            "There's no plan loaded for today. Make your next plan when you're ready.",
        ),
        "easy_riding_only": ("Easy riding only", "Recovered", "Keep any riding easy."),
    }
    headline, reading, line = calls[key]
    packet: dict[str, Any] = {
        "todaysCall": {
            "key": key,
            "headline": headline,
            "readingWords": reading,
            "line": line,
        },
        "metricsVsBaselines": deepcopy(ROWS),
        "yesterdayLoad": {"wholeDayCost": deepcopy(COST)},
        "tonightAdvice": deepcopy(TONIGHT),
        "dailyMetrics": {"hrvLastNightAvgMs": 49, "restingHeartRateBpm": 52},
        "verdict": {"graded": {"summary": SUMMARY, "domains": []}, "acutePhysiology": {}},
    }
    packet.update(over)
    return packet


def _section(markdown: str, heading: str) -> str:
    start = markdown.index(f"## {heading}")
    end = markdown.find("\n## ", start + 3)
    return markdown[start : end if end != -1 else len(markdown)].strip()


#: A brief as the model writes one, with the reviewer's faults: a usual from the mean, a
#: gap from the median, "inside" for a reading outside, an age band, and a wrong cause.
BRIEF = """## Today's call
Green light · Recovered

Your HRV was 49 ms against your usual 55 ms. Because everything sits inside your usual
range, the session is on as written. This would change it: a short night. Tonight: lights
out early.

## Sleep and recovery
A sleep score of 64.

## Metrics vs baselines
- **Body Battery charge:** 58, a touch above your usual 53, by 6 points.
- **Body Battery drain:** 40, inside your usual range of 48–60.
- **REM sleep:** 17.0%, below the healthy range for your age band (33–44%).

## Experiment update
- **Collagen:** still watching.
"""

HOLIDAY_BRIEF = BRIEF.replace(
    BRIEF[BRIEF.index("Green light") : BRIEF.index("\n\n## Sleep")],
    "Holiday\n\nToday is a day off. Because your heart-rate readings look a little flat, the "
    "gentle spin is off. This would change it: your HRV settling. Tonight: skip alcohol.",
)


# -- the metrics list ------------------------------------------------------------------------


def test_every_line_is_the_stored_figure_against_the_stored_usual_and_range() -> None:
    lines = metrics_lines(_packet())
    assert lines == [
        "- **Age-adjusted sleep score:** 71, against your usual 80 and below your usual range "
        "of 74–86.",
        "- **Sleep score:** 64, against your usual 75 and below your usual range of 68–81.",
        "- **7-day average HRV:** 51 ms, against your usual 55 ms and below your usual range "
        "of 54–58 ms.",
        "- **Resting heart rate:** 52 bpm, against your usual 50 bpm and just above your usual "
        "range of 49–51 bpm.",
        "- **Training readiness:** 62, against your usual 62 and inside your usual range of 55–70.",
        "- **Average respiration:** 13 breaths a minute, against your usual 13 and inside your "
        "usual range of 12–13.",
        "- **Average Pulse Ox:** 96%, against your usual 96% and inside your usual range of "
        "95–97%.",
        "- **Body Battery charge:** 58, against your usual 52 and inside your usual range of "
        "48–60.",
        "- **Body Battery drain (2 Mar, your last finished day):** 40, against your usual 52 "
        "and below your usual range of 48–60.",
        "- **REM sleep:** 17.0% of measured sleep (deep + light + REM + awake), against your "
        "usual 19.0% and inside your usual range of 16.2–21.4%.",
        "- **Also on 2 Mar:** Body Battery ended the day at 19 and stress averaged 27. There's no "
        "usual yet to set those against.",
    ]


def test_a_usual_is_the_median_and_never_the_mean() -> None:
    """29 Nov: the mean rounded to a whole point above the median, and the gap was the
    median's, so the two did not add up."""

    charge = next(line for line in metrics_lines(_packet()) if "charge" in line)
    assert "your usual 52 " in charge and "53" not in charge


def test_the_list_never_names_an_age_band() -> None:
    text = "\n".join(metrics_lines(_packet()))
    assert "33" not in text and "44" not in text and "age band" not in text


@pytest.mark.parametrize(
    ("value", "words"),
    [
        (48, "inside your usual range of 48–60"),
        (60, "inside your usual range of 48–60"),
        # The table on the same page calls this "just below, still typical": 3% of 52.
        (47, "just below your usual range of 48–60"),
        (61, "just above your usual range of 48–60"),
        (46, "below your usual range of 48–60"),
        (62, "above your usual range of 48–60"),
    ],
)
def test_where_a_reading_sits_follows_the_tables_rule(value: int, words: str) -> None:
    rows = [{**ROWS[3], "currentValue": value}]
    [line] = metrics_lines(_packet(metricsVsBaselines=rows, yesterdayLoad={}))
    assert line.endswith(f" and {words}.")
    assert words.startswith("just") or " just " not in line


def test_rem_is_judged_on_the_figures_as_printed() -> None:
    """A reading of 16.18 against an edge of 16.21 prints as 16.2 against 16.2: inside."""

    rows = [{**ROWS[7], "currentValue": 16.18}]
    [line] = metrics_lines(_packet(metricsVsBaselines=rows, yesterdayLoad={}))
    assert "16.2% of measured sleep" in line and "inside your usual range of 16.2–21.4%" in line


def test_a_recovery_weeks_usual_is_named_beside_the_ordinary_one() -> None:
    """29 Nov: the call said one usual and the list another, and neither said which."""

    packet = _packet()
    packet["verdict"]["graded"]["domains"] = [
        {
            "domain": "autonomic",
            "signals": [
                {
                    "signal": "hrv_7_day_persistent",
                    "reference": "his recovery-week usual 57.4 ms, SD 4.1 ms",
                }
            ],
        }
    ]
    # Batch 407: only when the call does set it against that usual.
    call = "Your 7-day HRV is 51 ms against 57, your usual for a recovery week."
    hrv = next(line for line in metrics_lines(packet, call) if "7-day average HRV" in line)
    assert hrv == (
        "- **7-day average HRV:** 51 ms, against your usual 55 ms and below your usual range "
        "of 54–58 ms. Today's call sets it against 57 ms, your usual for a recovery week."
    )
    plain = next(line for line in metrics_lines(packet) if "7-day average HRV" in line)
    assert "recovery week" not in plain
    # An ordinary week's reference adds nothing.
    packet["verdict"]["graded"]["domains"][0]["signals"][0]["reference"] = (
        "his usual 55.3 ms, SD 4.1 ms"
    )
    hrv = next(line for line in metrics_lines(packet, call) if "7-day average HRV" in line)
    assert "recovery week" not in hrv


def test_the_recovery_week_reference_is_the_engines_own_wording() -> None:
    """The list reads the usual out of the engine's reference line, so the two are pinned."""

    from src.services.brief_app_sections import RECOVERY_WEEK_REFERENCE
    from src.services.verdict_grading import _BASIS_RECOVERY_WEEK

    assert RECOVERY_WEEK_REFERENCE.match(f"{_BASIS_RECOVERY_WEEK} 57.0 ms, SD 4.1 ms")


def test_a_reading_that_is_missing_says_why_or_is_left_out() -> None:
    rows = [
        {**ROWS[3], "currentValue": None, "unavailableReason": "Garmin gave no window."},
        {**ROWS[4], "currentValue": None, "basis": None},
        {**ROWS[6]},
    ]
    assert metrics_lines(_packet(metricsVsBaselines=rows, yesterdayLoad={})) == [
        "- **Training readiness:** 62, against your usual 62 and inside your usual range of 55–70.",
        "- **Body Battery charge:** Garmin gave no window.",
    ]


def test_a_reading_without_a_range_or_a_usual_claims_neither() -> None:
    only_usual = {**ROWS[6], "lowerQuartile": None, "upperQuartile": None}
    one_value = {**ROWS[1], "lowerQuartile": 13, "upperQuartile": 13}
    neither = {
        **ROWS[9],
        "baselineMedian": None,
        "baselineMean": None,
        "lowerQuartile": None,
        "upperQuartile": None,
    }
    assert metrics_lines(
        _packet(metricsVsBaselines=[only_usual, one_value, neither], yesterdayLoad={})
    ) == [
        "- **Sleep score:** 64.",
        "- **Training readiness:** 62, against your usual 62.",
        "- **Average respiration:** 13 breaths a minute, against your usual 13.",
    ]


def test_yesterdays_cost_is_given_once_and_only_for_figures_the_app_has() -> None:
    cost = {**COST, "allDayStressAvg": None}
    packet = _packet(metricsVsBaselines=[ROWS[6]], yesterdayLoad={"wholeDayCost": cost})
    assert metrics_lines(packet)[-1] == (
        "- **Also on 2 Mar:** Body Battery ended the day at 19. There's no usual yet to set "
        "that against."
    )
    cost = {**COST, "bodyBatteryEnd": None}
    packet = _packet(metricsVsBaselines=[ROWS[6]], yesterdayLoad={"wholeDayCost": cost})
    assert metrics_lines(packet)[-1] == (
        "- **Also on 2 Mar:** stress averaged 27. There's no usual yet to set that against."
    )
    cost = {**COST, "bodyBatteryEnd": None, "allDayStressAvg": None}
    packet = _packet(metricsVsBaselines=[ROWS[6]], yesterdayLoad={"wholeDayCost": cost})
    assert len(metrics_lines(packet)) == 1
    # Once the app holds a usual for one of them, the line stops saying there is none.
    cost = {**COST, "baselines": {"bodyBatteryEnd": {"baselineMedian": 25}}}
    packet = _packet(metricsVsBaselines=[ROWS[6]], yesterdayLoad={"wholeDayCost": cost})
    assert "no usual" not in metrics_lines(packet)[-1]


def test_a_morning_with_no_stored_figures_has_no_list() -> None:
    for packet in ({}, {"metricsVsBaselines": []}, {"metricsVsBaselines": "x"}):
        assert metrics_lines(packet) == []


# -- placing it ------------------------------------------------------------------------------


def test_the_models_list_is_replaced_and_nothing_else_moves() -> None:
    placed = place_app_sections(_packet(), BRIEF)
    assert _section(placed, "Metrics vs baselines") == "## Metrics vs baselines\n" + "\n".join(
        metrics_lines(_packet())
    )
    for heading in ("Today's call", "Sleep and recovery", "Experiment update"):
        assert _section(placed, heading) == _section(BRIEF, heading)
    assert place_app_sections(_packet(), placed) == placed


def test_a_list_with_sub_headings_goes_whole() -> None:
    model = BRIEF.replace("- **REM sleep:**", "### Sleep stages\n- **REM sleep:**")
    placed = place_app_sections(_packet(), model)
    assert "Sleep stages" not in placed
    assert placed == place_app_sections(_packet(), BRIEF)


def test_a_section_ends_at_the_next_one_whatever_its_heading_level() -> None:
    """4 Nov's brief opened "# Today's call" above "##" sections."""

    packet = _packet("holiday")
    tall = HOLIDAY_BRIEF.replace("## Today's call", "# Today's call")
    placed = place_app_sections(packet, tall)
    assert placed.startswith(f"# Today's call\n{app_call(packet)}\n\n## Sleep and recovery\n")
    assert _section(placed, "Experiment update") == _section(BRIEF, "Experiment update")
    deep = BRIEF.replace("## Metrics", "# Metrics")
    placed = place_app_sections(_packet(), deep)
    assert _section(placed, "Experiment update") == _section(BRIEF, "Experiment update")


def test_a_list_the_model_left_out_goes_before_the_sections_that_follow_it() -> None:
    start, end = BRIEF.index("## Metrics"), BRIEF.index("## Experiment")
    placed = place_app_sections(_packet(), BRIEF[:start] + BRIEF[end:])
    assert (
        placed.index("## Sleep")
        < placed.index("## Metrics vs baselines")
        < (placed.index("## Experiment update"))
    )
    # With nothing after it, the list ends the brief.
    placed = place_app_sections(_packet(), BRIEF[:start])
    assert placed.rstrip().endswith(metrics_lines(_packet())[-1])


def test_with_no_stored_figures_the_models_own_list_stays() -> None:
    packet = _packet(metricsVsBaselines=[], yesterdayLoad={})
    assert place_app_sections(packet, BRIEF) == BRIEF


# -- the call on a day with no session -------------------------------------------------------


@pytest.mark.parametrize("key", ["holiday", "rest_day", "no_session_planned"])
def test_a_day_with_no_session_has_the_calls_own_words(key: str) -> None:
    """Home's line and reason and tonight's advice, word for word: the model no longer
    explains a rest day by whatever the numbers are doing."""

    packet = _packet(key)
    call = packet["todaysCall"]
    assert app_call(packet) == (
        f"{call['headline']} · {call['readingWords']}\n\n"
        f"{call['line']} {SUMMARY}\n\n"
        f"{TONIGHT['line']} {TONIGHT['evidence']}"
    )
    placed = place_app_sections(packet, HOLIDAY_BRIEF)
    assert _section(placed, "Today's call") == f"## Today's call\n{app_call(packet)}"
    assert "heart-rate readings" not in placed
    assert place_app_sections(packet, placed) == placed
    assert check_brief(packet, placed).passed, check_brief(packet, placed)


def test_a_morning_with_nothing_off_has_no_advice_to_give() -> None:
    packet = _packet("rest_day", tonightAdvice=None)
    packet["verdict"]["graded"]["summary"] = "Your numbers are all within your usual range."
    assert app_call(packet) == (
        "Rest day · Some fatigue\n\nGood timing — there's some fatigue about, and today lets "
        "it clear. Your numbers are all within your usual range."
    )


@pytest.mark.parametrize(
    "said",
    [
        "Tonight: you mentioned a noisy street, so try the back bedroom.",
        "**Tonight:** you mentioned a noisy street, so try the back bedroom.",
    ],
)
def test_with_no_advice_of_its_own_the_app_keeps_the_models_tonight(said: str) -> None:
    """23 Nov's was about something he had noted himself: worth more than nothing."""

    packet = _packet("rest_day", tonightAdvice=None)
    written = HOLIDAY_BRIEF.replace("Tonight: skip alcohol.", said)
    placed = place_app_sections(packet, written)
    call = _section(placed, "Today's call")
    assert call.endswith(f"{SUMMARY}\n\n{said}")
    assert "Because" not in call and "This would change it" not in call
    assert place_app_sections(packet, placed) == placed
    assert check_brief(packet, placed).passed, check_brief(packet, placed)


def test_the_apps_own_advice_always_wins() -> None:
    placed = place_app_sections(_packet("rest_day"), HOLIDAY_BRIEF)
    assert "skip alcohol" not in placed and TONIGHT["line"] in placed


def test_a_tonight_that_runs_on_is_not_kept() -> None:
    packet = _packet("rest_day", tonightAdvice=None)
    long = HOLIDAY_BRIEF.replace("skip alcohol.", "skip " + "and rest " * 40 + ".")
    assert "Tonight:" not in place_app_sections(packet, long)
    # And a call that has none is left without one.
    none = HOLIDAY_BRIEF.replace(" Tonight: skip alcohol.", "")
    assert "Tonight:" not in place_app_sections(packet, none)


def test_a_call_that_was_left_out_is_put_first() -> None:
    packet = _packet("holiday")
    placed = place_app_sections(packet, BRIEF[BRIEF.index("## Sleep") :])
    assert placed.startswith(f"## Today's call\n{app_call(packet)}\n\n## Sleep and recovery")


def test_his_question_keeps_its_answer() -> None:
    asked = HOLIDAY_BRIEF.replace("## Sleep", "## Your question\nYes, walk.\n\n## Sleep", 1)
    placed = place_app_sections(_packet("holiday"), asked)
    assert _section(placed, "Your question") == "## Your question\nYes, walk."


@pytest.mark.parametrize(
    "change",
    [
        {"graded": {"ageCreditGuardApplied": True}},
        {"graded": {"missingDataFloorApplied": True}},
        {"graded": {"easing": "chest_question"}},
        {"graded": {"floor": "easy_riding"}},
        {"graded": {"summary": ""}},
        {"acutePhysiology": {"symptoms": {"triggered": True}}},
        {"acutePhysiology": {"symptoms": {"floor": "easy_riding_only"}}},
        {"acutePhysiology": {"symptoms": {"easing": {"kind": "chest_question"}}}},
        {"acutePhysiology": {"symptoms": {"chestFollowUp": {"answer": "not_seen"}}}},
        {"acutePhysiology": {"symptoms": {"feverFollowUp": {"answer": None}}}},
        {"acutePhysiology": {"bloodPressure": {"triggered": True}}},
        {"acutePhysiology": {"dataSufficiency": {"status": "insufficient_data"}}},
        {"notesReading": {"askSymptomQuestion": True}},
        {"notesReading": {"status": "failed"}},
    ],
)
def test_a_morning_with_something_more_to_say_keeps_the_written_call(
    change: dict[str, Any],
) -> None:
    """The written call may carry a rule the app's words do not: a question waiting on him,
    a follow-up, a score the app refused to trust, or a night that did not come through."""

    packet = _packet("holiday")
    for part, values in change.items():
        packet["verdict"].setdefault(part, {}).update(values)
    assert app_call(packet) is None
    placed = place_app_sections(packet, HOLIDAY_BRIEF)
    assert "Because your heart-rate readings" in placed


def test_a_note_the_app_could_not_read_is_the_readers_own_status() -> None:
    from src.services.brief_app_sections import NOTE_UNREAD
    from src.services.notes_reader import STATUS_FAILED

    assert NOTE_UNREAD == STATUS_FAILED


def test_an_ordinary_mornings_empty_records_are_nothing_more_to_say() -> None:
    packet = _packet("holiday")
    packet["verdict"]["acutePhysiology"] = {
        "symptoms": {
            "triggered": False,
            "floor": None,
            "easing": None,
            "chestFollowUp": None,
            "feverFollowUp": None,
        },
        "bloodPressure": {"triggered": False},
        "dataSufficiency": {"status": "sufficient"},
        # One low night is already counted in the reason Home gives.
        "overnightHrv": {"triggered": True},
    }
    packet["verdict"]["notesReading"] = {"status": "no_notes", "askSymptomQuestion": False}
    packet["verdict"]["graded"].update(
        {"floor": None, "easing": None, "ageCreditGuardApplied": False}
    )
    assert app_call(packet) is not None


def test_a_training_day_keeps_the_written_call() -> None:
    assert app_call(_packet()) is None
    assert app_call({}) is None


# -- the call's opening line -----------------------------------------------------------------


@pytest.mark.parametrize(
    "opening",
    [
        "Holiday",
        "**Holiday**",
        "Holiday ·",
        "Holiday.",
        "Holiday – some fatigue today",
    ],
)
def test_a_bare_headline_becomes_the_stored_opening(opening: str) -> None:
    """26 and 29 Nov: the first line was the headline alone, and the repair could not fix it."""

    packet = _packet("holiday")
    packet["verdict"]["graded"]["ageCreditGuardApplied"] = True  # keeps the written call
    written = HOLIDAY_BRIEF.replace("Holiday\n", f"{opening}\n", 1)
    assert MISS_CALL_OPENING in check_brief(packet, written).misses
    placed = place_app_sections(packet, written)
    assert _section(placed, "Today's call").splitlines()[1] == "Holiday · Some fatigue"
    assert "Today is a day off." in placed
    assert MISS_CALL_OPENING not in check_brief(packet, placed).misses
    assert place_app_sections(packet, placed) == placed


def test_a_call_that_opens_with_prose_gets_the_opening_above_it() -> None:
    written = BRIEF.replace("Green light · Recovered\n\n", "")
    placed = place_app_sections(_packet(), written)
    assert _section(placed, "Today's call").startswith(
        "## Today's call\nGreen light · Recovered\n\nYour HRV was 49 ms"
    )


@pytest.mark.parametrize("opening", ["Green light · Recovered", "**Green light · Recovered**"])
def test_an_opening_that_is_already_there_is_left_as_written(opening: str) -> None:
    written = BRIEF.replace("Green light · Recovered", opening)
    placed = place_app_sections(_packet(), written)
    assert _section(placed, "Today's call") == _section(written, "Today's call")


def test_easy_riding_only_opens_with_its_headline_alone() -> None:
    written = BRIEF.replace("Green light · Recovered\n\n", "")
    placed = place_app_sections(_packet("easy_riding_only"), written)
    assert _section(placed, "Today's call").splitlines()[1] == "Easy riding only"


@pytest.mark.parametrize(
    "opening", ["Take the edge off · Some fatigue", "Green light · Some fatigue"]
)
def test_a_drifted_opening_is_not_hidden(opening: str) -> None:
    """Another call's words, or another reading, are a fault to report, not to paper over."""

    written = BRIEF.replace("Green light · Recovered", opening)
    placed = place_app_sections(_packet(), written)
    assert _section(placed, "Today's call") == _section(written, "Today's call")
    assert MISS_CALL_OPENING in check_brief(_packet(), placed).misses


def test_without_a_stored_headline_nothing_is_placed() -> None:
    packet = _packet(metricsVsBaselines=[], yesterdayLoad={})
    packet["todaysCall"] = {}
    assert place_app_sections(packet, BRIEF) == BRIEF


# -- the finish, and the stored brief --------------------------------------------------------


Call = Callable[[str, str], Awaitable[str]]


def _repair(reply: str) -> tuple[list[str], Call]:
    seen: list[str] = []

    async def call(_system: str, user: str) -> str:
        seen.append(user)
        return reply

    return seen, call


async def test_a_rest_days_faults_need_no_paid_repair() -> None:
    """26 and 29 Nov each paid for a repair that was then rejected."""

    packet = _packet("holiday")
    before = check_brief(packet, HOLIDAY_BRIEF)
    assert MISS_CALL_OPENING in before.misses
    seen, call = _repair("unused")
    text, record = await finish_brief(packet, HOLIDAY_BRIEF, call=call)
    assert (seen, record) == ([], {"attempted": False})
    assert check_brief(packet, text).passed


def test_the_apps_own_call_is_never_judged_as_the_models() -> None:
    packet = _packet("holiday")
    packet["verdict"]["graded"]["summary"] = "One thing is off: " + "a long reason " * 40 + "."
    placed = place_app_sections(packet, HOLIDAY_BRIEF)
    misses = check_brief(packet, placed).misses
    assert not {MISS_CALL_TOO_LONG, MISS_CALL_SHAPE, MISS_CALL_SENTENCE} & set(misses)
    # The same text as a training day's call is judged.
    other = {**packet, "todaysCall": _packet()["todaysCall"]}
    assert MISS_CALL_TOO_LONG in check_brief(other, placed).misses


async def test_a_repair_cannot_change_the_apps_figures() -> None:
    """The list is put back before the repair is judged, so an edited list neither reaches
    him nor costs the repair that fixed something else."""

    leaky = BRIEF.replace("A sleep score of 64.", "The median sleep score was 64.")
    clean = BRIEF.replace("A sleep score of 64.", "Your sleep score was 64.")
    edited = place_app_sections(_packet(), clean).replace("your usual 52 ", "your usual 77 ")
    seen, call = _repair(edited)
    text, record = await finish_brief(_packet(), leaky, call=call)
    assert record["outcome"] == OUTCOME_REPAIRED
    assert len(seen) == 1
    assert "your usual 77" not in text and "median" not in text
    assert _section(text, "Metrics vs baselines").endswith(metrics_lines(_packet())[-1])


@pytest.mark.asyncio
async def test_the_stored_brief_carries_the_apps_words(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = _stored(context_packet={**_stored().context_packet, **_packet("holiday")})
    service, _session, _claims = _writing_service(monkeypatch, stored)

    await service.write_brief(_profile(), DAY, client=_RecordingClient(markdown=HOLIDAY_BRIEF))

    assert _section(stored.output_markdown, "Today's call").endswith(TONIGHT["evidence"])
    assert "your usual 53" not in stored.output_markdown
    assert stored.raw_response[morning_analysis.BRIEF_CHECK_KEY]["passed"] is True


# -- the words Craig signs off ---------------------------------------------------------------


def test_every_new_line_is_in_the_draft() -> None:
    draft = " ".join(re.sub(r"\n>", " ", DRAFT.read_text(encoding="utf-8")).split())
    for line in metrics_lines(_packet()):
        assert line.removeprefix("- ") in draft, line
    for key in ("holiday", "rest_day"):
        call = " ".join(str(app_call(_packet(key))).split())
        assert call in draft, call
    assert "Today's call sets it against 57 ms, your usual for a recovery week." in draft
