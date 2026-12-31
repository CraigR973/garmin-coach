"""Batch 422 — a read says nothing of a session the app cannot have seen, and dates a dip.

A ride's read told him his dumbbells were still to do when he had finished them: the app had
last looked at his watch before he had. And the strength, walk and stretching reads were not
told, as a ride's is, what is on record only from after a dip in his HRV had begun.

Every date, name and figure here is invented.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import Analysis
from src.models.operations import JobRun
from src.models.profile import Profile
from src.services import day_sessions, post_activity_read_runner
from src.services.day_sessions import could_have_done_it_since
from src.services.post_activity_read_runner import told_what_came_after
from src.services.post_flexibility_analysis import PROMPT_VERSION as STRETCH_PROMPT
from src.services.post_flexibility_analysis import PostFlexibilityAnalysisService
from src.services.post_strength_analysis import PROMPT_VERSION as STRENGTH_PROMPT
from src.services.post_strength_analysis import (
    PostStrengthAnalysisService,
    build_strength_user_prompt,
)
from src.services.post_walk_analysis import PROMPT_VERSION as WALK_PROMPT
from src.services.post_walk_analysis import PostWalkAnalysisService
from src.services.post_workout_analysis import PROMPT_VERSION as RIDE_PROMPT
from src.services.post_workout_analysis import PostWorkoutAnalysisService
from src.services.read_fact_check import check_read_facts
from src.services.ride_read_facts import ride_prompt_view
from tests.test_batch_414_day_sessions import DAY, DUMBBELLS, _ride, _row, _seed, _strength

B_TITLE = "Dumbbells B (upper body)"
CIRCUIT = "Daily Bodyweight Workout"
NOT_KNOWN = "Not known when this was written: the app last heard from his watch at 13:26."
DIP = (
    "Your 7-day average HRV was already below your usual from Thursday 10 Jun, before this, so "
    "this did not start that dip."
)


# -- whether he could have done it since the app last looked --------------------------------


def _since(**overrides: Any) -> bool:
    options: dict[str, Any] = {
        "looked": datetime(2032, 6, 15, 12, 26),
        "now": datetime(2032, 6, 15, 13, 20),
        "busy_until": datetime(2032, 6, 15, 12, 25),
        "minutes": 40,
        "timezone_name": "Europe/London",
        "day": DAY,
    }
    options.update(overrides)
    return could_have_done_it_since(**options)


def test_a_session_he_had_time_for_since_the_last_look_is_not_known() -> None:
    assert _since()


@pytest.mark.parametrize(
    "overrides",
    [
        # The app has only just looked.
        {"looked": datetime(2032, 6, 15, 13, 16)},
        # No time for it since his ride.
        {"busy_until": datetime(2032, 6, 15, 12, 50)},
        # When it last looked is not on file.
        {"looked": None},
        # The day is over, and the app has looked since.
        {"now": datetime(2032, 6, 16, 13, 20), "looked": datetime(2032, 6, 16, 12, 26)},
    ],
)
def test_a_session_the_app_would_have_seen_is_still_to_do(overrides: dict[str, Any]) -> None:
    assert not _since(**overrides)


def test_a_day_the_app_has_not_looked_at_since_is_not_known() -> None:
    assert _since(now=datetime(2032, 6, 16, 9, 0))


def test_a_session_with_no_length_needs_time_for_a_short_one() -> None:
    assert _since(minutes=None)
    assert not _since(minutes=None, busy_until=datetime(2032, 6, 15, 13, 5))


# -- what each read is told -----------------------------------------------------------------


def _look(minute: int, *, hour: int = 12, status: str = "succeeded") -> JobRun:
    at = datetime(2032, 6, 15, hour, minute)
    return JobRun(
        job_name="activity-poll",
        scheduled_window_start_utc=at.replace(minute=0),
        scheduled_window_end_utc=at.replace(hour=hour + 1, minute=0),
        started_at_utc=at,
        finished_at_utc=at,
        status=status,
        counters={},
    )


async def _day(
    session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    *looks: JobRun,
) -> tuple[Profile, Any]:
    """His ride ends at 12:25 UTC and its read is written at 13:20 (14:20 to him)."""

    profile = await _seed(session)
    ride = _ride(hour=11, user_id=profile.id)
    session.add_all(
        [
            _row(version=1, user_id=profile.id),
            _row(B_TITLE, "strength", DUMBBELLS, minutes=40, version=2, user_id=profile.id),
            ride,
            *looks,
        ]
    )
    await session.flush()
    monkeypatch.setattr(day_sessions, "_utcnow", lambda: datetime(2032, 6, 15, 13, 20))
    return profile, ride


def _dumbbells(packet: dict[str, Any]) -> dict[str, Any]:
    return next(row for row in packet["plannedWorkouts"] if row["title"] == B_TITLE)


async def test_a_ride_s_read_is_told_when_the_dumbbells_are_not_known(
    db_conn: AsyncConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    # A look that failed saw nothing.
    profile, ride = await _day(session, monkeypatch, _look(26), _look(15, hour=13, status="failed"))
    packet = await PostWorkoutAnalysisService(session).assemble_context_packet(profile, ride)
    told = _dumbbells(packet)
    assert (told["status"], told["whatHappened"]) == ("not known", NOT_KNOWN)
    # The ride itself is on file, and is all the model is sent of the day.
    assert [row["title"] for row in ride_prompt_view(packet)["plannedWorkouts"]] == ["Z2"]
    assert {row["status"] for row in packet["plannedWorkouts"]} == {"completed", "not known"}


async def test_the_dumbbells_are_still_to_do_when_the_app_has_just_looked(
    db_conn: AsyncConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile, ride = await _day(session, monkeypatch, _look(26), _look(18, hour=13))
    packet = await PostWorkoutAnalysisService(session).assemble_context_packet(profile, ride)
    told = _dumbbells(packet)
    assert told["status"] == "planned"
    assert "whatHappened" not in told


async def test_his_circuit_s_read_is_not_told_to_call_them_still_to_do(
    db_conn: AsyncConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile, _ = await _day(session, monkeypatch, _look(26))
    circuit = _strength(CIRCUIT, minutes=10, hour=9, user_id=profile.id)
    session.add(circuit)
    await session.flush()
    packet = await PostStrengthAnalysisService(session).assemble_strength_packet(profile, circuit)
    assert packet["dumbbellSessions"] == []
    assert _dumbbells(packet)["whatHappened"] == NOT_KNOWN
    # Kept on the stored read, and never sent to the model.
    assert B_TITLE not in build_strength_user_prompt(packet)


async def test_a_session_still_to_come_another_day_is_not_touched(
    db_conn: AsyncConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile, ride = await _day(session, monkeypatch, _look(26))
    session.add(_row("Sweet Spot", "bike_sweet_spot", day=date(2032, 6, 16), user_id=profile.id))
    await session.flush()
    packet = await PostWorkoutAnalysisService(session).assemble_context_packet(profile, ride)
    [ahead] = packet["upcomingWorkouts"]
    assert ahead["status"] == "planned"
    assert "whatHappened" not in ahead


def test_the_look_it_counts_from_is_the_scheduler_s() -> None:
    from pathlib import Path

    source = Path(day_sessions.__file__).parents[1].joinpath("scheduler.py").read_text()
    assert f'"{day_sessions.ACTIVITY_LOOK_JOB}"' in source


# -- the finished read -----------------------------------------------------------------------


def _packet(*rows: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    return {
        "subjectDate": "2032-06-15",
        "plannedWorkouts": list(rows)
        or [
            {
                "title": B_TITLE,
                "workoutType": "strength",
                "status": "not known",
                "whatHappened": NOT_KNOWN,
            }
        ],
        **overrides,
    }


@pytest.mark.parametrize(
    ("said", "now"),
    [
        (
            "Have some soup. Dumbbells B (upper body), moved here from Saturday, is still on your "
            "list — a good one for this evening.",
            "Have some soup.",
        ),
        (
            "Drink some water now, and the dumbbells are still to do today — keep them light.",
            "Drink some water now.",
        ),
        (
            "Good ride. Your dumbbell session is still ahead this afternoon. Do it after a meal.",
            "Good ride.",
        ),
        ("Good ride. You have the strength session later today.", "Good ride."),
        (
            "- **This evening:** Dumbbells B is yet to come.\n- **Tonight:** Sleep early.",
            "- **Tonight:** Sleep early.",
        ),
        ("Solid work (the dumbbells are still to do).", "Solid work."),
        ("Good ride. You haven't done your dumbbells yet.", "Good ride."),
        ("Good ride. You still have Dumbbells B to do.", "Good ride."),
        # The label makes the claim, so its whole item goes.
        (
            "- **Now:** Eat well.\n- **Weights still to come:** Dumbbells B is waiting for "
            "you. Your arms are fresh for it.\n- **Tonight:** Sleep early.",
            "- **Now:** Eat well.\n- **Tonight:** Sleep early.",
        ),
        (
            "Good ride. Dumbbells B is still on your list. Your arms should be "
            "ready for it by six. Sleep early.",
            "Good ride. Sleep early.",
        ),
    ],
)
def test_a_session_not_known_is_not_said_to_be_still_to_do(said: str, now: str) -> None:
    text, record = check_read_facts(said, _packet())
    assert text.strip() == now
    assert {item["check"] for item in record} == {"notKnownDone"}


@pytest.mark.parametrize(
    "said",
    [
        "If your dumbbells are still to do, leave them until after a meal.",
        "Dumbbells B is still to come on Saturday.",
        "Tomorrow's dumbbells are still to come.",
        "Your ride is done and the dumbbells went well.",
        "You are still to have a proper meal.",
        "Take it easy later today.",
        "Your dumbbells build strength for the climbs.",
        "You still have fresh legs after the dumbbells.",
    ],
)
def test_a_line_that_claims_nothing_of_it_is_left(said: str) -> None:
    assert check_read_facts(said, _packet()) == (said, [])


def test_the_line_stays_when_the_session_is_known_to_be_still_to_do() -> None:
    said = "The dumbbells are still to do today."
    row = {"title": B_TITLE, "workoutType": "strength", "status": "planned"}
    assert check_read_facts(said, _packet(row)) == (said, [])


def test_his_circuit_s_read_can_call_the_ride_by_other_names() -> None:
    row = {"title": "Z2", "workoutType": "bike_endurance", "status": "not known"}
    for ride in ("Today's Zone 2 ride", "Your ride", "Z2"):
        said = f"Good circuit. {ride} is still on your plan. Sleep early."
        packet = _packet(row, packetType="post_strength_analysis")
        assert check_read_facts(said, packet)[0] == "Good circuit. Sleep early."


def test_a_ride_not_known_is_checked_by_its_own_name() -> None:
    row = {"title": "Sweet Spot (2 × 20 min)", "workoutType": "bike_sweet_spot"}
    packet = _packet({**row, "status": "not known"})
    assert check_read_facts("Good work. Sweet Spot is still to do.", packet)[0].strip() == (
        "Good work."
    )
    said = "The dumbbells are still to do today."
    assert check_read_facts(said, packet) == (said, [])


# -- a dip that came before what is on record ----------------------------------------------


def _record() -> dict[str, Any]:
    def item(reason: str, day: str) -> dict[str, Any]:
        return {"reason": reason, "firstMorning": day, "lastMorning": day, "settleBy": "2032-06-20"}

    return {
        "asOf": "2032-06-15",
        "items": [item("illness", "2032-06-08"), item("alcohol", "2032-06-13")],
    }


def _verdict(streak: int | None) -> dict[str, Any]:
    signal: dict[str, Any] = {"signal": "hrv_7_day_persistent", "rating": "marked"}
    if streak is not None:
        signal["streak"] = streak
    return {"graded": {"domains": [{"domain": "autonomic", "signals": [signal]}]}}


def _morning(profile: Profile, streak: int | None = 6, *, hour: int = 6) -> Analysis:
    return Analysis(
        user_id=profile.id,
        analysis_type="morning",
        subject_date=DAY,
        generated_at_utc=datetime(2032, 6, 15, hour, 30),
        prompt_version="morning-analysis-test",
        model_name="claude-test",
        verdict="Red",
        context_packet={"subjectDate": DAY.isoformat(), "verdict": _verdict(streak)},
        output_markdown="Short and easy today.",
        raw_response={},
    )


def test_only_what_came_after_the_dip_says_so() -> None:
    told = told_what_came_after(_record(), date(2032, 6, 10))
    assert [item.get("cameAfter") for item in told["items"]] == [None, DIP]


def test_with_no_day_on_file_the_record_is_as_it_was() -> None:
    assert told_what_came_after(_record(), None) == _record()


class _Client:
    """Stands in for the paid model, and keeps what it was sent."""

    def __init__(self, said: str) -> None:
        self.said = said
        self.sent = ""

    async def generate(self, *, context_packet: dict[str, Any], user_prompt: str) -> Any:
        self.sent = user_prompt
        return type(
            "Generation",
            (),
            {"output_markdown": self.said, "raw_response": {}, "model_name": "claude-test"},
        )()


@pytest.mark.parametrize(
    ("service", "activity_type"),
    [
        (PostStrengthAnalysisService, "strength_training"),
        (PostWalkAnalysisService, "walking"),
        (PostFlexibilityAnalysisService, "yoga"),
    ],
)
async def test_the_other_reads_are_told_the_dip_came_first(
    db_conn: AsyncConnection,
    monkeypatch: pytest.MonkeyPatch,
    service: Any,
    activity_type: str,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    activity = _ride(CIRCUIT, minutes=20, np=None, user_id=profile.id, activity_type=activity_type)
    # The last brief of the morning is the one he read.
    session.add_all([activity, _morning(profile, 1, hour=5), _morning(profile)])
    await session.flush()

    class _Recorded:
        def to_packet(self) -> dict[str, Any]:
            return _record()

    async def recorded(*_args: Any) -> _Recorded:
        return _Recorded()

    monkeypatch.setattr(post_activity_read_runner, "load_for_session", recorded)
    client = _Client("Steady session. The alcohol explains your low HRV. Eat well tonight.")
    result = await service(session).generate_and_store(
        profile, activity, client=client, commit=False
    )
    assert client.sent.count(DIP) == 1
    assert "The alcohol explains" not in result.analysis.output_markdown
    assert result.analysis.raw_response["factCheck"][0]["check"] == "laterCause"


def test_no_prompt_was_changed() -> None:
    assert (RIDE_PROMPT, STRENGTH_PROMPT) == (
        "post-workout-analysis-v25-2026-12-29",
        "post-strength-analysis-v15-2026-12-29",
    )
    assert WALK_PROMPT and STRETCH_PROMPT
