"""Batch 407.2 and 407.5: the app writes the bedroom's figures and the wind.

The loop's reviewer found the brief's "Thermal / environment" section setting the night's
readings against the disruption band wrongly (a low below the band called "at or above"
it), calling the reading when he fell asleep the start of the cool-down before bed, and
calling a gust the wind. Every figure was in the packet; the model put them together
wrongly. So the app writes them, and the model says what they mean. Every figure here is
invented.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from src.services.brief_check import check_brief
from src.services.coach_sections import thermal_review
from src.services.morning_analysis import SYSTEM_PROMPT
from src.services.morning_output_contract import required_morning_output_sections
from src.services.plain_words_repair import finish_brief
from src.services.thermal_lines import (
    BAND,
    BEFORE_BED,
    DID_NOT_COOL,
    GUSTS_ONLY,
    OVERNIGHT,
    REACHED_TARGET,
    SHORT_OF_TARGET,
    THERMAL_HEADING,
    THERMAL_LINE,
    WIND,
    place_thermal_lines,
    strip_thermal_lines,
    thermal_lines,
)

REPO = Path(__file__).resolve().parents[3]
DRAFT = REPO / "docs" / "drafts" / "2026-12-16-batch-407-wording.md"

REVIEW: dict[str, Any] = {
    "sampleCount": 30,
    "windowSource": "sleep",
    "indoorPeakC": 20.6,
    "indoorLowC": 19.2,
    "indoorLastC": 19.3,
    "preCoolStartC": 20.6,
    "preCoolLowC": 20.2,
    "sleepOnsetC": 20.5,
    "preCoolDropC": 0.4,
    "targetPreCoolC": 17.0,
    "disruptionThresholdC": {"low": 19.5, "high": 20.0},
    "overnightWeatherLowC": 6.2,
    "overnightWindMaxMph": 14.4,
    "overnightWindGustMph": 36.2,
    "flags": ["thermal_disruption_likely", "precool_target_missed", "wind_disruption_watch"],
}


def _morning(**review: Any) -> dict[str, Any]:
    return {"environment": {"thermalReview": {**REVIEW, **review}}}


BRIEF = (
    "## Today's call\n\n"
    "Take the edge off · Some fatigue\n\n"
    "Because your HRV is low, the hard intervals come down a zone. "
    "This would change it: a better night. Tonight: keep the last hour quiet.\n\n"
    "## Sleep and recovery\n\nYou slept well.\n\n"
    "## Thermal / environment\n\n"
    "The warm room is a likely part of the lighter night.\n\n"
    "## Experiment update\n\n- **Collagen:** no change.\n"
)


def test_each_reading_is_set_against_the_band_on_its_own() -> None:
    overnight = thermal_lines(_morning())[0]

    assert overnight == (
        "- **Bedroom overnight:** peak 20.6°C (above the 19.5–20.0°C band where a warm room "
        "starts to disturb sleep), low 19.2°C (below it), 19.3°C when you woke (below it)."
    )
    inside = thermal_lines(_morning(indoorPeakC=19.7, indoorLowC=19.5, indoorLastC=20.0))[0]
    assert "peak 19.7°C (inside the 19.5–20.0°C band" in inside
    assert "low 19.5°C (inside it)" in inside
    assert "20.0°C when you woke (inside it)" in inside


def test_the_cool_down_runs_from_its_start_to_its_low_then_says_when_he_fell_asleep() -> None:
    before = thermal_lines(_morning())[1]

    assert before == (
        "- **Before bed:** the room cooled from 20.6°C to 20.2°C, short of your 17°C "
        "pre-cool target, and was 20.5°C when you fell asleep."
    )
    # The reading when he fell asleep is never the start of the cool-down.
    assert "from 20.5" not in before


def test_an_older_morning_without_the_start_takes_it_from_the_low_and_the_drop() -> None:
    review = {key: value for key, value in REVIEW.items() if key != "preCoolStartC"}
    before = thermal_lines({"environment": {"thermalReview": review}})[1]

    assert "cooled from 20.6°C to 20.2°C" in before


def test_a_room_that_did_not_cool_and_a_low_at_the_target() -> None:
    flat = thermal_lines(_morning(preCoolStartC=20.2, preCoolDropC=0.0))[1]
    assert flat == (
        "- **Before bed:** the room didn't cool: its lowest was 20.2°C, short of your 17°C "
        "pre-cool target, and it was 20.5°C when you fell asleep."
    )
    reached = thermal_lines(_morning(preCoolStartC=18.4, preCoolLowC=16.9, preCoolDropC=1.5))[1]
    assert "cooled from 18.4°C to 16.9°C, reaching your 17°C pre-cool target" in reached


def test_the_gust_is_said_as_a_gust_and_the_wind_as_the_wind() -> None:
    assert (
        thermal_lines(_morning())[2] == "- **Overnight wind:** up to 14 mph, with gusts to 36 mph."
    )
    # Only on a night the wind is flagged, as the brief has only ever spoken of it then.
    calm = _morning(flags=["thermal_disruption_likely"], overnightWindGustMph=21.0)
    assert len(thermal_lines(calm)) == 2


def test_no_lines_on_a_holiday_without_readings_or_without_his_sleep_times() -> None:
    assert thermal_lines({"environment": {"thermalReview": None}}) == []
    assert thermal_lines({}) == []
    # No readings while he slept: no overnight line, but the evening's still stand.
    asleep_none = thermal_lines(_morning(sampleCount=0, flags=[]))
    assert [line.split(":**")[0] for line in asleep_none] == ["- **Before bed"]
    # Without sleep times the readings are a clock window, not his night: no room lines.
    clock = _morning(
        windowSource="night_fallback", preCoolStartC=None, preCoolLowC=None, sleepOnsetC=None
    )
    assert thermal_lines(clock) == ["- **Overnight wind:** up to 14 mph, with gusts to 36 mph."]


def test_placed_under_the_heading_before_the_models_words_and_placing_twice_is_once() -> None:
    placed = place_thermal_lines(_morning(), BRIEF)
    lines = "\n".join(thermal_lines(_morning()))

    assert f"## Thermal / environment\n{lines}\n\nThe warm room is a likely part" in placed
    assert place_thermal_lines(_morning(), placed) == placed
    assert strip_thermal_lines(placed).count("Bedroom overnight") == 0
    # A morning with none takes any copy out.
    assert "Bedroom overnight" not in place_thermal_lines({}, placed)


def test_a_copy_the_model_wrote_is_replaced_by_the_apps() -> None:
    written = BRIEF.replace(
        "The warm room",
        "**Bedroom overnight:** all at or above the band.\n\n**Before bed:** from 20.5 to 20.2.\n\n"
        "The warm room",
    )
    placed = place_thermal_lines(_morning(), written)

    assert "all at or above" not in placed
    assert "from 20.5 to 20.2" not in placed
    assert placed == place_thermal_lines(_morning(), BRIEF)


def test_a_brief_missing_the_section_gets_it_before_the_experiment_update() -> None:
    without = BRIEF.replace(
        "## Thermal / environment\n\nThe warm room is a likely part of the lighter night.\n\n", ""
    )
    placed = place_thermal_lines(_morning(), without)

    assert placed.index(f"## {THERMAL_HEADING}") < placed.index("## Experiment update")
    assert placed.index("## Sleep and recovery") < placed.index(f"## {THERMAL_HEADING}")
    assert place_thermal_lines(_morning(), placed) == placed


async def test_finishing_the_brief_places_them_and_the_repair_never_sees_them() -> None:
    seen: list[str] = []

    async def call(system: str, user: str) -> str:
        seen.append(user)
        return BRIEF

    long_call = BRIEF.replace(
        "Tonight: keep the last hour quiet.",
        "Tonight: keep the last hour quiet. " + "More words here. " * 40,
    )
    finished, _ = await finish_brief(
        _morning(), place_thermal_lines(_morning(), long_call), call=call
    )

    assert seen, "the long call should have been sent for repair"
    assert all("Bedroom overnight" not in text for text in seen)
    assert finished.count("Bedroom overnight") == 1
    plain, repaired = await finish_brief(_morning(), BRIEF, call=None)
    assert repaired == {"attempted": False}
    assert plain.count("Bedroom overnight") == 1


def test_the_check_finds_nothing_in_the_apps_lines() -> None:
    plain = check_brief(_morning(), BRIEF)
    placed = check_brief(_morning(), place_thermal_lines(_morning(), BRIEF))

    assert placed.misses == plain.misses


def test_the_room_review_carries_where_the_cool_down_began() -> None:
    class _Reading:
        def __init__(self, hour: int, minute: int, temperature_c: float) -> None:
            self.captured_at_utc = datetime(2026, 3, 10, hour, minute)
            self.temperature_c = temperature_c

    rows = [_Reading(21, 30, 21.14), _Reading(22, 0, 20.66), _Reading(22, 30, 20.9)]
    sleep = type(
        "S",
        (),
        {
            "sleep_start_utc": datetime(2026, 3, 10, 22, 45),
            "sleep_end_utc": datetime(2026, 3, 11, 6, 0),
        },
    )()
    review = thermal_review(rows, None, {}, sleep=sleep)  # type: ignore[arg-type]

    # From the reading itself: the low and the drop, each rounded, would give 21.2.
    assert review["preCoolStartC"] == 21.1
    assert review["preCoolLowC"] == 20.7
    assert review["sleepOnsetC"] == 20.9


def test_the_model_is_told_the_app_writes_the_figures_and_never_to_restate_them() -> None:
    prompt = " ".join(SYSTEM_PROMPT.split())

    assert "The app opens the Thermal / environment section with its own lines" in prompt
    assert "Never restate those readings, the cool-down, the target or the wind in figures" in (
        prompt
    )
    # The old instruction, which had the model put the figures together, is gone.
    assert "Treat preCoolLowC, sleepOnsetC, and preCoolDropC as the distinct" not in prompt
    sections = required_morning_output_sections(_morning())
    thermal = next(section for section in sections if section.heading == THERMAL_HEADING)
    assert "with no figure" in thermal.instruction


def _fixed_words(template: str) -> list[str]:
    """A template's own words, between its placeholders."""

    parts = (" ".join(part.split()).strip(" ,") for part in re.split(r"\{[^}]+\}", template))
    return [part for part in parts if len(part) > 2]


def test_every_word_the_app_writes_is_in_the_draft_and_its_own_pattern() -> None:
    draft = " ".join(DRAFT.read_text("utf-8").split())
    for template in (
        OVERNIGHT,
        BEFORE_BED,
        DID_NOT_COOL,
        SHORT_OF_TARGET,
        REACHED_TARGET,
        WIND,
        GUSTS_ONLY,
        BAND,
    ):
        for words in _fixed_words(template):
            assert words in draft, (words, template)
    # The draft's example is what the app writes from the example morning.
    for line in thermal_lines(_morning()):
        assert line in draft, line
    for packet in (
        _morning(),
        _morning(preCoolStartC=20.2, preCoolDropC=0.0),
        _morning(preCoolLowC=16.9),
    ):
        for line in thermal_lines(packet):
            assert THERMAL_LINE.fullmatch(line), line
            assert not re.search(r"\d{4}-\d{2}-\d{2}", line)
            for word in ("verdict", "packet", "flag", "credit", "UTC"):
                assert word not in line, (word, line)
