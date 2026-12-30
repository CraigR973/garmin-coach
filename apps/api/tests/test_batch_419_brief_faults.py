"""Batch 419: five faults in the morning brief.

* a drink, a trip or a night's illness was dated by the morning he reported it;
* the app's own correction of his usual HRV broke a range ("57-58" became "58-58");
* the ride a swap brings forward was given the hard session's day;
* the bedroom was put above a band it never reached, or said to have no cooling left to do
  when it was short of its target;
* "deterministic" and "engine" reached him.

Every note, date and figure here is invented.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from src.services.brief_check import MISS_ENGINE_WORDS, check_brief
from src.services.brief_fact_check import check_brief_facts
from src.services.hrv_usual import correct_usual_hrv
from src.services.note_days import day_it_happened
from src.services.plain_words_repair import finish_brief
from src.services.recorded_disruptions import (
    MEANING,
    CheckInRecord,
    build_recorded_disruptions,
)
from src.services.thermal_lines import bedroom_facts
from src.services.weekly_restructure import SwapSuggestion
from tests.test_batch_347_recorded_disruptions import _flag, _reading

#: A Wednesday.
MORNING = date(2032, 5, 19)


def _items(*check_ins: CheckInRecord, as_of: date = MORNING) -> list[dict[str, Any]]:
    record = build_recorded_disruptions(
        windows=[], check_ins=check_ins, window_start=date(2032, 4, 21), as_of=as_of
    )
    return list(record.to_packet()["items"])


def _drank(note: str, words: str, *, on: date = MORNING, when: str = "last_night") -> CheckInRecord:
    return CheckInRecord(
        entry_date=on, note=note, reading=_reading(alcohol=_flag(when=when, words=words))
    )


# -- 1. the day it happened, not the morning he said so ----------


def test_a_drink_is_dated_by_what_his_note_says_and_still_covers_the_morning() -> None:
    [item] = _items(
        _drank("Out for a meal yesterday and had two pints with it.", "had two pints with it")
    )

    assert (item["startDay"], item["endDay"]) == ("Tuesday 18 May", "Tuesday 18 May")
    assert (item["startDate"], item["endDate"]) == ("2032-05-18", "2032-05-18")
    # His recovery numbers: the mornings it covers and when they should settle do not move.
    assert (item["firstMorning"], item["lastMorning"]) == ("2032-05-19", "2032-05-19")
    assert item["settleBy"] == "2032-05-26"


@pytest.mark.parametrize(
    "note",
    [
        "Two pints with dinner.",  # says no day
        "Slept badly last night. Two pints with dinner.",  # the day is another sentence's
        "Two pints with dinner on Monday, and a poor sleep last night.",  # two days
        "Two pints with dinner over the weekend.",
        "Two pints with dinner every night since Sunday.",
        "Feel rough this morning, two pints with dinner.",  # how he is, not when he drank
        "Two pints with dinner on Wednesday.",  # today's own weekday: today, or last week
    ],
)
def test_a_drink_whose_day_is_unclear_is_given_none(note: str) -> None:
    [item] = _items(_drank(note, "Two pints with dinner"))

    assert not {"startDay", "endDay", "startDate", "endDate"} & set(item)
    assert item["firstMorning"] == "2032-05-19"


@pytest.mark.parametrize(
    ("said", "day"),
    [
        ("yesterday", date(2032, 5, 18)),
        ("last night", date(2032, 5, 18)),
        ("the day before yesterday", date(2032, 5, 17)),
        ("the night before last", date(2032, 5, 17)),
        ("two days ago", date(2032, 5, 17)),
        ("on Sunday", date(2032, 5, 16)),
        ("on Saturday night", date(2032, 5, 15)),
        ("on 16 May", date(2032, 5, 16)),
        ("on 16/05", date(2032, 5, 16)),
        ("on 16 April", None),  # over a week back: not the night his numbers show
        ("since yesterday", None),
        ("for the last three nights", None),
    ],
)
def test_the_day_is_read_from_his_words(said: str, day: date | None) -> None:
    assert day_it_happened(f"Had a glass of wine {said}.", "glass of wine", MORNING) == day


def test_the_day_can_be_in_the_quoted_words_and_a_quote_not_in_the_note_gives_none() -> None:
    note = "Slept well on Sunday but wine last night."
    assert day_it_happened(note, "wine last night", MORNING) == date(2032, 5, 18)
    assert day_it_happened(note, "three beers", MORNING) is None
    assert day_it_happened(None, "wine last night", MORNING) is None


def test_two_evenings_running_give_the_first_and_the_last() -> None:
    [item] = _items(
        _drank("Wine last night.", "Wine", on=date(2032, 5, 18)),
        _drank("Wine again last night.", "Wine again"),
    )
    assert (item["startDay"], item["endDay"]) == ("Monday 17 May", "Tuesday 18 May")
    # One evening of the two unclear, and the pair has no day to give.
    [unclear] = _items(
        _drank("Wine.", "Wine", on=date(2032, 5, 18)),
        _drank("Wine again last night.", "Wine again"),
    )
    assert "startDay" not in unclear


@pytest.mark.parametrize(
    ("note", "words", "when", "day"),
    [
        ("Last night was in a hotel, hot room.", "in a hotel", "last_night", "Tuesday 18 May"),
        ("Still away with work today.", "away with work", "now", "Wednesday 19 May"),
        ("Just back from 5 days away. Long drive yesterday.", "5 days away", "now", None),
        ("Slept in a hotel.", "Slept in a hotel", "last_night", None),
    ],
)
def test_a_trip_is_dated_the_same_way(note: str, words: str, when: str, day: str | None) -> None:
    [item] = _items(
        CheckInRecord(
            entry_date=MORNING, note=note, reading=_reading(travel=_flag(when=when, words=words))
        )
    )
    assert item.get("startDay") == item.get("endDay") == day


def test_an_illness_he_has_this_morning_keeps_its_morning_and_one_in_the_night_does_not() -> None:
    def ill(note: str, words: str, when: str) -> dict[str, Any]:
        flag = _flag(when=when, words=words)
        [item] = _items(
            CheckInRecord(entry_date=MORNING, note=note, reading=_reading(fever_aches=flag))
        )
        return item

    assert ill("Aching all over.", "Aching all over", "now")["startDay"] == "Wednesday 19 May"
    night = ill("Shivery last night, fine now.", "Shivery", "last_night")
    assert night["startDay"] == "Tuesday 18 May"


def test_the_record_says_what_each_date_is() -> None:
    assert "never the day he drank or travelled" in MEANING
    assert "give no day for it" in MEANING


# -- 2. his usual HRV written as a range ----------


def _hrv_packet(usual: float = 58.4) -> dict[str, Any]:
    return {"verdict": {"acutePhysiology": {"overnightHrv": {"usualMs": usual}}}}


@pytest.mark.parametrize(
    ("said", "now"),
    [
        ("Your HRV is 51 against your usual 57-58, so ease off.", "usual 58, so"),
        ("Your HRV is 51 against your usual 58–59 ms.", "usual 58 ms."),
        ("Your HRV is 51 against your usual 57.9-58 ms.", "usual 58 ms."),
        ("Your HRV is 51 against your usual 58.36 ms.", "usual 58 ms."),
    ],
)
def test_two_roundings_of_his_usual_become_the_one_usual(said: str, now: str) -> None:
    text, corrections = correct_usual_hrv(_hrv_packet(), said)
    assert now in text
    assert len(corrections) == 1


@pytest.mark.parametrize(
    "said",
    [
        "Your HRV is 51, under your usual 54-62 ms.",
        "Your HRV is 51, under your usual 54 to 62 ms.",
        "Your HRV sits inside your usual 57-59 range.",
        "Your HRV is 51 against your usual 58.",
    ],
)
def test_a_real_range_is_left_alone(said: str) -> None:
    assert correct_usual_hrv(_hrv_packet(), said) == (said, [])


def test_a_fall_from_his_usual_is_not_a_range() -> None:
    text, _ = correct_usual_hrv(_hrv_packet(), "Your HRV fell from your usual 57 to 51.")
    assert text == "Your HRV fell from your usual 58 to 51."


# -- 3. the ride a swap brings forward ----------


def _swap_packet(*, subject: str = "2032-05-19") -> dict[str, Any]:
    return {
        "subjectDate": subject,
        "verdict": {
            "swapSuggestion": {
                "hardWorkoutId": "11111111-1111-4111-8111-111111111111",
                "hardTitle": "Threshold (3 × 10 min)",
                "hardDate": "2032-05-19",
                "hardWeekday": "Wednesday",
                "moveToDate": "2032-05-23",
                "moveToWeekday": "Sunday",
                "bringForwardTitle": "Easy spin",
            }
        },
    }


@pytest.mark.parametrize(
    ("said", "now"),
    [
        (
            "It can go to Sunday if you bring Wednesday's lighter ride forward.",
            "It can go to Sunday if you bring Sunday's lighter ride forward.",
        ),
        (
            "Threshold work goes to Sunday, pulling your Wednesday easy spin forward.",
            "Threshold work goes to Sunday, pulling your Sunday easy spin forward.",
        ),
        (
            "It goes to Sunday and brings today’s easy spin forward.",
            "It goes to Sunday and brings Sunday’s easy spin forward.",
        ),
        (
            "Swap today's hard session with Wednesday's easy ride.",
            "Swap today's hard session with Sunday's easy ride.",
        ),
    ],
)
def test_the_ride_brought_forward_is_given_its_own_day(said: str, now: str) -> None:
    text, record = check_brief_facts(said, _swap_packet())
    assert text == now
    assert [item["check"] for item in record] == ["swapDay"]


@pytest.mark.parametrize(
    "said",
    [
        "Move Wednesday's hard session to Sunday and bring Sunday's easy spin forward.",
        "The easy spin is brought forward to Wednesday.",
        "Bring Wednesday's threshold session back to Sunday and pull the easy spin forward.",
        "Swap Wednesday's hard session with Sunday's easy ride.",
        "Wednesday's easier ride went well.",
    ],
)
def test_a_swap_said_right_is_left_alone(said: str) -> None:
    assert check_brief_facts(said, _swap_packet()) == (said, [])


def test_today_is_only_the_hard_day_on_that_day_and_no_swap_changes_nothing() -> None:
    said = "It goes to Sunday and brings today's easy spin forward."
    assert check_brief_facts(said, _swap_packet(subject="2032-05-18")) == (said, [])
    said = "Bring Wednesday's easier ride forward."
    assert check_brief_facts(said, {"verdict": {}}) == (said, [])


def test_the_swap_names_the_day_its_easier_ride_is_on() -> None:
    import uuid

    packet = SwapSuggestion(
        subject_date=date(2032, 5, 19),
        hard_workout_id=uuid.uuid4(),
        hard_title="Threshold",
        hard_category="threshold",
        move_to_date=date(2032, 5, 23),
        bring_forward_workout_id=uuid.uuid4(),
        bring_forward_title="Easy spin",
    ).to_packet()
    assert packet["bringForwardFromWeekday"] == "Sunday"


# -- 4. the bedroom against its band and its target ----------


def _room(**review: Any) -> dict[str, Any]:
    return {
        "environment": {
            "thermalReview": {
                "windowSource": "sleep",
                "sampleCount": 20,
                "indoorPeakC": 18.4,
                "indoorLowC": 17.2,
                "indoorLastC": 17.5,
                "preCoolStartC": 18.2,
                "preCoolLowC": 18.0,
                "sleepOnsetC": 18.3,
                "targetPreCoolC": 16.0,
                "disruptionThresholdC": {"low": 19.0, "high": 19.5},
                "flags": ["room_cool_before_bed"],
                **review,
            }
        }
    }


def _section(body: str) -> str:
    return f"## Thermal / environment\n{body}\n\n## Experiment update\nNothing new."


@pytest.mark.parametrize(
    ("body", "left"),
    [
        (
            "You went to bed in a cool room, so a warm spell at 3am is no surprise — it only "
            "drifted slightly over the usual band for an hour. It was a windy night.",
            "You went to bed in a cool room. It was a windy night.",
        ),
        (
            "It was a windy night. The bedroom was above the 19.0–19.5°C band for a while.",
            "It was a windy night.",
        ),
        (
            "It was a windy night. Your bedroom spent an hour in the range that can disturb sleep.",
            "It was a windy night.",
        ),
    ],
)
def test_a_room_that_never_reached_the_band_is_not_said_to_have(body: str, left: str) -> None:
    text, record = check_brief_facts(_section(body), _room())
    assert text == _section(left)
    assert {item["check"] for item in record} == {"bedroomBand"}


@pytest.mark.parametrize(
    "body",
    [
        "The room never got above the band where warmth disturbs sleep.",
        "The room stayed clear of the range that disturbs sleep, not above the band at any point.",
        "The room got close, but it ended up over the 16°C pre-cool target.",
        "The room was below the band all night.",
    ],
)
def test_a_true_sentence_about_a_cool_room_is_left_alone(body: str) -> None:
    assert check_brief_facts(_section(body), _room()) == (_section(body), [])


def test_a_room_that_did_reach_the_band_may_be_said_to_have() -> None:
    body = "The bedroom sat above the band for a while. It was a windy night."
    warm = _room(indoorPeakC=20.1, flags=["thermal_disruption_likely"])
    assert check_brief_facts(_section(body), warm) == (_section(body), [])
    # Without his sleep times the readings are not his night's.
    unknown = _room(windowSource="night_fallback")
    assert check_brief_facts(_section(body), unknown) == (_section(body), [])


def test_a_room_short_of_its_target_still_had_cooling_to_do() -> None:
    body = (
        "The bedroom felt cool at lights out, so little cooling was needed after that — it "
        "looked after itself. It was a windy night."
    )
    text, record = check_brief_facts(_section(body), _room())
    assert text == _section("The bedroom felt cool at lights out. It was a windy night.")
    assert [item["check"] for item in record] == ["coolingLeft"]
    reached = _room(preCoolLowC=15.8)
    assert check_brief_facts(_section(body), reached) == (_section(body), [])


def test_the_model_is_told_where_the_room_sat_in_words() -> None:
    review = _room()["environment"]["thermalReview"]
    assert bedroom_facts(review) == {
        "overnightAgainstBand": "below the band all night",
        "beforeBedAgainstTarget": "below the band, but still short of his pre-cool target",
    }
    warm = {**review, "indoorPeakC": 19.8, "preCoolLowC": 19.4}
    assert bedroom_facts(warm) == {
        "overnightAgainstBand": "above the band at its peak",
        "beforeBedAgainstTarget": "short of his pre-cool target",
    }
    assert bedroom_facts({**review, "indoorPeakC": 19.4, "preCoolLowC": 16.0}) == {
        "overnightAgainstBand": "inside the band at its peak",
        "beforeBedAgainstTarget": "reached his pre-cool target",
    }
    assert bedroom_facts({}) == {}


# -- 5. the app's words for itself ----------


@pytest.mark.parametrize(
    ("said", "word"),
    [
        ("That is how the deterministic engine has it.", "deterministic"),
        ("That is how the deterministic engine has it.", "engine"),
        ("Today was deterministically eased.", "deterministically"),
        ("Nothing the engine looks at is off.", "engine"),
    ],
)
def test_the_apps_words_for_itself_are_caught(said: str, word: str) -> None:
    check = check_brief({}, f"## Your question\n{said}")
    assert MISS_ENGINE_WORDS in check.misses
    assert word in check.engine_words


@pytest.mark.parametrize(
    "said",
    [
        "Zone 2 builds your aerobic engine.",
        "Long rides build the engine you race on.",
        "Your engine is bigger than it was in spring.",
        "You are determined to finish.",
    ],
)
def test_a_cyclists_engine_is_ordinary_english(said: str) -> None:
    assert MISS_ENGINE_WORDS not in check_brief({}, f"## Your question\n{said}").misses


# -- together, on the finished brief ----------


@pytest.mark.asyncio
async def test_the_finished_brief_is_checked_last_and_says_what_it_changed() -> None:
    """The one repair call can bring a fault in, so the facts are checked after it."""

    packet = {**_swap_packet(), **_room()}
    written = (
        "## Your question\nIt can go to Sunday if you bring Wednesday's lighter ride "
        "forward.\n\n## Thermal / environment\nThe room sat above the band for a while."
    )
    text, record = await finish_brief(packet, written, call=None)

    assert "bring Sunday's lighter ride forward" in text
    assert "sat above the band" not in text
    # The app's own lines still open the section, untouched.
    assert "**Bedroom overnight:** peak 18.4°C (below the 19.0–19.5°C band" in text
    assert [item["check"] for item in record["factCheck"]] == ["swapDay", "bedroomBand"]


@pytest.mark.asyncio
async def test_a_brief_with_nothing_wrong_records_nothing() -> None:
    _, record = await finish_brief(_room(), _section("It was a calm night."), call=None)
    assert "factCheck" not in record


def test_a_check_that_fails_never_costs_him_the_brief() -> None:
    broken: dict[str, Any] = {"verdict": {"swapSuggestion": {"hardWeekday": 3}}, "environment": 7}
    assert check_brief_facts("The brief.", broken) == ("The brief.", [])


@pytest.mark.asyncio
async def test_the_apps_words_for_itself_are_worth_the_one_repair() -> None:
    asked: list[str] = []

    async def call(system: str, user: str) -> Any:
        asked.append(user)
        raise RuntimeError("no model here")

    _, record = await finish_brief(
        {}, "## Your question\nThe deterministic engine has it covered.", call=call
    )
    assert record["attempted"] is True
    assert "deterministic" in asked[0]
