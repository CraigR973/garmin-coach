"""Batch 427: a drink is given the day he had it, and his numbers are not called no reason to ease.

* The record holds the day he drank and the first morning it could show. A brief and a coach
  answer named the morning as the day; the finished text now gets the day he drank.
* A coach answer told him there was no reason in his numbers to shorten a ride, on a morning
  the call had eased because of them. It is sent back once, and if the claim is still there it
  is taken out.

Every morning, note and sentence here is invented.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from unittest.mock import Mock

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.config import settings
from src.models.coaching import BriefMessage
from src.services import brief_chat, chat_answer_check
from src.services.brief_chat import AnthropicBriefChatClient, BriefChatService
from src.services.brief_fact_check import check_brief_facts
from src.services.chat_answer_check import (
    ALL_CLEAR_NOTE,
    FAULT_NO_REASON,
    answer_fault,
    put_answer_right,
    readings_denied,
)
from src.services.chat_this_morning import ThisMorning, describe_morning
from src.services.drink_day_check import drink_day_rule
from src.services.recorded_disruptions import CheckInRecord, build_recorded_disruptions
from tests.test_batch_313_todays_call import Z2, _packet
from tests.test_batch_416_answer_check import READINGS, _said
from tests.test_batch_416_this_morning import ASKED, _player, _seeded
from tests.test_coach_tool_loop import _Scripted

AS_OF = date(2033, 6, 14)


def _drank(entry: date, note: str, words: str, when: str = "last_night") -> CheckInRecord:
    return CheckInRecord(
        entry_date=entry,
        reading={"alcohol": {"state": "present", "when": when, "words": words}},
        note=note,
    )


def _record(*check_ins: CheckInRecord, as_of: date = AS_OF) -> dict[str, Any]:
    return build_recorded_disruptions(
        windows=[], check_ins=check_ins, window_start=as_of - timedelta(days=27), as_of=as_of
    ).to_packet()


#: Drinks on Tuesday 31 May and Friday 10 June, each written down the morning after.
TWO = _record(
    _drank(date(2033, 6, 1), "Two glasses of wine last night.", "Two glasses of wine"),
    _drank(date(2033, 6, 11), "A few beers last night.", "A few beers"),
)


def _now(said: str, record: dict[str, Any] = TWO) -> str:
    rule = drink_day_rule(record)
    assert rule is not None
    return rule(said)


def test_the_record_holds_both_days() -> None:
    assert [(item["startDay"], item["endDate"], item["firstMorning"]) for item in TWO["items"]] == [
        ("Tuesday 31 May", "2033-05-31", "2033-06-01"),
        ("Friday 10 Jun", "2033-06-10", "2033-06-11"),
    ]


@pytest.mark.parametrize(
    ("said", "now"),
    [
        (
            "You have two alcohol nights on record (1 June, 11 June) — each can hold HRV down.",
            "You have two alcohol nights on record (31 May, 10 June) — each can hold HRV down.",
        ),
        (
            "Both alcohol nights (1 Jun, 11 Jun) should clear by 8 and 18 June.",
            "Both alcohol nights (31 May, 10 Jun) should clear by 8 and 18 June.",
        ),
        (
            "The wine you had on Wednesday 1 June falls in that week.",
            "The wine you had on Tuesday 31 May falls in that week.",
        ),
        (
            "Your drinks on Sat 11 June and the late meal both count.",
            "Your drinks on Fri 10 June and the late meal both count.",
        ),
        (
            "The alcohol (4 units, 11 June) is on record.",
            "The alcohol (4 units, 10 June) is on record.",
        ),
        (
            "The 1 June drinks are the likeliest cause.",
            "The 31 May drinks are the likeliest cause.",
        ),
        ("Saturday 11 June's drinks are still about.", "Friday 10 June's drinks are still about."),
        ("On 1 June you had some alcohol.", "On 31 May you had some alcohol."),
        ("Two alcohol nights: 1 June and 11 June.", "Two alcohol nights: 31 May and 10 June."),
        ("You drank on the 11th of June.", "You drank on the 10th of June."),
        ("The alcohol on June 1st was the first.", "The alcohol on May 31st was the first."),
    ],
)
def test_a_drink_given_its_morning_is_given_its_day(said: str, now: str) -> None:
    assert _now(said) == now
    assert _now(now) == now


@pytest.mark.parametrize(
    "said",
    [
        # Right already.
        "The two alcohol nights (31 May, 10 June) should clear by 8 and 18 June.",
        "You had drinks on Tuesday 31 May, and your numbers fell on 1 June.",
        # The morning, said as the morning.
        "Your HRV was low on 1 June, after the drinks the evening before.",
        "The two mornings after alcohol (1 June, 11 June) were your lowest.",
        "The dips after alcohol (1 June, 11 June) were short.",
        "The alcohol showed on 1 June.",
        "The drinks, 1 June, the morning they showed.",
        "The alcohol on 1 June's numbers is plain to see.",
        "The effect of the alcohol on 1 June was small.",
        # When he wrote it down, which was that morning.
        "The alcohol you logged on 1 June is on record.",
        # The stretch it covers, and when it should be over.
        "The alcohol (1 June to 8 June) is still settling.",
        "The alcohol (1 June–8 June) is still settling.",
        "The alcohol is on record from 1 June, settling by 8 June.",
        "The drinks should clear by 11 June.",
        # Advice, another day, no day, and a date beside something else.
        "No alcohol on 11 June would help.",
        "An alcohol-free night on 11 June would help.",
        "The drinks on 25 May were too long ago to matter.",
        "You had drinks on Tuesday.",
        "You rode well on 1 June, and the drinks did not stop you.",
        "You drank on 11 June 2033.",
        "On 1 June alcohol held your HRV down.",
        "Your 1 June check-in names the alcohol.",
    ],
)
def test_a_true_or_uncertain_date_is_left_alone(said: str) -> None:
    assert _now(said) == said


def test_a_date_over_the_new_year_is_read_in_the_right_year() -> None:
    record = _record(
        _drank(date(2033, 12, 27), "Two beers last night.", "Two beers"), as_of=date(2034, 1, 9)
    )
    assert (
        _now("Your drinks on Tuesday 27 December still count.", record)
        == "Your drinks on Monday 26 December still count."
    )


def test_only_a_drink_with_one_day_of_its_own_gives_a_rule() -> None:
    two_evenings = _record(
        _drank(date(2033, 6, 1), "Two beers last night.", "Two beers"),
        _drank(date(2033, 6, 2), "Wine last night.", "Wine"),
    )
    assert two_evenings["items"][0]["startDate"] != two_evenings["items"][0]["endDate"]
    no_day = _record(_drank(date(2033, 6, 1), "Drinks at some point.", "Drinks"))
    assert "startDate" not in no_day["items"][0]
    for record in (two_evenings, no_day, _record(), {}, None, {"items": ["odd"]}):
        assert drink_day_rule(record) is None


def test_the_same_morning_is_not_a_drinks_day_when_he_drank_that_day_too() -> None:
    both = {
        "asOf": "2033-06-14",
        "items": [
            {
                "reason": "alcohol",
                "startDate": start,
                "endDate": start,
                "firstMorning": morning,
                "lastMorning": morning,
            }
            for start, morning in (("2033-05-31", "2033-06-01"), ("2033-06-01", "2033-06-03"))
        ],
    }
    assert _now("You had drinks on 1 June.", both) == "You had drinks on 1 June."
    assert _now("You had drinks on 3 June.", both) == "You had drinks on 1 June."


def test_the_finished_brief_is_put_right_and_both_wordings_are_kept() -> None:
    brief = (
        "## Your question\nTwo things overlap: a cold (20–22 May) and two alcohol nights "
        "(1 June, 11 June). Ride easy.\n\n## Sleep and recovery\nYou slept well.\n"
    )
    now, record = check_brief_facts(brief, {"recordedDisruptions": TWO})
    assert now == brief.replace("(1 June, 11 June)", "(31 May, 10 June)")
    assert [item["check"] for item in record] == ["drinkDay"]
    assert "1 June" in str(record[0]["was"]) and "31 May" in str(record[0]["now"])
    assert check_brief_facts(now, {"recordedDisruptions": TWO}) == (now, [])


# -- the same in a coach answer, and no reason in his numbers ----------------------------------


def _domain(domain: str, rating: str) -> dict[str, Any]:
    return {"domain": domain, "rating": rating, "signals": []}


def _morning(
    status: str = "Amber",
    *domains: dict[str, Any],
    readings: list[dict[str, Any]] | None = None,
) -> ThisMorning:
    packet = _packet(
        status, (Z2, "as_planned"), domains=list(domains) or [_domain("autonomic", "marked")]
    )
    packet["metricsVsBaselines"] = READINGS if readings is None else readings
    packet["recordedDisruptions"] = TWO
    return describe_morning(packet)


def test_a_coach_answer_gives_the_drink_its_day() -> None:
    answer = "They should settle. The two alcohol nights (1 Jun, 11 Jun) clear by 8 and 18 June."
    now, record = put_answer_right(answer, _morning("Green"))
    assert now == answer.replace("(1 Jun, 11 Jun)", "(31 May, 10 Jun)")
    assert [change["check"] for change in record] == ["drinkDay"]
    assert put_answer_right(answer, None) == (answer, [])


@pytest.mark.parametrize(
    "claim",
    [
        "No reason from your numbers to trim the spin - keep it as written.",
        "There's no reason in your numbers to cut the ride.",
        "There's no real reason to shorten it from your numbers.",
        "Nothing in your readings says to ease today's ride.",
        "Nothing in this morning's numbers points to shortening it.",
        "Your numbers don't give you a reason to ease it.",
        "Your recovery numbers do not call for a shorter ride.",
    ],
)
def test_no_reason_in_his_numbers_is_a_fault_when_the_call_rests_on_them(claim: str) -> None:
    answer = f"Do the full ride. {claim}"
    fault = answer_fault(answer, _morning())
    assert fault is not None and fault.kind == FAULT_NO_REASON
    # The note he approved for an all clear, with this morning's readings in it: no new words.
    named = [line for line in _morning().off if line.key != "resting_heart_rate_bpm"]
    assert fault.note == ALL_CLEAR_NOTE.format(
        readings="\n".join(f"- {reading.line}" for reading in named)
    )
    now, record = put_answer_right(answer, _morning())
    assert now.startswith("Do the full ride.") and "numbers" not in now and "reading" not in now
    assert [change["check"] for change in record] == ["noReason"]
    assert answer_fault(now, _morning()) is None


@pytest.mark.parametrize(
    "answer",
    [
        # He is told what is off.
        "Your readiness is low, but there's no reason in your numbers to shorten an easy ride.",
        # No more than the call asks, which is so.
        "There's no reason in your numbers to ease it further than today's call does.",
        # Another day, a condition, the past.
        "Nothing in your numbers says to shorten tomorrow's ride.",
        "If there's no reason in your numbers to shorten it, ride the lot.",
        "There was no reason in your numbers to shorten it.",
        # The advice without the claim, and what a cautious call does not ask for.
        "Ride the full 70 minutes. Easy riding stays as planned today.",
        "No reason to shorten it: the call keeps easy riding as planned.",
        "Your numbers don't call for a complete rest.",
        "There's good reason in your numbers to ease the hard part.",
    ],
)
def test_these_are_left_alone(answer: str) -> None:
    assert readings_denied(answer, _morning()) == ()
    assert answer_fault(answer, _morning()) is None
    assert put_answer_right(answer, _morning()) == (answer, [])


def test_it_is_true_on_a_morning_the_call_does_not_rest_on_his_numbers() -> None:
    answer = "Ride it. There's no reason in your numbers to shorten it."
    for morning in (
        _morning("Green", _domain("autonomic", "mild")),
        # Cautious for his own words alone.
        _morning("Amber", _domain("autonomic", "none"), _domain("subjective", "marked")),
        # Nothing outside his usual range.
        _morning(readings=[]),
        None,
    ):
        assert answer_fault(answer, morning) is None
        assert put_answer_right(answer, morning) == (answer, [])


def test_a_claim_inside_his_answer_is_not_cut_out_with_it() -> None:
    answer = "Ride the full 70 minutes because there's no reason in your numbers to shorten it."
    assert answer_fault(answer, _morning()) is not None
    assert put_answer_right(answer, _morning()) == (answer, [])


def test_the_sentence_before_it_stays_when_it_ends_on_a_figure() -> None:
    first = "Do the dumbbells after, so your legs are fresh for the Z2."
    answer = f"{first} No reason in your numbers to shorten it - ride it as planned."
    assert put_answer_right(answer, _morning())[0] == first


def test_a_check_that_breaks_leaves_the_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat_answer_check, "drink_day_rule", Mock(side_effect=RuntimeError("bug")))
    assert put_answer_right("Ride it.", _morning()) == ("Ride it.", [])


# -- the whole way, from the question to the stored answer ---------------------------------------


@pytest.fixture
def alert(monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setattr("src.services.anthropic_text.AsyncAnthropic", _Scripted)
    monkeypatch.setattr(settings, "suggestions_enabled", False)
    raised = Mock()
    monkeypatch.setattr(brief_chat, "admin_alert", raised)
    return raised


async def _ask(db_conn: AsyncConnection, *answers: str) -> tuple[str, dict[str, Any]]:
    """What he reads, and what is stored beside it, on a morning eased for his numbers."""

    _Scripted.load(*(_said(answer) for answer in answers))
    user_id, _, _, morning = await _seeded(db_conn)
    async with AsyncSession(bind=db_conn, expire_on_commit=False) as session:
        packet = dict(morning.context_packet)
        graded = {**packet["verdict"]["graded"], "domains": [_domain("autonomic", "marked")]}
        packet["verdict"] = {**packet["verdict"], "status": "Amber", "graded": graded}
        packet["recordedDisruptions"] = _record(
            _drank(date(2032, 6, 7), "Two beers last night.", "Two beers"),
            as_of=date(2032, 6, 10),
        )
        stored_morning = await session.merge(morning)
        stored_morning.context_packet = packet
        await session.commit()
        turn = await BriefChatService(session).ask(
            await _player(session, user_id),
            question="Should I shorten the easy ride today?",
            origin_kind="home",
            client=AnthropicBriefChatClient(api_key="test-key"),
            now=ASKED,
        )
        stored = await session.get(BriefMessage, turn.assistant_message.id)
        assert stored is not None
        return stored.content, dict(stored.generation_usage or {})


@pytest.mark.asyncio
async def test_his_answer_gives_the_drink_its_day_for_no_second_call(
    db_conn: AsyncConnection, alert: Mock
) -> None:
    said, usage = await _ask(db_conn, "Ride it. The drinks on Mon 7 June are still about.")
    assert said == "Ride it. The drinks on Sun 6 June are still about."
    assert _Scripted.calls == 1 and "answerCheck" not in usage
    assert [change["check"] for change in usage["factCheck"]] == ["drinkDay"]


@pytest.mark.asyncio
async def test_a_second_answer_that_names_the_reading_is_the_one_he_reads(
    db_conn: AsyncConnection, alert: Mock
) -> None:
    right = "Ride it in full. Readiness is 31, well under your usual, but easy riding stands."
    said, usage = await _ask(
        db_conn, "Ride it in full. No reason in your numbers to shorten it.", right
    )
    assert said == right
    assert usage["answerCheck"] == {"fault": "no_reason", "putRight": True}
    assert "factCheck" not in usage
    alert.assert_not_called()


@pytest.mark.asyncio
async def test_a_claim_still_there_after_the_second_go_is_taken_out(
    db_conn: AsyncConnection, alert: Mock
) -> None:
    first = "Ride it in full. No reason in your numbers to shorten it."
    said, usage = await _ask(db_conn, first, first)
    assert said == "Ride it in full."
    assert usage["answerCheck"] == {"fault": "no_reason", "putRight": True}
    assert [change["check"] for change in usage["factCheck"]] == ["noReason"]
    alert.assert_not_called()


@pytest.mark.asyncio
async def test_a_claim_that_cannot_be_taken_out_reaches_him_and_craig_hears_of_it(
    db_conn: AsyncConnection, alert: Mock
) -> None:
    first = "Ride the whole thing because there's no reason in your numbers to shorten it."
    said, usage = await _ask(db_conn, first, first)
    assert said == first
    assert usage["answerCheck"] == {"fault": "no_reason", "putRight": False}
    alert.assert_called_once()
