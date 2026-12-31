"""Which of the day's activities did which planned session (Batch 414).

Each read after exercise used to ask this on its own, one activity at a time, and the
answers disagreed. On a day with two rides the second was given the plan the first had
already done, because a row every ride had claimed was still the first row; its read then
graded a short ride against the whole session and called the rest a gap in the recording.
And a ride's read listed the dumbbells as still to do hours after they were done, because a
planned row turns ``completed`` only when its own read is written.

So the day is matched **as a whole**: every activity on file against every planned session
of its kind. :func:`match_sessions` is the rule and is pure. What it weighs, in order:

1. *not a different session*. A ride or a strength session that contradicts the plan
   (``workout_match``) loses to one that does not. A ride that did the changed version he
   was sent for the day does not contradict it, whatever the plan row still says.
2. *the session's name*, which the ride he does from the app carries.
3. *the length he was given*, to within a quarter; further off, the nearer one.
4. *the read already written*: between equals, the activity whose read has the session.
5. the plan's own order, then the earlier activity.

One activity does at most one session, and a session is done by at most one activity. The
rest of the day's activities are extra, and are read on their own.

Three places use it, so they cannot drift apart: the plan link (``workout_completion``), the
facts each read is given about the day (:class:`DayNotes`), and Home's waiting list. Nothing
here writes.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.coaching import (
    Activity,
    Analysis,
    KnowledgeBase,
    PlannedWorkout,
    PostActivityGenerationStatus,
    WorkoutDeliveryProposal,
)
from src.models.operations import JobRun
from src.models.profile import Profile
from src.services.activity_dates import timezone_or_utc
from src.services.day_context_loaders import load_activities
from src.services.move_provenance import AUDIT_TYPE_MOVED, SWAPPED_WORKOUT_KEY
from src.services.recorded_disruptions import day_words
from src.services.session_clock import STATUS_NOT_KNOWN
from src.services.workout_categories import (
    DAY_CATEGORY_CYCLE,
    DAY_CATEGORY_WEIGHTS,
    category_for_workout_type,
)
from src.services.workout_match import (
    activity_exercise_sets,
    material_difference,
    ride_difference_from_ir,
)

#: Within this share of the length he was given, a ride or session is the right length.
LENGTH_SLACK: Final = 0.25

#: How far back a move is looked for. A session is moved within its week or, for a batch
#: of them, a few weeks ahead.
MOVE_LOOKBACK_DAYS: Final = 90

STATUS_COMPLETED: Final = "completed"
STATUS_PLANNED: Final = "planned"

#: The hourly job that brings in what his watch recorded.
ACTIVITY_LOOK_JOB: Final = "activity-poll"
#: The app has looked this recently: long enough for the watch to send a session on.
_JUST_LOOKED: Final = timedelta(minutes=5)
#: The time a session with no planned length is taken to need.
_SHORT_SESSION_MIN: Final = 20


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


#: ``workout_delivery.STATUS_PUSHED``. A literal, so this leaf does not pull in the
#: delivery service's HTTP client.
_STATUS_PUSHED: Final = "pushed"
#: The app's interval editor, on the row it writes and the version it sends.
_EDITED: Final = "interval_editor"


@dataclass(frozen=True)
class SessionMatch:
    """One planned session and the activity that did it, or was done in its place."""

    workout: PlannedWorkout
    activity: Activity | None = None
    #: Why the activity is not the planned session (``material_difference``), or ``None``.
    difference: dict[str, Any] | None = None
    #: He was sent a changed version for the day, and the activity fits that version.
    did_the_version_given: bool = False

    @property
    def done(self) -> bool:
        return self.activity is not None and (self.difference is None or self.did_the_version_given)


@dataclass(frozen=True)
class DaySessions:
    """The day's planned sessions, its activities, and which did which."""

    subject_date: date
    timezone_name: str
    workouts: tuple[PlannedWorkout, ...] = ()
    matches: Mapping[uuid.UUID, SessionMatch] = field(default_factory=dict)
    #: The latest version of each ride that reached Zwift, by plan row.
    given: Mapping[uuid.UUID, WorkoutDeliveryProposal] = field(default_factory=dict)
    #: The planned rides whose changed version he said yes to, in the app.
    accepted: frozenset[uuid.UUID] = frozenset()
    #: The activity being read, when the day was loaded for one.
    reading: uuid.UUID | None = None
    #: When the last activity on file for the day ended (UTC).
    busy_until: datetime | None = None

    def match_for(self, activity_id: uuid.UUID) -> SessionMatch | None:
        """The planned session this activity was matched to, if any."""

        return next(
            (
                match
                for match in self.matches.values()
                if match.activity is not None and match.activity.id == activity_id
            ),
            None,
        )


# -- the rule ------------------------------------------------------------------


def _plain(text: str | None) -> str:
    """Lower case, no accents or subscripts, words and figures only (``VO₂`` → ``vo2``)."""

    folded = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", folded.lower()))


def names_the_session(activity_name: str | None, title: str | None) -> bool:
    """The activity's name holds the session's whole name, as a ride done from the app does."""

    wanted = _plain(title)
    return bool(wanted) and f" {wanted} " in f" {_plain(activity_name)} "


def _length_apart(activity: Activity, minutes_given: float | None) -> float:
    """Minutes between the activity and the length he was given; 0 when near enough or unknown."""

    if not minutes_given or minutes_given <= 0:
        return 0.0
    if not activity.duration_sec:
        return float("inf")
    apart = abs(activity.duration_sec / 60 - minutes_given)
    return 0.0 if apart <= minutes_given * LENGTH_SLACK else apart


def match_sessions(
    workouts: Sequence[PlannedWorkout],
    activities: Sequence[Activity],
    *,
    differs: Callable[[PlannedWorkout, Activity], dict[str, Any] | None],
    fits_version_given: Callable[[PlannedWorkout, Activity], bool],
    minutes_given: Callable[[PlannedWorkout], float | None],
    claimed: Callable[[PlannedWorkout, Activity], bool],
) -> dict[uuid.UUID, SessionMatch]:
    """Which activity goes with each planned session of one kind. Pure.

    ``workouts`` in the plan's own order and ``activities`` in any. Every planned session
    has an entry; its ``activity`` is ``None`` when nothing on file goes with it.
    """

    pairs: list[tuple[tuple[Any, ...], SessionMatch]] = []
    for order, workout in enumerate(workouts):
        for activity in activities:
            difference = differs(workout, activity)
            did_given = difference is not None and fits_version_given(workout, activity)
            match = SessionMatch(
                workout=workout,
                activity=activity,
                difference=difference,
                did_the_version_given=did_given,
            )
            pairs.append(
                (
                    (
                        0 if match.done else 1,
                        0 if names_the_session(activity.activity_name, workout.title) else 1,
                        _length_apart(activity, minutes_given(workout)),
                        0 if claimed(workout, activity) else 1,
                        order,
                        activity.start_utc,
                        str(activity.id),
                    ),
                    match,
                )
            )

    matched = {workout.id: SessionMatch(workout=workout) for workout in workouts}
    used: set[uuid.UUID] = set()
    for _key, match in sorted(pairs, key=lambda pair: pair[0]):
        assert match.activity is not None
        if matched[match.workout.id].activity is not None or match.activity.id in used:
            continue
        matched[match.workout.id] = match
        used.add(match.activity.id)
    return matched


# -- the day, from the database --------------------------------------------------


async def load_day(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    subject_date: date,
    activity: Activity | None = None,
    ftp_watts: int | None = None,
    categories: Collection[str] | None = None,
) -> DaySessions:
    """The day's plan matched to every activity on file for it.

    ``activity`` is the one being read, always part of the day even when it is not stored
    yet. ``categories`` limits the work to some kinds of session (the plan link needs one).
    ``ftp_watts`` is read from his profile when the caller does not have it.
    """

    timezone_name = (
        await session.scalar(select(Profile.timezone).where(Profile.id == user_id))
    ) or "UTC"
    rows = (
        (
            await session.execute(
                select(PlannedWorkout)
                .where(
                    PlannedWorkout.user_id == user_id,
                    PlannedWorkout.workout_date == subject_date,
                    PlannedWorkout.is_active.is_(True),
                )
                .order_by(PlannedWorkout.version.desc(), PlannedWorkout.id)
            )
        )
        .scalars()
        .all()
    )
    workouts = tuple(
        row
        for row in rows
        if categories is None or category_for_workout_type(row.workout_type) in categories
    )
    if not workouts:
        return DaySessions(subject_date=subject_date, timezone_name=timezone_name)

    on_file = [
        row
        for row in await load_activities(session, user_id, subject_date, timezone_name)
        if activity is None or row.id != activity.id
    ]
    if activity is not None:
        on_file.append(activity)
    by_category = _by_category(on_file)
    if ftp_watts is None:
        ftp_watts = await _stored_ftp_watts(session, user_id)
    given, accepted = await _versions_given(session, user_id, subject_date, workouts)
    claims = await _claims(session, workouts)

    matches: dict[uuid.UUID, SessionMatch] = {}
    for category in {category_for_workout_type(row.workout_type) for row in workouts}:
        of_kind = [
            row for row in workouts if category_for_workout_type(row.workout_type) == category
        ]
        activities = by_category.get(category, [])
        # The strength rule reads the watch's exercises. An activity may be loaded without
        # ``raw_summary`` (the evening backstop's loader), so they are projected by id; only
        # strength sessions pay the query.
        sets = (
            {row.id: await activity_exercise_sets(session, row.id) for row in activities}
            if category == DAY_CATEGORY_WEIGHTS
            else {}
        )
        matches.update(
            _match_kind(
                category,
                of_kind,
                activities,
                sets=sets,
                given=given,
                claims=claims,
                ftp_watts=ftp_watts,
            )
        )
    return DaySessions(
        subject_date=subject_date,
        timezone_name=timezone_name,
        workouts=workouts,
        matches=matches,
        given=given,
        accepted=accepted,
        reading=activity.id if activity is not None else None,
        busy_until=max((_ended(row) for row in on_file), default=None),
    )


async def _stored_ftp_watts(session: AsyncSession, user_id: uuid.UUID) -> int | None:
    """His FTP from the knowledge base, or ``None`` when it is unset.

    ``None`` rather than a default on purpose: Batch 278's bike rule reads executed power
    *against* this number, and guessing it would compare a real ride to an invented
    denominator.
    """

    content = await session.scalar(
        select(KnowledgeBase.content).where(
            KnowledgeBase.user_id == user_id,
            KnowledgeBase.section == "profile",
            KnowledgeBase.is_active.is_(True),
        )
    )
    ftp = content.get("ftpWatts") if isinstance(content, dict) else None
    return ftp if isinstance(ftp, int) and ftp > 0 else None


async def session_before_his_edit(
    session: AsyncSession, *, user_id: uuid.UUID, ir: Mapping[str, Any] | None
) -> PlannedWorkout | None:
    """The plan's own session behind one he changed in the app's interval editor.

    The editor writes a new row over the plan's, and only the version it sends names the row
    it was made from (``executable_coaching.approve_interval_edit``). An edit of an edit is
    followed back to the first.
    """

    found: PlannedWorkout | None = None
    seen: set[uuid.UUID] = set()
    basis = _edited_from(ir)
    while basis is not None and basis not in seen:
        seen.add(basis)
        row = await session.scalar(
            select(PlannedWorkout).where(
                PlannedWorkout.id == basis, PlannedWorkout.user_id == user_id
            )
        )
        if row is None:
            break
        found, basis = row, None
        if row.source == _EDITED:
            sent = await session.scalars(
                select(WorkoutDeliveryProposal.structured_workout_ir).where(
                    WorkoutDeliveryProposal.user_id == user_id,
                    WorkoutDeliveryProposal.planned_workout_id == row.id,
                )
            )
            basis = next((one for version in sent if (one := _edited_from(version))), None)
    return found


def _edited_from(ir: Any) -> uuid.UUID | None:
    if not isinstance(ir, Mapping) or ir.get("origin") != _EDITED:
        return None
    adjustment = ir.get("adjustment")
    basis = adjustment.get("basisPlannedWorkoutId") if isinstance(adjustment, Mapping) else None
    try:
        return uuid.UUID(str(basis))
    except ValueError:
        return None


def _match_kind(
    category: str,
    workouts: Sequence[PlannedWorkout],
    activities: Sequence[Activity],
    *,
    sets: Mapping[uuid.UUID, Any],
    given: Mapping[uuid.UUID, WorkoutDeliveryProposal],
    claims: Collection[tuple[uuid.UUID, uuid.UUID]],
    ftp_watts: int | None,
) -> dict[uuid.UUID, SessionMatch]:
    def differs(workout: PlannedWorkout, activity: Activity) -> dict[str, Any] | None:
        return material_difference(
            workout,
            activity,
            category=category,
            ftp_watts=ftp_watts,
            exercise_sets=sets.get(activity.id),
        )

    def fits_version_given(workout: PlannedWorkout, activity: Activity) -> bool:
        if category != DAY_CATEGORY_CYCLE or workout.id not in given:
            return False
        ir = given[workout.id].structured_workout_ir
        return version_changed(ir) and (
            ride_difference_from_ir(
                ir, activity, title=workout.title or "the session", ftp_watts=ftp_watts
            )
            is None
        )

    def minutes_given(workout: PlannedWorkout) -> float | None:
        proposal = given.get(workout.id)
        sent = version_minutes(proposal.structured_workout_ir) if proposal is not None else None
        return sent if sent is not None else workout.planned_duration_min

    return match_sessions(
        workouts,
        activities,
        differs=differs,
        fits_version_given=fits_version_given,
        minutes_given=minutes_given,
        claimed=lambda workout, activity: (workout.id, activity.id) in claims,
    )


def version_changed(ir: Mapping[str, Any] | None) -> bool:
    """The ride he was sent is not the plan's own: the morning or he changed it."""

    if not isinstance(ir, Mapping):
        return False
    adjustment = ir.get("adjustment")
    return isinstance(adjustment, Mapping) and adjustment.get("changed") is True


def version_minutes(ir: Mapping[str, Any] | None) -> float | None:
    """How long the ride he was sent was, in minutes."""

    total = ir.get("totalDurationSec") if isinstance(ir, Mapping) else None
    return total / 60 if isinstance(total, int | float) and total > 0 else None


def _by_category(activities: Iterable[Activity]) -> dict[str, list[Activity]]:
    # Imported here: ``post_activity_analysis`` holds the four readers, which import the
    # plan link, which imports this.
    from src.services.post_activity_analysis import post_activity_kind
    from src.services.post_activity_state import CATEGORY_BY_KIND

    found: dict[str, list[Activity]] = {}
    for activity in activities:
        kind = post_activity_kind(activity)
        if kind is not None:
            found.setdefault(CATEGORY_BY_KIND[kind], []).append(activity)
    return found


async def _claims(
    session: AsyncSession, workouts: Sequence[PlannedWorkout]
) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """(planned session, activity) for each read that has been written or is on its way."""

    ids = [workout.id for workout in workouts]
    claims: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for query in (
        select(Analysis.planned_workout_id, Analysis.activity_id).where(
            Analysis.planned_workout_id.in_(ids), Analysis.activity_id.is_not(None)
        ),
        select(
            PostActivityGenerationStatus.planned_workout_id,
            PostActivityGenerationStatus.activity_id,
        ).where(PostActivityGenerationStatus.planned_workout_id.in_(ids)),
    ):
        claims.update((row[0], row[1]) for row in (await session.execute(query)).all())
    return claims


async def _versions_given(
    session: AsyncSession,
    user_id: uuid.UUID,
    subject_date: date,
    workouts: Sequence[PlannedWorkout],
) -> tuple[dict[uuid.UUID, WorkoutDeliveryProposal], frozenset[uuid.UUID]]:
    """The latest ride that reached Zwift for each planned ride, by row or else by its date;
    and the rides whose changed version he said yes to.

    His yes is ``approved_by_profile_id``, which only a tap of his sets (Batch 173.1). It can
    sit on the offer's own row, beside the one that carried the ride to Zwift. A morning's
    change can also be sent with no tap, so a changed ride is not proof of one.
    """

    rides = [
        row for row in workouts if category_for_workout_type(row.workout_type) == DAY_CATEGORY_CYCLE
    ]
    if not rides:
        return {}, frozenset()
    ids = {row.id for row in rides}
    proposals = (
        (
            await session.execute(
                select(WorkoutDeliveryProposal)
                .where(
                    WorkoutDeliveryProposal.user_id == user_id,
                    or_(
                        WorkoutDeliveryProposal.planned_workout_id.in_(ids),
                        WorkoutDeliveryProposal.workout_date == subject_date,
                    ),
                )
                .order_by(desc(WorkoutDeliveryProposal.created_at))
            )
        )
        .scalars()
        .all()
    )
    pushed = [row for row in proposals if row.status == _STATUS_PUSHED and row.intervals_event_id]
    agreed = [
        row
        for row in proposals
        if row.approved_by_profile_id is not None and version_changed(row.structured_workout_ir)
    ]
    found: dict[uuid.UUID, WorkoutDeliveryProposal] = {}
    for proposal in pushed:
        if proposal.planned_workout_id in ids:
            found.setdefault(proposal.planned_workout_id, proposal)
    accepted = {row.planned_workout_id for row in agreed if row.planned_workout_id in ids}
    # An edited or re-slotted row has a new id, so its ride may still point at the old one.
    # The day's ride is then found by date, for the day's one planned ride only.
    if len(rides) == 1 and rides[0].id not in found:
        by_date = next((row for row in pushed if row.workout_date == subject_date), None)
        if by_date is not None:
            found[rides[0].id] = by_date
            if any(row.workout_date == subject_date for row in agreed):
                accepted.add(rides[0].id)
    return found, frozenset(row_id for row_id in accepted if row_id is not None)


# -- what a read is told ---------------------------------------------------------


def _clock(value: datetime, timezone_name: str) -> str:
    return value.replace(tzinfo=UTC).astimezone(timezone_or_utc(timezone_name)).strftime("%H:%M")


def _ended(activity: Activity) -> datetime:
    return activity.end_utc or activity.start_utc + timedelta(
        seconds=activity.elapsed_duration_sec or activity.duration_sec or 0
    )


def activity_times(activity: Activity, timezone_name: str) -> str:
    """``12:25 to 13:25 (60 min)``, in his own clock."""

    start = _clock(activity.start_utc, timezone_name)
    if not activity.duration_sec:
        return f"at {start}"
    end = _clock(_ended(activity), timezone_name)
    return f"{start} to {end} ({round(activity.duration_sec / 60)} min)"


def session_facts(day: DaySessions, workout: PlannedWorkout) -> dict[str, str | None]:
    """What became of a planned session of the day: its ``status`` and ``whatHappened``.

    From the activities on file, not the row alone, which turns ``completed`` only when its
    own read is written. ``whatHappened`` is ``None`` when there is nothing to add: still to
    do, or marked done or skipped with no activity on file.
    """

    match = day.matches.get(workout.id)
    if match is None or match.activity is None:
        return {"status": workout.status, "whatHappened": None}
    times = activity_times(match.activity, day.timezone_name)
    if match.did_the_version_given:
        # Always the easier ride: the plan asked for hard work this ride did not hold.
        how = "accepted in the app" if workout.id in day.accepted else "were sent"
        return {
            "status": STATUS_COMPLETED,
            "whatHappened": f"Done for the day, in an easier version you {how}: {times}.",
        }
    if match.done:
        return {"status": STATUS_COMPLETED, "whatHappened": f"Done {times}."}
    if (
        category_for_workout_type(workout.workout_type) == DAY_CATEGORY_CYCLE
        and workout.status != STATUS_COMPLETED
    ):
        return {
            "status": workout.status,
            "whatHappened": (
                "Not done as planned: you rode the ride in this read instead."
                if match.activity.id == day.reading
                else f"Not done: you rode something else that day, {times}."
            ),
        }
    # A bodyweight circuit is his daily routine, not a dumbbell session done differently.
    return {"status": workout.status, "whatHappened": None}


@dataclass(frozen=True)
class DayNotes:
    """What a read is told of the planned sessions it lists, beyond their rows."""

    day: DaySessions
    #: When the app last heard from his watch, by his own clock, for each session of the day he
    #: could have done since (:func:`could_have_done_it_since`).
    not_known: Mapping[uuid.UUID, str] = field(default_factory=dict)
    #: Where a session was moved from (:func:`moved_here`), by plan row.
    moved: Mapping[uuid.UUID, str] = field(default_factory=dict)

    def told(self, workout: PlannedWorkout, row: Mapping[str, Any]) -> dict[str, Any]:
        """``row``, a read's own packet of the session, with what became of it and where it
        came from. ``row`` is never changed."""

        told = dict(row)
        if workout.id in self.day.matches:
            facts = session_facts(self.day, workout)
            told["status"] = facts["status"]
            if facts["whatHappened"] is not None:
                told["whatHappened"] = facts["whatHappened"]
        if workout.id in self.not_known:
            told["status"] = STATUS_NOT_KNOWN
            told["whatHappened"] = (
                "Not known when this was written: the app last heard from his watch at "
                f"{self.not_known[workout.id]}."
            )
        if workout.id in self.moved:
            told["moved"] = self.moved[workout.id]
        return told

    def still_to_do(self, workout: PlannedWorkout) -> bool:
        return (
            workout.id not in self.not_known
            and session_facts(self.day, workout)["status"] == STATUS_PLANNED
        )


async def load_day_notes(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    subject_date: date,
    activity: Activity,
    workouts: Iterable[PlannedWorkout],
    ftp_watts: int | None = None,
) -> DayNotes:
    """The notes for ``workouts``, the sessions a read of ``activity`` lists: the day's and,
    for a ride's, the next days'."""

    day = await load_day(
        session,
        user_id=user_id,
        subject_date=subject_date,
        activity=activity,
        ftp_watts=ftp_watts,
    )
    return DayNotes(
        day=day,
        not_known=await _not_known(session, day),
        moved=await moved_here(session, user_id, workouts),
    )


def could_have_done_it_since(
    *,
    looked: datetime | None,
    now: datetime,
    busy_until: datetime | None,
    minutes: int | None,
    timezone_name: str,
    day: date,
) -> bool:
    """Whether he had time to do a session of ``day`` that the app cannot have seen (Batch 422).

    His watch's sessions come in once an hour, and a read is written when he checks in, so one
    told him his dumbbells were still to do ten minutes after he had finished them. ``looked``
    is when the app last heard from the watch; without it nothing is claimed. It is not known
    when some of the day had passed since then, and there was room for the session after the
    last thing on file ended.
    """

    if looked is None:
        return False
    midnight = datetime.combine(
        day + timedelta(days=1), datetime.min.time(), tzinfo=timezone_or_utc(timezone_name)
    )
    until = min(now, midnight.astimezone(UTC).replace(tzinfo=None))
    if until - looked <= _JUST_LOOKED:
        return False
    return busy_until is None or until - busy_until >= timedelta(
        minutes=minutes or _SHORT_SESSION_MIN
    )


async def _not_known(session: AsyncSession, day: DaySessions) -> dict[uuid.UUID, str]:
    still_planned = {"status": STATUS_PLANNED, "whatHappened": None}
    waiting = [
        row
        for row in day.workouts
        if category_for_workout_type(row.workout_type) in {DAY_CATEGORY_CYCLE, DAY_CATEGORY_WEIGHTS}
        and session_facts(day, row) == still_planned
    ]
    if not waiting:
        return {}
    looked = await session.scalar(
        select(func.max(JobRun.started_at_utc)).where(
            JobRun.job_name == ACTIVITY_LOOK_JOB, JobRun.status == "succeeded"
        )
    )
    if looked is None:
        return {}
    now = _utcnow()
    heard = _clock(looked, day.timezone_name)
    heard_on = looked.replace(tzinfo=UTC).astimezone(timezone_or_utc(day.timezone_name)).date()
    if heard_on != day.subject_date:
        heard = f"{heard} on {day_words(heard_on)}"
    return {
        row.id: heard
        for row in waiting
        if could_have_done_it_since(
            looked=looked,
            now=now,
            busy_until=day.busy_until,
            minutes=row.planned_duration_min,
            timezone_name=day.timezone_name,
            day=day.subject_date,
        )
    }


async def moved_here(
    session: AsyncSession, user_id: uuid.UUID, workouts: Iterable[PlannedWorkout]
) -> dict[uuid.UUID, str]:
    """The day each of these sessions was moved from, in a sentence, for those that were.

    A move writes a new plan row and an audit row naming it, and a later edit writes another
    row again, so a session is followed by its name and day, not its id. One moved away and
    back says nothing, and neither does one whose name has changed since.
    """

    wanted = {(row.title, row.workout_date): row.id for row in workouts}
    if not wanted:
        return {}
    earliest = min(day for _title, day in wanted) - timedelta(days=MOVE_LOOKBACK_DAYS)
    audits = [
        (left, _uuid(moved), _uuid(partner))
        for left, moved, partner in (
            await session.execute(
                select(
                    Analysis.subject_date,
                    Analysis.context_packet["plannedWorkoutId"].astext,
                    Analysis.context_packet[SWAPPED_WORKOUT_KEY].astext,
                )
                .where(
                    Analysis.user_id == user_id,
                    Analysis.analysis_type == AUDIT_TYPE_MOVED,
                    Analysis.subject_date >= earliest,
                )
                .order_by(Analysis.generated_at_utc, Analysis.created_at)
            )
        ).all()
    ]
    ids = {row_id for _left, *both in audits for row_id in both if row_id is not None}
    if not ids:
        return {}
    rows: dict[uuid.UUID, tuple[str, date]] = {
        row_id: (title, day)
        for row_id, title, day in (
            await session.execute(
                select(PlannedWorkout.id, PlannedWorkout.title, PlannedWorkout.workout_date).where(
                    PlannedWorkout.user_id == user_id, PlannedWorkout.id.in_(ids)
                )
            )
        ).all()
    }
    moves = [
        (left, rows[moved], rows.get(partner) if partner is not None else None)
        for left, moved, partner in audits
        if moved is not None and moved in rows
    ]
    return {
        wanted[key]: f"Moved here from {day_words(first)}"
        + (f", trading days with {partner}." if partner else ".")
        for key, (first, partner) in replay_moves(moves).items()
        if key in wanted
    }


def replay_moves(
    moves: Iterable[tuple[date, tuple[str, date], tuple[str, date] | None]],
) -> dict[tuple[str, date], tuple[date, str | None]]:
    """Where each moved session first came from, after every move in turn. Pure.

    Each move is (the day it left, the session as (name, its new day), the session it traded
    days with or ``None``). The answer is keyed the same way, and gives the first day and,
    for a session moved once, who it traded days with.
    """

    came_from: dict[tuple[str, date], tuple[date, str | None]] = {}
    for left, (title, arrived), partner in moves:
        # Both leave their days before either arrives.
        past = came_from.pop((title, left), None)
        partner_past = came_from.pop((partner[0], arrived), None) if partner else None
        arrivals = [((title, arrived), past, left, partner[0] if partner else None)]
        if partner:
            arrivals.append(((partner[0], left), partner_past, arrived, title))
        for key, earlier, source, traded_with in arrivals:
            first = earlier[0] if earlier is not None else source
            if first != key[1]:
                came_from[key] = (first, traded_with if earlier is None else None)
    return came_from


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None
