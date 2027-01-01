"""What a ride's read is told, in plain words (Batch 414).

The read used to be handed the app's own marking and asked to turn it into sentences: a
``rideDeviation`` with a "sanctioned change, not an override", a ``callAgainstRide``, the
morning's colour, a note on "interval placement". It repeated them. It was also left to work
out for itself things the app already knows, and got them wrong: how much of the ride he did
(a cool-down nobody recorded was described), which night a sleep score was for, and whether
a hard session could be moved before it was eased.

So the app says those four things, to him ("you accepted"), because the read repeats them,
and the marking stays in the stored facts for the app:

* :func:`ride_plan`: what he was set, what he rode of it, and ``choice`` only when he rode
  something else by choice. A change he accepted is told by its figures (its length and how
  hard it was), never by the name the app keeps for it.
* :func:`this_morning`: the call as he read it, with no colour, and the readings in the
  brief's own lines, each with what it covers.
* :func:`next_hard_ride`: the day it can trade places with, because his rule is to move a
  hard session first and ease it only when the week has no room, and the nights before it.
* :func:`efforts_by_target` and :func:`since_the_ride` (Batch 417): sums a read got wrong when
  it did them itself, the range of a set's peaks and how long ago the ride ended.
* :func:`offer_not_taken` and :func:`came_after` (Batch 421): the version the morning offered
  and he left, and what is on record only from after a dip in his HRV had begun.
* :func:`ride_prompt_view`: the packet as the model reads it, without the marking, and
  without a planned session's parts when he rode something else.

Pure: no database, no model call.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Final

from src.models.coaching import Activity, PlannedWorkout
from src.services.brief_app_sections import metric_lines_by_key, metric_position
from src.services.day_sessions import (
    DaySessions,
    activity_times,
    version_changed,
    version_minutes,
)
from src.services.recorded_disruptions import day_words
from src.services.ride_intervals import length_words, step_length, step_ridden
from src.services.session_clock import local_minute, minutes_since_end, session_prompt_view
from src.services.verdict_grading import HRV_LOW_MORNINGS
from src.services.verdict_scaling import ir_sustained_work_pct
from src.services.workout_categories import DAY_CATEGORY_CYCLE, category_for_workout_type

if TYPE_CHECKING:
    # It imports the daily loop, which imports the reads, which import this.
    from src.services.weekly_restructure import SwapSuggestion

#: A change in how hard a ride is counts from this many points of FTP. Capping a sprint at
#: the easy ceiling leaves it a point or two above the ride's own easy pace, which is not
#: a harder ride.
_EFFORT_STEP_PCT: Final = 3
#: The same for its short hard efforts, when the steady work did not change.
_SPRINT_STEP_PCT: Final = 10

#: He changed the session himself, in the app.
_HIS_OWN_CHANGES: Final = frozenset({"interval_editor", "manual_override"})

#: Said of a ride whose version was longer or shorter than the plan: beside a session he had
#: cut back, "all of it" was read as the full planned length.
_ALL_OF_VERSION: Final = "all of that version"

#: ``detect_ride_deviation``'s kinds in which he rode something else by choice.
_KIND_EXTRA: Final = "extra_ride"
_KIND_SKIPPED: Final = "skipped_and_rode"
_KIND_EASIER: Final = "easier_than_planned"
_KIND_HARDER: Final = "harder_than_planned"


def _whole(value: float) -> int:
    """Rounded as he reads it: a half rounds up."""

    return math.floor(value + 0.5)


# -- what he was set, and what he rode -----------------------------------------------------


def ride_plan(
    *,
    kind: str,
    activity: Activity,
    workout: PlannedWorkout | None,
    ir: Mapping[str, Any] | None,
    plan_ir: Mapping[str, Any] | None,
    accepted: bool,
    intervals: Sequence[Mapping[str, Any]],
    different: bool,
    other_rides: Sequence[str],
    moved: str | None,
    original: PlannedWorkout | None = None,
    original_ir: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """What he was set for this ride, what he rode of it, and the choice he made, if any.

    ``kind`` is ``detect_ride_deviation``'s. ``ir`` is the version the ride is read against
    and ``plan_ir`` the plan's own. ``different`` says the ride was another session
    altogether (``workout_match``); ``other_rides`` is :func:`planned_rides_taken`, for an
    extra one. ``original`` is the plan's own session when he changed it in the app's editor,
    which writes a new row over it (``day_sessions.session_before_his_edit``).
    """

    ridden = _whole(activity.duration_sec / 60) if activity.duration_sec else None
    length = f"{ridden} min" if ridden is not None else "Its length was not recorded"
    if workout is None and ir is None:
        return {"whatWasSet": _nothing_set(kind, other_rides), "whatWasRidden": f"{length}."}

    planned = _minutes_set(workout, plan_ir)
    given = version_minutes(ir)
    # The plan's own length as he sees it, unless he was sent another.
    set_for = planned if given is None or _same_length(given, planned) else given
    his_own = (
        _his_own_change(workout, ir, plan_ir, original, original_ir, planned, given)
        if workout is not None and ir is not None and ir.get("origin") in _HIS_OWN_CHANGES
        else None
    )
    plan = {"whatWasSet": his_own or _what_was_set(workout, ir, plan_ir, planned, given, accepted)}
    if moved:
        plan["whatWasSet"] += f" {moved}"
    choice = _choice(kind, intervals, different=different)
    if ridden is None or set_for is None or kind == _KIND_SKIPPED or different:
        plan["whatWasRidden"] = f"{length}."
    else:
        first = _minutes_set(original, original_ir) if original is not None else planned
        whole = "all of it" if first is None or _same_length(set_for, first) else _ALL_OF_VERSION
        plan["whatWasRidden"] = _what_he_rode(ridden, set_for, intervals, whole=whole)
    if choice is not None:
        plan["choice"] = choice
    return plan


#: The morning's changes that are an offer of one easier ride. On the others he picks
#: between two, or stays off the bike.
_OFFERS: Final = frozenset({"ease_hard", "recovery", "shortened_zone2"})


def offer_not_taken(
    *,
    morning: Mapping[str, Any] | None,
    call: Mapping[str, Any] | None,
    ir: Mapping[str, Any] | None,
    workout_id: str | None,
    ridden_min: float | None,
) -> str | None:
    """The easier version the morning offered, when he rode the planned session (Batch 421).

    Told only that the morning said "just shorter" and that he rode all of the session, a read
    praised him for riding the short one. ``call`` is ``call_against_ride``'s. ``None`` when he
    took it, changed the ride himself, rode something else (``choice`` tells that), or stopped
    nearer the length he was offered than the one he was set.
    """

    if (
        not isinstance(morning, Mapping)
        or call is None
        or call.get("tookTheCall") is not False
        or call.get("morningAction") not in _OFFERS
        or call.get("rode") != "on_plan"
        or ridden_min is None
        or (ir is not None and ir.get("origin") in _HIS_OWN_CHANGES)
    ):
        return None
    verdict = morning.get("verdict")
    change = verdict.get("verdictAdjustment") if isinstance(verdict, Mapping) else None
    if (
        not isinstance(change, Mapping)
        or change.get("changed") is not True
        or workout_id is None
        or str(change.get("plannedWorkoutId")) != workout_id
    ):
        return None
    planned, offered = change.get("plannedDurationMin"), change.get("adjustedDurationMin")
    effort, eased = change.get("plannedWorkPowerPct"), change.get("adjustedWorkPowerPct")
    if (
        isinstance(planned, int | float)
        and isinstance(offered, int | float)
        and planned - offered > 1
    ):
        if ridden_min <= (planned + offered) / 2:
            return None
        said = f"a shorter version, {_whole(offered)} min instead of {_whole(planned)}"
    elif (
        isinstance(effort, int | float)
        and isinstance(eased, int | float)
        and effort - eased >= _EFFORT_STEP_PCT
    ):
        said = (
            f"an easier version, its work at {_whole(eased)}% of FTP instead of {_whole(effort)}%"
        )
    else:
        return None
    return f"This morning offered {said}. You did not ride that one: you rode the planned session."


def _nothing_set(kind: str, other_rides: Sequence[str]) -> str:
    if kind != _KIND_EXTRA:
        return "Nothing: no ride was planned for the day."
    return " ".join(("Nothing: this was an extra ride.", *other_rides))


def planned_rides_taken(day: DaySessions) -> list[str]:
    """What became of the day's planned rides, for a ride that was not one of them."""

    said: list[str] = []
    for workout in day.workouts:
        match = day.matches.get(workout.id)
        if (
            category_for_workout_type(workout.workout_type) != DAY_CATEGORY_CYCLE
            or match is None
            or match.activity is None
        ):
            continue
        times = activity_times(match.activity, day.timezone_name)
        said.append(
            f"The day's planned session, {workout.title}, was another ride, {times}."
            if match.done
            else f"In place of the day's planned session, {workout.title}, you rode something "
            f"else, {times}."
        )
    return said


def _minutes_set(workout: PlannedWorkout | None, plan_ir: Mapping[str, Any] | None) -> float | None:
    if workout is not None and workout.planned_duration_min:
        return float(workout.planned_duration_min)
    return version_minutes(plan_ir)


def _same_length(one: float, other: float | None) -> bool:
    return other is not None and abs(one - other) <= 1


def _what_was_set(
    workout: PlannedWorkout | None,
    ir: Mapping[str, Any] | None,
    plan_ir: Mapping[str, Any] | None,
    planned: float | None,
    given: float | None,
    accepted: bool,
) -> str:
    if workout is None:
        # Its plan row is gone, and the ride was still on Zwift for the day.
        name = plain_ride_name(str((ir or {}).get("name") or "a ride"))
        minutes = f", {_whole(given)} min" if given is not None else ""
        return f"{name}{minutes}, which was on Zwift for the day and is no longer on the plan."
    session = f"The day's planned session, {workout.title}"
    with_length = f"{session}, {_whole(planned)} min" if planned is not None else session
    if not version_changed(ir):
        return f"{with_length}."
    assert ir is not None
    how = "you accepted in the app" if accepted else "you were sent for the day"
    change = _change(ir, plan_ir, planned, given)
    if change is None:
        return f"{with_length}, in the version {how}."
    kind, figures, length_said = change
    return f"{session if length_said else with_length}, in {kind} {how}: {figures}."


_EASIER: Final = "an easier version"
_HARDER: Final = "a harder version"
_CHANGED: Final = "a changed version"
#: The same change as something he did himself.
_DID: Final[Mapping[str, str]] = {
    _EASIER: "cut back",
    _HARDER: "made harder",
    _CHANGED: "changed",
}


def _his_own_change(
    workout: PlannedWorkout,
    ir: Mapping[str, Any],
    plan_ir: Mapping[str, Any] | None,
    original: PlannedWorkout | None,
    original_ir: Mapping[str, Any] | None,
    planned: float | None,
    given: float | None,
) -> str:
    """A session he changed himself in the app, and what it was.

    The editor writes a new row over the plan's, so the row alone says only what he chose: a
    trial read of a session he had cut back told him he had ridden it at its full target.
    Another took the morning's suggestion, which was to keep the length, for what he did.
    """

    plan_row, was_ir, was = (
        (original, original_ir, _minutes_set(original, original_ir))
        if original is not None
        else (workout, plan_ir, planned)
    )
    change = _change(ir, was_ir, was, given)
    if change is None:
        minutes = f", {_whole(planned)} min" if planned is not None else ""
        return (
            f"The day's planned session, {workout.title}{minutes}, as you set it in the app "
            "before the ride."
        )
    kind, figures, length_said = change
    minutes = f", {_whole(was)} min" if was is not None and not length_said else ""
    named = f", to {workout.title}" if workout.title != plan_row.title else ""
    return (
        f"The day's planned session, {plan_row.title}{minutes}, which you {_DID[kind]} yourself "
        f"in the app before the ride{named}: {figures}. That was your own change; what the "
        "morning suggested was separate."
    )


def _change(
    ir: Mapping[str, Any],
    plan_ir: Mapping[str, Any] | None,
    planned: float | None,
    given: float | None,
) -> tuple[str, str, bool] | None:
    """How the version differs from the plan: a word for it, its figures, and whether they
    give the length. ``None`` when neither its length nor how hard it is differs."""

    work, plan_work = _without_primers(ir), _without_primers(plan_ir)
    said: list[str] = []
    steps: list[int] = []
    length_said = given is not None and planned is not None and not _same_length(given, planned)
    if length_said:
        assert given is not None and planned is not None
        said.append(f"{_whole(given)} min instead of {_whole(planned)}")
        steps.append(-1 if given < planned else 1)
    steady, steady_planned = (
        ir_sustained_work_pct(work),
        ir_sustained_work_pct(plan_work),
    )
    top, top_planned = _top_pct(work), _top_pct(plan_work)
    if (
        steady is not None
        and steady_planned is not None
        and abs(steady - steady_planned) >= _EFFORT_STEP_PCT
    ):
        said.append(f"its hardest steady work at {steady}% of FTP instead of {steady_planned}%")
        steps.append(-1 if steady < steady_planned else 1)
    elif top is not None and top_planned is not None and abs(top - top_planned) >= _SPRINT_STEP_PCT:
        said.append(f"its short hard efforts at {top}% of FTP at most instead of {top_planned}%")
        steps.append(-1 if top < top_planned else 1)
    if not said:
        return None
    kind = (
        _EASIER
        if all(step < 0 for step in steps)
        else _HARDER
        if all(step > 0 for step in steps)
        else _CHANGED
    )
    return kind, ", ".join(said), length_said


def _without_primers(ir: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The version less the short efforts of its warm-up (``Primer 2×30s @100%``), which can be
    harder than the work itself and stay when that is eased."""

    steps = ir.get("steps") if isinstance(ir, Mapping) else None
    if ir is None or not isinstance(steps, list):
        return None
    return {
        **ir,
        "steps": [
            step
            for step in steps
            if not str((step if isinstance(step, Mapping) else {}).get("label") or "")
            .lower()
            .startswith("primer")
        ],
    }


def _top_pct(ir: Mapping[str, Any] | None) -> int | None:
    steps = ir.get("steps") if isinstance(ir, Mapping) else None
    found = [
        int(value)
        for step in (steps if isinstance(steps, list) else [])
        if isinstance(step, Mapping)
        for value in (step.get("powerStartPct"), step.get("powerEndPct"))
        if isinstance(value, int | float)
    ]
    return max(found) if found else None


def _what_he_rode(
    ridden: int, set_for: float, intervals: Sequence[Mapping[str, Any]], *, whole: str
) -> str:
    target = _whole(set_for)
    margin = max(1.0, target * 0.05)
    if ridden > target + margin:
        return f"{ridden} min, longer than the {target} it was set."
    if ridden >= target - margin:
        return f"{ridden} min, {whole}."
    parts = [f"{ridden} of the {target} min."]
    # Only beside a short ride: the trace's clock leaves pauses out, so on its own it can
    # come up short of a ride he finished.
    cut = [item for item in intervals if step_ridden(item) == "part"]
    missing = [item for item in intervals if step_ridden(item) == "none"]
    if any(item.get("role") == "work" for item in missing):
        missing = [item for item in missing if item.get("role") != "recovery"]
    if cut:
        parts.append(f"Cut short: {_named(cut)}.")
    if missing:
        parts.append(f"Not ridden: {_named(missing)}.")
    return " ".join(parts)


def _named(intervals: Iterable[Mapping[str, Any]]) -> str:
    """``Effort (2 × 8 min), Cool-down (10 min)``."""

    counts: dict[tuple[str, str], int] = {}
    for item in intervals:
        key = (str(item.get("label") or "a step"), step_length(item))
        counts[key] = counts.get(key, 0) + 1
    return ", ".join(
        f"{label} ({f'{count} × ' if count > 1 else ''}{length})"
        for (label, length), count in counts.items()
    )


def _choice(kind: str, intervals: Sequence[Mapping[str, Any]], *, different: bool) -> str | None:
    if kind == _KIND_SKIPPED:
        return "You skipped the planned session in the app and rode this instead of it."
    if kind not in {_KIND_EASIER, _KIND_HARDER}:
        return None
    if different:
        return "The planned session was a hard one, and this ride stayed an easy endurance effort."
    side, word = ("under", "easier") if kind == _KIND_EASIER else ("over", "harder")
    work = [item for item in intervals if item.get("role") == "work"]
    off = sum(1 for item in work if item.get("adherence") == side)
    which = (
        "its one effort"
        if off == 1 and len(work) == 1
        else f"all {off} efforts"
        if off == len(work)
        else f"all {off} of the efforts you rode"
    )
    return f"You rode the planned session {word} than it was set: {which} came in {side} target."


# -- this morning --------------------------------------------------------------------------

#: What each reading covers, for the brief's lines (``brief_app_sections``).
_COVERS: Final[Mapping[str, str]] = {
    "age_adjusted_sleep_score": "Last night",
    "sleep_score": "Last night",
    "rem_sleep_pct": "Last night",
    "average_respiration": "Last night",
    "average_spo2_pct": "Last night",
    "body_battery_charge": "Last night",
    "hrv_7_day_avg_ms": "The last 7 nights",
    "resting_heart_rate_bpm": "This morning",
    "readiness_score": "This morning",
    "body_battery_drain": "Yesterday",
}
_LINE: Final = re.compile(r"^- \*\*(?P<label>.+?):\*\* (?P<said>.+)$", re.DOTALL)
#: A reading the reasons give in brackets, which the readings give too, sometimes rounded
#: another way: ``(51 ms against 55)``. The training-load ratio is only here, so it stays.
_READING_IN_BRACKETS: Final = re.compile(r"\s*\((?=[^()]*\d)(?=[^()]*(?:\bms\b|\bbpm\b))[^()]*\)")
#: The lists the readings come in, by where each sits against his usual range.
OUTSIDE: Final = "outsideHisUsualRange"
INSIDE: Final = "insideHisUsualRange"
NOT_COMPARED: Final = "notCompared"
_SLEEP_FIGURE: Final = re.compile(r"\s*Age-adjusted sleep is \d+(?:\.\d+)?\.")


def this_morning(packet: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The morning's call, its reasons and its readings, from the morning's stored packet."""

    if not isinstance(packet, Mapping):
        return None
    call = packet.get("todaysCall")
    call = call if isinstance(call, Mapping) else {}
    verdict = packet.get("verdict")
    verdict = verdict if isinstance(verdict, Mapping) else {}
    found: dict[str, Any] = {}
    said = [
        str(call.get(key) or "").strip().rstrip(".") for key in ("headline", "readingWords", "line")
    ]
    if any(said):
        found["call"] = f"{'. '.join(part for part in said if part)}."
    if why := [_without_readings(text) for text in _texts(verdict.get("reasons"))]:
        found["why"] = why
    suggested = [
        _SLEEP_FIGURE.sub("", text).strip() for text in _texts(verdict.get("planAdjustments"))
    ]
    if suggested := [text for text in suggested if text]:
        found["suggested"] = suggested
    # Batch 417: in the chat's two lists (``chat_this_morning``), because one inside his usual
    # range was given as a reason for easing a ride.
    for key, line in morning_readings(packet).items():
        position = metric_position(packet, key)
        where = NOT_COMPARED if position is None else INSIDE if position == "inside" else OUTSIDE
        found.setdefault(where, []).append(line)
    if (since := hrv_low_since(packet)) is not None:
        found["hrvLowSince"] = since.isoformat()
    return found or None


def hrv_low_since(packet: Mapping[str, Any]) -> date | None:
    """The first morning of the run his 7-day HRV average has been below his usual (Batch 421).
    ``packet`` is the morning's; only its ``verdict`` and ``subjectDate`` are read.

    Only from a run the verdict counted: without one, the day it began is not on file. Batch 424
    counts one for every dip; a morning stored before it has one on a persistent dip alone.
    """

    verdict = packet.get("verdict")
    graded = verdict.get("graded") if isinstance(verdict, Mapping) else None
    today = iso_day(packet.get("subjectDate"))
    references = graded.get("references") if isinstance(graded, Mapping) else None
    if isinstance(references, Mapping) and HRV_LOW_MORNINGS in references:
        return _first_of(references[HRV_LOW_MORNINGS], today)
    domains = graded.get("domains") if isinstance(graded, Mapping) else None
    for domain in domains if isinstance(domains, list) else []:
        signals = domain.get("signals") if isinstance(domain, Mapping) else None
        for signal in signals if isinstance(signals, list) else []:
            if not isinstance(signal, Mapping) or signal.get("signal") != "hrv_7_day_persistent":
                continue
            if (first := _first_of(signal.get("streak"), today)) is not None:
                return first
    return None


def _first_of(mornings: Any, today: date | None) -> date | None:
    """The first of ``mornings`` in a row, the last of them ``today``."""

    if type(mornings) is not int or mornings <= 0 or today is None:
        return None
    return today - timedelta(days=mornings - 1)


def iso_day(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def told_what_came_after(record: Mapping[str, Any], since: date | None) -> dict[str, Any]:
    """The record of what disturbed his recovery, with a line beside each thing that came after
    the dip had begun. ``record`` is never changed."""

    items = record.get("items")
    if since is None or not isinstance(items, list):
        return dict(record)
    said = (
        f"Your 7-day average HRV was already below your usual from {day_words(since)}, before "
        "this, so this did not start that dip."
    )
    return {
        **record,
        "items": [
            {**item, "cameAfter": said} if came_after(item, since) else item for item in items
        ],
    }


def came_after(item: Any, since: date) -> bool:
    """Whether a disruption on record first touched his mornings after the dip had begun."""

    first = iso_day(item.get("firstMorning")) if isinstance(item, Mapping) else None
    return first is not None and first > since


def morning_readings(packet: Mapping[str, Any]) -> dict[str, str]:
    """Each of the morning's readings by its key, in the brief's words, with the night or day
    it covers (Batch 416: the coach is given the same lines as a ride's read)."""

    return {
        key: f"{_COVERS.get(key, 'This morning')}. {match['label']}: {_pointed(key, match['said'])}"
        for key, line in metric_lines_by_key(packet).items()
        if (match := _LINE.match(line)) is not None
    }


def _pointed(key: str, said: str) -> str:
    """A Body Battery drain with the way it points: below his usual is less used up, which a
    trial read called an "unusually heavy" day."""

    if key == "body_battery_drain":
        for side, day in (("below", "lighter"), ("above", "heavier")):
            if f"{side} your usual range" in said:
                return f"{said.rstrip('.')}: a {day} day than usual."
    return said


def _texts(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _without_readings(text: str) -> str:
    """The reason without the readings in brackets, his own quoted words left alone."""

    parts = text.split('"')
    return '"'.join(
        _READING_IN_BRACKETS.sub("", part) if index % 2 == 0 else part
        for index, part in enumerate(parts)
    )


# -- the next hard ride ----------------------------------------------------------------------


def next_hard_ride(
    workout: PlannedWorkout,
    *,
    subject_date: date,
    swap: SwapSuggestion | None,
    written: date | None = None,
) -> dict[str, str]:
    """The next hard ride, and what to do about it if he is not up to it.

    ``written`` is his own date when the read is written. The nights left before the ride are
    counted from it (Batch 417: a read called tonight the only one when it was not), and only
    on the day of the ride being read, which is the day the rest of the read speaks from.
    """

    nights = _nights(written, workout.workout_date) if written == subject_date else None
    return {
        "session": workout.title,
        "day": _near_day(workout.workout_date, subject_date),
        **({"nightsBefore": nights} if nights else {}),
        "ifTired": (
            f"Move it before easing it: it can trade days with {swap.bring_forward_title} on "
            f"{day_words(swap.move_to_date)}, and both stay in the week."
            if swap is not None
            else "No later day this week can take it, so ease it."
        ),
    }


def _nights(written: date, day: date) -> str | None:
    """``2: tonight and Wednesday night``."""

    count = (day - written).days
    if count < 1:
        return None
    named = [
        "tonight",
        *(f"{(written + timedelta(days=after)).strftime('%A')} night" for after in range(1, count)),
    ]
    said = named[0] if count == 1 else f"{', '.join(named[:-1])} and {named[-1]}"
    return f"{count}: {said}"


def _near_day(day: date, subject_date: date) -> str:
    """``tomorrow, Friday 11 Jun``."""

    near = {0: "today, ", 1: "tomorrow, "}.get((day - subject_date).days, "")
    return f"{near}{day_words(day)}"


# -- the efforts, and the time since -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WorkGroup:
    """The efforts he rode at one target and length, with what each reached and held."""

    low: int
    high: int
    planned_sec: float
    efforts: list[Mapping[str, Any]] = field(default_factory=list)

    @property
    def peaks(self) -> list[float]:
        return _numbers(self.efforts, "maxPowerWatts")


def work_groups(intervals: Any) -> list[WorkGroup]:
    """His efforts by the target and the length they were set, in the order he rode them.

    By the planned length: placed by where his power changed, a short effort can measure a few
    seconds more or less. One not ridden, or with no power recorded, is left out.
    """

    groups: dict[tuple[int, int, float], WorkGroup] = {}
    for item in intervals if isinstance(intervals, list) else []:
        if (
            not isinstance(item, Mapping)
            or item.get("role") != "work"
            or step_ridden(item) == "none"
            or not _numbers([item], "maxPowerWatts")
        ):
            continue
        low, high = item.get("targetPctFtpLow"), item.get("targetPctFtpHigh")
        length = item.get("plannedSec") or item.get("durationSec")
        if not (isinstance(low, int) and isinstance(high, int) and isinstance(length, int | float)):
            continue
        group = groups.setdefault((low, high, length), WorkGroup(low, high, length))
        group.efforts.append(item)
    return list(groups.values())


def efforts_by_target(intervals: Any) -> list[dict[str, Any]]:
    """Each set of efforts with the range of its peaks and of what he held (Batch 417).

    Left to read them off the list of efforts, a read gave the lowest power he held as the low end
    of his peaks, and the warm-up's two efforts the main set's target.
    """

    return [
        {
            "target": f"{group.low}% of FTP"
            if group.low == group.high
            else f"{group.low} to {group.high}% of FTP",
            "length": length_words(group.planned_sec),
            "efforts": len(group.efforts),
            "peak": _range(group.efforts, "maxPowerWatts", "peakPctFtp"),
            "heldAverage": _range(group.efforts, "avgPowerWatts", "pctFtp"),
        }
        for group in work_groups(intervals)
    ]


def _numbers(items: Iterable[Mapping[str, Any]], key: str) -> list[float]:
    return [
        float(value)
        for item in items
        if isinstance(value := item.get(key), int | float) and not isinstance(value, bool)
    ]


def _range(items: Sequence[Mapping[str, Any]], watts: str, share: str) -> str | None:
    """``184 to 193 W (92% to 96.5% of FTP)``."""

    power, of_ftp = _numbers(items, watts), _numbers(items, share)
    if not power:
        return None
    low, high = _whole(min(power)), _whole(max(power))
    said = f"{low} W" if low == high else f"{low} to {high} W"
    if not of_ftp:
        return said
    least, most = f"{min(of_ftp):g}%", f"{max(of_ftp):g}%"
    return f"{said} ({least if least == most else f'{least} to {most}'} of FTP)"


def since_the_ride(packet: Mapping[str, Any]) -> dict[str, str] | None:
    """When the ride ended, when the read is written, and the time between (Batch 417).

    Given both times and left to take one from the other, a read got it wrong.
    """

    minutes = minutes_since_end(packet)
    activity, profile = packet.get("activity"), packet.get("profile")
    if minutes is None or not isinstance(activity, Mapping):
        return None
    zone = profile.get("timezone") if isinstance(profile, Mapping) else None
    ended = local_minute(activity.get("endUtc"), zone)
    written = local_minute(packet.get("generatedAtUtc"), zone)
    if ended is None or written is None:
        return None
    hours, left = divmod(minutes, 60)
    return {
        "rideEnded": ended[-5:],
        "readWritten": written[-5:],
        "time": " ".join(
            part for part in (f"{hours} h" if hours else "", f"{left} min" if left else "") if part
        )
        or "0 min",
        "firstHourAfterTheRide": "passed" if minutes > 60 else "not over yet",
    }


# -- what the model is sent --------------------------------------------------------------------

#: The app's marking, and what the plain blocks above say in its place.
_MARKING: Final = frozenset(
    {
        "packetType",
        "packetVersion",
        "plannedWorkoutIr",
        "gradingTarget",
        "rideDeviation",
        "callAgainstRide",
        "morningVerdict",
        "recoveryDecision",
    }
)
_INTERVAL_BOOKKEEPING: Final = frozenset(
    {"boundarySource", "clockSource", "pausedSec", "sampleCount"}
)
_EXECUTION_BOOKKEEPING: Final = _INTERVAL_BOOKKEEPING | {
    "provenance",
    "boundarySourceNote",
    "summary",
}
_COUNTS: Final = frozenset(
    {"onTargetCount", "overCount", "underCount", "ungradedCount", "fadedCount"}
)
_ROW_BOOKKEEPING: Final = frozenset({"id", "version", "source"})
#: How each part of the ride was placed in time (``ride_intervals``), as he would say it.
_TIMING: Final[Mapping[str, str]] = {
    "actual_laps": "Each part is timed by the laps on his watch.",
    "actual_trace": "Each part is timed by where his power changed.",
    "planned_durations": (
        "Each part is timed by the plan's own clock, so a short effort can be a few seconds out."
    ),
}
_WHOLE_RIDE: Final = (
    "The warm-up, the easy parts and the cool-down pull the whole ride's average below the "
    "target, so it says nothing about how the efforts went."
)
_NO_POWER: Final = "No power was recorded on this ride, so none of it can be set against a target."
#: The names the app gives a ride it changed (``verdict_scaling``, ``executable_coaching``),
#: put before the session's own.
_GIVEN_NAME: Final = re.compile(
    r"\b(?:Amber-adjusted|Hard work eased|Short and easy|Shorter|Recovery substitution|"
    r"Easy Zone 2|Tempo|Repeat|Manual override): "
)


def plain_ride_name(name: str) -> str:
    """A ride's name without the one the app put before it: ``Shorter: Long Z2`` → ``Long Z2``."""

    return _GIVEN_NAME.sub("", name)


def _less(value: Any, keys: frozenset[str]) -> dict[str, Any]:
    return {key: item for key, item in value.items() if key not in keys}


#: The marks against the planned session's parts, which say nothing of a ride that was
#: another session.
_PLAN_MARKS: Final = frozenset({"intervals", "execution", "prescribedErgMode"})


def ride_prompt_view(packet: Mapping[str, Any]) -> dict[str, Any]:
    """A ride's packet as its model reads it. ``packet`` is never changed."""

    deviation = packet.get("rideDeviation")
    another = isinstance(deviation, Mapping) and deviation.get("rodeAnotherSession") is True
    view = _less(session_prompt_view(packet), _MARKING | _PLAN_MARKS if another else _MARKING)
    activity = view.get("activity")
    if isinstance(activity, Mapping) and isinstance(activity.get("activityName"), str):
        view["activity"] = {**activity, "activityName": plain_ride_name(activity["activityName"])}
    for key in ("plannedWorkouts", "upcomingWorkouts"):
        rows = view.get(key)
        if isinstance(rows, list):
            view[key] = [_row_view(row, packet.get("subjectDate")) for row in rows]
    for key in ("thisMorning", "nextHardRide"):
        if view.get(key) is None:
            view.pop(key, None)
    _tell_when_the_dip_began(view)
    if (since := since_the_ride(packet)) is not None:
        view["sinceTheRide"] = since
    intervals = view.get("intervals")
    if isinstance(intervals, list):
        view["intervals"] = [_interval_view(item) for item in intervals]
    execution = view.get("execution")
    if isinstance(execution, Mapping):
        view["execution"] = _execution_view(execution, packet.get("intervals"))
    if "workoutAdherence" in view:
        kept = _his_own(view["workoutAdherence"])
        if kept is None:
            del view["workoutAdherence"]
        else:
            view["workoutAdherence"] = kept
    return view


def _tell_when_the_dip_began(view: dict[str, Any]) -> None:
    """The dip's first day in words, and beside each disruption it came before (Batch 421).

    Asked to put a dip down to what is on record, a read named something that came
    after the dip had begun, and told him it was nothing new.
    """

    morning, record = view.get("thisMorning"), view.get("recordedDisruptions")
    if not isinstance(morning, Mapping):
        return
    since = iso_day(morning.get("hrvLowSince"))
    if since is None:
        return
    view["thisMorning"] = {**morning, "hrvLowSince": day_words(since)}
    if isinstance(record, Mapping):
        view["recordedDisruptions"] = told_what_came_after(record, since)


def _row_view(row: Any, subject_date: Any) -> Any:
    """A planned session with its day in words: left to work it out from the date, a trial
    read put a Saturday's session on the Friday."""

    if not isinstance(row, Mapping):
        return row
    kept = _less(row, _ROW_BOOKKEEPING)
    try:
        day = date.fromisoformat(str(kept["workoutDate"]))
        said = _near_day(day, date.fromisoformat(str(subject_date)))
    except (KeyError, ValueError):
        return kept
    return {"day": said, **_less(kept, frozenset({"workoutDate"}))}


def _interval_view(interval: Any) -> Any:
    if not isinstance(interval, Mapping):
        return interval
    ridden = step_ridden(interval)
    if ridden == "none":
        return {
            "label": interval.get("label"),
            "role": interval.get("role"),
            "ridden": f"none of its {step_length(interval)}",
        }
    kept = _less(interval, _INTERVAL_BOOKKEEPING)
    if ridden == "part":
        kept["ridden"] = step_length(interval)
    return kept


def _execution_view(execution: Mapping[str, Any], intervals: Any) -> dict[str, Any]:
    kept = _less(execution, _EXECUTION_BOOKKEEPING)
    if "wholeRideContextNote" in kept:
        kept["wholeRideContextNote"] = _WHOLE_RIDE
    timing = _TIMING.get(str(execution.get("boundarySource")))
    if timing is not None:
        kept["timing"] = timing
    parts = intervals if isinstance(intervals, list) else []
    if parts and not any(
        isinstance(item, Mapping)
        and (item.get("avgPowerWatts") is not None or item.get("pctFtp") is not None)
        for item in parts
    ):
        kept = _less(kept, _COUNTS)
        kept["noPower"] = _NO_POWER
    if efforts := efforts_by_target(intervals):
        kept["effortsByTarget"] = efforts
    return kept


def _his_own(entry: Any) -> dict[str, Any] | None:
    """What he entered for the planned session; the app's own note of a change he accepted is
    not his, and ``ridePlan`` says it."""

    if not isinstance(entry, Mapping):
        return None
    actual = entry.get("actualWorkoutJson")
    if not (isinstance(actual, Mapping) and actual.get("source") == "accepted_adjustment"):
        return dict(entry)
    his = ("rpe", "effort", "legs", "subjectiveScore", "feel", "notes")
    if not any(entry.get(key) not in (None, "") for key in his):
        return None
    return _less(entry, frozenset({"actualWorkoutJson", "adherenceStatus"}))
