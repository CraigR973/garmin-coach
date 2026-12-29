"""Batch 415: when the app would rather he moved a session, it says so first.

* Today's call leads with a move for today ("Swap recommended"), with what the call would
  otherwise have said to do as the second choice. A later day's move adds one sentence.
* The day's plan lines open with the same move, and read as they would without one once it
  can no longer be taken.
* The week's box holds only the move the morning offers, says it has not happened yet, and
  never says a session is missing from a week that has another of its kind.

The words were signed off by Craig on 28 Dec 2026
(``docs/drafts/2026-12-28-batch-415-wording.md``). Every morning here is invented.
"""

from __future__ import annotations

import re
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from src.models.coaching import PlannedWorkout
from src.services.coach_policy import internal_vocabulary_hits, statistics_wording_leaks
from src.services.daily_loop_envelope import _serialize_analysis
from src.services.morning_verdict import (
    EASY_RIDING_PLAN_LINE,
    RED_SUBSTITUTE_PLAN_LINE,
    RED_VO2_PLAN_LINE,
    SECOND_CHOICE_ORDERS,
    SECOND_CHOICE_PLAN_LINES,
)
from src.services.move_offer import MoveOffer
from src.services.todays_call import (
    LOOK_ADJUST,
    LOOK_RECOVER,
    STATE_SWAP_RECOMMENDED,
    TodaysCall,
    lines_with_move,
    lines_without_move,
    stored_call,
    todays_call,
)
from src.services.weekly_mix import (
    MIX_VO2,
    MixSession,
    build_move,
    mix_for_verdict,
)
from src.services.weekly_restructure import SwapSuggestion
from tests.test_batch_313_todays_call import LONG, VO2, Z2, _analysis, _packet, names_a_colour

REPO = Path(__file__).resolve().parents[3]
DRAFT = REPO / "docs" / "drafts" / "2026-12-28-batch-415-wording.md"

MON = date(2032, 6, 7)
TUE = date(2032, 6, 8)
WED = date(2032, 6, 9)
THU = date(2032, 6, 10)
SAT = date(2032, 6, 12)

SWAP = "Swap today's hard session with Saturday's easy ride and you keep both this week."


def _with_move(
    packet: dict[str, Any], *, on: date | None = TUE, to: date = SAT, easy: bool = True
) -> dict[str, Any]:
    """The packet of an invented Tuesday that offers to move the session planned ``on``."""
    packet["subjectDate"] = TUE.isoformat()
    packet["verdict"]["swapSuggestion"] = {
        "hardWorkoutId": str(uuid.uuid4()),
        "hardTitle": "VO2 5 x 4",
        **({"hardDate": on.isoformat(), "hardWeekday": on.strftime("%A")} if on else {}),
        "moveToDate": to.isoformat(),
        "moveToWeekday": to.strftime("%A"),
        "bringForwardWorkoutId": str(uuid.uuid4()),
        "bringForwardTitle": "Easy Zone 2",
        "bringForwardIsEasy": easy,
    }
    return packet


def _just_back() -> dict[str, Any]:
    packet = _packet("Green", (VO2, "ease_hard"))
    packet["verdict"]["graded"]["references"].update(holidayReturnDay=2, easedReturn=True)
    return packet


#: Every call a move can stand in front of: the morning, its own key, why, and otherwise.
IN_FRONT: dict[str, tuple[dict[str, Any], str, str, str, str]] = {
    "still recovering": (
        _packet("Red", (VO2, "recovery")),
        "recovery_day",
        "Your body's still recovering.",
        "make today rest or an easy spin",
        LOOK_RECOVER,
    ),
    "some fatigue": (
        _packet("Amber", (VO2, "ease_hard"), (Z2, "as_planned")),
        "take_the_edge_off",
        "There's some fatigue about.",
        "ride the easier version below",
        LOOK_ADJUST,
    ),
    "just home from a holiday": (
        _just_back(),
        "take_the_edge_off",
        "You're only just back from your holiday.",
        "ride the easier version below",
        LOOK_ADJUST,
    ),
    "a poor night": (
        _packet("Amber", (VO2, "pick_zone2_or_tempo"), tired_by="sleep"),
        "easy_or_tempo",
        "Sleep let you down last night.",
        "pick easy Zone 2 or tempo below",
        LOOK_ADJUST,
    ),
    "feeling flat": (
        _packet("Amber", (VO2, "pick_zone2_or_tempo"), tired_by="feel"),
        "easy_or_tempo",
        "You're feeling flat this morning.",
        "pick easy Zone 2 or tempo below",
        LOOK_ADJUST,
    ),
    "after symptoms": (
        _packet("Amber", (VO2, "recovery"), floor="hard_work_to_easy"),
        "easy_day",
        "Today needs to stay easy.",
        "ride the easy spin",
        LOOK_RECOVER,
    ),
}


# -- today's call --------------------------------------------------------------------------


@pytest.mark.parametrize("name", IN_FRONT, ids=str)
def test_a_move_for_today_is_said_first_with_the_days_own_reason(name: str) -> None:
    packet, key, why, otherwise, look = IN_FRONT[name]
    plain = todays_call(packet)
    assert plain.key == key and plain.week_move is None and plain.move_lines == ()

    call = todays_call(_with_move({**packet, "verdict": dict(packet["verdict"])}))
    assert (call.state, call.key) == (STATE_SWAP_RECOMMENDED, "swap_recommended")
    assert call.headline == "Swap recommended"
    assert call.line == f"{why} {SWAP} If you'd rather not, {otherwise}."
    # How he is today does not change because a move is on offer.
    assert (call.reading, call.look) == (plain.reading, plain.look) and call.look == look
    assert call.move_lines == (SWAP, f"If you'd rather not, {otherwise}.")
    assert call.week_move is None


@pytest.mark.parametrize("name", IN_FRONT, ids=str)
def test_once_the_move_has_gone_the_call_is_the_mornings_own(name: str) -> None:
    packet, *_ = IN_FRONT[name]
    offered = _with_move({**packet, "verdict": dict(packet["verdict"])})
    assert todays_call(offered, move_on_offer=False) == todays_call(packet)


def test_a_ride_that_is_not_easy_is_not_called_easy() -> None:
    call = todays_call(_with_move(_packet("Red", (VO2, "recovery")), easy=False))
    assert "Swap today's hard session with Saturday's ride and you keep both" in call.line
    assert "easy ride" not in call.line


def test_a_move_stored_without_its_day_is_todays() -> None:
    call = todays_call(_with_move(_packet("Red", (VO2, "recovery")), on=None))
    assert call.headline == "Swap recommended"


def _no_data() -> dict[str, Any]:
    packet = _packet("Amber", (VO2, "ease_hard"))
    packet["verdict"]["graded"]["missingDataFloorApplied"] = True
    return packet


@pytest.mark.parametrize(
    "packet",
    [
        _packet("Amber", (VO2, "hold_targets"), light_week="consolidation"),
        _packet("Green", (VO2, "move_or_hold"), held=True),
        _packet("Amber", (VO2, "move_test")),
        _packet("Amber", (LONG, "offer_shorter"), tired_by="sleep"),
        _packet("Red", (VO2, "no_training"), acute={"requiresTrainingRest": True}),
        _packet("Amber", (VO2, "off_the_bike"), acute={"requiresBikeRest": True}),
        _packet("Red", (VO2, "recovery"), acute={"symptoms": {"floor": "easy_riding_only"}}),
        _no_data(),
    ],
    ids=[
        "light week",
        "one reading off",
        "a test",
        "a long ride",
        "no training",
        "off the bike",
        "a head cold",
        "a night with no data",
    ],
)
def test_a_call_with_an_instruction_of_its_own_keeps_its_words(packet: dict[str, Any]) -> None:
    """No words were signed off for these with a move in front, and a caution comes first.

    The move is still the first of the plan lines, and still on its button."""
    plain = todays_call(packet)
    call = todays_call(_with_move({**packet, "verdict": dict(packet["verdict"])}))
    assert (call.key, call.headline, call.line) == (plain.key, plain.headline, plain.line)
    assert call.week_move is None
    assert call.move_lines == (SWAP,)


# -- a later day's move --------------------------------------------------------------------


def _rest_day(status: str = "Red") -> dict[str, Any]:
    return _packet(
        status, rest={"isRestDay": True, "reason": "planned_rest", "insidePlanWeek": True}
    )


@pytest.mark.parametrize("packet", [_rest_day(), _packet("Amber", (Z2, "as_planned"))])
@pytest.mark.parametrize(
    ("on", "day"), [(WED, "tomorrow's"), (THU, "Thursday's")], ids=["tomorrow", "Thursday"]
)
def test_a_later_days_move_adds_one_sentence_and_keeps_the_headline(
    packet: dict[str, Any], on: date, day: str
) -> None:
    plain = todays_call(packet)
    call = todays_call(_with_move({**packet, "verdict": dict(packet["verdict"])}, on=on))
    assert (call.state, call.headline, call.line) == (plain.state, plain.headline, plain.line)
    sentence = f"One for the week: swap {day} hard session with Saturday's easy ride."
    assert call.week_move == sentence and call.move_lines == (sentence,)
    assert call.to_packet()["weekMove"] == sentence


@pytest.mark.parametrize(
    "packet",
    [
        _packet("Red", (VO2, "no_training"), acute={"requiresTrainingRest": True}),
        _packet("Amber", rest={"isRestDay": True, "reason": "holiday", "insidePlanWeek": True}),
        _packet("Amber", rest={"isRestDay": False, "reason": None, "insidePlanWeek": False}),
        _packet(None),
    ],
    ids=["health warning", "holiday", "no plan loaded", "no data yet"],
)
def test_a_later_days_move_is_not_said_on_these_mornings(packet: dict[str, Any]) -> None:
    call = todays_call(_with_move(packet, on=WED))
    assert call.week_move is None and "weekMove" not in call.to_packet()


def test_a_morning_with_no_move_stores_the_same_call_as_before() -> None:
    packet = todays_call(_packet("Red", (VO2, "recovery"))).to_packet()
    assert set(packet) == {
        "state",
        "key",
        "headline",
        "line",
        "reading",
        "readingWords",
        "look",
    }


# -- read back, on Home and in old mornings ------------------------------------------------


@pytest.mark.parametrize("on", [TUE, WED], ids=["today", "tomorrow"])
def test_the_stored_call_is_served_word_for_word(on: date) -> None:
    packet = _with_move(_packet("Red", (VO2, "recovery")) if on == TUE else _rest_day(), on=on)
    packet["todaysCall"] = todays_call(packet).to_packet()
    assert stored_call(packet).to_packet() == packet["todaysCall"]
    served = _serialize_analysis(_analysis(packet))
    assert served is not None and served.todaysCall == packet["todaysCall"]


def test_a_morning_stored_before_the_calls_keeps_the_words_it_had() -> None:
    """Its call is worked out when it is read, and no call led with a move then."""
    call = stored_call(_with_move(_packet("Red", (VO2, "recovery"))))
    assert (call.headline, call.week_move) == ("Recovery day", None)


# -- the day's plan lines ------------------------------------------------------------------


def _lines(name: str, lines: list[str], **move: Any) -> tuple[list[str], TodaysCall]:
    packet, *_ = IN_FRONT[name]
    call = todays_call(_with_move({**packet, "verdict": dict(packet["verdict"])}, **move))
    return lines_with_move(lines, call, instead=SECOND_CHOICE_PLAN_LINES), call


@pytest.mark.parametrize(
    ("name", "order"),
    [
        ("still recovering", RED_SUBSTITUTE_PLAN_LINE),
        ("after symptoms", EASY_RIDING_PLAN_LINE),
    ],
)
def test_the_second_choice_is_not_also_given_as_an_order(name: str, order: str) -> None:
    other = "Keep today's stretching as planned."
    lines, call = _lines(name, [order, other])
    assert lines == [*call.move_lines, other]
    # The move gone, the order is the day's again, in its place.
    assert lines_without_move(lines, call, orders=SECOND_CHOICE_ORDERS) == [order, other]


def test_both_orders_of_a_vo2_morning_go_and_one_comes_back() -> None:
    lines, call = _lines("still recovering", [RED_SUBSTITUTE_PLAN_LINE, RED_VO2_PLAN_LINE])
    assert lines == list(call.move_lines)
    assert lines_without_move(lines, call, orders=SECOND_CHOICE_ORDERS) == [
        RED_SUBSTITUTE_PLAN_LINE
    ]


def test_the_easier_rides_own_line_stays_beside_the_move() -> None:
    eased = "VO2 5 x 4: ride it in full, with the hard parts a zone easier."
    lines, call = _lines("some fatigue", [eased])
    assert lines == [
        SWAP,
        "If you'd rather not, ride the easier version below.",
        eased,
    ]
    assert lines_without_move(lines, call, orders=SECOND_CHOICE_ORDERS) == [eased]


def test_a_later_days_move_opens_the_plan_lines_and_drops_nothing() -> None:
    call = todays_call(_with_move(_rest_day(), on=WED))
    lines = lines_with_move([RED_SUBSTITUTE_PLAN_LINE], call, instead=SECOND_CHOICE_PLAN_LINES)
    assert lines == [
        "One for the week: swap tomorrow's hard session with Saturday's easy ride.",
        RED_SUBSTITUTE_PLAN_LINE,
    ]
    assert lines_without_move(lines, call, orders=SECOND_CHOICE_ORDERS) == [
        RED_SUBSTITUTE_PLAN_LINE
    ]


def test_a_morning_with_no_move_keeps_every_line_in_order() -> None:
    lines = [RED_SUBSTITUTE_PLAN_LINE, RED_VO2_PLAN_LINE]
    call = todays_call(_packet("Red", (VO2, "recovery")))
    assert lines_with_move(lines, call, instead=SECOND_CHOICE_PLAN_LINES) == lines
    assert lines_without_move(lines, call, orders=SECOND_CHOICE_ORDERS) == lines


# -- the week's box ------------------------------------------------------------------------

NOT_THIS_WEEK = (
    "No VO2 session this week. That's the right call while you're recovering, not a gap to make up."
)


def _workout(
    day: date, workout_type: str, title: str = "Easy Zone 2", *, test: bool = False
) -> PlannedWorkout:
    return PlannedWorkout(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        workout_date=day,
        version=1,
        title=title,
        workout_type=workout_type,
        status="planned",
        is_active=True,
        planned_duration_min=60,
        structured_workout={"format": "bike", **({"test": "ramp"} if test else {})},
        source="test",
    )


def _offer(hard: PlannedWorkout, easy: PlannedWorkout) -> MoveOffer:
    return MoveOffer(
        hard=hard,
        hard_date=hard.workout_date,
        brought_forward=easy,
        move_to_date=easy.workout_date,
    )


def test_the_box_asks_about_a_move_that_has_not_happened() -> None:
    hard = _workout(TUE, "bike_vo2", "VO2 5 x 4")
    move = build_move(_offer(hard, _workout(SAT, "bike_endurance")), week_start=MON)
    assert move is not None
    assert move.to_packet() == {
        "bucket": "vo2",
        "label": "VO2",
        "workoutId": str(hard.id),
        "moveToDate": "2032-06-12",
        "moveToWeekday": "Saturday",
        "message": (
            "Not moved yet: your VO2 session is still on Tuesday. Swap it with Saturday's easy "
            "ride and you keep both this week."
        ),
    }
    tempo = build_move(_offer(hard, _workout(SAT, "bike_tempo")), week_start=MON)
    assert tempo is not None and "with Saturday's ride and you keep" in tempo.message


@pytest.mark.parametrize(
    ("hard", "why"),
    [
        (_workout(TUE, "bike_endurance"), "not one of the week's hard sessions"),
        (_workout(TUE, "bike_vo2", "Ramp test", test=True), "a test is not a VO2 session"),
        (_workout(date(2032, 6, 15), "bike_vo2"), "next week's"),
    ],
    ids=["easy", "a test", "next week"],
)
def test_the_box_has_no_move_for(hard: PlannedWorkout, why: str) -> None:
    offer = _offer(hard, _workout(SAT, "bike_endurance"))
    assert build_move(offer, week_start=MON) is None, why
    assert build_move(None, week_start=MON) is None


def _dropped(*others: MixSession, swap: SwapSuggestion | None = None) -> Any:
    """An invented Tuesday whose VO2 session the morning turns into an easy spin."""
    today = MixSession(workout_date=TUE, workout_type="bike_vo2", completed=False, workout_id="t")
    return mix_for_verdict(
        [today, *others],
        subject_date=TUE,
        verdict_status="Red",
        swap=swap,
        session_actions={"t": "recovery"},
    )


def test_a_week_with_another_of_its_kind_is_never_said_to_have_none() -> None:
    alone = _dropped()
    assert alone.shortfall is not None and alone.shortfall.message == NOT_THIS_WEEK

    done = _dropped(MixSession(workout_date=MON, workout_type="bike_vo2", completed=True))
    to_come = _dropped(MixSession(workout_date=THU, workout_type="bike_vo2", completed=False))
    for mix in (done, to_come):
        assert mix.shortfall is None
        # The count still shows that one is missing.
        vo2 = mix.bucket(MIX_VO2)
        assert vo2 is not None and vo2.target == 2


def test_the_morning_offers_a_free_day_or_the_box_names_none() -> None:
    """The box searched for a day itself, so it named moves the morning had withheld."""
    saturday = MixSession(workout_date=SAT, workout_type="bike_endurance", completed=False)
    withheld = _dropped(saturday)
    assert withheld.shortfall is not None and withheld.shortfall.message == NOT_THIS_WEEK

    offered = _dropped(
        saturday,
        swap=SwapSuggestion(
            subject_date=TUE,
            hard_workout_id=uuid.uuid4(),
            hard_title="VO2 5 x 4",
            hard_category="vo2",
            move_to_date=SAT,
            bring_forward_workout_id=uuid.uuid4(),
            bring_forward_title="Easy Zone 2",
            bring_forward_category="endurance",
        ),
    )
    assert offered.shortfall is not None
    assert offered.shortfall.message == (
        "Not moved yet: your VO2 session is still on Tuesday. Swap it with Saturday's easy ride "
        "and you keep both this week."
    )


# -- the words -----------------------------------------------------------------------------


def _said() -> list[str]:
    calls = [
        todays_call(_with_move({**packet, "verdict": dict(packet["verdict"])}))
        for packet, *_ in IN_FRONT.values()
    ]
    later = todays_call(_with_move(_rest_day(), on=WED))
    hard = _workout(TUE, "bike_vo2")
    move = build_move(_offer(hard, _workout(SAT, "bike_endurance")), week_start=MON)
    assert move is not None and later.week_move is not None
    return [
        *(call.headline for call in calls),
        *(call.line for call in calls),
        later.week_move,
        move.message,
        NOT_THIS_WEEK,
        "This morning's readings rule out riding today.",
    ]


def test_every_new_line_is_in_the_signed_off_draft() -> None:
    draft = " ".join(re.sub(r"\n>", " ", DRAFT.read_text(encoding="utf-8")).split())
    for said in _said():
        for sentence in re.split(r"(?<=[.!?])\s+", said):
            assert sentence in draft, sentence


def test_no_new_line_names_a_colour_or_an_app_word() -> None:
    for said in _said():
        assert not names_a_colour(said), said
        assert internal_vocabulary_hits(said) == (), said
        assert statistics_wording_leaks(said) == (), said
        assert re.search(r"\b(?:floors?|signals?|readiness|verdict)\b", said) is None, said
