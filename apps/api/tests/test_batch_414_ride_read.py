"""Batch 414 — the ride's read, from the day's facts to what the model is sent.

A second ride is read on its own and never against the plan the first had done; a change he
said yes to is told by its figures and is never a choice to judge; the morning comes in the
words he read; and a hard ride ahead is moved before it is eased.

Every date, name and figure here is invented.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import Activity, Analysis, ManualEntry, PlannedWorkout
from src.models.profile import Profile
from src.services.internal_words import marking_words
from src.services.post_activity_analysis import prepare_post_activity_read
from src.services.post_workout_analysis import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    PostWorkoutAnalysisService,
    RideGradingTarget,
    build_post_workout_user_prompt,
    detect_ride_deviation,
)
from src.services.ride_read_facts import ride_prompt_view
from src.services.workout_delivery import build_structured_workout_ir
from tests.test_batch_414_day_sessions import (
    DAY,
    DUMBBELLS,
    FTP_WATTS,
    SATURDAY,
    VO2,
    _delivered,
    _easy_spin,
    _moved,
    _ride,
    _row,
    _seed,
    _strength,
)
from tests.test_batch_414_ride_read_facts import _reading
from tests.test_post_workout_analysis import _sample

THURSDAY = date(2032, 6, 17)
VO2_TITLE = "VO₂ (5 × 3:00 @ 116%)"


async def _packet(session: AsyncSession, profile: Profile, ride: Activity) -> dict[str, Any]:
    return await PostWorkoutAnalysisService(session).assemble_context_packet(profile, ride)


async def _add(session: AsyncSession, *rows: Any) -> None:
    session.add_all(list(rows))
    await session.flush()


def _morning(profile: Profile, status: str = "Red") -> Analysis:
    """The morning as it is stored: his call in plain words beside the app's own colour."""

    return Analysis(
        user_id=profile.id,
        analysis_type="morning",
        subject_date=DAY,
        generated_at_utc=datetime(2032, 6, 15, 6, 30),
        prompt_version="morning-analysis-test",
        model_name="claude-test",
        verdict=status,
        context_packet={
            "todaysCall": {
                "headline": "Short and easy",
                "readingWords": "Still recovering",
                "line": "Keep today's ride, just shorter.",
            },
            "verdict": {
                "status": status,
                "reasons": ["A short night (6.1 hours)."],
                "planAdjustments": ["Substitute recovery, mobility, or rest."],
                "readinessInterpretation": "Red readiness.",
            },
            "metricsVsBaselines": [
                _reading(
                    "age_adjusted_sleep_score",
                    "Age-adjusted sleep score",
                    71,
                    baselineMedian=82,
                    lowerQuartile=78,
                    upperQuartile=88,
                )
            ],
        },
        output_markdown="Short and easy today.",
        raw_response={},
    )


# -- the second ride of the day ----------------------------------------------------


async def test_a_second_ride_is_read_on_its_own(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row("Long Z2", user_id=profile.id)
    did_it = _ride(minutes=62, hour=11, user_id=profile.id)
    extra = _ride(
        "Town Cycling", minutes=24, np=None, hour=15, user_id=profile.id, activity_type="cycling"
    )
    await _add(session, row, did_it, extra)
    his_words = ManualEntry(
        user_id=profile.id,
        activity_id=did_it.id,
        planned_workout_id=row.id,
        planned_workout_version=1,
        entry_date=DAY,
        entry_at_utc=datetime(2032, 6, 15, 12, 30),
        rpe=4,
        notes="Steady, legs fine.",
    )
    await _add(session, his_words)

    packet = await _packet(session, profile, extra)
    assert packet["gradingTarget"]["source"] == "extra_ride"
    assert packet["plannedWorkoutIr"] is None
    assert packet["intervals"] == []
    assert packet["rideDeviation"]["kind"] == "extra_ride"
    assert packet["rideDeviation"]["diverged"] is False
    assert packet["callAgainstRide"] is None
    # The check-in he left for the first ride is the first ride's.
    assert packet["postRideCheckIn"] is None
    assert packet["workoutAdherence"] is None
    assert packet["ridePlan"] == {
        "whatWasSet": (
            "Nothing: this was an extra ride. The day's planned session, Long Z2, was another "
            "ride, 12:25 to 13:27 (62 min)."
        ),
        "whatWasRidden": "24 min.",
    }
    [planned] = packet["plannedWorkouts"]
    assert planned["status"] == "completed"
    assert planned["whatHappened"] == "Done 12:25 to 13:27 (62 min)."

    first = await _packet(session, profile, did_it)
    assert first["gradingTarget"]["source"] == "planned_workout"
    assert first["plannedWorkoutIr"] is not None
    assert first["ridePlan"]["whatWasSet"] == "The day's planned session, Long Z2, 60 min."
    assert first["ridePlan"]["whatWasRidden"] == "62 min, all of it."
    assert first["postRideCheckIn"]["notes"] == "Steady, legs fine."


def test_an_extra_ride_is_never_a_skipped_session() -> None:
    skipped = _row(VO2_TITLE, "bike_vo2", VO2, status="skipped")
    result = detect_ride_deviation(
        grading_target=RideGradingTarget(
            ir=None, source="extra_ride", planned_workout=None, proposal=None
        ),
        execution={"hasPlan": False},
        planned_workouts=[skipped],
        workout_adherence=None,
        activity=_ride(),
        morning_verdict=None,
    )
    assert (result["kind"], result["diverged"]) == ("extra_ride", False)


def test_another_row_he_skipped_says_nothing_of_a_ride_that_did_its_own() -> None:
    done, skipped = _row(), _row(VO2_TITLE, "bike_vo2", VO2, status="skipped")
    result = detect_ride_deviation(
        grading_target=RideGradingTarget(
            ir={"name": "Z2"}, source="planned_workout", planned_workout=done, proposal=None
        ),
        execution={"hasPlan": True, "workIntervalCount": 1, "onTargetCount": 1},
        planned_workouts=[done, skipped],
        workout_adherence=None,
        activity=_ride(),
        morning_verdict=None,
    )
    assert (result["kind"], result["diverged"]) == ("on_plan", False)


def test_only_the_efforts_he_rode_are_counted_against_the_plan() -> None:
    row = _row(VO2_TITLE, "bike_vo2", VO2)
    result = detect_ride_deviation(
        grading_target=RideGradingTarget(
            ir={"name": VO2_TITLE}, source="planned_workout", planned_workout=row, proposal=None
        ),
        execution={"hasPlan": True, "workIntervalCount": 5, "underCount": 3, "notRiddenCount": 2},
        planned_workouts=[row],
        workout_adherence=None,
        activity=_ride(),
        morning_verdict=None,
    )
    assert result["kind"] == "easier_than_planned"
    assert "all 3 of the efforts he rode" in result["reason"]
    assert result["signals"]["notRiddenCount"] == 2


# -- the version he was given ---------------------------------------------------------


async def test_the_easier_ride_he_said_yes_to_is_the_plan_he_is_read_against(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row(VO2_TITLE, "bike_vo2", VO2, minutes=50, user_id=profile.id)
    spin = _ride(minutes=20, np=140, hour=11, user_id=profile.id)
    await _add(session, row, spin, _morning(profile))
    sent = _delivered(row, _easy_spin(row))
    sent.approved_by_profile_id = profile.id
    await _add(session, sent)

    packet = await _packet(session, profile, spin)
    assert packet["gradingTarget"]["source"] == "delivered_proposal"
    assert packet["rideDeviation"]["kind"] == "approved_adjustment"
    assert packet["ridePlan"] == {
        "whatWasSet": (
            f"The day's planned session, {VO2_TITLE}, in an easier version you accepted in the "
            "app: 20 min instead of 50, its hardest steady work at 50% of FTP instead of 116%."
        ),
        "whatWasRidden": "20 min, all of that version.",
    }
    assert packet["plannedWorkouts"][0]["whatHappened"] == (
        "Done for the day, in an easier version you accepted in the app: 12:25 to 12:45 (20 min)."
    )


def _sweet_spot(minutes: int, pct: int) -> dict[str, Any]:
    return {
        "format": "bike",
        "steps": [
            {"label": "Warm-up", "ramp": [45, 60], "minutes": 10},
            {"label": f"Effort @{pct}%", "target": f"{pct}%", "minutes": minutes},
            {"label": "Cool-down", "ramp": [60, 45], "minutes": 10},
        ],
    }


async def test_a_session_he_cut_back_himself_is_read_with_what_it_was(
    db_conn: AsyncConnection,
) -> None:
    """Edited twice in the app: the plan's own session is two rows back."""

    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    titles = ("Sweet Spot (70 min @ 90%)", "Sweet Spot (55 min @ 88%)", "Sweet Spot (40 min @ 85%)")
    rows = [
        _row(
            title,
            "bike_sweet_spot",
            _sweet_spot(minutes, pct),
            minutes=minutes + 20,
            version=version,
            user_id=profile.id,
        )
        for version, (title, minutes, pct) in enumerate(
            zip(titles, (70, 55, 40), (90, 88, 85), strict=True), start=1
        )
    ]
    for row in rows[:2]:
        row.is_active = False
    for row in rows[1:]:
        row.source = "interval_editor"
    ride = _ride(minutes=60, np=210, hour=11, user_id=profile.id)
    await _add(session, *rows, ride, _morning(profile, "Amber"))
    for before, after in zip(rows, rows[1:], strict=False):
        ir = build_structured_workout_ir(after, ftp_watts=FTP_WATTS)
        ir["origin"] = "interval_editor"
        ir["adjustment"] = {
            "changed": True,
            "kind": "interval_editor",
            "basisPlannedWorkoutId": str(before.id),
            "basisPlannedWorkoutVersion": before.version,
        }
        await _add(session, _delivered(after, ir))

    packet = await _packet(session, profile, ride)
    assert packet["ridePlan"]["whatWasSet"] == (
        "The day's planned session, Sweet Spot (70 min @ 90%), which you cut back yourself in "
        "the app before the ride, to Sweet Spot (40 min @ 85%): 60 min instead of 90, its "
        "hardest steady work at 85% of FTP instead of 90%. That was your own change; what the "
        "morning suggested was separate."
    )
    assert packet["ridePlan"]["whatWasRidden"] == "60 min, all of that version."
    assert "choice" not in packet["ridePlan"]


async def test_an_easy_ride_for_a_hard_session_nobody_changed_is_his_choice(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row(VO2_TITLE, "bike_vo2", VO2, minutes=50, user_id=profile.id)
    easy = _ride(minutes=50, np=150, hour=11, user_id=profile.id)
    await _add(session, row, easy)
    # Its samples miss the efforts, so the ride's own power has to say it.
    await _add(session, _sample(easy.id, 0, 100, 150, 110), _sample(easy.id, 1, 2900, 120, 105))

    prepared = await prepare_post_activity_read(session, profile, easy, commit=False)
    assert prepared.planned_workout_id is None
    packet = await _packet(session, profile, easy)
    assert packet["rideDeviation"]["kind"] == "easier_than_planned"
    assert packet["rideDeviation"]["diverged"] is True
    assert packet["ridePlan"]["choice"] == (
        "The planned session was a hard one, and this ride stayed an easy endurance effort."
    )
    assert packet["ridePlan"]["whatWasRidden"] == "50 min."
    assert packet["plannedWorkouts"][0]["whatHappened"] == (
        "Not done as planned: you rode the ride in this read instead."
    )
    # He did not ride those efforts, so none of them is put to him as a miss.
    view = ride_prompt_view(packet)
    assert packet["intervals"]
    assert "intervals" not in view
    assert "execution" not in view
    assert "prescribedErgMode" not in view


async def test_a_ride_that_left_the_eased_version_too_is_still_his_choice(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row(VO2_TITLE, "bike_vo2", VO2, minutes=50, user_id=profile.id)
    easy = _ride(minutes=50, np=140, hour=11, user_id=profile.id)
    await _add(session, row, easy)
    eased = _easy_spin(row, minutes=50)
    eased["steps"][0].update({"powerStartPct": 90, "powerEndPct": 90})
    await _add(session, _delivered(row, eased))
    packet = await _packet(session, profile, easy)
    assert packet["rideDeviation"]["kind"] == "easier_than_planned"
    assert "choice" in packet["ridePlan"]


# -- the rest of the day -----------------------------------------------------------------


async def test_the_dumbbells_he_has_done_are_not_still_to_do(db_conn: AsyncConnection) -> None:
    """The ride's read is written before the dumbbells have one of their own."""

    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    ride_row = _row(user_id=profile.id)
    dumbbells = _row(
        "Dumbbells B (upper body)",
        "strength",
        DUMBBELLS,
        minutes=40,
        version=2,
        user_id=profile.id,
    )
    ride = _ride(hour=15, user_id=profile.id)
    lifted = _strength("Dumbbells B (upper body)", hour=9, user_id=profile.id)
    await _add(session, ride_row, dumbbells, ride, lifted)

    packet = await _packet(session, profile, ride)
    [told] = [row for row in packet["plannedWorkouts"] if row["workoutType"] == "strength"]
    assert told["status"] == "completed"
    assert told["whatHappened"] == "Done 10:30 to 11:08 (38 min)."
    assert dumbbells.status == "planned"  # the plan itself is left to its own read


async def test_where_a_session_came_from_is_said_for_today_s_and_the_next(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    today = _row("Long Z2", version=2, user_id=profile.id)
    hard = _row(VO2_TITLE, "bike_vo2", VO2, version=2, day=THURSDAY, user_id=profile.id)
    ride = _ride(user_id=profile.id)
    await _add(session, today, hard, ride)
    await _add(
        session,
        _moved(profile, today, source=SATURDAY),
        _moved(profile, hard, source=DAY),
    )
    packet = await _packet(session, profile, ride)
    assert packet["ridePlan"]["whatWasSet"] == (
        "The day's planned session, Long Z2, 60 min. Moved here from Saturday 19 Jun."
    )
    assert packet["upcomingWorkouts"][0]["moved"] == "Moved here from Tuesday 15 Jun."


# -- the next hard ride ----------------------------------------------------------------------


async def _week(
    session: AsyncSession, profile: Profile, *, easy_day: date | None = SATURDAY
) -> tuple[Activity, PlannedWorkout]:
    today = _row(user_id=profile.id)
    hard = _row(VO2_TITLE, "bike_vo2", VO2, day=THURSDAY, user_id=profile.id)
    ride = _ride(user_id=profile.id)
    await _add(session, today, hard, ride)
    if easy_day is not None:
        await _add(session, _row("Long Z2", day=easy_day, user_id=profile.id))
    return ride, hard


async def test_a_hard_ride_ahead_can_be_moved_before_it_is_eased(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    ride, hard = await _week(session, profile)
    packet = await _packet(session, profile, ride)
    assert packet["nextHardRide"] == {
        "session": VO2_TITLE,
        "day": "Thursday 17 Jun",
        "ifTired": (
            "Move it before easing it: it can trade days with Long Z2 on Saturday 19 Jun, and "
            "both stay in the week."
        ),
    }
    assert hard.workout_date == THURSDAY  # nothing is moved for him


async def test_with_no_later_day_for_it_easing_is_what_is_left(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    ride, _hard = await _week(session, profile, easy_day=None)
    packet = await _packet(session, profile, ride)
    assert packet["nextHardRide"]["ifTired"] == ("No later day this week can take it, so ease it.")


async def test_nothing_is_said_of_moving_when_that_is_not_his_rule(
    db_conn: AsyncConnection,
) -> None:
    from src.models.coaching import KnowledgeBase

    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    await _add(
        session,
        KnowledgeBase(
            user_id=profile.id,
            section="coaching_protocol",
            version=1,
            is_active=True,
            source="test",
            content={"lowReadinessResponse": {"preference": "ease"}},
        ),
    )
    ride, _hard = await _week(session, profile)
    assert (await _packet(session, profile, ride))["nextHardRide"] is None


async def test_an_easy_ride_ahead_is_not_a_hard_one(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    today, ride = _row(user_id=profile.id), _ride(user_id=profile.id)
    await _add(session, today, ride, _row("Long Z2", day=THURSDAY, user_id=profile.id))
    assert (await _packet(session, profile, ride))["nextHardRide"] is None


# -- what the model is sent ---------------------------------------------------------------------


async def test_the_app_s_marking_never_reaches_the_model(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row(VO2_TITLE, "bike_vo2", VO2, minutes=50, user_id=profile.id)
    spin = _ride(f"Recovery substitution: {VO2_TITLE}", minutes=20, np=140, user_id=profile.id)
    await _add(session, row, spin, _morning(profile))
    sent = _delivered(row, _easy_spin(row))
    sent.approved_by_profile_id = profile.id
    await _add(session, sent)
    await _add(
        session,
        # What the app writes when he taps yes.
        ManualEntry(
            user_id=profile.id,
            planned_workout_id=row.id,
            planned_workout_version=1,
            entry_date=DAY,
            entry_at_utc=datetime(2032, 6, 15, 8, 5),
            adherence_status="modified",
            actual_workout_json={
                "source": "accepted_adjustment",
                "changeSummary": "Accepted the Red recovery substitution.",
            },
        ),
    )

    service = PostWorkoutAnalysisService(session)
    packet = await service.assemble_context_packet(profile, spin)
    # Kept for the app, the record and the verdict replay.
    assert packet["rideDeviation"]["wasApprovedAdjustment"] is True
    assert packet["morningVerdict"]["verdict"] == "Red"

    view = service.prompt_view(packet)
    assert view == ride_prompt_view(packet)
    for key in ("rideDeviation", "gradingTarget", "callAgainstRide", "morningVerdict"):
        assert key not in view
    assert view["activity"]["activityName"] == VO2_TITLE
    assert view["thisMorning"]["call"] == (
        "Short and easy. Still recovering. Keep today's ride, just shorter."
    )
    assert view["thisMorning"]["outsideHisUsualRange"] == [
        "Last night. Age-adjusted sleep score: 71, against your usual 82 and below your usual "
        "range of 78–88."
    ]
    # The knowledge base is his own plan and profile; everything the app says is plain.
    said = json.dumps(
        {key: value for key, value in view.items() if key != "knowledgeBase"}, default=str
    )
    assert marking_words(said) == ()

    prompt = service.build_user_prompt(packet)
    assert prompt == build_post_workout_user_prompt(packet)
    assert "packet" not in prompt.split("{", 1)[0].lower()
    assert json.dumps(view, sort_keys=True, default=str) in prompt


def test_the_prompt_asks_for_no_mark_and_no_colour() -> None:
    assert PROMPT_VERSION.startswith("post-workout-analysis-v25-")
    for gone in ("rideDeviation", "gradingTarget", "boundarySourceNote", "morningVerdict"):
        assert gone not in SYSTEM_PROMPT
    for said in ("ridePlan", "thisMorning", "nextHardRide", "whatHappened"):
        assert said in SYSTEM_PROMPT
    assert "never say that anything has recovered overnight" in " ".join(SYSTEM_PROMPT.split())


@pytest.mark.parametrize("field", ["ridePlan", "thisMorning", "nextHardRide"])
async def test_the_plain_facts_are_kept_with_the_read(db_conn: AsyncConnection, field: str) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    ride = _ride(user_id=profile.id)
    await _add(session, ride)
    packet = await _packet(session, profile, ride)
    assert field in packet
    assert str(uuid.UUID(packet["activity"]["id"])) == str(ride.id)
