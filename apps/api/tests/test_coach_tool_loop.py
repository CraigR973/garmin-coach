"""The agentic loop the coach answers through (Batch 257.3/257.6).

These are pure boundary tests — no database, no provider — so they run locally
rather than only in CI, which matters for a loop whose failure modes are all
shape errors the provider rejects on the *next* turn rather than this one.
"""

from __future__ import annotations

from typing import Any

import pytest
from anthropic.types import Message

from src.config import settings
from src.services.anthropic_text import (
    MAX_TOOL_ROUNDS,
    THINKING_OFF,
    ToolResult,
    generate_anthropic_text_with_tools,
    thinking_off_for,
)
from src.services.morning_analysis import MorningAnalysisError

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_sleep_nights",
        "description": "Look up nights.",
        "input_schema": {
            "type": "object",
            "properties": {"startDate": {"type": "string"}, "endDate": {"type": "string"}},
            "required": ["startDate", "endDate"],
            "additionalProperties": False,
        },
        "strict": True,
    }
]


def _message(payload: dict[str, Any]) -> Message:
    return Message.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-test",
            "content": [],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 0, "output_tokens": 0},
            **payload,
        }
    )


def _tool_use(block_id: str, name: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_use", "id": block_id, "name": name, "input": payload}


class _Messages:
    async def create(self, **kwargs: Any) -> Message:
        index = _Scripted.calls
        _Scripted.calls += 1
        _Scripted.payloads.append(kwargs)
        return _message(_Scripted.script[index])


class _Scripted:
    script: list[dict[str, Any]] = []
    payloads: list[dict[str, Any]] = []
    calls: int = 0
    #: The ``timeout=`` kwarg each ``AsyncAnthropic(...)`` construction was given,
    #: in call order — how the shared-deadline tests observe what read budget
    #: each round actually asked for (Batch 261).
    timeouts: list[Any] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.messages = _Messages()
        _Scripted.timeouts.append(kwargs.get("timeout"))

    async def __aenter__(self) -> _Scripted:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    @classmethod
    def load(cls, *responses: dict[str, Any]) -> None:
        cls.script = list(responses)
        cls.payloads = []
        cls.calls = 0
        cls.timeouts = []


class _Recorder:
    """A tool executor that records what it was asked and answers as told."""

    def __init__(self, *, fail: bool = False) -> None:
        self.seen: list[tuple[str, str, Any]] = []
        self.fail = fail

    async def __call__(self, *, tool_use_id: str, name: str, payload: Any) -> ToolResult:
        self.seen.append((tool_use_id, name, payload))
        if self.fail:
            return ToolResult(tool_use_id=tool_use_id, content="no such night", is_error=True)
        return ToolResult(tool_use_id=tool_use_id, content='{"rows": []}')


async def _run(executor: _Recorder, **overrides: Any) -> Any:
    options: dict[str, Any] = {"model_name": "claude-test", **overrides}
    return await generate_anthropic_text_with_tools(
        api_key="test-key",
        max_tokens=4096,
        system_prompt="system",
        user_prompt="How did I sleep on 12 August?",
        error_cls=MorningAnalysisError,
        tools=TOOLS,
        execute_tool=executor,
        **options,
    )


@pytest.fixture(autouse=True)
def _patch_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.services.anthropic_text.AsyncAnthropic", _Scripted)


@pytest.mark.asyncio
async def test_a_single_lookup_is_executed_and_answered() -> None:
    _Scripted.load(
        {
            "stop_reason": "tool_use",
            "content": [
                _tool_use(
                    "tu_1", "get_sleep_nights", {"startDate": "2026-08-12", "endDate": "2026-08-12"}
                )
            ],
        },
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "You slept 6h20."}]},
    )
    executor = _Recorder()

    result = await _run(executor)

    assert result.output_markdown == "You slept 6h20."
    assert result.tool_uses == 1
    assert result.api_calls == 2
    # The input arrives already parsed. Never string-matched: the 4.6+ models
    # vary their JSON escaping inside tool inputs, so matching on the serialized
    # form is a bug that only shows up on some inputs.
    assert executor.seen == [
        ("tu_1", "get_sleep_nights", {"startDate": "2026-08-12", "endDate": "2026-08-12"})
    ]


@pytest.mark.asyncio
async def test_answer_usage_sums_every_paid_tool_round() -> None:
    _Scripted.load(
        {
            "stop_reason": "tool_use",
            "content": [_tool_use("one", "get_sleep_nights", {})],
            "usage": {
                "input_tokens": 100,
                "output_tokens": 50,
                "cache_creation_input_tokens": 400,
            },
        },
        {
            "content": [{"type": "text", "text": "You slept 6h20."}],
            "usage": {
                "input_tokens": 10,
                "output_tokens": 20,
                "cache_read_input_tokens": 400,
            },
        },
    )
    result = await _run(_Recorder())
    assert result.usage == {
        "input_tokens": 110,
        "output_tokens": 70,
        "cache_creation_input_tokens": 400,
        "cache_read_input_tokens": 400,
    }


@pytest.mark.asyncio
async def test_parallel_calls_come_back_in_one_user_message() -> None:
    """Splitting them across messages trains the model out of parallel calls.

    That is the whole reason a two-lookup answer costs one round trip instead of
    two, so it is asserted on the *message array* rather than on the count of
    results — a loop that returned them correctly but in two messages would pass
    a naive count and still teach the model to stop asking.
    """
    _Scripted.load(
        {
            "stop_reason": "tool_use",
            "content": [
                _tool_use(
                    "tu_1", "get_sleep_nights", {"startDate": "2026-08-12", "endDate": "2026-08-12"}
                ),
                _tool_use(
                    "tu_2", "get_sleep_nights", {"startDate": "2026-08-13", "endDate": "2026-08-13"}
                ),
            ],
        },
        {
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "Both nights were short."}],
        },
    )
    executor = _Recorder()

    result = await _run(executor)

    assert result.tool_uses == 2
    assert result.api_calls == 2
    sent = _Scripted.payloads[-1]["messages"]
    tool_result_messages = [
        message
        for message in sent
        if message["role"] == "user"
        and isinstance(message["content"], list)
        and any(block.get("type") == "tool_result" for block in message["content"])
    ]
    assert len(tool_result_messages) == 1
    assert [block["tool_use_id"] for block in tool_result_messages[0]["content"]] == [
        "tu_1",
        "tu_2",
    ]


@pytest.mark.asyncio
async def test_the_assistant_turn_is_echoed_back_unedited() -> None:
    """Thinking blocks included.

    Re-serialising only the parts that look useful is how a harness silently
    invalidates its own history — and on this path thinking is on, so the
    assistant turn routinely carries a block nothing downstream reads.
    """
    assistant_content = [
        {"type": "thinking", "thinking": "he means the 12th", "signature": "sig"},
        _tool_use("tu_1", "get_sleep_nights", {"startDate": "2026-08-12", "endDate": "2026-08-12"}),
    ]
    _Scripted.load(
        {"stop_reason": "tool_use", "content": assistant_content},
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Short night."}]},
    )

    await _run(_Recorder())

    sent = _Scripted.payloads[-1]["messages"]
    echoed = [message for message in sent if message["role"] == "assistant"]
    assert len(echoed) == 1
    assert [block["type"] for block in echoed[0]["content"]] == ["thinking", "tool_use"]


@pytest.mark.asyncio
async def test_a_failing_tool_degrades_to_an_honest_answer() -> None:
    """`is_error`, not a dropped block and not a 502.

    A dropped result leaves a ``tool_use`` with no answer, which the provider
    rejects on the next turn — turning a failed lookup into a failed answer. The
    lookup was only ever supplementary; Mark still gets a reply.
    """
    _Scripted.load(
        {
            "stop_reason": "tool_use",
            "content": [_tool_use("tu_1", "get_sleep_nights", {"startDate": "x", "endDate": "y"})],
        },
        {
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "I couldn't find that night."}],
        },
    )

    result = await _run(_Recorder(fail=True))

    assert result.output_markdown == "I couldn't find that night."
    block = _Scripted.payloads[-1]["messages"][-1]["content"][0]
    assert block == {
        "type": "tool_result",
        "tool_use_id": "tu_1",
        "content": "no such night",
        "is_error": True,
    }


@pytest.mark.asyncio
async def test_a_successful_result_carries_no_is_error_key() -> None:
    _Scripted.load(
        {
            "stop_reason": "tool_use",
            "content": [_tool_use("tu_1", "get_sleep_nights", {"startDate": "a", "endDate": "b"})],
        },
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]},
    )

    await _run(_Recorder())

    assert "is_error" not in _Scripted.payloads[-1]["messages"][-1]["content"][0]


@pytest.mark.asyncio
async def test_the_tool_budget_forces_a_prose_answer_rather_than_looping() -> None:
    """Chat runs in-request, so an unbounded loop is Mark watching a spinner.

    Once the budget is spent the next call goes out with ``tool_choice: none``,
    which guarantees prose. That is cheap on purpose: a ``tool_choice`` change
    invalidates only the *messages* cache, and both of this path's breakpoints
    are in ``system``.
    """
    _Scripted.load(
        {
            "stop_reason": "tool_use",
            "content": [_tool_use("tu_1", "get_sleep_nights", {"startDate": "a", "endDate": "b"})],
        },
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Here is what I found."}]},
    )

    result = await _run(_Recorder(), max_tool_uses=1)

    assert result.tool_uses == 1
    assert _Scripted.payloads[0].get("tool_choice") is None
    assert _Scripted.payloads[1]["tool_choice"] == {"type": "none"}
    assert result.output_markdown == "Here is what I found."


@pytest.mark.asyncio
async def test_the_round_cap_bounds_a_model_that_keeps_asking() -> None:
    keeps_asking = {
        "stop_reason": "tool_use",
        "content": [_tool_use("tu_1", "get_sleep_nights", {"startDate": "a", "endDate": "b"})],
    }
    _Scripted.load(
        keeps_asking,
        keeps_asking,
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Enough."}]},
    )

    result = await _run(_Recorder(), max_tool_uses=99)

    assert result.api_calls == MAX_TOOL_ROUNDS
    assert _Scripted.payloads[-1]["tool_choice"] == {"type": "none"}
    assert result.output_markdown == "Enough."


@pytest.mark.asyncio
async def test_an_answer_with_no_lookups_costs_exactly_one_call() -> None:
    """The common case must not pay for the capability it did not use."""
    _Scripted.load({"stop_reason": "end_turn", "content": [{"type": "text", "text": "Fine."}]})

    result = await _run(_Recorder())

    assert (result.api_calls, result.tool_uses) == (1, 0)
    assert _Scripted.payloads[0]["tools"] == TOOLS
    assert "tool_choice" not in _Scripted.payloads[0]


@pytest.mark.asyncio
async def test_a_later_round_shares_the_first_rounds_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Batch 261.1: one deadline for the whole answer, not one per round.

    Before this, every round called ``_create_with_retry`` with no deadline of
    its own, so each round restarted the full read budget from scratch — three
    rounds could take three times as long as the single-call path, in-request,
    with Mark watching. A round's first attempt must be sized off what is
    *left* of the shared deadline, not the full budget again.
    """
    monkeypatch.setattr(settings, "anthropic_read_timeout_seconds", 100.0)
    clock = {"t": 0.0}
    monkeypatch.setattr("src.services.anthropic_text.time.monotonic", lambda: clock["t"])

    _Scripted.load(
        {
            "stop_reason": "tool_use",
            "content": [_tool_use("tu_1", "get_sleep_nights", {"startDate": "a", "endDate": "b"})],
        },
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]},
    )

    real_create = _Messages.create

    async def _timed_create(self: _Messages, **kwargs: Any) -> Message:
        message = await real_create(self, **kwargs)
        # The first round's call took 40s of the shared 100s budget.
        if clock["t"] == 0.0:
            clock["t"] = 40.0
        return message

    monkeypatch.setattr(_Messages, "create", _timed_create)

    await _run(_Recorder())

    # Round 1 gets the whole budget; round 2 gets what round 1 left behind, not
    # a fresh 100s.
    assert [timeout.read for timeout in _Scripted.timeouts] == [100.0, 60.0]


@pytest.mark.asyncio
async def test_a_round_that_asks_for_more_than_the_cap_refuses_the_excess() -> None:
    """Batch 261.3: the cap gates what executes, not just what the next round
    may ask for.

    ``tool_uses`` used to increment only after every call in a round had
    already run, so a round asking for more parallel lookups than the cap
    allows executed all of them and the cap only gated the round after. The
    excess in an over-budget round is now refused as ``is_error`` — a dropped
    ``tool_use`` is a 400 on the next turn — rather than executed.
    """
    _Scripted.load(
        {
            "stop_reason": "tool_use",
            "content": [
                _tool_use("tu_1", "get_sleep_nights", {"startDate": "a", "endDate": "b"}),
                _tool_use("tu_2", "get_sleep_nights", {"startDate": "c", "endDate": "d"}),
            ],
        },
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]},
    )
    executor = _Recorder()

    result = await _run(executor, max_tool_uses=1)

    assert result.tool_uses == 1
    assert executor.seen == [("tu_1", "get_sleep_nights", {"startDate": "a", "endDate": "b"})]
    sent = _Scripted.payloads[-1]["messages"][-1]["content"]
    assert [block["tool_use_id"] for block in sent] == ["tu_1", "tu_2"]
    refused_block = next(block for block in sent if block["tool_use_id"] == "tu_2")
    assert refused_block["is_error"] is True


@pytest.mark.asyncio
async def test_max_tokens_is_still_loud_on_the_tool_path() -> None:
    """A truncated answer that returned quietly would read as a complete one."""
    _Scripted.load(
        {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "Your readiness is"}]}
    )

    with pytest.raises(MorningAnalysisError, match="max_tokens"):
        await _run(_Recorder())


@pytest.mark.asyncio
async def test_a_refusal_is_loud_on_the_tool_path() -> None:
    """Batch 341 (AI329-05): the text before a refusal is not an answer."""
    _Scripted.load({"stop_reason": "refusal", "content": [{"type": "text", "text": "You slept"}]})

    with pytest.raises(MorningAnalysisError, match="refusal"):
        await _run(_Recorder())


# 26 Nov 2026 (Decision #514): a coach-chat answer spent its three rounds, and the
# last one, sent with tools off, came back as thinking only: an empty ``end_turn``,
# so Mark got the error message instead of an answer. Anthropic's stop-reason guide
# describes exactly this after tool results ("exactly 2-3 tokens with no content")
# and says to add a continuation in a new user message, never to resend the empty
# response. The wording is pinned here so a change to it is deliberate.
EMPTY_ANSWERS: dict[str, list[dict[str, Any]]] = {
    "thinking_only": [{"type": "thinking", "thinking": "", "signature": "sig_empty"}],
    "whitespace_text": [
        {"type": "thinking", "thinking": "", "signature": "sig_empty"},
        {"type": "text", "text": "  \n"},
    ],
    "no_content": [],
}


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", EMPTY_ANSWERS.values(), ids=EMPTY_ANSWERS.keys())
async def test_an_empty_last_round_gets_one_continuation_and_answers(
    empty: list[dict[str, Any]],
) -> None:
    lookup = {"startDate": "2026-11-01", "endDate": "2026-11-30"}
    _Scripted.load(
        {"stop_reason": "tool_use", "content": [_tool_use("tu_1", "get_sleep_nights", lookup)]},
        {
            "stop_reason": "tool_use",
            "content": [
                _tool_use("tu_2", "get_sleep_nights", lookup),
                _tool_use("tu_3", "get_sleep_nights", lookup),
            ],
        },
        {
            "stop_reason": "end_turn",
            "content": empty,
            "usage": {"input_tokens": 30, "output_tokens": 3},
        },
        {
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "Here is your week."}],
            "usage": {"input_tokens": 40, "output_tokens": 25},
        },
    )

    result = await _run(_Recorder(), thinking={"type": "adaptive"})

    assert result.output_markdown == "Here is your week."
    assert (result.api_calls, result.tool_uses) == (MAX_TOOL_ROUNDS + 1, 3)
    continuation = _Scripted.payloads[-1]
    assert continuation["tool_choice"] == {"type": "none"}
    # Thinking is not toggled inside the turn, and the tools stay declared because
    # the history carries tool_use blocks.
    assert continuation["thinking"] == {"type": "adaptive"}
    assert continuation["tools"] == TOOLS
    # A new user message after the tool results; the empty response is not echoed.
    assert continuation["messages"][-1] == {"role": "user", "content": "Please continue"}
    after_tools = continuation["messages"][-2]
    assert after_tools["role"] == "user"
    assert [block["tool_use_id"] for block in after_tools["content"]] == ["tu_2", "tu_3"]
    # Both of the last two calls were paid, so both count towards the answer's cost.
    assert result.usage is not None
    assert (result.usage["input_tokens"], result.usage["output_tokens"]) == (70, 28)


@pytest.mark.asyncio
async def test_a_second_empty_answer_still_fails_loudly() -> None:
    """One continuation, never a loop: a model that stays silent is a failed answer."""
    empty = {"stop_reason": "end_turn", "content": EMPTY_ANSWERS["thinking_only"]}
    _Scripted.load(empty, empty)

    with pytest.raises(MorningAnalysisError, match="did not contain text output"):
        await _run(_Recorder())

    assert _Scripted.calls == 2
    assert _Scripted.payloads[1]["tool_choice"] == {"type": "none"}
    assert _Scripted.payloads[1]["messages"][-1] == {"role": "user", "content": "Please continue"}


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["max_tokens", "refusal"])
async def test_a_continuation_cut_off_or_refused_is_still_loud(stop: str) -> None:
    _Scripted.load(
        {"stop_reason": "end_turn", "content": []},
        {"stop_reason": stop, "content": [{"type": "text", "text": "Your week"}]},
    )

    with pytest.raises(MorningAnalysisError, match=stop):
        await _run(_Recorder())


# -- Batch 403: an answer that stays empty gets one last try with thinking off ---------------

SONNET_5 = "claude-sonnet-5"


@pytest.mark.asyncio
async def test_on_sonnet_5_a_second_empty_answer_gets_one_last_try_with_thinking_off() -> None:
    """5 Dec 2026: the continuation came back as reasoning only too, and Mark got an error."""

    lookup = {"startDate": "2026-11-01", "endDate": "2026-11-30"}
    empty = {"stop_reason": "end_turn", "content": EMPTY_ANSWERS["thinking_only"]}
    _Scripted.load(
        {"stop_reason": "tool_use", "content": [_tool_use("tu_1", "get_sleep_nights", lookup)]},
        {**empty, "usage": {"input_tokens": 30, "output_tokens": 3}},
        {**empty, "usage": {"input_tokens": 31, "output_tokens": 3}},
        {
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "Here is your month."}],
            "usage": {"input_tokens": 50, "output_tokens": 20},
        },
    )

    result = await _run(_Recorder(), model_name=SONNET_5, thinking={"type": "adaptive"})

    assert result.output_markdown == "Here is your month."
    assert result.api_calls == 4
    continuation, last_try = _Scripted.payloads[2], _Scripted.payloads[3]
    assert continuation["thinking"] == {"type": "adaptive"}
    assert last_try["thinking"] == {"type": "disabled"}
    assert last_try["tool_choice"] == {"type": "none"}
    # The same conversation: neither empty response is echoed back.
    assert last_try["messages"] == continuation["messages"]
    assert last_try["messages"][-1] == {"role": "user", "content": "Please continue"}
    assert result.usage is not None
    assert result.usage["input_tokens"] == 30 + 31 + 50


@pytest.mark.asyncio
async def test_a_third_empty_answer_fails_loudly_and_never_loops() -> None:
    empty = {"stop_reason": "end_turn", "content": EMPTY_ANSWERS["thinking_only"]}
    _Scripted.load(empty, empty, empty)

    with pytest.raises(MorningAnalysisError, match="did not contain text output"):
        await _run(_Recorder(), model_name=SONNET_5, thinking={"type": "adaptive"})

    assert _Scripted.calls == 3
    assert _Scripted.payloads[2]["thinking"] == {"type": "disabled"}


@pytest.mark.asyncio
async def test_with_thinking_already_off_there_is_no_third_try() -> None:
    empty = {"stop_reason": "end_turn", "content": EMPTY_ANSWERS["thinking_only"]}
    _Scripted.load(empty, empty)

    with pytest.raises(MorningAnalysisError, match="did not contain text output"):
        await _run(_Recorder(), model_name=SONNET_5, thinking={"type": "disabled"})

    assert _Scripted.calls == 2


@pytest.mark.asyncio
async def test_a_first_try_that_answers_needs_no_last_try() -> None:
    _Scripted.load(
        {"stop_reason": "end_turn", "content": []},
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Your week."}]},
    )

    result = await _run(_Recorder(), model_name=SONNET_5, thinking={"type": "adaptive"})

    assert result.output_markdown == "Your week." and _Scripted.calls == 2
    assert all(payload["thinking"] == {"type": "adaptive"} for payload in _Scripted.payloads)


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["max_tokens", "refusal"])
async def test_a_last_try_cut_off_or_refused_is_still_loud(stop: str) -> None:
    empty = {"stop_reason": "end_turn", "content": []}
    _Scripted.load(empty, empty, {"stop_reason": stop, "content": [{"type": "text", "text": "x"}]})

    with pytest.raises(MorningAnalysisError, match=stop):
        await _run(_Recorder(), model_name=SONNET_5, thinking={"type": "adaptive"})


def test_only_a_model_known_to_accept_it_turns_thinking_off() -> None:
    """Sonnet 5 accepts ``disabled``; Sonnet 5.5 would 400 on it and Opus 5.5 can't turn
    thinking off at all, so an unknown model keeps #514's single retry."""

    assert THINKING_OFF == {SONNET_5: {"type": "disabled"}}
    assert thinking_off_for(SONNET_5, {"type": "adaptive"}) == {"type": "disabled"}
    assert thinking_off_for(SONNET_5, None) == {"type": "disabled"}
    assert thinking_off_for(SONNET_5, {"type": "disabled"}) is None
    for model in ("claude-sonnet-5-5", "claude-opus-5-5", "claude-test"):
        assert thinking_off_for(model, {"type": "adaptive"}) is None
