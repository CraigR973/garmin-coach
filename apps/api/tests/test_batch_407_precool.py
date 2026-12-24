"""Batch 407.2: the pre-cool credit says what the room did before bed.

Until 407 a pre-bed low at or under the band's lower edge was "credited" as if the room had
been cooled, so on a winter night that never cooled at all the brief said "the cooling
before bed worked" (the loop's reviewer, 19-21 Dec). The credit is now kept for a real
cool-down; a room that was already below the band gets its own flag, and the brief is told
to say which. Every figure here is invented.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from src.services.coach_sections import thermal_review
from src.services.morning_analysis import SYSTEM_PROMPT

CREDITED = "precool_credited"
ALREADY_COOL = "room_cool_before_bed"
MISSED = "precool_target_missed"


class _Reading:
    def __init__(self, hour: int, minute: int, temperature_c: float) -> None:
        day = 10 if hour >= 12 else 11
        self.captured_at_utc = datetime(2026, 1, day, hour, minute)
        self.temperature_c = temperature_c


class _Sleep:
    sleep_start_utc = datetime(2026, 1, 11, 0, 30)
    sleep_end_utc = datetime(2026, 1, 11, 8, 0)


def _flags(evening: list[float]) -> list[str]:
    rows = [
        _Reading(21 + index // 4, (index % 4) * 15, value) for index, value in enumerate(evening)
    ]
    rows += [_Reading(3, 0, 18.4), _Reading(7, 0, 18.1)]
    review: dict[str, Any] = thermal_review(rows, None, {}, sleep=_Sleep())  # type: ignore[arg-type]
    return list(review["flags"])


def test_a_room_already_below_the_band_that_never_cooled_is_not_credited() -> None:
    flags = _flags([18.9, 18.9, 19.0, 18.9])

    assert ALREADY_COOL in flags
    assert CREDITED not in flags
    assert MISSED not in flags


def test_a_small_drop_inside_a_cool_room_is_not_a_cool_down() -> None:
    flags = _flags([19.2, 19.0, 18.8, 18.8])

    assert ALREADY_COOL in flags
    assert CREDITED not in flags


def test_a_real_cool_down_is_credited_and_only_credited() -> None:
    flags = _flags([21.6, 20.8, 19.9, 19.1])

    assert CREDITED in flags
    assert ALREADY_COOL not in flags
    assert MISSED not in flags


def test_a_warm_room_that_barely_cooled_still_misses_its_target() -> None:
    flags = _flags([20.9, 20.7, 20.6])

    assert MISSED in flags
    assert CREDITED not in flags
    assert ALREADY_COOL not in flags


def test_the_brief_is_told_to_say_which_and_never_praise_a_room_that_did_not_cool() -> None:
    prompt = " ".join(SYSTEM_PROMPT.split())

    assert "When flags contains `precool_credited`, the room cooled by a degree or more" in prompt
    assert (
        "When it contains `room_cool_before_bed`, the room was already below the band before "
        "bed without much cooling: say the room was already cool before bed, never that the "
        "cooling worked or that it cooled well." in prompt
    )
