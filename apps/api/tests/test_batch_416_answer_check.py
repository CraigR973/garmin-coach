"""Batch 416: a coach answer the app can see is wrong is sent back once before he reads it.

* An answer has a set number of lookups, and the result of the last one says so.
* An answer that ends on something the coach is about to look up is sent back: he reads one
  reply, and nothing follows it.
* So is one that calls the morning's readings clear while the app holds one outside his
  usual range, and one with a word he must never be shown, which used to cost him the answer.
* The second answer is used only if it passes; whatever goes wrong with it, he still gets
  the first.
* An answer that says it is about to pass something on to Craig has it passed on.

Every morning and every sentence here is invented.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from src.config import settings
from src.services import anthropic_text, brief_chat
from src.services.anthropic_text import (
    LAST_LOOKUP_NOTE,
    MAX_TOOL_ROUNDS,
    MAX_TOOL_USES,
    MIN_SECOND_GO_SECONDS,
)
from src.services.brief_chat import (
    CoachChatToolbox,
    _answer_check,
    _keep_promised_pass_on,
)
from src.services.chat_answer_check import (
    ALL_CLEAR_NOTE,
    FAULT_ALL_CLEAR,
    FAULT_UNFINISHED,
    FAULT_WORDS,
    UNFINISHED_NOTE,
    WORDS_NOTE,
    AnswerFault,
    answer_fault,
    ends_on_a_lookup,
    promises_a_pass_on,
    readings_wrongly_cleared,
)
from src.services.chat_this_morning import ThisMorning, describe_morning
from src.services.coach_tools import CoachToolbox
from tests.test_batch_313_todays_call import Z2, _packet
from tests.test_coach_tool_loop import _message, _Recorder, _run, _Scripted, _tool_use


def _reading(
    key: str, label: str, value: float, usual: float, low: float, high: float
) -> dict[str, Any]:
    return {
        "metricKey": key,
        "label": label,
        "currentValue": value,
        "baselineMedian": usual,
        "baselineMean": usual,
        "lowerQuartile": low,
        "upperQuartile": high,
    }


#: A recovered, invented morning with two readings well below his usual range and one just
#: above it on the side that counts against him.
READINGS = [
    _reading("sleep_score", "Sleep score", 79, 77, 70, 84),
    _reading("hrv_7_day_avg_ms", "7-day average HRV", 52, 51, 48, 55),
    _reading("resting_heart_rate_bpm", "Resting heart rate", 53, 50, 48, 52),
    _reading("readiness_score", "Training readiness", 31, 64, 55, 73),
    _reading("body_battery_charge", "Body Battery charge", 40, 58, 50, 66),
]


def _morning(*readings: dict[str, Any]) -> ThisMorning:
    packet = _packet("Green", (Z2, "as_planned"))
    packet["metricsVsBaselines"] = list(readings) if readings else READINGS
    return describe_morning(packet)


# -- an answer that ends on a lookup -------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        "I'll check the three weeks before this one to see how the sets went.",
        "Good question. Let me pull your rides since September.",
        "I will look at the build weeks first.\n\nI'll go back through those weeks to compare.",
        "That could be the holiday. I'm going to fetch those nights now.",
        # The "if" of a question, not of a condition.
        "I'll check if your heart rate dipped in each of those weeks.",
        "Let me just see whether the earlier block shows the same.",
    ],
)
def test_an_answer_that_ends_on_a_lookup_is_unfinished(answer: str) -> None:
    assert ends_on_a_lookup(answer)
    fault = answer_fault(answer, None)
    assert fault is not None and fault.kind == FAULT_UNFINISHED
    assert fault.note == UNFINISHED_NOTE


@pytest.mark.parametrize(
    "answer",
    [
        "Ride it as planned. Your legs have had two easy days.",
        # The lookup came before the answer, not after it.
        "I'll check the record first. You rode 62 minutes, five short of the plan.",
        # It waits on him, or on a later day.
        "Yes, ride it. If you tell me how it felt, I'll compare it with last week's.",
        "Keep the room at 17. I'll compare the two weeks when you ask.",
        "It should settle. I'll look at it with you tomorrow.",
        "Once the ride is in, I'll check how the last block compares.",
        # Not lookups at all.
        "Enjoy it. I'll look forward to hearing how it went.",
        "Ride the easy one, and I'll see you after Saturday.",
        "Let me know how it feels.",
        "Take the easy spin. That's all today needs.",
        "",
    ],
)
def test_an_answer_that_is_finished_is_left_alone(answer: str) -> None:
    assert not ends_on_a_lookup(answer)
    assert answer_fault(answer, None) is None


# -- an all clear that isn't -----------------------------------------------------------------


@pytest.mark.parametrize(
    "claim",
    [
        "Today's recovery signals are all clear, so ride it as planned.",
        "Everything looks normal this morning.",
        "Your readings are all fine, so there's no reason to ease it.",
        "Nothing is off this morning, so go for it.",
        "None of your readings are off today.",
        "Your numbers look good, so ride it as written.",
        "Everything's where it should be. Ride it as planned.",
        "Sleep was solid and all your metrics are in range.",
    ],
)
def test_calling_the_readings_clear_when_they_are_not_is_a_fault(claim: str) -> None:
    morning = _morning()
    wrong = readings_wrongly_cleared(claim, morning)
    # Only the ones clearly on the wrong side: a resting heart rate a beat over is not one.
    assert [reading.key for reading in wrong] == ["readiness_score", "body_battery_charge"]

    fault = answer_fault(claim, morning)
    assert fault is not None and fault.kind == FAULT_ALL_CLEAR
    assert "Training readiness: 31, against your usual 64" in fault.note
    assert "Body Battery charge: 40, against your usual 58" in fault.note


def test_a_claim_is_held_to_the_measures_it_names() -> None:
    morning = _morning()
    # True of both.
    assert not readings_wrongly_cleared("Your sleep and HRV both look normal.", morning)
    # Not true of readiness, whatever else is.
    wrong = readings_wrongly_cleared("Your HRV and readiness are both normal today.", morning)
    assert [reading.key for reading in wrong] == ["readiness_score"]
    # "Inside your usual range" is exact, so a reading just outside it counts too.
    wrong = readings_wrongly_cleared(
        "Your resting heart rate is inside your usual range today.", morning
    )
    assert [reading.key for reading in wrong] == ["resting_heart_rate_bpm"]


@pytest.mark.parametrize(
    "answer",
    [
        # The call is clear, and the readings that are not are named.
        "Today's call is clear, though your readiness (31) and overnight Body Battery charge "
        "(40) sit below your usual range.",
        "Your readiness is low at 31 and Body Battery only charged to 40; everything else "
        "looks normal.",
        # Not a claim.
        "Your signals aren't all clear this morning: readiness is 31.",
        "If your readings are all clear on Thursday, ride it as written.",
        "Once everything is back to normal, the harder rides come back.",
        # Another day, or a stretch of them.
        "Your readings were all clear yesterday.",
        "Back then your HRV and readiness were both normal.",
        "Your HRV and readiness were both normal when you rode it.",
        "On Tuesday everything looked normal.",
        "Across those weeks your numbers are all in range.",
        "Everything else this week is sitting in the normal range.",
        # The app's own line for a clear day, and ordinary talk.
        "Nothing is far enough from your usual to change today.",
        "Everything we've talked about says it's a good idea.",
        "Your numbers are good enough to ride.",
    ],
)
def test_these_are_not_an_all_clear(answer: str) -> None:
    assert readings_wrongly_cleared(answer, _morning()) == ()
    assert answer_fault(answer, _morning()) is None


def test_a_morning_that_really_is_clear_can_be_called_clear() -> None:
    clear = _morning(*READINGS[:2])
    assert clear.off == ()
    assert answer_fault("Today's recovery signals are all clear.", clear) is None
    # Before today's morning is in, there is nothing to hold it to.
    assert answer_fault("Today's recovery signals are all clear.", None) is None


def test_a_reading_better_than_usual_is_not_counted_against_him() -> None:
    morning = _morning(
        _reading("readiness_score", "Training readiness", 88, 64, 55, 73),
        _reading("body_battery_drain", "Body Battery drain", 90, 60, 50, 70),
    )
    assert len(morning.off) == 2
    # Yesterday's drain is load, not recovery, and a high readiness is good news.
    assert answer_fault("Your readings are all clear this morning.", morning) is None


# -- what the coach is told ------------------------------------------------------------------


def test_each_note_says_who_is_speaking_and_that_the_next_reply_is_the_only_one() -> None:
    for note in (UNFINISHED_NOTE, ALL_CLEAR_NOTE, WORDS_NOTE):
        assert note.startswith("This is the app, not Mark, and he has not seen your reply.")
        assert "Write the whole reply again" in note
        assert note.endswith("Your next reply is the only one he will see.")
    # A change it had offered him must survive the second go.
    for note in (ALL_CLEAR_NOTE, WORDS_NOTE):
        assert "any change you offered him, marker included" in note
    assert "send the same reply again" in " ".join(ALL_CLEAR_NOTE.split())


# -- the toolbox's check ---------------------------------------------------------------------


def _toolbox(morning: ThisMorning | None = None) -> CoachChatToolbox:
    return CoachChatToolbox(
        None,  # type: ignore[arg-type]
        SimpleNamespace(id=uuid.uuid4()),  # type: ignore[arg-type]
        "Is today's ride still right?",
        this_morning=morning,
    )


def test_the_base_toolbox_finds_no_fault() -> None:
    base = CoachToolbox(None, SimpleNamespace(id=uuid.uuid4()))  # type: ignore[arg-type]
    assert base.check_answer("I'll check those nights.") is None


def test_a_word_he_must_never_be_shown_is_sent_back_before_it_costs_him_the_answer() -> None:
    toolbox = _toolbox()
    note = toolbox.check_answer("Your plannedWorkouts hold an easy ride today.")
    assert note is not None and '"plannedWorkouts"' in note
    assert [fault and fault.kind for fault in toolbox.checked] == [FAULT_WORDS]
    # A training grade is put into words by the app itself, so it is no fault.
    assert toolbox.check_answer("It's a Green day, so ride it as planned.") is None


def test_the_offer_and_the_history_label_are_not_read_as_words() -> None:
    toolbox = _toolbox()
    assert (
        toolbox.check_answer(
            "[[TURN_CONTEXT: Today 8 Jun 2032, 09:00 (Europe/London); from Home]]\n"
            "I've put a shorter version below for you to confirm.\n"
            '[[PROPOSE_WORKOUT_ADJUSTMENT {"repeat": 3, "workSec": 240, "workPct": 105, '
            '"restSec": 180, "restPct": 55}]]'
        )
        is None
    )
    assert toolbox.checked == [None]


def test_a_check_that_breaks_never_costs_him_the_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(brief_chat, "answer_fault", Mock(side_effect=RuntimeError("bug")))
    toolbox = _toolbox(_morning())
    assert toolbox.check_answer("Ride it as planned.") is None
    assert toolbox.checked == [None]


def test_the_stored_record_says_what_was_found_and_whether_it_was_put_right() -> None:
    fault = AnswerFault(FAULT_ALL_CLEAR, "note")
    assert _answer_check([]) is None
    assert _answer_check([None]) is None
    # Sent back, and the second go never came.
    assert _answer_check([fault]) == {"fault": "all_clear", "putRight": False}
    assert _answer_check([fault, None]) == {"fault": "all_clear", "putRight": True}
    assert _answer_check([fault, fault]) == {"fault": "all_clear", "putRight": False}


# -- the pass-on it promised -----------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        "I don't have the reason on record, so I'll flag it to Craig.",
        "That is Craig's choice and I can't see why, so I'll raise it with him now.",
        "Fair point. Let me pass that on to Craig.",
    ],
)
def test_a_promise_to_tell_craig_is_seen(answer: str) -> None:
    assert promises_a_pass_on(answer)


@pytest.mark.parametrize(
    "answer",
    [
        "I've passed that on to Craig.",
        "If it happens again, I'll flag it to Craig.",
        "I'll pass it on to Craig if you still think it's wrong tomorrow.",
        "Tell me what you saw and I'll send it to Craig.",
        # Nobody named: "him" could be anyone.
        "I'll mention it to him.",
        "I'll put that to him.",
        "Craig set those sets, and they come down as the weight goes up.",
    ],
)
def test_what_is_done_or_conditional_is_not_a_promise(answer: str) -> None:
    assert not promises_a_pass_on(answer)


def _route(monkeypatch: pytest.MonkeyPatch, *, ready: bool = True) -> AsyncMock:
    for name, value in (
        ("alert_email_relay_url", "https://script.google.com/macros/s/AKfycbTest/exec"),
        ("alert_email_relay_secret", "relay-secret"),
    ):
        monkeypatch.setattr(settings, name, value if ready else "")
    monkeypatch.setattr(settings, "suggestions_enabled", False)
    monkeypatch.setattr("src.services.brief_chat.admin_alert", Mock())
    monkeypatch.setattr("src.services.brief_chat.improvement_items.record_item", AsyncMock())
    send = AsyncMock(return_value=True)
    monkeypatch.setattr("src.services.operator_email.send_pass_on", send)
    return send


@pytest.mark.asyncio
async def test_a_promised_pass_on_is_kept_once(monkeypatch: pytest.MonkeyPatch) -> None:
    send = _route(monkeypatch)
    toolbox = _toolbox()
    answer = "I can't see why it changed, so I'll flag it to Craig."

    assert await _keep_promised_pass_on(answer, toolbox)
    assert toolbox.passed_to_craig
    # The coach's words only: his own go to the queue, never the email.
    send.assert_awaited_once_with("The coach told Mark it would pass this question on to Craig.")
    assert not await _keep_promised_pass_on(answer, toolbox)
    send.assert_awaited_once()


@pytest.mark.asyncio
async def test_no_promise_or_no_route_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    send = _route(monkeypatch)
    assert not await _keep_promised_pass_on("Ride it as planned.", _toolbox())
    _route(monkeypatch, ready=False)
    assert not await _keep_promised_pass_on("I'll flag it to Craig.", _toolbox())
    send.assert_not_awaited()


# -- the loop --------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _patch_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.services.anthropic_text.AsyncAnthropic", _Scripted)


def _said(text: str, **usage: int) -> dict[str, Any]:
    return {
        "stop_reason": "end_turn",
        "content": [{"type": "text", "text": text}],
        **({"usage": {"input_tokens": 0, "output_tokens": 0, **usage}} if usage else {}),
    }


def _lookups(*ids: str) -> dict[str, Any]:
    night = {"startDate": "2032-06-01", "endDate": "2032-06-01"}
    return {
        "stop_reason": "tool_use",
        "content": [_tool_use(block_id, "get_sleep_nights", night) for block_id in ids],
    }


def _results() -> list[list[dict[str, Any]]]:
    """Each round's message of tool results, in order, from the last request made."""
    return [
        message["content"]
        for message in _Scripted.payloads[-1]["messages"]
        if message["role"] == "user" and isinstance(message["content"], list)
    ]


@pytest.mark.asyncio
async def test_the_result_of_the_last_round_says_it_was_the_last() -> None:
    _Scripted.load(_lookups("tu_1"), _lookups("tu_2"), _said("Six hours, near enough."))

    await _run(_Recorder())

    first, second = _results()
    # One more go to come: nothing is said.
    assert first == [{"type": "tool_result", "tool_use_id": "tu_1", "content": '{"rows": []}'}]
    # The next request goes out with lookups off, and the result says so. Inside the result:
    # text after the results is a known cause of an empty answer.
    assert second == [
        {
            "type": "tool_result",
            "tool_use_id": "tu_2",
            "content": [
                {"type": "text", "text": '{"rows": []}'},
                {"type": "text", "text": LAST_LOOKUP_NOTE},
            ],
        }
    ]
    assert _Scripted.payloads[2]["tool_choice"] == {"type": "none"}


@pytest.mark.asyncio
async def test_the_note_follows_the_fourth_lookup_whichever_round_it_falls_in() -> None:
    _Scripted.load(_lookups("a", "b", "c", "d", "e"), _said("Steady all week."))

    await _run(_Recorder())

    [results] = _results()
    assert [block["tool_use_id"] for block in results] == ["a", "b", "c", "d", "e"]
    # The last result is the one refused for going over, and it stays an error.
    assert results[-1]["is_error"] is True
    assert results[-1]["content"][-1] == {"type": "text", "text": LAST_LOOKUP_NOTE}
    assert all(LAST_LOOKUP_NOTE not in str(block["content"]) for block in results[:-1])


def _faulty(*faults: str) -> Any:
    """A check that objects to an answer holding any of these words."""

    def check(answer: str) -> str | None:
        return "Write it again." if any(word in answer for word in faults) else None

    return check


@pytest.mark.asyncio
async def test_a_faulty_answer_goes_back_once_and_the_second_is_used() -> None:
    _Scripted.load(
        _said("All clear today.", input_tokens=100, output_tokens=20),
        _said("The call is clear; readiness is low.", input_tokens=130, output_tokens=25),
    )

    result = await _run(_Recorder(), check_answer=_faulty("All clear"))

    assert result.output_markdown == "The call is clear; readiness is low."
    assert result.api_calls == 2
    # Both calls were paid for, and both are counted.
    assert result.usage is not None
    assert (result.usage["input_tokens"], result.usage["output_tokens"]) == (230, 45)
    again = _Scripted.payloads[1]
    assert again["tool_choice"] == {"type": "none"}
    assert again["messages"][-2] == {
        "role": "assistant",
        "content": [{"type": "text", "text": "All clear today."}],
    }
    assert again["messages"][-1] == {"role": "user", "content": "Write it again."}


@pytest.mark.asyncio
async def test_an_answer_that_passes_costs_nothing_more() -> None:
    _Scripted.load(_said("Ride it as planned."))
    result = await _run(_Recorder(), check_answer=_faulty("All clear"))
    assert (result.output_markdown, result.api_calls) == ("Ride it as planned.", 1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "second",
    [
        _said("All clear, honestly."),
        {"stop_reason": "end_turn", "content": []},
        {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "Cut off"}]},
        {"stop_reason": "refusal", "content": []},
    ],
    ids=["still faulty", "empty", "cut off", "refused"],
)
async def test_whatever_goes_wrong_with_the_second_he_gets_the_first(
    second: dict[str, Any],
) -> None:
    _Scripted.load(_said("All clear today."), second)
    result = await _run(_Recorder(), check_answer=_faulty("All clear"))
    assert result.output_markdown == "All clear today."
    # Once, never a third time.
    assert result.api_calls == 2


@pytest.mark.asyncio
async def test_a_second_go_that_runs_out_of_time_costs_only_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(anthropic_text, "MIN_SECOND_GO_SECONDS", 0.0)
    calls = 0

    async def create(*_: Any, **__: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls > 1:
            await asyncio.sleep(10)
        return _message(_said("All clear today."))

    monkeypatch.setattr(anthropic_text, "_create_with_retry", create)
    result = await _run(_Recorder(), check_answer=_faulty("All clear"), answer_within_seconds=0.05)
    assert result.output_markdown == "All clear today."
    assert calls == 2


@pytest.mark.asyncio
async def test_a_second_go_is_not_started_without_time_for_it() -> None:
    _Scripted.load(_said("All clear today."))
    result = await _run(
        _Recorder(),
        check_answer=_faulty("All clear"),
        answer_within_seconds=MIN_SECOND_GO_SECONDS - 1,
    )
    assert (result.output_markdown, result.api_calls) == ("All clear today.", 1)


def test_the_second_go_ends_before_the_whole_answer_does() -> None:
    """The outer limit gives him an error, so the inner one has to come first."""
    assert 0 < brief_chat._SECOND_GO_MARGIN_SECONDS < 30
    assert (
        settings.anthropic_chat_wall_timeout_seconds - brief_chat._SECOND_GO_MARGIN_SECONDS
        > 2 * MIN_SECOND_GO_SECONDS
    )


def test_the_prompt_says_the_same_limits_as_the_loop() -> None:
    assert (MAX_TOOL_ROUNDS - 1, MAX_TOOL_USES) == (2, 4)
    prompt = " ".join(brief_chat.SYSTEM_PROMPT.split())
    assert "two goes at looking things up, four lookups in all" in prompt
    assert "the result of the last one says so" in prompt
