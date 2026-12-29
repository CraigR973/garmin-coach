"""Tests for Batch 70 weekly-mix maintenance & dynamic rebalancing (#143).

Covers the acceptance pillars: deterministic done/due/at-risk accounting derived
from the plan's own mix; a readiness-dropped hard session re-patched when spacing
allows and an explicit "not this week" otherwise; Mon/Fri protection; nothing
mutated or scheduled.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, async_sessionmaker

from src.models.coaching import PlannedWorkout
from src.models.profile import Profile, UserRole
from src.services.coach_policy import internal_vocabulary_hits
from src.services.weekly_mix import (
    MIX_SWEET_SPOT,
    MIX_VO2,
    MIX_Z2,
    MixSession,
    WeeklyMixService,
    _eased_bucket,
    build_shortfall,
    mix_bucket,
    summarize_weekly_mix,
)
from src.services.weekly_restructure import (
    PROTECTED_WEEKDAYS,
    SwapSuggestion,
    WeeklyRestructureService,
)

# Week of Monday 2026-06-22, a usual plan shape: VO2 Tue, SS Wed, Z2 Thu/Sat/Sun.
MON = date(2026, 6, 22)
TUE = date(2026, 6, 23)
WED = date(2026, 6, 24)
THU = date(2026, 6, 25)
FRI = date(2026, 6, 26)
SAT = date(2026, 6, 27)
SUN = date(2026, 6, 28)


def _session(workout_date: date, workout_type: str, *, completed: bool = False) -> MixSession:
    return MixSession(workout_date=workout_date, workout_type=workout_type, completed=completed)


def _plan_week(*, completed: set[date] | None = None) -> list[MixSession]:
    """The plan's intended mix (VO2×1 / SS×1 / Z2×3), with ``completed`` dates flipped."""
    done = completed or set()
    return [
        _session(TUE, "bike_vo2", completed=TUE in done),
        _session(WED, "bike_sweet_spot", completed=WED in done),
        _session(THU, "bike_endurance", completed=THU in done),
        _session(SAT, "bike_endurance", completed=SAT in done),
        _session(SUN, "bike_endurance", completed=SUN in done),
    ]


# ---------------------------------------------------------------------------
# Bucket mapping
# ---------------------------------------------------------------------------


def test_mix_bucket_maps_bike_types_and_ignores_non_bike() -> None:
    assert mix_bucket("bike_vo2") == MIX_VO2
    assert mix_bucket("bike_sweet_spot") == MIX_SWEET_SPOT
    assert mix_bucket("bike_threshold") == MIX_SWEET_SPOT
    assert mix_bucket("bike_endurance") == MIX_Z2
    assert mix_bucket("bike_recovery") == MIX_Z2
    assert mix_bucket("bike_tempo") == MIX_Z2
    assert mix_bucket("strength_maintenance") is None
    assert mix_bucket("mobility") is None


# ---------------------------------------------------------------------------
# 70.1 — deterministic accounting
# ---------------------------------------------------------------------------


def test_full_week_nothing_done_is_on_track() -> None:
    mix = summarize_weekly_mix(_plan_week(), subject_date=MON)
    assert mix.week_start == MON
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None
    assert (vo2.target, vo2.done, vo2.due, vo2.remaining_planned, vo2.at_risk) == (
        1,
        0,
        1,
        1,
        False,
    )
    z2 = mix.bucket(MIX_Z2)
    assert z2 is not None
    assert (z2.target, z2.done, z2.due, z2.remaining_planned, z2.at_risk) == (3, 0, 3, 3, False)
    assert mix.at_risk_buckets == []
    assert mix.shortfall is None


def test_target_is_derived_from_the_week_not_hardcoded() -> None:
    # A recovery week with no VO2 must read target 0, never a phantom shortfall.
    recovery_week = [
        _session(TUE, "bike_endurance"),
        _session(THU, "bike_recovery"),
        _session(SAT, "bike_endurance"),
    ]
    mix = summarize_weekly_mix(recovery_week, subject_date=MON)
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None
    assert vo2.target == 0 and vo2.due == 0 and vo2.at_risk is False
    z2 = mix.bucket(MIX_Z2)
    assert z2 is not None
    assert z2.target == 3


def test_completed_counts_as_done_and_past_uncompleted_is_a_miss() -> None:
    # As of Friday: Tue VO2 done, Thu Z2 done; Wed SS was never done (a miss).
    mix = summarize_weekly_mix(_plan_week(completed={TUE, THU}), subject_date=FRI)
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None
    assert vo2.done == 1 and vo2.due == 0 and vo2.at_risk is False
    ss = mix.bucket(MIX_SWEET_SPOT)
    assert ss is not None
    # Wednesday's SS is past and uncompleted → a miss, not a future slot.
    assert ss.done == 0 and ss.due == 1 and ss.remaining_planned == 0 and ss.at_risk is True
    z2 = mix.bucket(MIX_Z2)
    assert z2 is not None
    # Thu done; Sat+Sun still ahead → due 2, two slots left, on track.
    assert z2.done == 1 and z2.due == 2 and z2.remaining_planned == 2 and z2.at_risk is False


def test_easing_todays_hard_session_reads_that_bucket_at_risk() -> None:
    mix = summarize_weekly_mix(_plan_week(), subject_date=TUE, eased_bucket=MIX_VO2)
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None
    # Today's VO2 is dropped, so it is no longer a scheduled hard slot.
    assert vo2.target == 1 and vo2.done == 0 and vo2.remaining_planned == 0 and vo2.at_risk is True
    # The still-upcoming Sweet-Spot (Wed) is untouched.
    ss = mix.bucket(MIX_SWEET_SPOT)
    assert ss is not None
    assert ss.at_risk is False
    assert [b.bucket for b in mix.at_risk_buckets] == [MIX_VO2]


# ---------------------------------------------------------------------------
# Batch 213 — the reducer counts sessions, not rows
# ---------------------------------------------------------------------------


def test_a_skip_replaced_by_a_ride_yields_target_1_done_1() -> None:
    """As production once held it: v1 skipped (a stale ghost that leaked through
    with ``is_active=True`` — the data-integrity bug this batch also closes), v2
    superseded, v3 the completed ride. Fed to the reducer as duplicate rows for
    one date, because the reducer must not depend on the database already being
    clean."""
    sessions = [
        MixSession(
            workout_date=TUE, workout_type="bike_vo2", completed=False, skipped=True, version=1
        ),
        MixSession(
            workout_date=TUE, workout_type="bike_vo2", completed=False, skipped=False, version=2
        ),
        MixSession(
            workout_date=TUE, workout_type="bike_vo2", completed=True, skipped=False, version=3
        ),
    ]
    mix = summarize_weekly_mix(sessions, subject_date=WED)
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None
    assert (vo2.target, vo2.done) == (1, 1)


def test_a_lone_never_superseded_skip_contributes_no_target() -> None:
    # A skipped session with nothing replacing it is not a plan commitment — the
    # week's VO2 target drops to 0 rather than reading "1 of 1, missed".
    sessions = [
        MixSession(workout_date=TUE, workout_type="bike_vo2", completed=False, skipped=True),
    ]
    mix = summarize_weekly_mix(sessions, subject_date=WED)
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None
    assert (vo2.target, vo2.done, vo2.at_risk) == (0, 0, False)


def test_duplicate_active_rows_per_bucket_still_dedupe_to_one_session_each() -> None:
    # A pure-reducer stress case: every bucket corrupted with a duplicate row on
    # the same date, none of them skipped — the highest version must still win
    # and target must still read the session count, not the row count.
    sessions = [
        MixSession(workout_date=TUE, workout_type="bike_vo2", completed=False, version=1),
        MixSession(workout_date=TUE, workout_type="bike_vo2", completed=True, version=2),
        MixSession(workout_date=WED, workout_type="bike_sweet_spot", completed=False, version=1),
        MixSession(workout_date=WED, workout_type="bike_sweet_spot", completed=False, version=2),
        MixSession(workout_date=THU, workout_type="bike_endurance", completed=False, version=1),
        MixSession(workout_date=THU, workout_type="bike_endurance", completed=True, version=2),
    ]
    mix = summarize_weekly_mix(sessions, subject_date=MON)
    vo2 = mix.bucket(MIX_VO2)
    ss = mix.bucket(MIX_SWEET_SPOT)
    z2 = mix.bucket(MIX_Z2)
    assert vo2 is not None and (vo2.target, vo2.done) == (1, 1)
    assert ss is not None and (ss.target, ss.done) == (1, 0)
    assert z2 is not None and (z2.target, z2.done) == (1, 1)


@pytest.mark.asyncio
async def test_service_dedupes_a_skip_then_reinstate_chain_end_to_end(
    db_conn: AsyncConnection,
) -> None:
    """A skip-then-reinstate lifecycle through ``WeeklyMixService``: a
    stale skipped v1 leaked through with ``is_active=True`` (the data-integrity
    bug this batch also closes at the source in ``swap_day``), and the
    accounting must not double-count it regardless."""
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    player = _profile()
    async with session_factory() as session:
        session.add(player)
        await session.flush()
        session.add_all(
            [
                _planned(player.id, TUE, "bike_vo2", status="skipped"),
                PlannedWorkout(
                    user_id=player.id,
                    workout_date=TUE,
                    version=2,
                    title="bike_vo2",
                    workout_type="bike_vo2",
                    status="completed",
                    is_active=True,
                    planned_duration_min=60,
                    intensity_target="test",
                    structured_workout={"format": "bike"},
                    source="test",
                ),
                _planned(player.id, WED, "bike_sweet_spot", status="planned"),
                _planned(player.id, THU, "bike_endurance", status="planned"),
            ]
        )
        await session.commit()

        mix = await WeeklyMixService(session).summarize_for_verdict(
            player, THU, verdict_status="Green", swap=None
        )

    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None and (vo2.target, vo2.done) == (1, 1)


# ---------------------------------------------------------------------------
# eased-bucket detection
# ---------------------------------------------------------------------------


def test_eased_bucket_only_on_cautious_morning_with_uncompleted_hard_today() -> None:
    today_vo2 = [_session(TUE, "bike_vo2")]
    for colour in ("Amber", "Red", "Green"):
        assert _eased_bucket(today_vo2, subject_date=TUE, verdict_status=colour, actions={}) is None
    actions = {"": "recovery"}
    assert (
        _eased_bucket(today_vo2, subject_date=TUE, verdict_status="Amber", actions=actions)
        == MIX_VO2
    )
    assert (
        _eased_bucket(today_vo2, subject_date=TUE, verdict_status="Red", actions=actions) == MIX_VO2
    )
    assert (
        _eased_bucket(today_vo2, subject_date=TUE, verdict_status="Green", actions=actions) is None
    )
    already_done = [_session(TUE, "bike_vo2", completed=True)]
    assert (
        _eased_bucket(already_done, subject_date=TUE, verdict_status="Amber", actions=actions)
        is None
    )
    easy_today = [_session(TUE, "bike_endurance")]
    assert (
        _eased_bucket(easy_today, subject_date=TUE, verdict_status="Amber", actions=actions) is None
    )


# ---------------------------------------------------------------------------
# 70.2 — shortfall message (re-patch vs not-this-week)
# ---------------------------------------------------------------------------


def test_build_shortfall_repatched_names_the_day() -> None:
    swap = SwapSuggestion(
        subject_date=TUE,
        hard_workout_id=uuid.uuid4(),
        hard_title="VO2 30/15",
        hard_category="vo2",
        move_to_date=SAT,
        bring_forward_workout_id=uuid.uuid4(),
        bring_forward_title="Saturday Z2",
    )
    shortfall = build_shortfall(eased_bucket=MIX_VO2, swap=swap)
    assert shortfall.repatched is True
    assert shortfall.move_to_weekday == "Saturday"
    assert shortfall.move_to_date == SAT
    # Batch 415: it has not happened yet, and the line says so. The ride it trades with is
    # called easy only when it is known to be.
    assert shortfall.message == (
        "Not moved yet: your VO2 session is still on Tuesday. Swap it with Saturday's ride "
        "and you keep both this week."
    )


def test_build_shortfall_not_this_week_when_no_swap() -> None:
    shortfall = build_shortfall(eased_bucket=MIX_VO2, swap=None)
    assert shortfall.repatched is False
    assert shortfall.move_to_weekday is None
    assert shortfall.move_to_date is None
    # Batch 415: signed off by Craig, 28 Dec 2026.
    assert shortfall.message == (
        "No VO2 session this week. That's the right call while you're recovering, not a gap "
        "to make up."
    )


# ---------------------------------------------------------------------------
# 70.2/70.3 — service over real rows (DB-backed)
# ---------------------------------------------------------------------------


def _profile() -> Profile:
    return Profile(
        id=uuid.uuid4(),
        display_name="Mix Test",
        role=UserRole.admin,
        timezone="Europe/London",
        latitude=55.61,
        longitude=-4.5,
        is_active=True,
    )


def _planned(
    user_id: uuid.UUID, workout_date: date, workout_type: str, *, status: str
) -> PlannedWorkout:
    return PlannedWorkout(
        user_id=user_id,
        workout_date=workout_date,
        version=1,
        title=workout_type,
        workout_type=workout_type,
        status=status,
        is_active=True,
        planned_duration_min=60,
        intensity_target="test",
        structured_workout={"format": "bike"},
        source="test",
    )


@pytest.mark.asyncio
async def test_service_names_a_later_day_only_when_the_morning_offers_the_move(
    db_conn: AsyncConnection,
) -> None:
    """Batch 415: it searched for a slot of its own, so it named a move the morning withheld."""
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    player = _profile()
    async with session_factory() as session:
        session.add(player)
        await session.flush()
        session.add_all(
            [
                _planned(player.id, TUE, "bike_vo2", status="planned"),
                _planned(player.id, WED, "bike_sweet_spot", status="planned"),
                _planned(player.id, SAT, "bike_endurance", status="planned"),
            ]
        )
        await session.commit()

        offered = await WeeklyRestructureService(session).swap_suggestion_for_day(
            player, subject_date=TUE, protected_weekdays=PROTECTED_WEEKDAYS
        )
        assert offered is not None and offered.move_to_date == SAT
        actions = {
            str(w.id): "recovery"
            for w in (
                await session.scalars(
                    select(PlannedWorkout).where(PlannedWorkout.user_id == player.id)
                )
            ).all()
        }
        service = WeeklyMixService(session)
        mix = await service.summarize_for_verdict(
            player, TUE, verdict_status="Amber", swap=offered, session_actions=actions
        )
        withheld = await service.summarize_for_verdict(
            player, TUE, verdict_status="Amber", swap=None, session_actions=actions
        )

    assert mix.shortfall is not None
    assert mix.shortfall.bucket == MIX_VO2
    assert mix.shortfall.repatched is True
    assert mix.shortfall.move_to_date == SAT
    # The raw accounting still reflects the current (un-swapped) plan: at risk.
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None and vo2.at_risk is True
    # Message flows through to the verdict's plan adjustments.
    assert mix.plan_adjustments() == [
        "Not moved yet: your VO2 session is still on Tuesday. Swap it with Saturday's easy "
        "ride and you keep both this week."
    ]
    # The same week, with the same free Saturday, on a morning that offers no move.
    assert withheld.shortfall is not None
    assert withheld.shortfall.repatched is False
    assert "Saturday" not in withheld.shortfall.message


@pytest.mark.asyncio
async def test_service_says_not_this_week_when_no_sound_later_slot(
    db_conn: AsyncConnection,
) -> None:
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    player = _profile()
    async with session_factory() as session:
        session.add(player)
        await session.flush()
        # VO2 today, and the only later bike day is a protected Friday — no sound slot.
        session.add_all(
            [
                _planned(player.id, TUE, "bike_vo2", status="planned"),
                _planned(player.id, FRI, "bike_endurance", status="planned"),
            ]
        )
        await session.commit()

        mix = await WeeklyMixService(session).summarize_for_verdict(
            player,
            TUE,
            verdict_status="Red",
            swap=None,
            session_actions={
                str(w.id): "recovery"
                for w in (
                    await session.scalars(
                        select(PlannedWorkout).where(PlannedWorkout.user_id == player.id)
                    )
                ).all()
            },
        )

    assert mix.shortfall is not None
    assert mix.shortfall.repatched is False
    assert "No VO2 session this week" in mix.shortfall.message


@pytest.mark.asyncio
async def test_service_green_morning_reports_mix_without_a_shortfall(
    db_conn: AsyncConnection,
) -> None:
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    player = _profile()
    async with session_factory() as session:
        session.add(player)
        await session.flush()
        session.add_all(
            [
                _planned(player.id, TUE, "bike_vo2", status="completed"),
                _planned(player.id, WED, "bike_sweet_spot", status="planned"),
                _planned(player.id, THU, "bike_endurance", status="planned"),
            ]
        )
        await session.commit()

        mix = await WeeklyMixService(session).summarize_for_verdict(
            player, THU, verdict_status="Green", swap=None
        )

    assert mix.shortfall is None
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None and vo2.done == 1 and vo2.due == 0
    assert mix.plan_adjustments() == []


# ---------------------------------------------------------------------------
# Batch 217 — the numbers say how they were reached
# ---------------------------------------------------------------------------


def test_every_bucket_carries_a_basis_naming_the_plan_derived_count() -> None:
    """A question about a target, answerable from the accounting itself.

    A target was once challenged and the coach could only say the app had recorded
    it and that it looked wrong. The number was defensible — it is a count of the
    sessions his own plan carries that week — and nothing in the accounting said so.
    """
    mix = summarize_weekly_mix(_plan_week(completed={TUE}), subject_date=WED)
    for bucket in mix.buckets:
        assert bucket.basis, f"{bucket.bucket} has no basis"
        assert internal_vocabulary_hits(bucket.basis) == ()
        assert bucket.to_packet()["basis"] == bucket.basis

    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None
    # The two facts he actually needed: it is his own week's count, and it is
    # not a standing quota.
    assert "your own plan" in vo2.basis
    assert "not a standing weekly quota" in vo2.basis
    assert "1 VO2 session scheduled, 1 completed" in vo2.basis
    # The window is stated, because "this week" is exactly what was ambiguous.
    assert "Mon 22 Jun to Sun 28 Jun" in vo2.basis


def test_a_zero_target_says_there_is_nothing_to_fall_short_of() -> None:
    """A recovery week reads target 0, which without a basis looks like a bug."""
    sessions = [_session(THU, "bike_endurance")]
    mix = summarize_weekly_mix(sessions, subject_date=WED)
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None
    assert vo2.target == 0
    assert "carries no VO2 session" in vo2.basis
    assert "no target to fall short of" in vo2.basis


def test_a_silently_dropped_skip_is_named_in_the_basis() -> None:
    """The subtraction Mark can see on the Week page but not in the number.

    A lone skipped session is correctly excluded from ``target`` (Batch 213),
    which means he sees a session on his calendar and a target that does not
    count it. Unexplained, that looks like a wrong number.
    """
    sessions = [
        MixSession(workout_date=TUE, workout_type="bike_vo2", completed=False, skipped=True),
        _session(THU, "bike_endurance"),
    ]
    mix = summarize_weekly_mix(sessions, subject_date=WED)
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None
    assert vo2.target == 0
    assert "you skipped (Tue 23 Jun)" in vo2.basis
    assert "never a commitment" in vo2.basis


def test_a_superseded_skip_is_not_reported_as_dropped() -> None:
    """The skip was replaced, so nothing was subtracted.

    Naming a skip that a later version already superseded would tell him a
    session was excluded when it was counted — a false explanation, which is
    the failure this batch exists to stop.
    """
    sessions = [
        MixSession(
            workout_date=TUE, workout_type="bike_vo2", completed=False, skipped=True, version=1
        ),
        MixSession(
            workout_date=TUE, workout_type="bike_vo2", completed=True, skipped=False, version=3
        ),
    ]
    mix = summarize_weekly_mix(sessions, subject_date=WED)
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None
    assert (vo2.target, vo2.done) == (1, 1)
    assert "you skipped" not in vo2.basis


def test_an_at_risk_bucket_says_what_is_owed_against_what_is_left() -> None:
    mix = summarize_weekly_mix(_plan_week(), subject_date=SUN)
    vo2 = mix.bucket(MIX_VO2)
    assert vo2 is not None
    assert vo2.at_risk is True
    assert "1 still owed with 0 left scheduled" in vo2.basis
