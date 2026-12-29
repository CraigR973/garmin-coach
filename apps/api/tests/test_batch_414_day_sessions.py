"""Batch 414 — which activity did which of the day's planned sessions.

A day with two rides had its short second ride read as the session the first had already
done: graded against that plan, called a gap in the recording, and given the first ride's
check-in. A dumbbell session already done was listed as still to do, because the ride's
read went to the plan row before the dumbbells had a read of their own. One rule now
answers both: what is on file for the day, matched to the plan as a whole.

Every date and figure here is invented.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.models.coaching import (
    Activity,
    Analysis,
    KnowledgeBase,
    PlannedWorkout,
    WorkoutDeliveryProposal,
)
from src.models.profile import Profile, UserRole
from src.services.day_sessions import (
    load_day,
    load_day_notes,
    match_sessions,
    moved_here,
    session_facts,
)
from src.services.post_activity_analysis import prepare_post_activity_read
from src.services.workout_delivery import STATUS_PUSHED, build_structured_workout_ir

DAY = date(2032, 6, 15)
SATURDAY = date(2032, 6, 19)
FTP_WATTS = 260

Z2 = {
    "steps": [
        {"ramp": [50, 65], "label": "Warm-up ramp", "minutes": 5},
        {"label": "Z2 @65%", "target": "65%", "minutes": 50},
        {"ramp": [65, 45], "label": "Cool-down ramp", "minutes": 5},
    ],
    "format": "bike",
}
VO2 = {
    "steps": [
        {"ramp": [55, 80], "label": "Warm-up ramp", "minutes": 10},
        {
            "block": {
                "rest": {"powerPct": 60, "durationSec": 180},
                "work": {"powerPct": 116, "durationSec": 180},
                "repeat": 5,
            },
            "label": "VO₂ 5×3:00 @116%",
        },
        {"ramp": [70, 45], "label": "Cool-down ramp", "minutes": 10},
    ],
    "format": "bike",
}
DUMBBELLS = {
    "steps": [{"label": "Dumbbell circuit", "target": "3 x 10", "minutes": 40}],
    "format": "strength",
    "summary": "Dumbbells, upper body",
}
BODYWEIGHT = {
    "steps": [{"label": "Bodyweight circuit", "target": "10 reps each", "minutes": 18}],
    "format": "strength",
    "summary": "Bodyweight circuit",
}


def _row(
    title: str = "Z2",
    workout_type: str = "bike_endurance",
    structured: dict[str, Any] | None = None,
    *,
    minutes: int | None = 60,
    version: int = 1,
    status: str = "planned",
    day: date = DAY,
    user_id: uuid.UUID | None = None,
) -> PlannedWorkout:
    return PlannedWorkout(
        id=uuid.uuid4(),
        user_id=user_id or uuid.uuid4(),
        workout_date=day,
        version=version,
        title=title,
        workout_type=workout_type,
        status=status,
        is_active=True,
        planned_duration_min=minutes,
        structured_workout=structured if structured is not None else Z2,
    )


_garmin_ids = iter(range(5_000, 9_000))


def _ride(
    name: str = "Indoor Cycling",
    *,
    minutes: float = 60,
    np: int | None = 168,
    hour: int = 11,
    user_id: uuid.UUID | None = None,
    activity_type: str = "indoor_cycling",
) -> Activity:
    start = datetime(2032, 6, 15, hour, 25)
    return Activity(
        id=uuid.uuid4(),
        user_id=user_id or uuid.uuid4(),
        garmin_activity_id=next(_garmin_ids),
        activity_name=name,
        activity_type=activity_type,
        start_utc=start,
        duration_sec=minutes * 60,
        normalized_power_watts=np,
        raw_summary={},
    )


def _strength(
    name: str,
    *,
    minutes: float = 38,
    hour: int = 9,
    user_id: uuid.UUID | None = None,
    sets: list[dict[str, Any]] | None = None,
) -> Activity:
    return Activity(
        id=uuid.uuid4(),
        user_id=user_id or uuid.uuid4(),
        garmin_activity_id=next(_garmin_ids),
        activity_name=name,
        activity_type="strength_training",
        start_utc=datetime(2032, 6, 15, hour, 30),
        duration_sec=minutes * 60,
        exclude_from_recovery=True,
        raw_summary={"summarizedExerciseSets": sets} if sets is not None else {},
    )


def _match(rows: list[PlannedWorkout], activities: list[Activity], **overrides: Any) -> Any:
    options: dict[str, Any] = {
        "differs": lambda _row, _activity: None,
        "fits_version_given": lambda _row, _activity: False,
        "minutes_given": lambda row: row.planned_duration_min,
        "claimed": lambda _row, _activity: False,
    }
    options.update(overrides)
    return match_sessions(rows, activities, **options)


# -- the rule ----------------------------------------------------------------


def test_one_ride_and_one_planned_ride_are_the_same_session() -> None:
    row, ride = _row(), _ride()
    matched = _match([row], [ride])
    assert matched[row.id].activity is ride
    assert matched[row.id].done


@pytest.mark.parametrize("short_first", [True, False])
def test_a_short_second_ride_never_takes_the_session_from_the_one_that_did_it(
    short_first: bool,
) -> None:
    row = _row()
    did_it = _ride(minutes=62, hour=11)
    short = _ride(
        "Town Cycling", minutes=24, np=None, hour=7 if short_first else 15, activity_type="cycling"
    )
    rides = [short, did_it] if short_first else [did_it, short]
    matched = _match([row], rides)
    assert matched[row.id].activity is did_it


def test_a_ride_named_after_the_session_is_that_session_even_cut_short() -> None:
    row = _row("Z2 + Neuromuscular", minutes=60)
    named = _ride("Wk 3 WO 4 Z2 + Neuromuscular", minutes=35, hour=15)
    other = _ride("Indoor Cycling", minutes=60, hour=9)
    assert _match([row], [other, named])[row.id].activity is named


def test_the_agreed_easier_ride_owns_the_session_over_a_ride_with_no_power() -> None:
    """He was sent a short easy spin in place of the hard session and rode it. A short
    outdoor ride with no power cannot be shown to differ, and must not win for that."""

    row = _row("VO₂ (5 × 3:00 @ 116%)", "bike_vo2", VO2, minutes=60)
    spin = _ride(minutes=23, np=140, hour=15)
    outdoor = _ride("Town Cycling", minutes=70, np=None, hour=9, activity_type="cycling")
    matched = _match(
        [row],
        [outdoor, spin],
        differs=lambda _row, activity: {"kind": "intensity_mismatch"} if activity is spin else None,
        fits_version_given=lambda _row, activity: activity is spin,
        minutes_given=lambda _row: 20,
    )
    assert matched[row.id].activity is spin
    assert matched[row.id].did_the_version_given
    assert matched[row.id].done


def test_a_different_session_never_takes_the_row_from_one_that_fits() -> None:
    row = _row("VO₂ (5 × 3:00 @ 116%)", "bike_vo2", VO2)
    easy, hard = _ride(minutes=60, np=150, hour=8), _ride(minutes=52, np=225, hour=16)
    matched = _match(
        [row],
        [easy, hard],
        differs=lambda _row, activity: {"kind": "intensity_mismatch"} if activity is easy else None,
    )
    assert matched[row.id].activity is hard


def test_a_ride_that_was_something_else_is_named_but_not_as_done() -> None:
    row, ride = _row(), _ride()
    matched = _match([row], [ride], differs=lambda _r, _a: {"kind": "intensity_mismatch"})
    assert matched[row.id].activity is ride
    assert not matched[row.id].done


def test_between_equals_the_ride_whose_read_has_the_session_keeps_it() -> None:
    row = _row()
    first, second = _ride(minutes=60, hour=9), _ride(minutes=60, hour=15)
    assert _match([row], [first, second])[row.id].activity is first
    kept = _match([row], [first, second], claimed=lambda _row, activity: activity is second)
    assert kept[row.id].activity is second


def test_each_activity_takes_the_row_it_fits_whichever_row_is_newer() -> None:
    circuit_row = _row("Bodyweight", "strength", BODYWEIGHT, minutes=18, version=3)
    dumbbell_row = _row("Dumbbells B (upper body)", "strength", DUMBBELLS, minutes=40, version=2)
    session = _strength("Dumbbells B (upper body)")
    matched = _match(
        [circuit_row, dumbbell_row],
        [session],
        differs=lambda row, _activity: (
            {"kind": "modality_mismatch"} if row is circuit_row else None
        ),
    )
    assert matched[dumbbell_row.id].activity is session
    assert matched[circuit_row.id].activity is None


# -- the plan link -----------------------------------------------------------


async def _seed(session: AsyncSession) -> Profile:
    profile = Profile(
        id=uuid.uuid4(),
        display_name="Batch 414",
        role=UserRole.player,
        timezone="Europe/London",
        is_active=True,
    )
    session.add(profile)
    await session.flush()
    session.add(
        KnowledgeBase(
            user_id=profile.id,
            section="profile",
            version=1,
            is_active=True,
            source="test",
            content={"ftpWatts": FTP_WATTS},
        )
    )
    await session.flush()
    return profile


def _delivered(
    row: PlannedWorkout, ir: dict[str, Any], *, created: datetime = datetime(2032, 6, 15, 8)
) -> WorkoutDeliveryProposal:
    return WorkoutDeliveryProposal(
        user_id=row.user_id,
        planned_workout_id=row.id,
        planned_workout_version=row.version,
        workout_date=row.workout_date,
        provider="intervals_icu",
        status=STATUS_PUSHED,
        proposed_at_utc=created,
        pushed_at_utc=created,
        structured_workout_ir=ir,
        zwo_xml="<workout_file/>",
        intervals_event_id=str(uuid.uuid4()),
        created_at=created,
    )


def _easy_spin(row: PlannedWorkout, minutes: int = 20) -> dict[str, Any]:
    return {
        "name": f"Recovery substitution: {row.title}",
        "origin": "red_substitution",
        "adjustment": {"changed": True, "verdict": "Red"},
        "totalDurationSec": minutes * 60,
        "steps": [
            {
                "label": "Easy spin",
                "phase": "interval",
                "durationSec": minutes * 60,
                "powerStartPct": 50,
                "powerEndPct": 50,
            }
        ],
    }


async def test_the_second_ride_of_the_day_is_not_linked_to_the_plan(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row(user_id=profile.id)
    did_it = _ride(minutes=62, hour=11, user_id=profile.id)
    short = _ride(
        "Town Cycling",
        minutes=24,
        np=None,
        hour=15,
        user_id=profile.id,
        activity_type="cycling",
    )
    session.add_all([row, did_it, short])
    await session.flush()

    first = await prepare_post_activity_read(session, profile, did_it, commit=False)
    second = await prepare_post_activity_read(session, profile, short, commit=False)
    assert first.planned_workout_id == row.id
    assert second.planned_workout_id is None
    assert row.status == "completed"
    # Read again, the answer is the same.
    again = await prepare_post_activity_read(session, profile, did_it, commit=False)
    assert again.planned_workout_id == row.id


async def test_a_short_ride_read_first_does_not_keep_the_real_session_out(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row(user_id=profile.id)
    short = _ride(
        "Town Cycling", minutes=24, np=None, hour=7, user_id=profile.id, activity_type="cycling"
    )
    session.add_all([row, short])
    await session.flush()
    alone = await prepare_post_activity_read(session, profile, short, commit=False)
    assert alone.planned_workout_id == row.id  # nothing else is on file yet

    did_it = _ride(minutes=62, hour=11, user_id=profile.id)
    session.add(did_it)
    await session.flush()
    real = await prepare_post_activity_read(session, profile, did_it, commit=False)
    assert real.planned_workout_id == row.id


# -- the facts every read is given -------------------------------------------


async def test_dumbbells_already_done_are_said_to_be_done_before_they_have_a_read(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    ride_row = _row(user_id=profile.id)
    dumbbell_row = _row(
        "Dumbbells B (upper body)",
        "strength",
        DUMBBELLS,
        minutes=40,
        version=2,
        user_id=profile.id,
    )
    ride = _ride(hour=15, user_id=profile.id)
    session_done = _strength(
        "Dumbbells B (upper body)",
        user_id=profile.id,
        hour=11,
        sets=[{"category": "BENCH_PRESS", "sets": 3, "reps": 30, "maxWeight": 12000}],
    )
    session.add_all([ride_row, dumbbell_row, ride, session_done])
    await session.flush()

    day = await load_day(
        session, user_id=profile.id, subject_date=DAY, activity=ride, ftp_watts=FTP_WATTS
    )
    facts = session_facts(day, dumbbell_row)
    assert facts["status"] == "completed"
    # Told in his own clock: 11:30 UTC is 12:30 in June.
    assert facts["whatHappened"] == "Done 12:30 to 13:08 (38 min)."
    assert dumbbell_row.status == "planned"  # said, never written


async def test_a_bodyweight_circuit_never_marks_the_dumbbells_done(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    dumbbell_row = _row(
        "Dumbbells B (upper body)", "strength", DUMBBELLS, minutes=40, user_id=profile.id
    )
    circuit = _strength("Daily Bodyweight Workout", minutes=18, user_id=profile.id)
    session.add_all([dumbbell_row, circuit])
    await session.flush()
    day = await load_day(
        session, user_id=profile.id, subject_date=DAY, activity=circuit, ftp_watts=FTP_WATTS
    )
    facts = session_facts(day, dumbbell_row)
    assert facts["status"] == "planned"
    assert facts["whatHappened"] is None


async def test_the_agreed_easy_spin_is_done_in_the_version_he_was_sent(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row("VO₂ (5 × 3:00 @ 116%)", "bike_vo2", VO2, minutes=50, user_id=profile.id)
    spin = _ride(minutes=20, np=140, hour=11, user_id=profile.id)
    outdoor = _ride(
        "Town Cycling", minutes=24, np=None, hour=16, user_id=profile.id, activity_type="cycling"
    )
    session.add_all([row, spin, outdoor])
    await session.flush()
    session.add(_delivered(row, _easy_spin(row)))
    await session.flush()

    day = await load_day(
        session, user_id=profile.id, subject_date=DAY, activity=spin, ftp_watts=FTP_WATTS
    )
    match = day.matches[row.id]
    assert match.activity is spin
    assert match.did_the_version_given
    facts = session_facts(day, row)
    assert facts["status"] == "completed"
    assert facts["whatHappened"] == (
        "Done for the day, in an easier version you were sent: 12:25 to 12:45 (20 min)."
    )
    # The plan's hard session is still not recorded as done (Batch 278).
    prepared = await prepare_post_activity_read(session, profile, spin, commit=False)
    assert prepared.planned_workout_id is None
    assert row.status == "planned"


async def test_only_his_own_yes_makes_it_the_version_he_accepted(
    db_conn: AsyncConnection,
) -> None:
    """The app can send a changed ride by itself; ``approved_by_profile_id`` is his tap."""

    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row("VO₂ (5 × 3:00 @ 116%)", "bike_vo2", VO2, minutes=50, user_id=profile.id)
    spin = _ride(minutes=20, np=140, hour=11, user_id=profile.id)
    session.add_all([row, spin])
    await session.flush()
    session.add(_delivered(row, _easy_spin(row)))
    # The offer he tapped yes to is a row of its own, beside the one that carried it to Zwift.
    offer = _delivered(row, _easy_spin(row), created=datetime(2032, 6, 15, 7))
    offer.status, offer.intervals_event_id = "approved", None
    offer.approved_by_profile_id = profile.id
    session.add(offer)
    await session.flush()
    day = await load_day(
        session, user_id=profile.id, subject_date=DAY, activity=spin, ftp_watts=FTP_WATTS
    )
    assert day.accepted == {row.id}
    assert session_facts(day, row)["whatHappened"] == (
        "Done for the day, in an easier version you accepted in the app: 12:25 to 12:45 (20 min)."
    )


async def test_an_easy_ride_in_place_of_an_unchanged_hard_session_is_said_so(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row = _row("VO₂ (5 × 3:00 @ 116%)", "bike_vo2", VO2, minutes=50, user_id=profile.id)
    easy = _ride(minutes=50, np=150, hour=11, user_id=profile.id)
    session.add_all([row, easy])
    await session.flush()
    as_planned = build_structured_workout_ir(row, ftp_watts=FTP_WATTS)
    session.add(_delivered(row, {**as_planned, "origin": "as_planned"}))
    await session.flush()
    day = await load_day(
        session, user_id=profile.id, subject_date=DAY, activity=easy, ftp_watts=FTP_WATTS
    )
    facts = session_facts(day, row)
    assert facts["status"] == "planned"
    # In that ride's own read, "something else" would be a second ride.
    assert facts["whatHappened"] == "Not done as planned: you rode the ride in this read instead."
    later = _strength("Daily Bodyweight Workout", minutes=18, hour=18, user_id=profile.id)
    session.add(later)
    await session.flush()
    day = await load_day(
        session, user_id=profile.id, subject_date=DAY, activity=later, ftp_watts=FTP_WATTS
    )
    assert session_facts(day, row)["whatHappened"] == (
        "Not done: you rode something else that day, 12:25 to 13:15 (50 min)."
    )


# -- the day a session came from ---------------------------------------------


def _moved(
    profile: Profile,
    moved: PlannedWorkout,
    *,
    source: date,
    partner: PlannedWorkout | None = None,
    at: datetime = datetime(2032, 6, 14, 8),
) -> Analysis:
    return Analysis(
        user_id=profile.id,
        analysis_type="workout_moved",
        subject_date=source,
        generated_at_utc=at,
        prompt_version="executable-coaching",
        context_packet={
            "plannedWorkoutId": str(moved.id),
            "swappedPlannedWorkoutId": str(partner.id) if partner is not None else None,
            "movedBy": "owner",
        },
        output_markdown="Moved.",
        raw_response={},
    )


async def test_a_swapped_session_says_the_day_it_came_from(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    easy = _row("Z2 + Neuromuscular", version=2, user_id=profile.id)
    hard = _row(
        "VO₂ (5 × 3:00 @ 116%)",
        "bike_vo2",
        VO2,
        version=2,
        day=SATURDAY,
        user_id=profile.id,
    )
    session.add_all([easy, hard])
    await session.flush()
    session.add(_moved(profile, hard, source=DAY, partner=easy))
    await session.flush()

    said = await moved_here(session, profile.id, [easy, hard])
    assert said == {
        easy.id: "Moved here from Saturday 19 Jun, trading days with VO₂ (5 × 3:00 @ 116%).",
        hard.id: "Moved here from Tuesday 15 Jun, trading days with Z2 + Neuromuscular.",
    }


async def test_a_session_moved_away_and_back_says_nothing(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    thursday = date(2032, 6, 17)
    away = _row("Sweet Spot (2 × 20)", day=thursday, version=2, user_id=profile.id)
    away.is_active = False
    back = _row("Sweet Spot (2 × 20)", version=3, user_id=profile.id)
    never = _row("Long Z2", day=date(2032, 6, 20), user_id=profile.id)
    session.add_all([away, back, never])
    await session.flush()
    session.add(_moved(profile, away, source=DAY, at=datetime(2032, 6, 13, 8)))
    session.add(_moved(profile, back, source=thursday, at=datetime(2032, 6, 13, 9)))
    await session.flush()
    assert await moved_here(session, profile.id, [back, never]) == {}


async def test_a_session_edited_after_its_move_still_says_where_it_came_from(
    db_conn: AsyncConnection,
) -> None:
    """An edit writes a new row with a new id, so the day is found by date and name."""

    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    moved = _row("Long Z2", version=2, user_id=profile.id)
    moved.is_active = False
    edited = _row("Long Z2", version=3, minutes=45, user_id=profile.id)
    session.add_all([moved, edited])
    await session.flush()
    session.add(_moved(profile, moved, source=date(2032, 6, 13)))
    await session.flush()
    assert await moved_here(session, profile.id, [edited]) == {
        edited.id: "Moved here from Sunday 13 Jun."
    }


# -- the planned rows as every read is given them ------------------------------


async def test_the_day_s_rows_say_what_happened_and_where_they_came_from(
    db_conn: AsyncConnection,
) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    today = _row("Z2", version=2, user_id=profile.id)
    dumbbells = _row(
        "Dumbbells B (upper body)", "strength", DUMBBELLS, minutes=40, user_id=profile.id
    )
    hard = _row("VO₂ (5 × 3:00 @ 116%)", "bike_vo2", VO2, day=SATURDAY, user_id=profile.id)
    ride = _ride(hour=15, user_id=profile.id)
    session.add_all([today, dumbbells, hard, ride])
    await session.flush()
    session.add(_moved(profile, hard, source=DAY, partner=today))
    await session.flush()

    notes = await load_day_notes(
        session,
        user_id=profile.id,
        subject_date=DAY,
        activity=ride,
        ftp_watts=FTP_WATTS,
        workouts=[today, dumbbells, hard],
    )
    base = {"title": "as the read has it", "status": "planned"}
    assert notes.told(today, base) == {
        "title": "as the read has it",
        "status": "completed",
        "whatHappened": "Done 16:25 to 17:25 (60 min).",
        "moved": "Moved here from Saturday 19 Jun, trading days with VO₂ (5 × 3:00 @ 116%).",
    }
    assert notes.told(dumbbells, base) == base
    assert notes.still_to_do(dumbbells)
    assert not notes.still_to_do(today)
    # A later day's session has only where it came from.
    assert notes.told(hard, base) == {
        **base,
        "moved": "Moved here from Tuesday 15 Jun, trading days with Z2.",
    }
    assert base == {"title": "as the read has it", "status": "planned"}
