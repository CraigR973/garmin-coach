"""Batch 421 — a ride read says what he did with the morning's call, and when a dip began.

A read told him he had ridden the shorter ride the morning offered when he had ridden the
planned one, and put a dip in his HRV down to something that came after it had begun. The
app knew both. It now says both to the model in words, and the finished read loses a claim
that goes against them.

Every date, name and figure here is invented.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.services.post_workout_analysis import PROMPT_VERSION, PostWorkoutAnalysisService
from src.services.read_fact_check import check_read_facts
from src.services.ride_read_facts import offer_not_taken, ride_prompt_view, this_morning
from tests.test_batch_414_day_sessions import _ride, _row, _seed
from tests.test_batch_414_ride_read import _morning as _stored_morning

WORKOUT = "0b8f7c5e-0000-4000-8000-000000000001"
OFFER = (
    "This morning offered a shorter version, 20 min instead of 50. You did not ride that one: "
    "you rode the planned session."
)


def _adjustment(**overrides: Any) -> dict[str, Any]:
    return {
        "changed": True,
        "plannedWorkoutId": WORKOUT,
        "plannedDurationMin": 50,
        "adjustedDurationMin": 20,
        "plannedWorkPowerPct": 68,
        "adjustedWorkPowerPct": 60,
        **overrides,
    }


def _offer(adjustment: dict[str, Any] | None = None, **overrides: Any) -> str | None:
    options: dict[str, Any] = {
        "morning": {"verdict": {"verdictAdjustment": adjustment or _adjustment()}},
        "call": {"tookTheCall": False, "morningAction": "shortened_zone2", "rode": "on_plan"},
        "ir": {"origin": "as_planned"},
        "workout_id": WORKOUT,
        "ridden_min": 50,
    }
    options.update(overrides)
    return offer_not_taken(**options)


def _morning(streak: int | None = 6, signal: str = "hrv_7_day_persistent") -> dict[str, Any]:
    reading: dict[str, Any] = {"signal": signal, "rating": "marked"}
    if streak is not None:
        reading["streak"] = streak
    return {
        "subjectDate": "2032-06-15",
        "todaysCall": {"headline": "Short and easy"},
        "verdict": {"graded": {"domains": [{"domain": "autonomic", "signals": [reading]}]}},
    }


def _record(first: str = "2032-06-13", reason: str = "alcohol") -> dict[str, Any]:
    return {
        "asOf": "2032-06-15",
        "items": [
            {
                "reason": reason,
                "firstMorning": first,
                "lastMorning": first,
                "settleBy": "2032-06-20",
            }
        ],
    }


def _packet(**overrides: Any) -> dict[str, Any]:
    packet: dict[str, Any] = {
        "packetType": "post_workout_analysis",
        "subjectDate": "2032-06-15",
        "ridePlan": {
            "whatWasSet": "The day's planned session, Z2, 50 min.",
            "whatWasRidden": "50 min, all of it.",
            "morningOffer": OFFER,
        },
        "thisMorning": {"call": "Short and easy.", "hrvLowSince": "2032-06-10"},
        "recordedDisruptions": _record(),
    }
    packet.update(overrides)
    return packet


def _checked(said: str, **overrides: Any) -> str:
    return check_read_facts(said, _packet(**overrides))[0]


# -- the offer he did not take ------------------------------------------------------------


def test_an_offer_he_did_not_take_is_told_with_its_length() -> None:
    assert _offer() == OFFER


def test_an_eased_hard_ride_he_did_not_take_is_told_by_its_effort() -> None:
    said = _offer(
        _adjustment(adjustedDurationMin=50, plannedWorkPowerPct=118, adjustedWorkPowerPct=88),
        call={"tookTheCall": False, "morningAction": "ease_hard", "rode": "on_plan"},
    )
    assert said == (
        "This morning offered an easier version, its work at 88% of FTP instead of 118%. You did "
        "not ride that one: you rode the planned session."
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"call": {"tookTheCall": True, "morningAction": "shortened_zone2", "rode": "on_plan"}},
        {"call": {"tookTheCall": None, "morningAction": None, "rode": "on_plan"}},
        {"call": None},
        # He rode something else, which ``choice`` tells.
        {
            "call": {
                "tookTheCall": False,
                "morningAction": "ease_hard",
                "rode": "easier_than_planned",
            }
        },
        # Either ride was his to pick.
        {
            "call": {
                "tookTheCall": False,
                "morningAction": "pick_zone2_or_tempo",
                "rode": "on_plan",
            }
        },
        # He cut it back himself.
        {"ir": {"origin": "interval_editor"}},
        # He stopped near the length that was offered.
        {"ridden_min": 24},
        {"ridden_min": None},
        {"workout_id": "another"},
        {"morning": None},
        {"adjustment": _adjustment(changed=False)},
        {"adjustment": _adjustment(adjustedDurationMin=50, adjustedWorkPowerPct=68)},
    ],
)
def test_nothing_is_said_of_an_offer_the_app_is_not_sure_he_left(
    overrides: dict[str, Any],
) -> None:
    assert _offer(**overrides) is None


@pytest.mark.parametrize(
    ("said", "now"),
    [
        (
            "Your HRV was low. Doing the short spin as the app advised (not going long) made "
            "sense today. Legs felt fine.",
            "Your HRV was low. Legs felt fine.",
        ),
        ("A steady ride. You took the morning's advice.", "A steady ride. "),
        ("It was steady — you rode the shortened version — and calm.", "It was steady — and calm."),
        (
            "Steady work from start to finish, and you followed this morning's call.",
            "Steady work from start to finish.",
        ),
        ("Good legs. That was exactly what this morning's call asked for.", "Good legs. "),
    ],
)
def test_he_is_not_said_to_have_taken_an_offer_he_left(said: str, now: str) -> None:
    text, record = check_read_facts(said, _packet())
    assert text.rstrip() == now.rstrip()
    assert [item["check"] for item in record] == ["offerNotTaken"]


@pytest.mark.parametrize(
    "said",
    [
        "This was a short, easy ride.",
        "You did not take the shorter version, and the ride stayed easy.",
        "You rode the full 50 minutes rather than the shorter version offered this morning.",
        "Try the breathwork session the app suggested.",
        "If you had taken the morning's advice, you would have stopped at 20 minutes.",
        "Tomorrow, take the shorter ride as suggested.",
        "This morning's call was short and easy.",
    ],
)
def test_a_true_line_about_the_call_is_left(said: str) -> None:
    assert _checked(said) == said


def test_a_ride_with_no_offer_left_is_not_checked_for_one() -> None:
    said = "Steady. You took the morning's advice."
    assert _checked(said, ridePlan={"whatWasRidden": "20 min, all of that version."}) == said


async def test_the_ride_s_packet_carries_the_offer_he_left(db_conn: AsyncConnection) -> None:
    session = AsyncSession(bind=db_conn, expire_on_commit=False)
    profile = await _seed(session)
    row, ride, morning = (
        _row(user_id=profile.id),
        _ride(user_id=profile.id),
        _stored_morning(profile),
    )
    morning.context_packet["verdict"] |= {
        "graded": {"actions": [{"plannedWorkoutId": str(row.id), "action": "shortened_zone2"}]},
        "verdictAdjustment": _adjustment(plannedWorkoutId=str(row.id), plannedDurationMin=60),
    }
    session.add_all([row, ride, morning])
    await session.flush()
    packet = await PostWorkoutAnalysisService(session).assemble_context_packet(profile, ride)
    assert packet["callAgainstRide"]["tookTheCall"] is False
    assert packet["ridePlan"]["morningOffer"].startswith(
        "This morning offered a shorter version, 20 min instead of 60."
    )


# -- a dip that began before what it is put down to ---------------------------------------


def test_the_day_the_dip_began_is_counted_from_the_app_s_own_run() -> None:
    found = this_morning(_morning())
    assert found is not None and found["hrvLowSince"] == "2032-06-10"


@pytest.mark.parametrize(
    "morning", [_morning(streak=None), _morning(signal="hrv_7_day_low_night"), _morning(streak=0)]
)
def test_with_no_run_counted_no_day_is_given(morning: dict[str, Any]) -> None:
    assert "hrvLowSince" not in (this_morning(morning) or {})


def test_the_model_is_told_the_dip_came_first() -> None:
    packet = _packet()
    view = ride_prompt_view(packet)
    assert view["thisMorning"]["hrvLowSince"] == "Thursday 10 Jun"
    assert view["recordedDisruptions"]["items"][0]["cameAfter"] == (
        "Your 7-day average HRV was already below your usual from Thursday 10 Jun, before this, so "
        "this did not start that dip."
    )
    assert "cameAfter" not in packet["recordedDisruptions"]["items"][0]


@pytest.mark.parametrize("first", ["2032-06-10", "2032-06-08"])
def test_a_cause_that_came_first_can_still_explain_it(first: str) -> None:
    packet = _packet(recordedDisruptions=_record(first))
    assert "cameAfter" not in ride_prompt_view(packet)["recordedDisruptions"]["items"][0]
    said = "Your HRV is low because of the drinks at the party."
    assert _checked(said, recordedDisruptions=_record(first)) == said


@pytest.mark.parametrize(
    ("said", "now"),
    [
        (
            "You had 5 drinks on Saturday, which explains your recovery numbers. This is the "
            "reason your HRV is down — it should settle by 20 Jun. Eat well tonight.",
            "You had 5 drinks on Saturday. Eat well tonight.",
        ),
        (
            "- **Tomorrow:** Go by your legs since the drink-related recovery dip is settling "
            "(20 Jun) — if your HRV has not picked up, take it easier.",
            "- **Tomorrow:** Go by your legs — if your HRV has not picked up, take it easier.",
        ),
        ("Good ride. Your low HRV is down to the alcohol.", "Good ride. "),
    ],
)
def test_a_dip_is_not_put_down_to_what_came_after_it(said: str, now: str) -> None:
    text, record = check_read_facts(said, _packet())
    assert text.rstrip() == now.rstrip()
    assert {item["check"] for item in record} == {"laterCause"}


@pytest.mark.parametrize(
    "said",
    [
        "Your HRV was already low before the alcohol, so it does not explain the dip.",
        "The alcohol explains part of the dip in your HRV.",
        "You had 5 drinks on Saturday.",
        "Your heart rate ran high, and the alcohol is the most likely cause.",
        "Your HRV is low, so ease back after the alcohol and keep tomorrow short.",
        "Your HRV is settling well this month.",
        "That fits your plan for the week.",
    ],
)
def test_a_line_the_dates_do_not_rule_out_is_left(said: str) -> None:
    assert _checked(said) == said


def test_a_sentence_that_also_names_an_earlier_cause_is_left() -> None:
    record = _record()
    record["items"].append(_record("2032-06-07", "illness")["items"][0])
    said = "Your HRV is low because of your cold and the alcohol."
    assert _checked(said, recordedDisruptions=record) == said


def test_no_prompt_was_changed() -> None:
    assert PROMPT_VERSION == "post-workout-analysis-v25-2026-12-29"
