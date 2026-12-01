"""Batch 396: a session's clock times and durations, as the post-session reads are given them.

The reviewer's 30 Nov finding was a walk whose timer was called moving time, with the paused
minutes called standing still. The check behind it found the packets hand every post-session
read UTC times only and leave the conversion to the model: of 100 reads in British Summer
Time (20 Aug to 24 Oct 2026), 17 gave the session's UTC time as his local time, an hour
early (6 of 11 walks, 9 of 42 strength sessions, 2 of 42 rides), and the 30 Nov walk's end
time was in neither. Every figure here is invented.
"""

from __future__ import annotations

import json
import uuid
from copy import deepcopy
from datetime import date, datetime
from typing import Any

import pytest

from src.models.coaching import Activity
from src.services.post_flexibility_analysis import build_flexibility_user_prompt
from src.services.post_strength_analysis import build_strength_user_prompt
from src.services.post_walk_analysis import (
    _walk_activity_packet,
    active_recovery_walk_context,
    build_walk_user_prompt,
)
from src.services.post_workout_analysis import build_post_workout_user_prompt
from src.services.session_clock import (
    session_prompt_view,
    walk_session_time,
    with_local_times,
)

LONDON = "Europe/London"


def _walk(
    *,
    start: datetime = datetime(2027, 7, 6, 9, 10, 20),
    end: datetime | None = datetime(2027, 7, 6, 11, 0, 40),
    timer: float | None = 64 * 60,
    moving: float | None = 41 * 60,
    elapsed: float | None = 110 * 60,
) -> Activity:
    return Activity(
        user_id=uuid.uuid4(),
        garmin_activity_id=1,
        activity_name="A walk",
        activity_type="walking",
        start_utc=start,
        end_utc=end,
        duration_sec=timer,
        moving_duration_sec=moving,
        elapsed_duration_sec=elapsed,
        distance_m=3100,
        raw_summary={},
    )


def _packet(**over: Any) -> dict[str, Any]:
    walk = _walk()
    packet: dict[str, Any] = {
        "generatedAtUtc": "2027-07-06T19:30:02.749273Z",
        "subjectDate": "2027-07-06",
        "profile": {"timezone": LONDON},
        "activity": with_local_times(_walk_activity_packet(walk), LONDON),
        "sessionTime": walk_session_time(walk, LONDON),
        "activeRecoveryContext": {
            "deliberateWalkCount": 2,
            "totalDurationMin": 94,
            "totalMovingMin": 70,
        },
        "activityCheckIn": {"entryAtUtc": "2027-07-06T11:20:00Z", "notes": "Left at 09:10."},
        "recentCorrections": [{"createdAtUtc": "2027-01-06T11:20:00Z", "note": "x"}],
    }
    packet.update(over)
    return packet


# -- local times -------------------------------------------------------------------------------


def test_the_session_carries_his_own_clock_in_summer_and_winter() -> None:
    summer = with_local_times(_walk_activity_packet(_walk()), LONDON)
    assert (summer["startLocal"], summer["endLocal"]) == ("2027-07-06 10:10", "2027-07-06 12:00")
    winter = with_local_times(
        _walk_activity_packet(
            _walk(start=datetime(2027, 1, 6, 9, 10, 20), end=datetime(2027, 1, 6, 11, 0, 40))
        ),
        LONDON,
    )
    assert (winter["startLocal"], winter["endLocal"]) == ("2027-01-06 09:10", "2027-01-06 11:00")
    # The stored stamps stay for everything that reads them.
    assert summer["startUtc"] == "2027-07-06T09:10:20Z"


def test_a_session_past_midnight_carries_its_local_date() -> None:
    late = with_local_times(
        _walk_activity_packet(_walk(start=datetime(2027, 7, 6, 23, 30), end=None)), LONDON
    )
    assert late["startLocal"] == "2027-07-07 00:30"
    assert late["endLocal"] is None


# -- the walk's durations ----------------------------------------------------------------------


def test_the_walks_time_says_what_each_part_is() -> None:
    assert walk_session_time(_walk(), LONDON) == {
        "startLocal": "10:10",
        "endLocal": "12:00",
        "startToFinishMin": 110,
        "recordedMin": 64,
        "movingMin": 41,
        "stoppedMin": 23,
        "pausedMin": 46,
        "statement": (
            "Started at 10:10 and finished at 12:00, 110 minutes later. The watch recorded 64 of "
            "those minutes: 41 moving and 23 stopped. It was paused for the other 46."
        ),
    }


@pytest.mark.parametrize(
    ("walk", "statement"),
    [
        (
            _walk(timer=30 * 60, moving=28 * 60, elapsed=30 * 60),
            "Started at 10:10 and finished at 12:00, 30 minutes later. The watch recorded all "
            "30 minutes: 28 moving and 2 stopped.",
        ),
        (
            _walk(timer=30 * 60, moving=30 * 60, elapsed=30 * 60),
            "Started at 10:10 and finished at 12:00, 30 minutes later. The watch recorded all "
            "30 minutes, all of them moving.",
        ),
        (
            _walk(moving=None),
            "Started at 10:10 and finished at 12:00, 110 minutes later. The watch recorded 64 of "
            "those minutes. It was paused for the other 46.",
        ),
        (
            _walk(elapsed=None),
            "The watch recorded 64 minutes: 41 moving and 23 stopped.",
        ),
        (
            _walk(end=None),
            "Started at 10:10 and took 110 minutes. The watch recorded 64 of those minutes: 41 "
            "moving and 23 stopped. It was paused for the other 46.",
        ),
    ],
)
def test_a_part_the_watch_did_not_record_is_not_stated(walk: Activity, statement: str) -> None:
    assert walk_session_time(walk, LONDON)["statement"] == statement


def test_rounding_never_makes_a_part_negative() -> None:
    time = walk_session_time(
        _walk(timer=29 * 60 + 29, moving=29 * 60 + 31, elapsed=29 * 60 + 20), LONDON
    )
    assert (time["stoppedMin"], time["pausedMin"]) == (0, 0)


def test_a_walk_with_no_timer_has_no_statement() -> None:
    time = walk_session_time(_walk(timer=None, moving=None, elapsed=None), LONDON)
    assert time["statement"] is None and time["recordedMin"] is None


# -- what the model is sent --------------------------------------------------------------------


def test_no_utc_stamp_reaches_the_model() -> None:
    view = session_prompt_view(_packet())
    text = json.dumps(view)
    assert "Utc" not in text and "T09:10" not in text and 'Z"' not in text
    assert view["activity"]["startLocal"] == "2027-07-06 10:10"
    assert view["generatedAtLocal"] == "2027-07-06 20:30"
    assert view["activityCheckIn"]["entryAtLocal"] == "2027-07-06 12:20"
    assert view["recentCorrections"][0]["createdAtLocal"] == "2027-01-06 11:20"
    # His own words are never rewritten.
    assert view["activityCheckIn"]["notes"] == "Left at 09:10."


def test_a_walks_ambiguous_durations_do_not_reach_the_model() -> None:
    view = session_prompt_view(_packet())
    for name in ("durationMin", "elapsedDurationMin", "movingDurationMin"):
        assert name not in view["activity"]
    assert view["sessionTime"]["pausedMin"] == 46
    # The week's walking is recorded time, and says so.
    assert view["activeRecoveryContext"] == {
        "deliberateWalkCount": 2,
        "totalRecordedMin": 94,
        "totalMovingMin": 70,
    }


def test_another_sessions_durations_stay() -> None:
    packet = _packet()
    del packet["sessionTime"]
    view = session_prompt_view(packet)
    assert view["activity"]["durationMin"] == 64
    assert view["activeRecoveryContext"]["totalDurationMin"] == 94


def test_the_stored_packet_is_untouched() -> None:
    packet = _packet()
    before = deepcopy(packet)
    session_prompt_view(packet)
    assert packet == before


@pytest.mark.parametrize(
    "packet",
    [
        {},
        {"generatedAtUtc": None, "activity": None},
        {"generatedAtUtc": "not a time", "profile": "x"},
        {"activity": {"startUtc": "2027-07-06T09:10:20Z"}, "profile": {"timezone": "Nowhere/X"}},
    ],
)
def test_an_odd_packet_is_sent_without_raising(packet: dict[str, Any]) -> None:
    json.dumps(session_prompt_view(packet))


def test_a_stamp_that_will_not_parse_is_left_as_it_is() -> None:
    view = session_prompt_view({"generatedAtUtc": "not a time", "profile": {"timezone": LONDON}})
    assert view == {"generatedAtUtc": "not a time", "profile": {"timezone": LONDON}}


@pytest.mark.parametrize(
    "build",
    [
        build_walk_user_prompt,
        build_post_workout_user_prompt,
        build_strength_user_prompt,
        build_flexibility_user_prompt,
    ],
)
def test_all_four_reads_are_sent_the_local_clock(build: Any) -> None:
    prompt = build(_packet())
    assert "2027-07-06 10:10" in prompt and "startUtc" not in prompt and "09:10:20" not in prompt


# -- the weekly walking totals -----------------------------------------------------------------


def test_the_weeks_walking_gives_moving_minutes_beside_recorded_ones() -> None:
    first = _walk(start=datetime(2027, 7, 5, 9, 0), timer=40 * 60, moving=30 * 60)
    second = _walk(timer=64 * 60, moving=41 * 60)
    context = active_recovery_walk_context([first, second], as_of_date=date(2027, 7, 6))
    assert (context["totalDurationMin"], context["totalMovingMin"]) == (104, 71)
    # One walk without a moving time, and the total is not known.
    second.moving_duration_sec = None
    context = active_recovery_walk_context([first, second], as_of_date=date(2027, 7, 6))
    assert context["totalMovingMin"] is None
