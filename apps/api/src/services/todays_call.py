"""Today's call: what to do today, in a coach's words (Batch 313).

The morning reached Mark as a colour. Home and the brief page led with a grade ("Rest or
substitute" on any Red, a "Red verdict" chip and, on Red, a stop sign above "Today's a
rest day"), the written brief opened "**Red.**" and the sleep calendar marked G, A and
R, though the engine already decides what happens to each session (``verdict_grading``'s
session actions). Craig signed off, on Mark's behalf (4 Oct 2026,
``docs/drafts/2026-10-04-morning-call-wording.md``, and two more lines on 5 Oct), the
morning states that separate the two things the colour fused:

* the **headline** says what to do today, from the engine's own session actions;
* the **reading**, a chip, says how recovered he is: Recovered, Some fatigue or Still
  recovering, the engine's Green, Amber and Red in words;
* rest days lead with "Rest day" whatever the reading, and a low reading makes the rest
  "well timed", not a warning;
* red is kept for the two health warnings; recovery and rest days are a calm blue.

One function, :func:`todays_call`, picks the state from the stored morning packet. It
runs when the morning is graded, before the paid brief, and its result is stored with
the morning (``todaysCall``), so Home, the brief page, the written brief and the coach
chat read one copy. A morning stored before this batch is read with the same rule from
its stored fields. Nothing here changes the colour, the engine, the ride changes or the
rule that a Red day never sends VO2 to Zwift.

Batch 415 (Craig, 28 Dec 2026, ``docs/drafts/2026-12-28-batch-415-wording.md``): when the
app would rather he moved a session, the call says so first. A move for today is the
headline ("Swap recommended"), with what the call would otherwise have said to do as the
second choice; a move for a later day keeps the headline and adds one sentence. The calls
that carry a caution of their own (a health warning, a head cold, a night with no data), a
test and a held session keep their words, move or no move. Once the move can no longer be
taken, ``move_on_offer=False`` gives the call the morning would have had without it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any, Final

from src.services.holiday_return import return_day
from src.services.workout_categories import is_bike_workout_type

#: How every prompt that speaks to Mark names the morning: the written brief and the
#: coach chat (the weekly review states its own count, in the same words).
TODAYS_CALL_RULE: Final = """Speak to Mark about the morning in today's call's words,
never in colours. todaysCall is the morning's call: its headline says what to do today,
its line says why, and readingWords says how recovered he is (Recovered, Some fatigue or
Still recovering: the engine's Green, Amber and Red in words). Use the headline and the
reading word for word, call a rest day a rest day, and never write Green, Amber, Red or
verdict to him. If he uses a colour himself, answer in kind and give the call's words
beside it. The stored colour stays the engine's record, and nothing you say changes it."""

# -- the readings: the engine's Green, Amber and Red, in words (the chip) ------------------

READING_RECOVERED: Final = "recovered"
READING_SOME_FATIGUE: Final = "some_fatigue"
READING_STILL_RECOVERING: Final = "still_recovering"
READING_WAITING: Final = "waiting"
#: Batch 321.3: a morning the engine held at Amber for a missing Garmin or sleep row. Its
#: Amber is not fatigue, so the chip does not say so. Like "waiting", the calendar shows no
#: reading for it.
READING_NOT_ENOUGH_DATA: Final = "not_enough_data"
READING_WORDS: Final[dict[str, str]] = {
    READING_RECOVERED: "Recovered",
    READING_SOME_FATIGUE: "Some fatigue",
    READING_STILL_RECOVERING: "Still recovering",
    READING_WAITING: "Waiting for data",
    READING_NOT_ENOUGH_DATA: "Not enough data",
}
_READING_BY_STATUS: Final[dict[str, str]] = {
    "Green": READING_RECOVERED,
    "Amber": READING_SOME_FATIGUE,
    "Red": READING_STILL_RECOVERING,
}

# -- the looks (313.4) ------------------------------------------------------------------

#: Green and a tick: the go calls (states 1-4).
LOOK_GO: Final = "go"
#: Amber and a gauge: the adjust calls (5-7).
LOOK_ADJUST: Final = "adjust"
#: Blue and a charging battery: recovery and rest (8-10, 12-15). In Zwift's zone
#: colours, which he rides by, blue is easy and red is all-out.
LOOK_RECOVER: Final = "recover"
#: Grey: no session planned, and the call not ready (16, 17).
LOOK_NEUTRAL: Final = "neutral"
#: Red and the stop icon: the two health warnings only (11).
LOOK_WARNING: Final = "warning"

# -- the words, signed off by Craig on Mark's behalf (4 Oct 2026; 5 Oct where marked) -----

GREEN_LIGHT: Final = "Green light"
GREEN_LIGHT_LINE: Final = "You're recovered. Today's session is on as written."
GREEN_LIGHT_HARD_ADD: Final = "Make it count."
GREEN_LIGHT_EASY_ADD: Final = "Keep the easy riding easy."

HOLD_TARGETS: Final = "Green light — hold the targets"
HOLD_TARGETS_EASY_LINE: Final = (
    "One reading's a touch off. Today's session is on as written; leave a little in the tank."
)
HOLD_TARGETS_HARD_LINE: Final = (
    "One reading's a touch off. If there's a better day this week, move the hard session "
    "there; if not, ride it and hold the targets."
)

LIGHT_WEEK: Final = "As planned — hold the targets"
LIGHT_WEEK_LINE: Final = (
    "It's your {week} week, so the session's already light. Ride it as written and hold the "
    "targets."
)

AS_PLANNED: Final = "As planned"
AS_PLANNED_LINE: Final = (
    "There's some fatigue about, and today's plan already suits it. Keep it comfortable."
)
#: Craig, 5 Oct 2026: a still-recovering morning with no ride planned, only strength or
#: mobility, which the engine keeps as planned.
AS_PLANNED_STILL_RECOVERING_LINE: Final = (
    "Your body's still recovering, and today's plan already suits it. Keep it comfortable."
)

TAKE_THE_EDGE_OFF: Final = "Take the edge off"
TAKE_THE_EDGE_OFF_LINE: Final = (
    "There's some fatigue about. Ride the full session with the hard efforts eased a zone; "
    "easy riding stays as planned."
)
#: Batch 406: a recovered morning eases a hard ride only on one of his first mornings home
#: after a holiday, where "There's some fatigue about" would not be true. Draft for Craig's
#: sign-off (docs/drafts/2026-12-07-batch-406-wording.md).
TAKE_THE_EDGE_OFF_RETURN_LINE: Final = (
    "You're recovered, but you're only just back from your holiday. Ride the full session "
    "with the hard efforts eased a zone; easy riding stays as planned."
)

EASY_OR_TEMPO: Final = "Easy or tempo — your call"
_SLEEP_CAUSE: Final = "Sleep let you down last night"
_FEEL_CAUSE: Final = "You're feeling flat this morning"
EASY_OR_TEMPO_LINE: Final = (
    "{cause}, so the hard efforts are off today. Move the session to a fresher day, or pick "
    "easy Zone 2 or tempo below."
)

LONG_RIDE_SHORTER: Final = "Long ride — shorter if you like"
#: The feel version is Craig's of 5 Oct 2026; the sleep version is the draft's.
LONG_RIDE_SHORTER_LINE: Final = (
    "{cause}. Ride it as planned, or take the shorter version in one tap."
)

RECOVERY_DAY: Final = "Recovery day"
RECOVERY_DAY_LINE: Final = (
    "Your body's still recovering. The hard session will do more for you on a fresher day "
    "— today, rest or an easy spin."
)

SHORT_AND_EASY: Final = "Short and easy"
SHORT_AND_EASY_LINE: Final = (
    "Your body's still recovering. Keep today's Zone 2 ride, just shorter — easy miles, "
    "nothing more."
)

EASY_DAY: Final = "Easy day"
EASY_DAY_LINE: Final = "Today's hard session becomes an easy spin — the note below explains why."

#: The health warnings keep the words signed off on 28 Sep 2026 (Batches 277 and 294).
NO_TRAINING: Final = "No training today"
NO_TRAINING_LINE: Final = "The symptoms you've reported rule out training today."
OFF_THE_BIKE: Final = "Take today off the bike"
#: Batch 415: it was "An acute recovery signal rules out riding today."; "signal" is the
#: app's word, not his. The web's ``restHeadline`` holds the same line.
OFF_THE_BIKE_LINE: Final = "This morning's readings rule out riding today."

REST_DAY: Final = "Rest day"
REST_DAY_LINES: Final[dict[str, str]] = {
    READING_RECOVERED: (
        "You're recovered — enjoy the day off. Rest is where this week's training turns into "
        "fitness."
    ),
    READING_SOME_FATIGUE: "Good timing — there's some fatigue about, and today lets it clear.",
    READING_STILL_RECOVERING: (
        "Well timed — your body's still recovering, and rest is exactly what it needs."
    ),
    #: Batch 364: draft for Craig's sign-off (``REST_DAY_NO_DATA_LINE``).
    READING_NOT_ENOUGH_DATA: (
        "Last night's data didn't come through, but nothing about today changes. Enjoy the rest."
    ),
}

HOLIDAY: Final = "Holiday"
HOLIDAY_LINE: Final = "Enjoy the break. The plan picks up when you're home."

#: Batch 336 (CI330-03): a test on a morning that is not a clean Green. Signed off
#: by Craig on 28 Oct (docs/drafts/2026-10-28-batch-336-wording.md).
TEST_DAY: Final = "Test day — fresh or move it"
TEST_DAY_LINE: Final = (
    "A test needs you fresh, and you're not quite there today. Move it to a fresher day "
    "this week if you can; if not, ride it as planned. Don't ride it eased."
)
#: Batch 406: a test on one of his first mornings home after a holiday, on a recovered
#: morning, where "you're not quite there today" would not say why it moves. Draft for
#: Craig's sign-off (docs/drafts/2026-12-07-batch-406-wording.md).
TEST_DAY_RETURN_LINE: Final = (
    "A test needs you fresh, and you're only just back from your holiday. Move it to a "
    "fresher day this week if you can; if not, ride it as planned. Don't ride it eased."
)

#: Batch 339 (HS332-05): an open chest or heart follow-up on a day with no hard ride, which
#: read "Green light. You're recovered." beside the follow-up's card. Draft for Craig's
#: sign-off (docs/drafts/2026-10-29-batch-339-wording.md).
EASY_RIDING_ONLY: Final = "Easy riding only"
EASY_RIDING_ONLY_LINE: Final = (
    "Until you've spoken to your GP or 111 about the chest or heart symptoms you reported, "
    "keep any riding easy and swap strength for gentle mobility."
)
#: Batch 364: an open fever follow-up with no hard ride to ease (draft for Craig's sign-off,
#: docs/drafts/2026-11-02-batch-364-wording.md).
FEVER_EASY_RIDING_ONLY_LINE: Final = (
    "Until you've told me the fever has gone, keep any riding easy and swap strength for "
    "gentle mobility."
)

#: Batch 321.3: two calls that said more than the engine knew. A head cold with normal
#: numbers read "Recovery day · Your body's still recovering"; a morning held at Amber for
#: a missing row read "There's some fatigue about". Drafts for Craig's sign-off
#: (docs/drafts/2026-10-29-batch-321-wording.md).
HEAD_COLD: Final = "Easy riding at most"
HEAD_COLD_LINE: Final = (
    "You've told me you have a head cold. Easy riding at most today, and only if you feel "
    "up to it: nothing hard."
)
NOT_ENOUGH_DATA: Final = "Not enough data"
NOT_ENOUGH_DATA_HARD_LINE: Final = (
    "Last night's data didn't fully come through, so today errs on the careful side: ride "
    "the full session with the hard efforts eased a zone."
)
NOT_ENOUGH_DATA_EASY_LINE: Final = (
    "Last night's data didn't fully come through, so today errs on the careful side. "
    "Today's plan already suits that; keep it comfortable."
)

#: Batch 364 (CI359-01): a morning graded without its night's data now gets a call on
#: every kind of day, not only the two above. Drafts for Craig's sign-off
#: (docs/drafts/2026-11-02-batch-364-wording.md).
NOT_ENOUGH_DATA_RIDE_LINE: Final = (
    "Last night's data didn't fully come through, so today errs on the careful side. Ride "
    "as planned with an easy first 15 minutes; if your heart rate sits higher than usual "
    "or it feels harder than it should, make it shorter and easier."
)
TEST_DAY_NO_DATA_LINE: Final = (
    "Last night's data didn't come through, so I can't tell whether you're fresh enough "
    "for a test. Move it to a morning with data; don't ride it eased."
)
REST_DAY_NO_DATA_LINE: Final = REST_DAY_LINES[READING_NOT_ENOUGH_DATA]

#: Batch 343 (UX333-06): state 16 is a day outside every plan block, so it says no plan
#: is loaded, not that nothing is planned (draft for Craig's sign-off). The key stays.
NO_SESSION_PLANNED: Final = "No plan loaded"
NO_SESSION_PLANNED_LINE: Final = (
    "There's no plan loaded for today. Make your next plan when you're ready."
)

#: Batch 415: the move the app would rather he made, said first. Signed off by Craig on
#: 28 Dec 2026 (docs/drafts/2026-12-28-batch-415-wording.md). ``{ride}`` is "easy ride", or
#: "ride" when what comes forward is not an easy one.
SWAP_RECOMMENDED: Final = "Swap recommended"
SWAP_TODAY_LINE: Final = (
    "Swap today's hard session with {weekday}'s {ride} and you keep both this week."
)
SWAP_OTHERWISE_LINE: Final = "If you'd rather not, {otherwise}."
SWAP_WEEK_LINE: Final = "One for the week: swap {day} hard session with {weekday}'s {ride}."
#: Why today, in the words of the call the move stands in front of, and that call's own
#: thing to do as the second choice.
SWAP_STILL_RECOVERING: Final = "Your body's still recovering."
SWAP_SOME_FATIGUE: Final = "There's some fatigue about."
SWAP_JUST_BACK: Final = "You're only just back from your holiday."
SWAP_AFTER_SYMPTOMS: Final = "Today needs to stay easy."
SWAP_OR_REST: Final = "make today rest or an easy spin"
SWAP_OR_EASIER: Final = "ride the easier version below"
SWAP_OR_PICK: Final = "pick easy Zone 2 or tempo below"
SWAP_OR_SPIN: Final = "ride the easy spin"

NOT_READY: Final = "Not ready yet"
NOT_READY_LINE: Final = "Today's call lands once your overnight data has synced."

# -- the states ---------------------------------------------------------------------------

STATE_GREEN_LIGHT: Final = 1
STATE_HOLD_TARGETS: Final = 2
STATE_LIGHT_WEEK: Final = 3
STATE_AS_PLANNED: Final = 4
STATE_TAKE_THE_EDGE_OFF: Final = 5
STATE_EASY_OR_TEMPO: Final = 6
STATE_LONG_RIDE_SHORTER: Final = 7
STATE_RECOVERY_DAY: Final = 8
STATE_SHORT_AND_EASY: Final = 9
STATE_EASY_DAY: Final = 10
STATE_HEALTH_WARNING: Final = 11
STATE_REST_RECOVERED: Final = 12
STATE_REST_SOME_FATIGUE: Final = 13
STATE_REST_STILL_RECOVERING: Final = 14
STATE_HOLIDAY: Final = 15
STATE_NO_SESSION_PLANNED: Final = 16
STATE_NOT_READY: Final = 17
#: Batch 336: after the numbered draft's 17, so no stored state changes meaning.
STATE_TEST_DAY: Final = 18
#: Batch 339: an open chest or heart follow-up with no hard ride to ease.
STATE_EASY_RIDING_ONLY: Final = 19
#: Batch 321.3.
STATE_HEAD_COLD: Final = 20
STATE_NOT_ENOUGH_DATA: Final = 21
#: Batch 364: a rest day graded without the night's data.
STATE_REST_NOT_ENOUGH_DATA: Final = 22
#: Batch 415: a move for today is on offer, in front of states 5, 6, 8 or 10.
STATE_SWAP_RECOMMENDED: Final = 23

#: The calls a later day's move is not said beside: a health warning, a holiday ("the plan
#: picks up when you're home"), no plan loaded, and no call yet.
_NO_WEEK_MOVE: Final = frozenset(
    {STATE_HEALTH_WARNING, STATE_HOLIDAY, STATE_NO_SESSION_PLANNED, STATE_NOT_READY}
)

_REST_STATES: Final[dict[str, int]] = {
    READING_RECOVERED: STATE_REST_RECOVERED,
    READING_SOME_FATIGUE: STATE_REST_SOME_FATIGUE,
    READING_STILL_RECOVERING: STATE_REST_STILL_RECOVERING,
    READING_NOT_ENOUGH_DATA: STATE_REST_NOT_ENOUGH_DATA,
}

#: The rest-day reasons the morning stores (``restDay.reason``). A planned rest day is
#: Batch 313's: nothing planned inside a week a plan block covers.
REST_HOLIDAY: Final = "holiday"
REST_ALL_SKIPPED: Final = "all_skipped"
REST_PLANNED: Final = "planned_rest"

#: Session statuses that are not a live session today.
_NOT_LIVE: Final = frozenset({"completed", "skipped"})
#: Workout types a morning stored before 30 Sep 2026, which the rule ladder decided, reads
#: as hard (the replay's own list). Kept: stored mornings are never rewritten (Batch 308).
_LADDER_HARD_TYPES: Final = frozenset({"bike_vo2", "bike_sweet_spot", "bike_threshold"})


@dataclass(frozen=True, slots=True)
class TodaysCall:
    """One morning's call: its state, headline, line, reading and look.

    ``week_move`` (Batch 415) is the one sentence added while a later day's session has a
    move on offer. ``move_lines`` is how that morning's plan lines open: the same move, then
    the second choice. They are the plan lines' words, so they are not stored with the call.
    """

    state: int
    key: str
    headline: str
    line: str
    reading: str
    look: str
    week_move: str | None = None
    move_lines: tuple[str, ...] = ()

    @property
    def reading_words(self) -> str:
        return READING_WORDS[self.reading]

    def to_packet(self) -> dict[str, Any]:
        packet = {
            "state": self.state,
            "key": self.key,
            "headline": self.headline,
            "line": self.line,
            "reading": self.reading,
            "readingWords": self.reading_words,
            "look": self.look,
        }
        # Present only while a later day's session has a move on offer.
        if self.week_move is not None:
            packet["weekMove"] = self.week_move
        return packet


@dataclass(frozen=True, slots=True)
class _Move:
    """The move a morning offers (``verdict.swapSuggestion``), as it is said to him."""

    is_today: bool
    day: str
    weekday: str
    ride: str

    @property
    def today_line(self) -> str:
        return SWAP_TODAY_LINE.format(weekday=self.weekday, ride=self.ride)

    @property
    def week_line(self) -> str:
        return SWAP_WEEK_LINE.format(day=self.day, weekday=self.weekday, ride=self.ride)


@dataclass(frozen=True, slots=True)
class _Session:
    action: str
    is_bike: bool
    is_hard: bool


NOT_READY_CALL: Final = TodaysCall(
    state=STATE_NOT_READY,
    key="not_ready",
    headline=NOT_READY,
    line=NOT_READY_LINE,
    reading=READING_WAITING,
    look=LOOK_NEUTRAL,
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _status(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return {"green": "Green", "amber": "Amber", "red": "Red"}.get(value.strip().lower())


def reading_for_status(status: str | None) -> str | None:
    """The chip for a stored colour: Recovered, Some fatigue or Still recovering."""

    normalized = _status(status)
    return _READING_BY_STATUS[normalized] if normalized is not None else None


def rest_reason(packet: Mapping[str, Any], *, in_plan_week: bool | None = None) -> str | None:
    """Why a stored morning is a rest day, or ``None`` (Batch 313's one rule).

    A holiday, a day whose sessions are all skipped, or a day with nothing planned
    inside a week the plan covers. A morning stored with Batch 313's rule records
    ``restDay.insidePlanWeek``; one stored before it is read with the same rule, from
    its own sessions and ``in_plan_week`` (the plan blocks, which the caller reads).
    """

    rest_day = _mapping(packet.get("restDay"))
    if rest_day.get("isRestDay") is True:
        reason = rest_day.get("reason")
        return str(reason) if isinstance(reason, str) else REST_ALL_SKIPPED
    if "insidePlanWeek" in rest_day:
        return None
    planned = packet.get("plannedWorkouts")
    if isinstance(planned, list) and not planned and in_plan_week is True:
        return REST_PLANNED
    return None


def _sessions(packet: Mapping[str, Any], verdict: Mapping[str, Any], status: str) -> list[_Session]:
    """Today's live sessions and what the morning decided for each."""

    graded = _mapping(verdict.get("graded"))
    actions = graded.get("actions")
    if verdict.get("engine") == "graded" and isinstance(actions, list):
        return [
            _Session(
                action=str(item.get("action") or ""),
                is_bike=is_bike_workout_type(item.get("workoutType")),
                is_hard=item.get("isHard") is True,
            )
            for item in actions
            if isinstance(item, Mapping)
        ]
    # A morning the rule ladder decided (before 30 Sep 2026) stored no session actions:
    # read the ladder's own rule for each live session.
    held = _mapping(verdict.get("hrvGradedResponse")).get("tier") == "hold"
    sessions: list[_Session] = []
    planned = packet.get("plannedWorkouts")
    for item in planned if isinstance(planned, list) else []:
        if not isinstance(item, Mapping) or item.get("status") in _NOT_LIVE:
            continue
        workout_type = item.get("workoutType")
        is_bike = is_bike_workout_type(workout_type)
        is_hard = is_bike and str(workout_type or "").lower() in _LADDER_HARD_TYPES
        if not is_bike:
            action = "as_planned"
        elif status == "Red":
            action = "recovery" if is_hard else "shortened_zone2"
        elif status == "Amber":
            action = "ease_hard" if is_hard else "as_planned"
        elif held and is_hard:
            action = "move_or_hold"
        else:
            action = "as_planned"
        sessions.append(_Session(action=action, is_bike=is_bike, is_hard=is_hard))
    return sessions


def _tired_cause(verdict: Mapping[str, Any]) -> str:
    """Sleep or how he feels: what made a tired morning tired (Batch 306's flag).

    Stored since Batch 313 (``references.tiredBy``). Before that the domains decide; when
    both are marked the sleep wording leads (313, open at its start: settled as
    recommended).
    """

    graded = _mapping(verdict.get("graded"))
    stored = _mapping(graded.get("references")).get("tiredBy")
    if stored in ("sleep", "feel"):
        return str(stored)
    ratings = {
        str(item.get("domain")): item.get("rating")
        for item in graded.get("domains") or []
        if isinstance(item, Mapping)
    }
    if ratings.get("subjective") == "marked" and ratings.get("sleep") != "marked":
        return "feel"
    return "sleep"


def _call(state: int, key: str, headline: str, line: str, reading: str, look: str) -> TodaysCall:
    return TodaysCall(
        state=state, key=key, headline=headline, line=line, reading=reading, look=look
    )


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _move(packet: Mapping[str, Any]) -> _Move | None:
    """The move this morning offers, or ``None`` (Batch 415)."""

    swap = _mapping(_mapping(packet.get("verdict")).get("swapSuggestion"))
    weekday = swap.get("moveToWeekday")
    if not swap.get("hardWorkoutId") or not isinstance(weekday, str) or not weekday:
        return None
    subject, hard = _day(packet.get("subjectDate")), _day(swap.get("hardDate"))
    tomorrow = subject is not None and hard == subject + timedelta(days=1)
    return _Move(
        # A move stored without its day (before Batch 182) was always today's.
        is_today=hard is None or hard == subject,
        day="tomorrow's" if tomorrow or hard is None else f"{hard.strftime('%A')}'s",
        weekday=weekday,
        ride="easy ride" if swap.get("bringForwardIsEasy") is True else "ride",
    )


def _or_swap(call: TodaysCall, move: _Move | None, *, why: str, otherwise: str) -> TodaysCall:
    """``call``, or on a morning with a move for today, that move first (Batch 415).

    ``why`` and ``otherwise`` are the call's own reason and its own thing to do, which
    becomes the second choice. The reading and the look stay the call's.
    """

    if move is None or not move.is_today:
        return call
    second = SWAP_OTHERWISE_LINE.format(otherwise=otherwise)
    return replace(
        call,
        state=STATE_SWAP_RECOMMENDED,
        key="swap_recommended",
        headline=SWAP_RECOMMENDED,
        line=f"{why} {move.today_line} {second}",
        move_lines=(move.today_line, second),
    )


def todays_call(
    packet: Any, *, in_plan_week: bool | None = None, move_on_offer: bool = True
) -> TodaysCall:
    """The call for one stored morning (313.3). Pure and deterministic.

    ``move_on_offer`` (Batch 415): ``False`` gives the call the morning would have had
    without the move it suggests, for a move he has taken, or can no longer take.
    """

    packet = _mapping(packet)
    move = _move(packet) if move_on_offer else None
    call = _pick_call(packet, in_plan_week=in_plan_week, move=move)
    if move is None or call.state == STATE_SWAP_RECOMMENDED:
        return call
    if move.is_today:
        # The call keeps its own words; the plan lines still open with the move.
        return replace(call, move_lines=(move.today_line,))
    if call.state in _NO_WEEK_MOVE:
        return call
    return replace(call, week_move=move.week_line, move_lines=(move.week_line,))


def _pick_call(
    packet: Mapping[str, Any], *, in_plan_week: bool | None, move: _Move | None
) -> TodaysCall:
    """The state the morning is in, and its words.

    The order is the draft's: a health warning first, on any day; then a holiday or a
    rest day; then a day with nothing planned; then the session actions, the most
    consequential first (recovery spin, shorter Zone 2, pick Zone 2 or tempo, ease the
    hard work, offer shorter, move or hold, hold the targets, as planned).
    """

    verdict = _mapping(packet.get("verdict"))
    status = _status(verdict.get("status"))
    if status is None:
        return NOT_READY_CALL
    graded = _mapping(verdict.get("graded"))
    # Batch 321.3: an Amber held only for a missing row is not fatigue. Batch 364: on any
    # kind of day, since a morning without its night's data is now graded on every one.
    no_data = status == "Amber" and graded.get("missingDataFloorApplied") is True
    reading = READING_NOT_ENOUGH_DATA if no_data else _READING_BY_STATUS[status]

    acute = _mapping(verdict.get("acutePhysiology"))
    if acute.get("requiresTrainingRest") is True:
        return _call(
            STATE_HEALTH_WARNING,
            "no_training",
            NO_TRAINING,
            NO_TRAINING_LINE,
            reading,
            LOOK_WARNING,
        )
    if acute.get("requiresBikeRest") is True:
        return _call(
            STATE_HEALTH_WARNING,
            "off_the_bike",
            OFF_THE_BIKE,
            OFF_THE_BIKE_LINE,
            reading,
            LOOK_WARNING,
        )

    # Batch 339 (HS332-05): while a chest or heart follow-up is open, a day with no hard
    # ride to ease reads this, whatever is planned; a hard ride's easy spin keeps Easy day.
    # Batch 364: and while a fever follow-up is open.
    graded_easing = graded.get("easing")
    if graded_easing in ("chest_follow_up", "fever_follow_up") and not any(
        session.action == "recovery" and session.is_hard
        for session in _sessions(packet, verdict, status)
    ):
        return _call(
            STATE_EASY_RIDING_ONLY,
            "easy_riding_only",
            EASY_RIDING_ONLY,
            EASY_RIDING_ONLY_LINE
            if graded_easing == "chest_follow_up"
            else FEVER_EASY_RIDING_ONLY_LINE,
            reading,
            LOOK_RECOVER,
        )

    rest = rest_reason(packet, in_plan_week=in_plan_week)
    if rest == REST_HOLIDAY:
        return _call(STATE_HOLIDAY, "holiday", HOLIDAY, HOLIDAY_LINE, reading, LOOK_RECOVER)
    if rest is not None:
        return _call(
            _REST_STATES[reading],
            "rest_day",
            REST_DAY,
            REST_DAY_LINES[reading],
            reading,
            LOOK_RECOVER,
        )

    planned = packet.get("plannedWorkouts")
    if not (isinstance(planned, list) and planned):
        # Nothing planned and not a rest day: outside every plan week (state 16).
        return _call(
            STATE_NO_SESSION_PLANNED,
            "no_session_planned",
            NO_SESSION_PLANNED,
            NO_SESSION_PLANNED_LINE,
            reading,
            LOOK_NEUTRAL,
        )
    # A session already ridden or skipped has no action; the colour's own call stands.
    sessions = _sessions(packet, verdict, status)
    actions = {session.action for session in sessions}
    # Batch 406: a recovered morning that is one of his first mornings home after a holiday,
    # where the engine eases a hard ride or moves a test because of it.
    back = status == "Green" and return_day(packet) is not None

    if status == "Red":
        # Batch 321.3: a head cold sets a Red floor whatever his numbers say; the call
        # says why, rather than that his body is still recovering.
        if _mapping(acute.get("symptoms")).get("floor") == "easy_riding_only":
            return _call(
                STATE_HEAD_COLD,
                "head_cold",
                HEAD_COLD,
                HEAD_COLD_LINE,
                reading,
                LOOK_RECOVER,
            )
        if any(session.action == "recovery" and session.is_hard for session in sessions):
            return _or_swap(
                _call(
                    STATE_RECOVERY_DAY,
                    "recovery_day",
                    RECOVERY_DAY,
                    RECOVERY_DAY_LINE,
                    reading,
                    LOOK_RECOVER,
                ),
                move,
                why=SWAP_STILL_RECOVERING,
                otherwise=SWAP_OR_REST,
            )
        if "shortened_zone2" in actions:
            return _call(
                STATE_SHORT_AND_EASY,
                "short_and_easy",
                SHORT_AND_EASY,
                SHORT_AND_EASY_LINE,
                reading,
                LOOK_RECOVER,
            )
        return _call(
            STATE_AS_PLANNED,
            "as_planned_still_recovering",
            AS_PLANNED,
            AS_PLANNED_STILL_RECOVERING_LINE,
            reading,
            LOOK_GO,
        )
    # Batch 321.3: an Amber held only for a missing row is not fatigue.
    if no_data and actions <= {"ease_hard", "as_planned"}:
        if "ease_hard" in actions:
            line = NOT_ENOUGH_DATA_HARD_LINE
        elif any(session.is_bike for session in sessions):
            # Batch 364: Zone 2 as planned, with an easy start (CI359-01).
            line = NOT_ENOUGH_DATA_RIDE_LINE
        else:
            line = NOT_ENOUGH_DATA_EASY_LINE
        return _call(
            STATE_NOT_ENOUGH_DATA,
            "not_enough_data",
            NOT_ENOUGH_DATA,
            line,
            READING_NOT_ENOUGH_DATA,
            LOOK_ADJUST,
        )
    if "recovery" in actions:
        # Below Red only what follows a symptom (Batch 303) makes a hard session an
        # easy spin: an easy day back after a fever, or an unanswered chest question.
        return _or_swap(
            _call(STATE_EASY_DAY, "easy_day", EASY_DAY, EASY_DAY_LINE, reading, LOOK_RECOVER),
            move,
            why=SWAP_AFTER_SYMPTOMS,
            otherwise=SWAP_OR_SPIN,
        )
    # Batch 336: a test is moved or ridden as planned, before any other session's call.
    if "move_test" in actions:
        return _call(
            STATE_TEST_DAY,
            "test_day",
            TEST_DAY,
            TEST_DAY_NO_DATA_LINE if no_data else TEST_DAY_RETURN_LINE if back else TEST_DAY_LINE,
            reading,
            LOOK_ADJUST,
        )
    if "pick_zone2_or_tempo" in actions:
        cause = _FEEL_CAUSE if _tired_cause(verdict) == "feel" else _SLEEP_CAUSE
        return _or_swap(
            _call(
                STATE_EASY_OR_TEMPO,
                "easy_or_tempo",
                EASY_OR_TEMPO,
                EASY_OR_TEMPO_LINE.format(cause=cause),
                reading,
                LOOK_ADJUST,
            ),
            move,
            why=f"{cause}.",
            otherwise=SWAP_OR_PICK,
        )
    if "ease_hard" in actions:
        # Batch 406: a recovered morning eases a hard ride only on one of his first mornings
        # home after a holiday, so its line names that rather than fatigue.
        return _or_swap(
            _call(
                STATE_TAKE_THE_EDGE_OFF,
                "take_the_edge_off",
                TAKE_THE_EDGE_OFF,
                TAKE_THE_EDGE_OFF_RETURN_LINE if back else TAKE_THE_EDGE_OFF_LINE,
                reading,
                LOOK_ADJUST,
            ),
            move,
            why=SWAP_JUST_BACK if back else SWAP_SOME_FATIGUE,
            otherwise=SWAP_OR_EASIER,
        )
    if "offer_shorter" in actions:
        cause = _FEEL_CAUSE if _tired_cause(verdict) == "feel" else _SLEEP_CAUSE
        return _call(
            STATE_LONG_RIDE_SHORTER,
            "long_ride_shorter",
            LONG_RIDE_SHORTER,
            LONG_RIDE_SHORTER_LINE.format(cause=cause),
            reading,
            LOOK_ADJUST,
        )
    if "move_or_hold" in actions:
        return _call(
            STATE_HOLD_TARGETS,
            "hold_targets",
            HOLD_TARGETS,
            HOLD_TARGETS_HARD_LINE,
            reading,
            LOOK_GO,
        )
    if "hold_targets" in actions:
        week = _mapping(graded.get("references")).get("lightWeek")
        return _call(
            STATE_LIGHT_WEEK,
            "light_week",
            LIGHT_WEEK,
            LIGHT_WEEK_LINE.format(week=week if isinstance(week, str) and week else "recovery"),
            reading,
            LOOK_GO,
        )
    if verdict.get("held") is True or (
        status == "Green" and _mapping(verdict.get("hrvGradedResponse")).get("tier") == "hold"
    ):
        return _call(
            STATE_HOLD_TARGETS,
            "hold_targets",
            HOLD_TARGETS,
            HOLD_TARGETS_EASY_LINE,
            reading,
            LOOK_GO,
        )
    if status == "Amber":
        return _call(STATE_AS_PLANNED, "as_planned", AS_PLANNED, AS_PLANNED_LINE, reading, LOOK_GO)
    line = GREEN_LIGHT_LINE
    if any(session.is_bike and session.is_hard for session in sessions):
        line = f"{line} {GREEN_LIGHT_HARD_ADD}"
    elif any(session.is_bike for session in sessions):
        line = f"{line} {GREEN_LIGHT_EASY_ADD}"
    return _call(STATE_GREEN_LIGHT, "green_light", GREEN_LIGHT, line, reading, LOOK_GO)


def lines_with_move(lines: Sequence[str], call: TodaysCall, *, instead: Sequence[str]) -> list[str]:
    """The day's plan lines, opening with the move the morning offers (Batch 415).

    The brief is told them and Home lists them under the ride. The move used to come first
    and the ride's own change after it, as one more order. ``instead`` names the lines that
    say, as an order, what "If you'd rather not…" now says as the second choice; they go on
    a morning whose call is the move.
    """

    dropped = frozenset(instead) if call.state == STATE_SWAP_RECOMMENDED else frozenset()
    return [*call.move_lines, *(line for line in lines if line not in dropped)]


def lines_beside_move(lines: Sequence[str], call: TodaysCall) -> list[str]:
    """The lines for the box over the ride's own button, while the move is open (Batch 415).

    That button approves the easier ride. The move has its own card and its own button, so
    its sentence in this box would read as what the button does.
    """

    move = call.move_lines[:1]
    return [line for line in lines if line not in move]


def lines_without_move(
    lines: Sequence[str], call: TodaysCall, *, orders: Mapping[str, str]
) -> list[str]:
    """The same lines once the move can no longer be taken (Batch 415).

    What was the second choice is the day's order again: ``orders`` gives, for each
    ``otherwise`` that stood in for one, the plan line that says it.
    """

    kept = [line for line in lines if line not in call.move_lines]
    said = " ".join(call.move_lines)
    order = next((line for otherwise, line in orders.items() if otherwise in said), None)
    return [order, *kept] if order is not None and order not in kept else kept


def stored_call(packet: Any, *, in_plan_week: bool | None = None) -> TodaysCall:
    """The call a morning stored, or the same rule read from its stored fields.

    A morning stored without its call is one from before 5 Oct 2026, read as it would have
    been then: no call led with a move before Batch 415.
    """

    stored = _mapping(_mapping(packet).get("todaysCall"))
    if isinstance(stored.get("state"), int) and isinstance(stored.get("headline"), str):
        reading = str(stored.get("reading") or "")
        if reading in READING_WORDS:
            return TodaysCall(
                state=int(stored["state"]),
                key=str(stored.get("key") or ""),
                headline=str(stored["headline"]),
                line=str(stored.get("line") or ""),
                reading=reading,
                look=str(stored.get("look") or LOOK_NEUTRAL),
                week_move=(
                    str(stored["weekMove"]) if isinstance(stored.get("weekMove"), str) else None
                ),
            )
    return todays_call(packet, in_plan_week=in_plan_week, move_on_offer=False)


def call_without_move(packet: Any, call: Mapping[str, Any]) -> dict[str, Any]:
    """The stored ``call`` once the move it suggests can no longer be taken (Batch 415).

    A call that led with the move reads as it would have without one; any other call loses
    the sentence about a later day's move. Batch 416: Home and the coach share the rule.
    """

    if call.get("state") == STATE_SWAP_RECOMMENDED:
        return todays_call(packet, move_on_offer=False).to_packet()
    return {key: value for key, value in call.items() if key != "weekMove"}


def needs_plan_week(packet: Any) -> bool:
    """Whether reading a stored morning's call needs the plan blocks (Batch 313).

    Only a morning stored before the batch, with nothing planned, no stored call and
    no rest flag, needs to know whether a plan week covered it.
    """

    packet = _mapping(packet)
    if isinstance(_mapping(packet.get("todaysCall")).get("state"), int):
        return False
    rest_day = _mapping(packet.get("restDay"))
    if rest_day.get("isRestDay") is True or "insidePlanWeek" in rest_day:
        return False
    planned = packet.get("plannedWorkouts")
    return isinstance(planned, list) and not planned


def calendar_day(
    verdict: str | None,
    rest_day: Any,
    planned_count: int | None,
    *,
    in_plan_week: bool | None = None,
) -> dict[str, Any] | None:
    """One stored morning as the sleep calendar shows it: its reading, and rest or not.

    The calendar reads the colour column and two small parts of the packet, never the
    whole packet (``batch-verify``'s JSONB rule); the rest-day rule is the call's own.
    """

    reading = reading_for_status(verdict)
    if reading is None:
        return None
    planned: list[Any] | None = [{}] * planned_count if planned_count is not None else None
    packet = {"restDay": dict(_mapping(rest_day)), "plannedWorkouts": planned}
    return {
        "reading": reading,
        "restDay": rest_reason(packet, in_plan_week=in_plan_week) is not None,
    }
