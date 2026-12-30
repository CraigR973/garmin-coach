"""Batch 420: the next plan's long rides start from what he has been riding.

A long ride starts 15 minutes above the longest ride of the four weeks before the plan is
made and never rises by more than 15 minutes; week 12 keeps a medium VO₂; the note says why.
Every date and figure here is invented.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import Activity, PlannedWorkout
from src.models.profile import Profile
from src.services.block_generator import BlockGeneratorService
from src.services.long_ride_return import LONG_LINE, LONG_LINE_NONE
from src.services.long_rides import duration_words, longest_ridden
from src.services.next_plan import (
    HARD_SESSIONS_LINE,
    MISSED_WEEKS_LINE,
    WEEK_12_LINE,
    WEEKS,
    next_plan_draft,
)
from src.services.plan_changes import _rebuild, apply_change
from src.services.plan_protections import plan_comparison
from src.services.return_after_break import dose_of_steps
from src.services.workout_delivery import expand_structured_steps
from tests.test_executable_coaching import _seed_profile

DRAFT = Path(__file__).resolve().parents[3] / "docs/drafts/2026-12-30-batch-420-wording.md"
START = date(2032, 3, 1)  # a Monday
BUILD_WEEKS = (1, 2, 4, 5, 7, 8, 10, 11)


def _plan(**overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "start_date": START,
        "ftp_watts": 200,
        "athlete_name": "Rider",
        "generated_at_utc": datetime(2032, 2, 24, 9, 0),
        "plan_number": 7,
        "previous_name": "Plan No. 6",
    }
    kwargs.update(overrides)
    return next_plan_draft(**kwargs)


def _one(plan: dict[str, Any], week: int, kind: str) -> dict[str, Any]:
    [only] = [w for w in plan["weeks"][week - 1]["workouts"] if w["kind"] == kind]
    return only


def _longs(plan: dict[str, Any]) -> list[int]:
    return [_one(plan, week, "long")["plannedDurationMin"] for week in BUILD_WEEKS]


@pytest.mark.parametrize(
    ("recent", "expected"),
    [
        (0, [60, 75, 75, 90, 90, 105, 105, 120]),
        (30, [60, 75, 75, 90, 90, 105, 105, 120]),
        (45, [60, 75, 75, 90, 90, 105, 105, 120]),
        (75, [90, 105, 105, 120, 120, 135, 135, 135]),
        (90, [105, 120, 120, 120, 120, 135, 135, 135]),
        (105, [120, 120, 120, 120, 120, 135, 135, 135]),
        (200, [120, 120, 120, 120, 120, 135, 135, 135]),
        # A ride a few minutes off a quarter hour still never starts more than 15 above it.
        (100, [105, 120, 120, 120, 120, 135, 135, 135]),
    ],
)
def test_long_rides_start_from_the_longest_recent_one(recent: int, expected: list[int]) -> None:
    longs = _longs(_plan(longest_recent_ride_min=recent))
    assert longs == expected
    assert all(b - a <= 15 for a, b in zip(longs, longs[1:]))


def test_no_recent_ride_to_read_keeps_the_table() -> None:
    table = [WEEKS[week - 1].long_ride.minutes for week in BUILD_WEEKS]
    assert _longs(_plan()) == table == [120, 120, 120, 120, 135, 135, 135, 135]


@pytest.mark.parametrize("recent", [None, 0, 45, 60, 75, 90, 105, 150])
def test_nothing_is_ever_longer_than_the_table(recent: int | None) -> None:
    table, plan = _plan(), _plan(longest_recent_ride_min=recent)
    for before, after in zip(table["weeks"], plan["weeks"], strict=True):
        assert after["totalMin"] <= before["totalMin"] <= 453
        for a, b in zip(before["workouts"], after["workouts"], strict=True):
            assert b["plannedDurationMin"] <= a["plannedDurationMin"]


def test_a_recovery_weeks_ride_is_never_longer_than_the_build_ride_before_it() -> None:
    plan = _plan(longest_recent_ride_min=0)
    assert _one(plan, 3, "long")["plannedDurationMin"] == 75
    assert _one(plan, 6, "long")["plannedDurationMin"] == 90
    assert _one(_plan(longest_recent_ride_min=90), 3, "long")["plannedDurationMin"] == 90


def test_a_lighter_last_plan_still_caps_the_week_and_the_step() -> None:
    plan = _plan(longest_recent_ride_min=90, longest_week_min=415)
    assert max(week["totalMin"] for week in plan["weeks"]) <= 415
    longs = _longs(plan)
    assert all(b - a <= 15 for a, b in zip(longs, longs[1:]))


def test_week_12_keeps_a_medium_vo2_and_the_taper_stays_light() -> None:
    plan = _plan(longest_recent_ride_min=90)
    assert _one(plan, 12, "vo2")["title"] == "VO₂ (30/30s, 2 × 10 @ 130%)"
    assert _one(plan, 13, "vo2")["title"] == "VO₂ Primer (3 × 1 min @ 120%)"
    assert plan["weeks"][11]["totalMin"] <= 453

    def work(week: int) -> float:
        session = _one(plan, week, "vo2")
        steps = expand_structured_steps(session["structuredWorkout"], session["intensityTarget"])
        found = dose_of_steps("vo2", steps)
        assert found is not None
        return found.work_seconds

    assert work(12) == 600
    assert work(12) < work(11)


def test_week_4s_dumbbells_say_when_to_go_up() -> None:
    text = str(_one(_plan(), 4, "strength_a")["structuredWorkout"])
    assert "go up a weight if week 2 felt easy; 2 reps in reserve" in text


# -- the words -------------------------------------------------------------------------------


def test_the_why_lines_are_the_signed_off_words() -> None:
    why = _plan(longest_recent_ride_min=90)["whyThisPlan"]
    assert why[2:5] == [
        "Your hard sessions build through the plan: sweet spot from 2 × 25 minutes to 2 × 40, "
        "and VO₂ from 30/30s to 30/15s.",
        "Your long rides start at 1 hour 45, because the longest you've ridden in the last four "
        "weeks is 1½ hours. They go up by no more than 15 minutes at a time, to 2 hours 15 from "
        "week 8.",
        "Week 12 keeps a medium VO₂, two sets of 10 × 30 seconds, so you don't go four weeks "
        "without one. Week 13 stays light, so you're fresh for your next fitness test.",
    ]
    assert (
        "If you miss a week or two, your first hard sessions and long rides back start from what "
        "you last rode, not from the plan's dates."
    ) in why
    assert not any("Each build week asks" in line for line in why)


@pytest.mark.parametrize(
    ("recent", "line"),
    [
        (
            None,
            "Your long rides start at 2 hours. They go up by no more than 15 minutes at a time, "
            "to 2 hours 15 from week 7.",
        ),
        (
            150,
            "Your long rides start at 2 hours. They go up by no more than 15 minutes at a time, "
            "to 2 hours 15 from week 8.",
        ),
        (
            0,
            "Your long rides start at 1 hour, because you haven't ridden in the last four weeks. "
            "They go up by no more than 15 minutes at a time, to 2 hours in week 11.",
        ),
    ],
)
def test_the_long_ride_line_says_only_what_is_true(recent: int | None, line: str) -> None:
    assert line in _plan(longest_recent_ride_min=recent)["whyThisPlan"]


def test_every_new_line_is_in_the_signed_off_draft() -> None:
    draft = " ".join(DRAFT.read_text(encoding="utf-8").replace("\n> ", " ").split())
    for words in (
        HARD_SESSIONS_LINE,
        WEEK_12_LINE,
        MISSED_WEEKS_LINE,
        LONG_LINE,
        LONG_LINE_NONE,
        "go up a weight if week 2 felt easy; 2 reps in reserve",
    ):
        assert words in draft, words


def test_lengths_in_words() -> None:
    assert [duration_words(m) for m in (45, 60, 65, 90, 105, 120, 135, 150)] == [
        "45 minutes",
        "1 hour",
        "1 hour 5",
        "1½ hours",
        "1 hour 45",
        "2 hours",
        "2 hours 15",
        "2½ hours",
    ]


# -- his changes rebuild the same plan ---------------------------------------------------------


def test_changing_his_days_and_back_keeps_the_sizes() -> None:
    plan = _plan(longest_recent_ride_min=90)
    assert plan["basis"]["longestRecentRideMin"] == 90
    days = {
        **plan["days"],
        "longRide": plan["days"]["sprints"],
        "sprints": plan["days"]["longRide"],
    }
    changed = apply_change(
        plan,
        {"kind": "days", "days": days},
        today=date(2032, 2, 24),
        by="mark",
        at_utc=datetime(2032, 2, 24, 10, 0),
    ).draft
    assert _longs(changed) == _longs(plan)
    rebuilt = _rebuild(plan, start=START, days=plan["days"])
    assert rebuilt["weeks"] == plan["weeks"]
    assert rebuilt["whyThisPlan"] == plan["whyThisPlan"]


def test_a_plan_made_before_this_batch_is_still_compared_with_its_own_table() -> None:
    old = _plan(medium_week_12=False)
    del old["basis"]["longestRecentRideMin"]
    assert _one(old, 12, "vo2")["title"] == "VO₂ Light (4 × 2 min @ 115%)"
    [week_12] = [row for row in plan_comparison(old)["vo2Sessions"] if row["week"] == 12]
    assert week_12["asProposed"] == week_12["yourPlan"]


# -- the longest ride, from his own recorded rides -------------------------------------------


def _activity(user_id: uuid.UUID, days_ago: int, minutes: float, kind: str) -> Activity:
    start = datetime(2032, 2, 24, 9, 0) - timedelta(days=days_ago)
    return Activity(
        user_id=user_id,
        garmin_activity_id=9_000_000 + days_ago * 10 + int(minutes),
        activity_name="Invented",
        activity_type=kind,
        start_utc=start,
        duration_sec=minutes * 60,
        raw_summary={},
    )


def test_the_longest_is_to_the_nearest_five_minutes() -> None:
    assert longest_ridden([4980.0, 5390.0, None]) == 90
    assert longest_ridden([]) == 0


@pytest.mark.asyncio
async def test_on_postgres_the_draft_reads_what_he_rode_not_what_was_planned(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "src.services.block_generator.profile_today", lambda user: date(2032, 2, 24)
    )
    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        session.add_all(
            [
                _activity(user_id, 40, 180, "road_biking"),  # too long ago
                _activity(user_id, 5, 74, "indoor_cycling"),
                _activity(user_id, 3, 200, "walking"),  # not a ride
                PlannedWorkout(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    workout_date=date(2032, 2, 19),
                    version=1,
                    title="Long Z2",
                    workout_type="bike_endurance",
                    status="completed",
                    is_active=True,
                    planned_duration_min=140,
                    structured_workout={},
                    source="block_generator_lock",
                ),
            ]
        )
        await session.commit()
        user = await session.get(Profile, user_id)
        assert user is not None
        draft = await BlockGeneratorService(session).generate(user)
    assert draft["basis"]["longestRecentRideMin"] == 75
    assert _longs(draft)[0] == 90


@pytest.mark.asyncio
async def test_on_postgres_a_new_rider_starts_at_an_hour(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "src.services.block_generator.profile_today", lambda user: date(2032, 2, 24)
    )
    user_id = uuid.uuid4()
    await _seed_profile(db_conn, user_id)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        user = await session.get(Profile, user_id)
        assert user is not None
        draft = await BlockGeneratorService(session).generate(user)
    assert draft["basis"]["longestRecentRideMin"] == 0
    assert _longs(draft) == [60, 75, 75, 90, 90, 105, 105, 120]
