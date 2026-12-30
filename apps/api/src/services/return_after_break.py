"""After a break, the plan picks up from what he last rode (Batch 408, Craig's option c).

In two Suggestions of December 2026 Mark asked for the plan to see a gap and reshape itself:
after a break his last hard build week can be weeks
back, yet the plan resumed at the block's next calendar step, above anything he had
completed since. Each morning eased the day from that morning's numbers; nothing looked at
what he had missed. Craig chose both halves of the answer (design and words signed off
24 Dec 2026, ``docs/drafts/2026-12-24-batch-408-design.md``):

**A break.** A *missed build week* is a build week of the current block, already over, in
which he completed none of its key sessions (VO₂ or sweet spot), whatever the reason.
Recovery, consolidation and taper weeks never count, so an ordinary recovery week is never a
break. A *break* is one or more missed build weeks after the last build week in which he
completed a key session (his *last completed build week*). Counting weeks rather than days
says which steps were skipped, and never trips on a recovery week (Tuesday to the next build
week's Tuesday can be 15 days).

**The offer** (:func:`return_offer`): while there is a break and build weeks are still to
come, Home offers to "pick up where you left off". Only the key sessions of the remaining
build weeks change: the next build week repeats his last completed build week's key sessions,
and each build week after it takes the next week's in the block's own order, the missed weeks
first. Dates, easy rides, long rides, strength, recovery weeks, consolidation and taper stay;
the block's top steps that no longer fit are dropped. A future key session he or Craig has
edited (the interval editor, an operator edit) is kept as it is.

**The floor** (:func:`floor_repeats`): if he does not take the offer, then on the morning of
a key session whose dose is above his last completed one of the same kind, and a missed build
week lies between that one and today, the session repeats that last completed one, whatever
the colour; an Amber morning's easing then applies to the repeat. Once he completes one of
that kind, the next steps up as planned. "Above" is a higher work power, or more work at the
same power, read from the structured workouts (:func:`dose`), never their titles; VO₂ from
120% to 130% counts as one power (:data:`VO2_LEVEL_PCT`, Batch 420). A repeat
only takes away (Batch 412): it is sent only where it fits inside today's session in both
work power and time at work (:func:`fits_inside`), so a session sharper but shorter than his
last one is never lengthened; there the plan's session stands.

**The return** (:func:`step_caps`, Batch 409, Craig's option (a), 24 Dec 2026): the floor
ends with his first completed session of a kind after a break, and the plan's next step can
sit well above what he rode. So after a break, each hard session of a kind is capped at the
next step of the block's progression above what he last rode of that kind, until a session
reaches the plan's own dose for its week; one step per completed session. The progression
is the plan's own key sessions of the block's build weeks (:data:`PLAN_SOURCES`, whatever
edits came after); a step is the smallest of them above what he rode. *What he rode*
(:func:`ridden_dose`) is the ride delivered to his trainer where one was pushed, and the row
where none was; a morning's easing is taken back off, because an eased day is not a step
back in fitness. The cap applies in every week of the block but a recovery week, so a
consolidation week after a return is capped too, and a recovery week's light session is
never his last one. A cap only takes away: the step is sent only where it fits inside the
session in both work power and time at work (:func:`fits_inside`), so a short, sharp session
is never lengthened.
A session he or Craig edited by hand is kept as it is. While a break is still open for that
kind, the floor acts instead. A morning's Amber easing then applies to the capped session,
as it does to a repeat.

Pure: no database, no model call. The service (``return_restructure``) loads the rows.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Final

from fastapi import HTTPException

from src.services.verdict_scaling import (
    MORNING_TRANSFORM_ORIGINS,
    RETURN_FLOOR_ORIGIN,
    RETURN_LONG_ORIGIN,
    RETURN_STEP_ORIGIN,
)
from src.services.workout_delivery import expand_structured_steps

KIND_VO2: Final = "vo2"
KIND_SWEET_SPOT: Final = "sweet_spot"
#: The key sessions, by ``planned_workouts.workout_type``.
KEY_KINDS: Final[Mapping[str, str]] = {"bike_vo2": KIND_VO2, "bike_sweet_spot": KIND_SWEET_SPOT}
#: A key session edited by hand, which the offer keeps as it is.
KEPT_SOURCES: Final = frozenset({"interval_editor", "operator_edit"})
#: The source of a row the offer writes.
RETURN_SOURCE: Final = "return_restructure"
#: The plan's own rows, as the block was written or imported: the block's progression.
PLAN_SOURCES: Final = frozenset({"block_generator_lock", "plan_import", "plan_no2_import"})
#: A morning's easing of one day's ride. The return's own origins carry the session he rode,
#: so they are not easings.
MORNING_EASINGS: Final = MORNING_TRANSFORM_ORIGINS - {
    RETURN_FLOOR_ORIGIN,
    RETURN_STEP_ORIGIN,
    RETURN_LONG_ORIGIN,
}
BUILD: Final = "build"
RECOVERY: Final = "recovery"
COMPLETED: Final = "completed"
PLANNED: Final = "planned"

#: The work of each kind, in % FTP, on steady steps only (ramps and primers are not work):
#: VO₂ work sits above 106% (``plan_protections.VO2_THRESHOLD_PCT``); sweet spot from 80% to
#: under 100%, which leaves out the 100% primer and the 72% warm-up.
VO2_WORK_ABOVE_PCT: Final = 106.0
SWEET_SPOT_WORK_PCT: Final = (80.0, 100.0)
#: Batch 420: VO₂ from 120% to 130% is one level. The block goes from 30/30s at 130% to
#: 30/15s at 125% as it gets harder, so comparing powers read the harder session as the easier
#: one, and after a break it was neither repeated nor capped. Within the band, minutes of hard
#: work decide; sweet spot never reaches it.
VO2_LEVEL_PCT: Final = (120.0, 130.0)
#: Powers and durations closer than this are the same.
POWER_EPSILON_PCT: Final = 0.5
WORK_EPSILON_SEC: Final = 1.0

# -- the words, signed off by Craig on 24 Dec 2026 (design draft, section 4) -------------

KIND_WORDS: Final[Mapping[str, str]] = {KIND_VO2: "VO₂", KIND_SWEET_SPOT: "sweet spot"}
FLOOR_LINE: Final = (
    "Today's {kind} repeats your last one ({day}) instead of stepping up: you've missed "
    "{count} hard {weeks}."
)
#: Batch 409, signed off by Craig in his overnight brief of 24 Dec 2026.
STEP_LINE: Final = (
    "Today's {kind} is one step up from your last one ({day}), not the plan's: you're still "
    "working back."
)
OFFER_TITLE: Final = "Pick up where you left off"
OFFER_BODY: Final = (
    "Your last hard week was the week of {week}. I'd repeat that week's hard sessions next, "
    "then carry on from the weeks you missed. Your easy rides, strength and the end of your "
    "plan stay as they are."
)
#: The same card when only one build week is left to change: there is nothing to carry on to.
OFFER_BODY_ONE_WEEK: Final = (
    "Your last hard week was the week of {week}. I'd repeat that week's hard sessions next. "
    "Your easy rides, strength and the end of your plan stay as they are."
)
OFFER_SHOW: Final = "Show me"
OFFER_NOT_NOW: Final = "Not now"
PREVIEW_HEADING: Final = "Your hard sessions from here"
CHANGED_LINE: Final = "{day}: {before} → {after}"
AS_ON: Final = " (as on {day})"
KEPT_LINE: Final = "{day}: kept as you set it"
APPLY_BUTTON: Final = "Use this plan"
DONE_LINE: Final = "Done. Your hard sessions now pick up from the week of {week}."

_COUNT: Final = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def day_month(value: date) -> str:
    """ "10 Mar"."""

    return f"{value.day} {value:%b}"


def weekday_day_month(value: date) -> str:
    """ "Tue 6 Apr"."""

    return f"{value:%a} {value.day} {value:%b}"


def count_words(count: int) -> str:
    return _COUNT[count - 1] if 1 <= count <= len(_COUNT) else str(count)


# -- the rows, as the rules read them ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class Week:
    """One week of the plan (a ``plan_blocks`` row)."""

    start: date
    end: date
    block_type: str | None
    sequence_index: int | None = None
    name: str = ""

    @property
    def is_build(self) -> bool:
        return (self.block_type or "").strip().lower() == BUILD

    @property
    def is_recovery(self) -> bool:
        return (self.block_type or "").strip().lower() == RECOVERY

    def holds(self, day: date) -> bool:
        return self.start <= day <= self.end


@dataclass(frozen=True, slots=True)
class Session:
    """One active planned session (a ``planned_workouts`` row)."""

    id: str
    workout_date: date
    workout_type: str
    status: str
    title: str
    structured: Mapping[str, Any]
    intensity_target: str | None = None
    source: str | None = None
    planned_duration_min: int | None = None

    @property
    def kind(self) -> str | None:
        return KEY_KINDS.get((self.workout_type or "").strip().lower())

    @property
    def completed(self) -> bool:
        return self.status == COMPLETED


@dataclass(frozen=True, slots=True)
class Dose:
    """A key session's work: its highest work power and its total time at work."""

    power_pct: float
    work_seconds: float


def _is_work(kind: str, power: float) -> bool:
    if kind == KIND_VO2:
        return power > VO2_WORK_ABOVE_PCT
    low, high = SWEET_SPOT_WORK_PCT
    return low <= power < high


def dose(session: Session) -> Dose | None:
    """The session's work, from its structured workout; ``None`` when it has none to read."""

    kind = session.kind
    if kind is None:
        return None
    try:
        steps = expand_structured_steps(dict(session.structured), session.intensity_target)
    except HTTPException:
        return None
    return dose_of_steps(kind, steps)


def dose_of_steps(kind: str, steps: Iterable[Any]) -> Dose | None:
    """The work of a kind in expanded steps (a structured workout's, or a delivered ride's)."""

    power, seconds = 0.0, 0.0
    for step in steps:
        if not isinstance(step, Mapping):
            continue
        start = float(step.get("powerStartPct") or 0)
        end = float(step.get("powerEndPct") or 0)
        if abs(start - end) > POWER_EPSILON_PCT or not _is_work(kind, start):
            continue
        power = max(power, start)
        seconds += float(step.get("durationSec") or 0)
    return Dose(power_pct=power, work_seconds=seconds) if seconds > 0 else None


def _level(value: Dose) -> float:
    """The work power as the rules compare it: 120–130% is one level (Batch 420)."""

    low, high = VO2_LEVEL_PCT
    within = low - POWER_EPSILON_PCT <= value.power_pct <= high + POWER_EPSILON_PCT
    return low if within else value.power_pct


def above(candidate: Dose, reference: Dose) -> bool:
    """Is ``candidate`` more than ``reference``: a higher work power, or more work at the same
    power (or higher)? VO₂ powers within :data:`VO2_LEVEL_PCT` are the same power."""

    if _level(candidate) > _level(reference) + POWER_EPSILON_PCT:
        return True
    return (
        _level(candidate) >= _level(reference) - POWER_EPSILON_PCT
        and candidate.work_seconds > reference.work_seconds + WORK_EPSILON_SEC
    )


def fits_inside(sent: Dose, planned: Dose) -> bool:
    """Is ``sent`` no more than ``planned`` in both work power and time at work?

    The floor's repeat (Batch 412) and the step's cap (Batch 409) only ever take away: a short,
    sharp session (more power, far less work) is never swapped for a longer one.
    """

    return (
        _level(sent) <= _level(planned) + POWER_EPSILON_PCT
        and sent.work_seconds <= planned.work_seconds + WORK_EPSILON_SEC
    )


# -- the block and the break -------------------------------------------------------------


def current_block(weeks: Iterable[Week], today: date) -> tuple[Week, ...]:
    """The weeks of the block running today: from its first week (``sequence_index`` 1) on
    or before today up to the next block's first week. A plan with no numbered weeks is one
    block."""

    ordered = sorted(weeks, key=lambda week: week.start)
    starts = [i for i, week in enumerate(ordered) if week.sequence_index == 1]
    if not starts:
        return tuple(ordered)
    begun = [i for i in starts if ordered[i].start <= today]
    first = begun[-1] if begun else starts[0]
    later = [i for i in starts if i > first]
    return tuple(ordered[first : later[0] if later else len(ordered)])


def _week_of(day: date, weeks: Sequence[Week]) -> Week | None:
    return next((week for week in weeks if week.holds(day)), None)


def _done(week: Week, sessions: Sequence[Session]) -> bool:
    return any(s.completed and s.kind is not None and week.holds(s.workout_date) for s in sessions)


@dataclass(frozen=True, slots=True)
class BreakState:
    """The block's build weeks, his last completed one, and the missed ones after it."""

    build_weeks: tuple[Week, ...]
    last_done: Week | None
    missed: tuple[Week, ...]

    @property
    def active(self) -> bool:
        return self.last_done is not None and bool(self.missed)


def break_state(weeks: Iterable[Week], sessions: Sequence[Session], today: date) -> BreakState:
    """Is he on a break today, and from which week? (module docstring)"""

    build = tuple(week for week in current_block(weeks, today) if week.is_build)
    done = [week for week in build if week.start <= today and _done(week, sessions)]
    last = done[-1] if done else None
    if last is None:
        return BreakState(build_weeks=build, last_done=None, missed=())
    missed = tuple(
        week
        for week in build
        if week.start > last.end and week.end < today and not _done(week, sessions)
    )
    return BreakState(build_weeks=build, last_done=last, missed=missed)


# -- the floor ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FloorRepeat:
    """Today's key session, and the last completed one of its kind it repeats."""

    session: Session
    repeat_of: Session
    missed_weeks: int

    @property
    def kind(self) -> str:
        return self.session.kind or ""

    @property
    def line(self) -> str:
        return floor_line(self.kind, self.repeat_of.workout_date, self.missed_weeks)

    def to_packet(self) -> dict[str, Any]:
        return {
            "plannedWorkoutId": self.session.id,
            "kind": self.kind,
            "sessionTitle": self.session.title,
            "repeatOfId": self.repeat_of.id,
            "repeatOfDate": self.repeat_of.workout_date.isoformat(),
            "repeatOfTitle": self.repeat_of.title,
            "missedBuildWeeks": self.missed_weeks,
            "line": self.line,
        }


def floor_line(kind: str, repeat_of: date, missed_weeks: int) -> str:
    return FLOOR_LINE.format(
        kind=KIND_WORDS.get(kind, "session"),
        day=day_month(repeat_of),
        count=count_words(missed_weeks),
        weeks="week" if missed_weeks == 1 else "weeks",
    )


def _last_completed(
    kind: str, before: date, build: Sequence[Week], sessions: Sequence[Session]
) -> Session | None:
    done = [
        s
        for s in sessions
        if s.kind == kind
        and s.completed
        and s.workout_date < before
        and _week_of(s.workout_date, build) is not None
    ]
    return max(done, key=lambda s: s.workout_date) if done else None


def floor_repeats(
    weeks: Iterable[Week], sessions: Sequence[Session], today: date
) -> list[FloorRepeat]:
    """Today's key sessions that repeat his last completed one of their kind (module
    docstring), each with the last one and the build weeks missed since it."""

    week_list = list(weeks)
    build = tuple(week for week in current_block(week_list, today) if week.is_build)
    if _week_of(today, build) is None:
        return []
    repeats: list[FloorRepeat] = []
    for session in sessions:
        kind = session.kind
        if kind is None or session.workout_date != today or session.status != PLANNED:
            continue
        reference = _last_completed(kind, today, build, sessions)
        reference_week = _week_of(reference.workout_date, build) if reference else None
        if reference is None or reference_week is None:
            continue
        missed = [
            week
            for week in build
            if week.start > reference_week.end and week.end < today and not _done(week, sessions)
        ]
        planned, last = dose(session), dose(reference)
        if not missed or planned is None or last is None or not above(planned, last):
            continue
        if not fits_inside(last, planned):
            continue  # the repeat would add work or power to today's: the plan's stands
        repeats.append(FloorRepeat(session=session, repeat_of=reference, missed_weeks=len(missed)))
    return repeats


# -- the return (Batch 409) --------------------------------------------------------------


def ridden_dose(
    session: Session, delivered: Mapping[str, Any] | None, sources: Mapping[str, Session]
) -> Dose | None:
    """What he rode of a completed key session (module docstring): the delivered ride's
    work, or the row's where nothing was pushed. A ride a morning eased counts as the
    session it eased, the repeat or the step it carried (``sources``, by planned workout
    id) or else the row."""

    kind = session.kind
    if kind is None:
        return None
    if not isinstance(delivered, Mapping):
        return dose(session)
    if delivered.get("origin") in MORNING_EASINGS:
        adjustment = delivered.get("adjustment")
        for key in ("stepOf", "repeatOf"):
            carried = adjustment.get(key) if isinstance(adjustment, Mapping) else None
            source_id = carried.get("plannedWorkoutId") if isinstance(carried, Mapping) else None
            source = sources.get(str(source_id)) if source_id else None
            if source is not None:
                return dose(source)
        return dose(session)
    steps = delivered.get("steps")
    found = dose_of_steps(kind, steps) if isinstance(steps, list) else None
    return found if found is not None else dose(session)


def step_line(kind: str, last: date) -> str:
    return STEP_LINE.format(kind=KIND_WORDS.get(kind, "session"), day=day_month(last))


@dataclass(frozen=True, slots=True)
class StepCap:
    """Today's key session, capped at the plan's session one step up from his last one."""

    session: Session
    step: Session
    last: Session

    @property
    def kind(self) -> str:
        return self.session.kind or ""

    @property
    def line(self) -> str:
        return step_line(self.kind, self.last.workout_date)

    def to_packet(self) -> dict[str, Any]:
        return {
            "plannedWorkoutId": self.session.id,
            "kind": self.kind,
            "sessionTitle": self.session.title,
            "stepOfId": self.step.id,
            "stepOfDate": self.step.workout_date.isoformat(),
            "stepOfTitle": self.step.title,
            "lastId": self.last.id,
            "lastDate": self.last.workout_date.isoformat(),
            "lastTitle": self.last.title,
            "line": self.line,
        }


def _order(value: Dose) -> tuple[float, float]:
    return (_level(value), value.work_seconds)


def _rode(session: Session, ridden: Mapping[str, Dose | None]) -> Dose | None:
    return ridden[session.id] if session.id in ridden else dose(session)


def _plan_dose(kind: str, week: Week, plan: Sequence[Session]) -> Dose | None:
    """The plan's own dose of a kind for a week: its hardest session of that kind."""

    doses = [
        found
        for s in plan
        if s.kind == kind and week.holds(s.workout_date) and (found := dose(s)) is not None
    ]
    return max(doses, key=_order) if doses else None


def _next_step(
    kind: str, rode: Dose, plan: Sequence[Session], build: Sequence[Week]
) -> Session | None:
    """The plan's session at the smallest step of the block's progression above ``rode``."""

    steps = [
        (found, s)
        for s in plan
        if s.kind == kind
        and _week_of(s.workout_date, build) is not None
        and (found := dose(s)) is not None
        and above(found, rode)
    ]
    if not steps:
        return None
    return min(steps, key=lambda pair: (_order(pair[0]), pair[1].workout_date))[1]


def _latest_break(build: Sequence[Week], sessions: Sequence[Session], before: date) -> Week | None:
    """The last missed build week ending before ``before`` that follows a completed one."""

    latest: Week | None = None
    started = False
    for week in build:
        if week.end >= before:
            break
        if _done(week, sessions):
            started = True
        elif started:
            latest = week
    return latest


def step_caps(
    weeks: Iterable[Week],
    sessions: Sequence[Session],
    plan: Sequence[Session],
    today: date,
    ridden: Mapping[str, Dose | None],
) -> list[StepCap]:
    """Today's key sessions capped one step up from his last one of their kind (module
    docstring). ``sessions`` are the block's active key sessions; ``plan`` its own rows
    (:data:`PLAN_SOURCES`), the progression; ``ridden`` what he rode of each completed one
    (:func:`ridden_dose`), by id, where a ride was delivered."""

    block = current_block(list(weeks), today)
    build = tuple(week for week in block if week.is_build)
    capped_weeks = tuple(week for week in block if not week.is_recovery)
    if _week_of(today, capped_weeks) is None:
        return []
    own = [s for s in plan if (s.source or "") in PLAN_SOURCES]
    caps: list[StepCap] = []
    for session in sessions:
        kind = session.kind
        if kind is None or session.workout_date != today or session.status != PLANNED:
            continue
        if (session.source or "") in KEPT_SOURCES:
            continue
        done = [
            s
            for s in sessions
            if s.kind == kind
            and s.completed
            and s.workout_date < today
            and _week_of(s.workout_date, capped_weeks) is not None
        ]
        if not done:
            continue
        last = max(done, key=lambda s: s.workout_date)
        last_week = _week_of(last.workout_date, capped_weeks)
        if last_week is None or any(
            week.start > last_week.end and week.end < today and not _done(week, sessions)
            for week in build
        ):
            continue  # the break is still open for this kind: the floor's
        gap = _latest_break(build, sessions, last.workout_date)
        if gap is None:
            continue
        back = [s for s in done if s.workout_date > gap.end]
        if any(_reached(s, ridden, own, capped_weeks) for s in back):
            continue
        rode = _rode(last, ridden)
        step = _next_step(kind, rode, own, build) if rode is not None else None
        planned, step_dose = dose(session), dose(step) if step is not None else None
        if step is None or planned is None or step_dose is None or not above(planned, step_dose):
            continue
        if not fits_inside(step_dose, planned):
            continue  # the step would add work or power to today's: the plan's stands
        caps.append(StepCap(session=session, step=step, last=last))
    return caps


def _reached(
    session: Session,
    ridden: Mapping[str, Dose | None],
    plan: Sequence[Session],
    weeks: Sequence[Week],
) -> bool:
    """Did he ride ``session`` at the plan's own dose for its week, or above?"""

    kind, week = session.kind, _week_of(session.workout_date, weeks)
    rode = _rode(session, ridden)
    own = _plan_dose(kind, week, plan) if kind is not None and week is not None else None
    return rode is not None and own is not None and not above(own, rode)


# -- the offer ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Change:
    """One future key session: replaced by ``source``'s content, or kept as he set it."""

    target: Session
    source: Session | None

    @property
    def kept(self) -> bool:
        return self.source is None

    @property
    def line(self) -> str:
        day = weekday_day_month(self.target.workout_date)
        if self.source is None:
            return KEPT_LINE.format(day=day)
        line = CHANGED_LINE.format(day=day, before=self.target.title, after=self.source.title)
        if self.source.completed:
            line += AS_ON.format(day=day_month(self.source.workout_date))
        return line

    def to_packet(self) -> dict[str, Any]:
        return {
            "plannedWorkoutId": self.target.id,
            "workoutDate": self.target.workout_date.isoformat(),
            "before": self.target.title,
            "after": self.source.title if self.source is not None else None,
            "sourceId": self.source.id if self.source is not None else None,
            "sourceDate": (
                self.source.workout_date.isoformat() if self.source is not None else None
            ),
            "kept": self.kept,
            "line": self.line,
        }


@dataclass(frozen=True, slots=True)
class Offer:
    """What "pick up where you left off" would change."""

    last_done: Week
    missed: tuple[Week, ...]
    target_weeks: tuple[Week, ...]
    changes: tuple[Change, ...]

    @property
    def week_label(self) -> str:
        monday = self.last_done.start - timedelta(days=self.last_done.start.weekday())
        return day_month(monday)

    @property
    def body(self) -> str:
        template = OFFER_BODY if len(self.target_weeks) > 1 else OFFER_BODY_ONE_WEEK
        return template.format(week=self.week_label)

    @property
    def done_line(self) -> str:
        return DONE_LINE.format(week=self.week_label)

    @property
    def fingerprint(self) -> str:
        """The changes it would make, so an apply only ever makes the changes he saw."""

        return "|".join(
            f"{change.target.id}>{change.source.id if change.source else 'kept'}"
            for change in self.changes
        )

    def to_packet(self) -> dict[str, Any]:
        return {
            "lastHardWeekStart": self.last_done.start.isoformat(),
            "missedBuildWeeks": [week.start.isoformat() for week in self.missed],
            "title": OFFER_TITLE,
            "body": self.body,
            "showLabel": OFFER_SHOW,
            "notNowLabel": OFFER_NOT_NOW,
            "previewHeading": PREVIEW_HEADING,
            "applyLabel": APPLY_BUTTON,
            "doneLine": self.done_line,
            "fingerprint": self.fingerprint,
            "changes": [change.to_packet() for change in self.changes],
        }


def _key_sessions(week: Week, kind: str, sessions: Sequence[Session]) -> list[Session]:
    return sorted(
        (s for s in sessions if s.kind == kind and week.holds(s.workout_date)),
        key=lambda s: s.workout_date,
    )


def return_offer(weeks: Iterable[Week], sessions: Sequence[Session], today: date) -> Offer | None:
    """What the offer would change today, or ``None`` when there is no break or nothing to
    change (module docstring)."""

    state = break_state(weeks, sessions, today)
    if not state.active or state.last_done is None:
        return None
    build = state.build_weeks
    first = build.index(state.last_done)
    # A week still to come with a key session left to ride; a week already ridden out (or
    # with none left) takes no step of the progression.
    targets = tuple(
        week
        for week in build
        if week.start > state.last_done.end
        and week not in state.missed
        and any(
            s.kind is not None
            and week.holds(s.workout_date)
            and s.workout_date >= today
            and s.status == PLANNED
            for s in sessions
        )
    )
    changes: list[Change] = []
    for offset, target_week in enumerate(targets):
        source_week = build[first + offset]
        for kind in (KIND_VO2, KIND_SWEET_SPOT):
            future = [
                s
                for s in _key_sessions(target_week, kind, sessions)
                if s.workout_date >= today and s.status == PLANNED
            ]
            for target, source in zip(future, _key_sessions(source_week, kind, sessions)):
                if (target.source or "") in KEPT_SOURCES:
                    changes.append(Change(target=target, source=None))
                elif dict(target.structured) != dict(source.structured):
                    changes.append(Change(target=target, source=source))
    if not any(not change.kept for change in changes):
        return None
    ordered = sorted(changes, key=lambda change: change.target.workout_date)
    return Offer(
        last_done=state.last_done,
        missed=state.missed,
        target_weeks=targets,
        changes=tuple(ordered),
    )
