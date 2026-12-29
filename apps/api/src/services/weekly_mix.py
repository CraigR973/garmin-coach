"""Weekly-mix maintenance & dynamic rebalancing (Batch 70, #143).

Mark's own plan carries a deliberate weekly bike mix — **VO2×1, Sweet-Spot×1,
Zone-2×3** — and a masters athlete keeps top-end fitness on that small dose of
quality work. When a low-readiness morning eases or drops a hard session, the
week can quietly fall short of that mix without anyone noticing (observation 4).

This module answers "did I keep my mix this week, and if today's hard session is
being dropped, is it made up or not?" as **advisory accounting** over the rows
that already exist — no migration, no auto-scheduling.

  * :func:`summarize_weekly_mix` is a pure, deterministic reducer over the week's
    planned + completed bike sessions. It reports, per bucket, the plan's
    ``target`` (derived from his own week — not a hardcoded number), what's
    ``done``, what's still ``due``, and whether the bucket is ``at_risk`` of
    missing target given what's genuinely still scheduled.
  * When a morning drops today's hard session, the mix says whether it can still be
    kept. Batch 415: it names a move only when the morning itself offers one, and says it
    has not happened yet. It used to look for a slot of its own, so it could name a move the
    morning had withheld, and its line read as if the session had already moved.

:class:`WeeklyMixService` reads the week once and assembles the packet the
morning verdict carries; the pure reducer keeps the rules unit-testable without a
database.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import Analysis, PlannedWorkout
from src.models.profile import Profile
from src.services.move_offer import MoveOffer
from src.services.verdict_grading import (
    ACTION_EASE_HARD,
    ACTION_NO_TRAINING,
    ACTION_OFF_THE_BIKE,
    ACTION_PICK_ZONE2_OR_TEMPO,
    ACTION_RECOVERY,
    ACTION_SHORTENED_Z2,
    is_test_workout,
    stored_actions,
    stored_rest_day,
)
from src.services.weekly_restructure import (
    CATEGORY_ENDURANCE,
    CATEGORY_RECOVERY,
    CATEGORY_SWEET_SPOT,
    CATEGORY_TEMPO,
    CATEGORY_THRESHOLD,
    CATEGORY_VO2,
    INTENSITY_EASY,
    SwapSuggestion,
    categorize,
    intensity_for,
)
from src.services.workout_completion import WORKOUT_STATUS_COMPLETED

# Not imported from a shared module — every service that needs it defines its own
# (executable_coaching.py, daily_loop.py, post_workout_analysis.py); matching that
# convention rather than introducing a new shared-constants import here.
WORKOUT_STATUS_SKIPPED = "skipped"

# The three tracked mix buckets. Quality (hard) work is VO2 and Sweet-Spot; the
# rest of the week is aerobic Zone-2 volume. Threshold rides — quality, absent
# from Mark's current plan — count with Sweet-Spot; tempo/recovery count as Z2.
MIX_VO2 = "vo2"
MIX_SWEET_SPOT = "sweet_spot"
MIX_Z2 = "z2"
MIX_BUCKETS: tuple[str, ...] = (MIX_VO2, MIX_SWEET_SPOT, MIX_Z2)
HARD_BUCKETS: frozenset[str] = frozenset({MIX_VO2, MIX_SWEET_SPOT})

_BUCKET_LABELS = {
    MIX_VO2: "VO2",
    MIX_SWEET_SPOT: "Sweet Spot",
    MIX_Z2: "Zone 2",
}
_CATEGORY_TO_BUCKET = {
    CATEGORY_VO2: MIX_VO2,
    CATEGORY_SWEET_SPOT: MIX_SWEET_SPOT,
    CATEGORY_THRESHOLD: MIX_SWEET_SPOT,
    CATEGORY_TEMPO: MIX_Z2,
    CATEGORY_ENDURANCE: MIX_Z2,
    CATEGORY_RECOVERY: MIX_Z2,
}

#: Batch 299: the graded actions that take today's hard session out of the week. A Red
#: morning's recovery spin or shortened ride, and the floors' days off, drop it. An eased
#: session (``ease_hard``) is eased, not lost, and a held or moved one stands. Batch 306:
#: on a tired morning neither of his picks (easy Zone 2, tempo) keeps the hard work, so
#: the session counts as missed and the week's line offers to move it.
DROPPING_ACTIONS: frozenset[str] = frozenset(
    {
        ACTION_RECOVERY,
        ACTION_SHORTENED_Z2,
        ACTION_OFF_THE_BIKE,
        ACTION_NO_TRAINING,
        ACTION_PICK_ZONE2_OR_TEMPO,
    }
)


#: Batch 415: the two lines about a hard session this morning drops. Signed off by Craig on
#: 28 Dec 2026 (docs/drafts/2026-12-28-batch-415-wording.md).
NOT_MOVED_LINE = (
    "Not moved yet: your {label} session is still on {weekday}. Swap it with {to_weekday}'s "
    "{ride} and you keep both this week."
)
NOT_THIS_WEEK_LINE = (
    "No {label} session this week. That's the right call while you're recovering, not a gap "
    "to make up."
)


def bucket_label(bucket: str) -> str:
    return _BUCKET_LABELS.get(bucket, bucket)


def not_moved_line(
    label: str, *, weekday: str, to_weekday: str, bring_forward_is_easy: bool
) -> str:
    return NOT_MOVED_LINE.format(
        label=label,
        weekday=weekday,
        to_weekday=to_weekday,
        ride="easy ride" if bring_forward_is_easy else "ride",
    )


def mix_bucket(workout_type: str) -> str | None:
    """Map a workout type to its weekly-mix bucket, or ``None`` for a non-bike
    session (strength/mobility never counts toward the bike mix)."""
    if not workout_type.startswith("bike_"):
        return None
    return _CATEGORY_TO_BUCKET.get(categorize(workout_type))


@dataclass(frozen=True)
class MixSession:
    """A single bike session positioned in the week, with its completion state.

    ``version`` and ``skipped`` exist so the reducer can collapse a version chain
    on its own (Batch 213): the database is expected to hold exactly one active
    row per ``workout_date``, but a supersede bug can leave more than one, and the
    reducer must be robust to that rather than trust it silently.
    """

    workout_date: date
    workout_type: str
    completed: bool
    skipped: bool = False
    version: int = 1
    #: Batch 299: the planned workout's id, which the graded verdict's actions are keyed by.
    workout_id: str | None = None

    @property
    def bucket(self) -> str | None:
        return mix_bucket(self.workout_type)


@dataclass(frozen=True)
class MixBucketStatus:
    """Per-bucket accounting for one week.

    ``basis`` is Batch 217: one readable sentence saying how ``target`` and
    ``done`` were reached. Mark once asked where a target of two VO2 sessions came
    from, when his week only ever holds one, and the coach
    could only say the app had recorded a 2 and that the 2 looked wrong. It
    could not say that ``target`` is a count of his own week's sessions rather
    than a standing quota, which is the whole of what he was asking.
    """

    bucket: str
    label: str
    target: int
    done: int
    due: int
    remaining_planned: int
    at_risk: bool
    basis: str

    def to_packet(self) -> dict[str, Any]:
        return {
            "bucket": self.bucket,
            "label": self.label,
            "target": self.target,
            "done": self.done,
            "due": self.due,
            "remainingPlanned": self.remaining_planned,
            "atRisk": self.at_risk,
            "basis": self.basis,
        }


@dataclass(frozen=True)
class MixShortfall:
    """The dropped-hard-session outcome the verdict narrates.

    Set only when a low-readiness morning eases today's hard bike session. It records
    whether the morning offers to move that session (``repatched``; nothing moves until he
    taps) or it is explicitly not made up — never a silent loss.
    """

    bucket: str
    label: str
    repatched: bool
    move_to_weekday: str | None
    move_to_date: date | None
    message: str

    def to_packet(self) -> dict[str, Any]:
        return {
            "bucket": self.bucket,
            "label": self.label,
            "repatched": self.repatched,
            "moveToWeekday": self.move_to_weekday,
            "moveToDate": self.move_to_date.isoformat() if self.move_to_date else None,
            "message": self.message,
        }


@dataclass(frozen=True)
class MixEased:
    """Today's hard session, eased a zone at full length: still in the week (Batch 299).

    An eased session keeps its full length and still counts toward the week's mix.
    """

    bucket: str
    label: str
    message: str

    def to_packet(self) -> dict[str, Any]:
        return {"bucket": self.bucket, "label": self.label, "message": self.message}


@dataclass(frozen=True)
class MixMove:
    """A move he can still take for one of this week's hard sessions (Batch 415).

    The Week page's line and its button. Built only from a morning's open offer
    (``move_offer``), so the box never suggests a move the app did not make, and stops
    suggesting it once it is taken.
    """

    bucket: str
    label: str
    workout_id: str
    move_to_date: date
    message: str

    def to_packet(self) -> dict[str, Any]:
        return {
            "bucket": self.bucket,
            "label": self.label,
            "workoutId": self.workout_id,
            "moveToDate": self.move_to_date.isoformat(),
            "moveToWeekday": self.move_to_date.strftime("%A"),
            "message": self.message,
        }


@dataclass(frozen=True)
class WeeklyMix:
    week_start: date
    subject_date: date
    buckets: list[MixBucketStatus]
    shortfall: MixShortfall | None = None
    eased: MixEased | None = None

    def bucket(self, name: str) -> MixBucketStatus | None:
        return next((b for b in self.buckets if b.bucket == name), None)

    @property
    def at_risk_buckets(self) -> list[MixBucketStatus]:
        return [b for b in self.buckets if b.at_risk]

    def plan_adjustments(self) -> list[str]:
        """The verdict text this mix contributes: the shortfall or the eased line, if any."""
        if self.shortfall:
            return [self.shortfall.message]
        return [self.eased.message] if self.eased else []

    def to_packet(self) -> dict[str, Any]:
        packet: dict[str, Any] = {
            "weekStart": self.week_start.isoformat(),
            "subjectDate": self.subject_date.isoformat(),
            "buckets": [b.to_packet() for b in self.buckets],
            "shortfall": self.shortfall.to_packet() if self.shortfall else None,
        }
        # Present only when today's hard session is eased.
        if self.eased is not None:
            packet["eased"] = self.eased.to_packet()
        return packet


def _dedupe_by_date(
    sessions: Sequence[MixSession],
) -> tuple[list[MixSession], list[MixSession]]:
    """One session per ``workout_date`` (Batch 213), plus what was dropped.

    A version chain is scoped to a single date (confirmed: every re-slot/edit
    path computes its next version from ``MAX(version) WHERE workout_date =
    ...``), so two rows sharing a date are always the same slot's history, never
    two distinct sessions. The highest version wins — but only among the
    non-``skipped`` rows: a skipped session was never delivered, so it is not a
    plan commitment and must not count toward ``target`` even when it is the
    only row left for that date (a lone, never-superseded skip).

    Batch 217 returns the skipped-only dates as well. Dropping them is correct
    and invisible: Mark sees a skipped session on the Week page and a target
    that does not count it, with nothing joining the two. That silent
    subtraction is the same shape as the 2026-08-11 chain he challenged, so the
    basis sentence names it rather than leaving him to infer it.
    """
    by_date: dict[date, list[MixSession]] = {}
    for session in sessions:
        by_date.setdefault(session.workout_date, []).append(session)
    deduped: list[MixSession] = []
    skipped_only: list[MixSession] = []
    for day_sessions in by_date.values():
        live = [s for s in day_sessions if not s.skipped]
        if not live:
            skipped_only.append(max(day_sessions, key=lambda s: s.version))
            continue
        deduped.append(max(live, key=lambda s: s.version))
    return deduped, skipped_only


def _day_label(value: date) -> str:
    return f"{value:%a} {value.day} {value:%b}"


def _bucket_basis(
    *,
    label: str,
    target: int,
    done: int,
    due: int,
    remaining: int,
    at_risk: bool,
    skipped_dates: Sequence[date],
    week_start: date,
) -> str:
    """One readable sentence for how a bucket's numbers were reached (Batch 217).

    Deliberately a sentence and not a set of fields. The coach is forbidden from
    repeating the app's internal names to Mark, so a basis that cannot be read
    out loud is a basis that does not exist — the lesson from the 2026-08-20
    ``batch_5_seed`` answer.
    """
    window = f"{_day_label(week_start)} to {_day_label(week_start + timedelta(days=6))}"
    if target == 0:
        base = (
            f"Your plan carries no {label} session in the week of {window}, "
            "so there is no target to fall short of."
        )
    else:
        sessions = "session" if target == 1 else "sessions"
        base = (
            f"Counted from your own plan for the week of {window}: {target} {label} "
            f"{sessions} scheduled, {done} completed. The target is your own week's "
            "count, not a standing weekly quota."
        )
    if skipped_dates:
        days = ", ".join(_day_label(day) for day in sorted(skipped_dates))
        base += (
            f" A {label} session you skipped ({days}) is not counted, "
            "because a skipped session was never a commitment."
        )
    if at_risk:
        base += f" {due} still owed with {remaining} left scheduled, so the bucket reads short."
    return base


def summarize_weekly_mix(
    sessions: Sequence[MixSession],
    *,
    subject_date: date,
    eased_bucket: str | None = None,
) -> WeeklyMix:
    """Deterministic weekly-mix accounting over the week's bike sessions.

    ``target`` for each bucket is the count the week's own plan carries (so a
    recovery week with no VO2 has ``target=0`` and never reads short). ``done``
    counts completed sessions. ``remaining_planned`` counts sessions that will
    still genuinely happen as that bucket — not completed, dated today or later,
    and excluding the single hard session ``eased_bucket`` names as being dropped
    by today's verdict. A bucket is ``at_risk`` when what's still owed
    (``due = target - done``) exceeds what's still scheduled.

    Sessions are deduped to one per date before counting (:func:`_dedupe_by_date`)
    so a stray duplicate/superseded row — the data-integrity bug this accounting
    must not depend on being already fixed — cannot inflate ``target``.

    Each bucket also carries a ``basis`` (Batch 217): the same counting, said in
    a sentence, so the number can be defended when Mark asks where it came from
    instead of being conceded as probably wrong.

    Pure: no database, no clock. ``eased_bucket`` is the only channel through
    which the verdict's easing of today's hard session enters the accounting.
    """
    sessions, skipped_only = _dedupe_by_date(sessions)
    week_start = subject_date - timedelta(days=subject_date.weekday())
    buckets: list[MixBucketStatus] = []
    for name in MIX_BUCKETS:
        in_bucket = [s for s in sessions if s.bucket == name]
        skipped_dates = [s.workout_date for s in skipped_only if s.bucket == name]
        target = len(in_bucket)
        done = sum(1 for s in in_bucket if s.completed)
        remaining = 0
        for session in in_bucket:
            if session.completed:
                continue
            if session.workout_date < subject_date:
                # A past, uncompleted session is a miss, not a future slot.
                continue
            if name == eased_bucket and session.workout_date == subject_date:
                # Today's hard session is being eased away — it no longer counts
                # as a scheduled hard slot (that's the whole shortfall).
                continue
            remaining += 1
        due = max(target - done, 0)
        at_risk = due > remaining
        label = bucket_label(name)
        buckets.append(
            MixBucketStatus(
                bucket=name,
                label=label,
                target=target,
                done=done,
                due=due,
                remaining_planned=remaining,
                at_risk=at_risk,
                basis=_bucket_basis(
                    label=label,
                    target=target,
                    done=done,
                    due=due,
                    remaining=remaining,
                    at_risk=at_risk,
                    skipped_dates=skipped_dates,
                    week_start=week_start,
                ),
            )
        )
    return WeeklyMix(week_start=week_start, subject_date=subject_date, buckets=buckets)


def build_shortfall(
    *,
    eased_bucket: str,
    swap: SwapSuggestion | None = None,
) -> MixShortfall:
    """What the week says of a hard session this morning drops.

    ``swap`` is the move the morning offers for it, or ``None`` when it offers none, when
    he has taken the easier ride instead, or when the move can no longer be made.
    """
    label = bucket_label(eased_bucket)
    if swap is None:
        return MixShortfall(
            bucket=eased_bucket,
            label=label,
            repatched=False,
            move_to_weekday=None,
            move_to_date=None,
            message=NOT_THIS_WEEK_LINE.format(label=label),
        )
    weekday = swap.move_to_date.strftime("%A")
    return MixShortfall(
        bucket=eased_bucket,
        label=label,
        repatched=True,
        move_to_weekday=weekday,
        move_to_date=swap.move_to_date,
        message=not_moved_line(
            label,
            weekday=swap.subject_date.strftime("%A"),
            to_weekday=weekday,
            bring_forward_is_easy=swap.bring_forward_is_easy,
        ),
    )


def _shortfall_for(
    mix: WeeklyMix, eased_bucket: str, *, swap: SwapSuggestion | None = None
) -> MixShortfall | None:
    """The dropped session's line, or ``None`` when another of its kind is done or to come.

    "No VO2 session this week" would be untrue then (Batch 415); the chip still shows the
    count.
    """
    counted = mix.bucket(eased_bucket)
    if swap is None and counted is not None and (counted.done or counted.remaining_planned):
        return None
    return build_shortfall(eased_bucket=eased_bucket, swap=swap)


def build_move(offer: MoveOffer | None, *, week_start: date) -> MixMove | None:
    """The Week box's move for this week's hard session, from the morning's open offer.

    ``None`` for a session outside the week, and for a test: the week counts it with its
    kind of ride, and "your Sweet Spot session" is not what he would call a test.
    """
    if offer is None or not week_start <= offer.hard_date <= week_start + timedelta(days=6):
        return None
    bucket = mix_bucket(offer.hard.workout_type)
    if bucket not in HARD_BUCKETS or is_test_workout(offer.hard):
        return None
    label = bucket_label(bucket)
    return MixMove(
        bucket=bucket,
        label=label,
        workout_id=str(offer.hard.id),
        move_to_date=offer.move_to_date,
        message=not_moved_line(
            label,
            weekday=offer.hard_date.strftime("%A"),
            to_weekday=offer.move_to_date.strftime("%A"),
            bring_forward_is_easy=intensity_for(categorize(offer.brought_forward.workout_type))
            == INTENSITY_EASY,
        ),
    )


def build_eased(bucket: str) -> MixEased:
    """The line for a hard session eased a zone at full length (Batch 299).

    Mark-facing wording, signed off by Craig on Mark's behalf on 1 Oct 2026
    (``docs/drafts/2026-10-01-batch-298-wording.md``, section 6).
    """
    label = bucket_label(bucket)
    return MixEased(
        bucket=bucket,
        label=label,
        message=(
            f"Today's {label} session is eased, not lost: its hard intervals drop a zone and "
            "it keeps its full length."
        ),
    )


def mix_for_verdict(
    sessions: Sequence[MixSession],
    *,
    subject_date: date,
    verdict_status: str,
    swap: SwapSuggestion | None,
    suppress_today_easing: bool = False,
    session_actions: Mapping[str, str] | None = None,
) -> WeeklyMix:
    """The week's mix as the morning verdict carries it, from the week already read.

    Pure: :meth:`WeeklyMixService.summarize_for_verdict` reads the week and hands it
    here. ``session_actions`` are the graded verdict's actions for today's sessions,
    keyed by planned workout id; absent actions never imply a dropped session. ``swap`` is
    the move the morning offers for today's hard session, if it offers one (Batch 415: the
    only move the mix names).
    """
    eased_bucket = None
    kept_bucket = None
    if not suppress_today_easing:
        eased_bucket = _eased_bucket(
            sessions,
            subject_date=subject_date,
            verdict_status=verdict_status,
            actions=session_actions or {},
        )
        if eased_bucket is None:
            kept_bucket = _kept_eased_bucket(
                sessions,
                subject_date=subject_date,
                verdict_status=verdict_status,
                actions=session_actions or {},
            )
    mix = summarize_weekly_mix(sessions, subject_date=subject_date, eased_bucket=eased_bucket)
    if kept_bucket is not None:
        return WeeklyMix(
            week_start=mix.week_start,
            subject_date=mix.subject_date,
            buckets=mix.buckets,
            eased=build_eased(kept_bucket),
        )
    if eased_bucket is None:
        return mix

    shortfall = _shortfall_for(mix, eased_bucket, swap=swap)
    return WeeklyMix(
        week_start=mix.week_start,
        subject_date=mix.subject_date,
        buckets=mix.buckets,
        shortfall=shortfall,
    )


class WeeklyMixService:
    """Assemble the weekly-mix packet the morning verdict carries."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _week_sessions(self, player: Profile, week_start: date) -> list[MixSession]:
        week_end = week_start + timedelta(days=6)
        workouts = (
            (
                await self.session.execute(
                    select(PlannedWorkout)
                    .where(
                        PlannedWorkout.user_id == player.id,
                        PlannedWorkout.is_active.is_(True),
                        PlannedWorkout.workout_date >= week_start,
                        PlannedWorkout.workout_date <= week_end,
                    )
                    .order_by(PlannedWorkout.workout_date.asc())
                )
            )
            .scalars()
            .all()
        )
        return [
            MixSession(
                workout_date=w.workout_date,
                workout_type=w.workout_type,
                completed=w.status == WORKOUT_STATUS_COMPLETED,
                skipped=w.status == WORKOUT_STATUS_SKIPPED,
                version=w.version,
                workout_id=str(w.id),
            )
            for w in workouts
            if w.workout_type.startswith("bike_")
        ]

    async def summarize_for_verdict(
        self,
        player: Profile,
        subject_date: date,
        *,
        verdict_status: str,
        swap: SwapSuggestion | None,
        suppress_today_easing: bool = False,
        session_actions: Mapping[str, str] | None = None,
    ) -> WeeklyMix:
        """Compute the week's mix and, on a cautious morning that drops today's
        hard bike session, the "not moved yet"/"not this week" shortfall.

        ``swap`` is the move the morning packet already offers for today (Batch 66), or
        ``None``. Batch 415: with none, the mix says the session is not made up. It used to
        run the move engine again here, without the morning's own checks, and so named a
        move the morning had withheld. Nothing is mutated or scheduled.

        ``suppress_today_easing`` is the Batch 98 rest-day guard: the weekly
        accounting remains visible, but a paused holiday session cannot become a
        readiness-driven shortfall or re-patch suggestion.

        ``session_actions`` (Batch 299) are the graded verdict's actions, so a held,
        moved or eased session is not counted as lost. Missing actions do not drop it.
        """
        week_start = subject_date - timedelta(days=subject_date.weekday())
        sessions = await self._week_sessions(player, week_start)
        return mix_for_verdict(
            sessions,
            subject_date=subject_date,
            verdict_status=verdict_status,
            swap=swap,
            suppress_today_easing=suppress_today_easing,
            session_actions=session_actions or {},
        )

    async def live_packet(
        self, player: Profile, morning: Analysis, *, offer: MoveOffer | None = None
    ) -> dict[str, Any] | None:
        """A stored morning's week mix, counted from the plan rows as they stand (Batch 335).

        Home once kept saying "Sweet Spot 0/1 → Sat" all day after Mark had moved
        the session to Saturday, and the state-change alert announced the same
        shortfall, both from the morning's packet. The counts here are the week's live rows.
        The morning's own lines (the shortfall, or the session eased and kept) stand while
        the session they speak of is still today's; once it has moved, they go.

        ``offer`` (Batch 415) is the morning's move while he can still take it
        (``move_offer``). While it stands, the box holds that move, its day and its button
        (``move``), in place of the morning's line; once he has taken the easier ride
        instead, or the move can no longer be made, the line says the session is not made
        up this week.
        """
        packet = morning.context_packet if isinstance(morning.context_packet, dict) else {}
        verdict = packet.get("verdict")
        stored = verdict.get("weeklyMix") if isinstance(verdict, dict) else None
        if not isinstance(stored, dict) or not isinstance(verdict, dict):
            return None
        subject_date = morning.subject_date
        week_start = subject_date - timedelta(days=subject_date.weekday())
        sessions = await self._week_sessions(player, week_start)
        status = str(verdict.get("status") or "")
        actions = stored_actions(packet)
        eased_bucket = None
        kept_bucket = None
        if not stored_rest_day(packet):
            eased_bucket = _eased_bucket(
                sessions, subject_date=subject_date, verdict_status=status, actions=actions
            )
            if eased_bucket is None:
                kept_bucket = _kept_eased_bucket(
                    sessions, subject_date=subject_date, verdict_status=status, actions=actions
                )
        mix = summarize_weekly_mix(sessions, subject_date=subject_date, eased_bucket=eased_bucket)
        live = mix.to_packet()
        move = build_move(offer, week_start=week_start)
        if move is not None:
            live["move"] = move.to_packet()
            return live
        shortfall = _shortfall_for(mix, eased_bucket) if eased_bucket is not None else None
        if shortfall is not None:
            live["shortfall"] = shortfall.to_packet()
        eased = stored.get("eased")
        if isinstance(eased, dict) and eased.get("bucket") == kept_bucket:
            live["eased"] = eased
        return live


def _today_hard(sessions: Sequence[MixSession], *, subject_date: date) -> list[MixSession]:
    """Today's as-yet-uncompleted hard bike sessions (a ridden one isn't being dropped)."""
    return [
        session
        for session in sessions
        if session.workout_date == subject_date
        and not session.completed
        and session.bucket in HARD_BUCKETS
    ]


def _eased_bucket(
    sessions: Sequence[MixSession],
    *,
    subject_date: date,
    verdict_status: str,
    actions: Mapping[str, str],
) -> str | None:
    """The hard bucket whose today session the verdict drops, if any.

    Only an Amber/Red morning drops a session, and only an as-yet-uncompleted
    hard bike session on ``subject_date`` counts (a session already ridden isn't
    being dropped).

    Only an explicit action that takes it out of the week counts as dropped
    (:data:`DROPPING_ACTIONS`). A held, moved or eased session stays, and a session
    without an action (skipped, or added after the morning) is not dropped.
    """
    if verdict_status not in {"Amber", "Red"}:
        return None
    for session in _today_hard(sessions, subject_date=subject_date):
        if actions.get(session.workout_id or "") in DROPPING_ACTIONS:
            return session.bucket
    return None


def _kept_eased_bucket(
    sessions: Sequence[MixSession],
    *,
    subject_date: date,
    verdict_status: str,
    actions: Mapping[str, str],
) -> str | None:
    """The hard bucket whose today session the graded verdict eases but keeps (Batch 299).

    ``ease_hard`` drops the hard intervals a zone at full length, so the session still
    counts toward the week. Batch 406: on a Green morning too, one of his first mornings
    home after a holiday, where the graded verdict eases a hard ride whatever the colour.
    """
    if verdict_status not in {"Amber", "Red", "Green"}:
        return None
    for session in _today_hard(sessions, subject_date=subject_date):
        if actions.get(session.workout_id or "") == ACTION_EASE_HARD:
            return session.bucket
    return None
