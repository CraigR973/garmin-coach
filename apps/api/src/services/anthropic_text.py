"""Shared Anthropic text-generation boundary for Garmin Coach analyses.

**Batch 257 moved this onto the official ``anthropic`` SDK**, superseding the
SDK clause of Decision #47. What sits *around* the call is unchanged and is the
reason the migration was worth doing carefully rather than quickly: the
classified error taxonomy (Batch 141), the transport slugs (Batch 248), the
shared-deadline retry (Batch 248, bounded by Batch 232's lease) and the usage
logging (Batch 233) are all still owned here. The SDK replaces exactly one
thing — hand-rolled HTTP against ``POST /v1/messages`` — and every public name
this module exported before the migration still means the same thing, so all
nine ``generate_anthropic_text`` callers were untouched by it.

Two deliberate settings keep the repo's contracts rather than the SDK's:

* ``max_retries=0`` on the client. The SDK retries 408/409/429/5xx twice by
  default, and the app already has a retry whose budget is *the whole call*
  (:data:`_MAX_ANTHROPIC_ATTEMPTS`) because Batch 232 made the generation lease
  expire before Batch 144's stale-after guard. Two retry layers would multiply
  into 9 attempts against a budget sized for 3, which is precisely the class of
  defect Batch 232 exists to remove. One retry layer, and it is this one.
* Per-phase timeouts built here, not the SDK's flat 10-minute default, so
  ``connect``/``write``/``pool`` still fail fast while only ``read`` scales with
  generation length (Batch 234).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal, Protocol, TypedDict

import structlog
from anthropic import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    AsyncAnthropic,
    Timeout,
)
from anthropic.types import Message
from pydantic import BaseModel

from src.config import settings

log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

# Batch 257 deleted ``ANTHROPIC_MESSAGES_URL`` and ``ANTHROPIC_VERSION`` with the
# migration. The SDK owns both — it sends ``anthropic-version: 2023-06-01``, the
# same value this module pinned by hand — and a hand-maintained copy of a header
# nothing sends is the kind of constant a later reader trusts and should not.


def _timeout(*, read: float | None = None) -> Timeout:
    """Per-phase timeouts for a non-streamed Messages call.

    The single ``timeout=60.0`` this replaces applied 60s to *every* phase, so the
    read budget was really "60s for Claude to finish the whole answer" — which the
    morning brief outgrew on 2026-08-30 (measured 75.1s). Only ``read`` needs to
    scale with generation length; connect/write/pool stay short so a genuinely
    unreachable API still fails fast instead of hanging for the full read budget.

    ``anthropic.Timeout`` *is* ``httpx2.Timeout`` (the SDK is built on ``httpx2``,
    not the ``httpx`` the rest of the app uses), so this is the same per-phase
    object it always was, reached through the SDK's own re-export.
    """
    return Timeout(
        connect=10.0,
        # Batch 248: a retry shares one budget with its predecessors, so an
        # attempt gets what is left rather than the whole thing. ``None`` keeps
        # the pre-248 behaviour for every direct caller and every test.
        read=settings.anthropic_read_timeout_seconds if read is None else max(read, 1.0),
        write=30.0,
        pool=10.0,
    )


class AnthropicThinking(TypedDict):
    """The ``thinking`` request field (Batch 233.3).

    ``adaptive`` lets the model decide how much to think, steered by ``effort``.
    ``budget_tokens`` — the pre-4.6 way to ask for extended thinking — is
    **rejected with a 400** on this model generation and deliberately has no
    representation here, so it cannot be reintroduced by a caller.
    """

    type: Literal["adaptive", "disabled"]


def configured_thinking() -> AnthropicThinking:
    """The thinking mode every analysis caller passes, resolved from settings."""

    mode: Literal["adaptive", "disabled"] = (
        "disabled" if settings.anthropic_thinking_mode == "disabled" else "adaptive"
    )
    return {"type": mode}


def configured_effort() -> str:
    """The effort level every analysis caller passes, resolved from settings."""

    return settings.anthropic_effort


class AnthropicCacheControl(TypedDict):
    type: Literal["ephemeral"]


class AnthropicSystemTextBlock(TypedDict, total=False):
    type: Literal["text"]
    text: str
    cache_control: AnthropicCacheControl


AnthropicSystemPrompt = str | list[AnthropicSystemTextBlock]


@dataclass(frozen=True)
class AnthropicTextResult:
    output_markdown: str
    raw_response: dict[str, Any]
    model_name: str
    #: How many tool calls were executed to produce this answer, and how many
    #: paid API calls it took (Batch 257.6). Both default to the single-call
    #: shape, so every pre-257 caller reads exactly what it always did.
    tool_uses: int = 0
    api_calls: int = 1
    usage: dict[str, int] | None = None


@dataclass(frozen=True, slots=True)
class ToolResult:
    """One executed tool call, on its way back to the model."""

    tool_use_id: str
    content: str
    is_error: bool = False

    def to_block(self) -> dict[str, Any]:
        block: dict[str, Any] = {
            "type": "tool_result",
            "tool_use_id": self.tool_use_id,
            "content": self.content,
        }
        if self.is_error:
            # A failed tool is *reported*, never dropped. Dropping it leaves a
            # ``tool_use`` block with no matching result, which the provider
            # rejects on the next turn — turning a failed lookup into a failed
            # answer.
            block["is_error"] = True
        return block


class ToolExecutor(Protocol):
    """Runs one tool call. Supplied by the caller; unknown to this module."""

    async def __call__(self, *, tool_use_id: str, name: str, payload: Any) -> ToolResult: ...


class AnthropicApiError(RuntimeError):
    """A non-2xx from the Anthropic Messages API, carrying a classified ``reason``.

    ``reason`` is a stable, log-safe slug (``billing`` / ``rate_limit`` / ``auth`` /
    ``overloaded`` / ``prompt_too_long`` / ``invalid_request`` / ``server_error`` /
    ``other``) so a caller can act on the *class* of failure — notably firing the
    admin billing alert (Batch 141) — without re-parsing the provider's prose. The
    eight analysis callers all catch ``Exception``, so raising this distinct type on
    the HTTP path (the parse/semantic failures below still raise the caller's
    ``error_cls``) doesn't change any existing handler.
    """

    def __init__(
        self,
        message: str,
        *,
        reason: str,
        status_code: int,
        anthropic_type: str | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.status_code = status_code
        self.anthropic_type = anthropic_type


def classify_anthropic_error(
    status_code: int, *, error_type: str | None, error_message: str | None
) -> str:
    """Map an Anthropic error response to a stable reason slug (Batch 141).

    The credit-exhaustion case that froze the brief on 2026-07-21 arrives as a
    **400** ``invalid_request_error`` whose *message* names the credit balance — it
    can't be told from an ordinary bad request by status code alone, so the message
    is the signal and is checked first. Deterministic and case-folded for a reliable
    ``billing`` classification (which is what raises the admin alert).
    """
    message = (error_message or "").lower()
    etype = (error_type or "").lower()
    if (
        etype == "billing_error"
        or "credit balance" in message
        or "plans & billing" in message
        # Batch 341 (AI329-05): a bare "billing" anywhere in the message used to count,
        # so a request error naming a field such as ``metadata.billing_code`` raised the
        # billing alert. Only the error type and the two known outage wordings count now.
        # Batch 248 (AI238-03): a *configured spend cap* is the same outage under a
        # sentence Batch 141 never saw — HTTP 400 ``invalid_request_error`` reading
        # "You have reached your specified API usage limits", with no "billing" or
        # "credit balance" anywhere in it. It classified as ``invalid_request``, so
        # Mark got generic copy and the operator got nothing. Proved live on
        # 2026-08-31 when verification itself tripped the cap (Batch 233 gotcha 1).
        or "usage limit" in message
    ):
        return "billing"
    if status_code == 429 or etype == "rate_limit_error":
        return "rate_limit"
    if status_code in (401, 403) or etype == "authentication_error":
        return "auth"
    if status_code == 529 or etype == "overloaded_error":
        return "overloaded"
    if "prompt is too long" in message or "max_tokens" in message:
        return "prompt_too_long"
    if status_code >= 500:
        return "server_error"
    if status_code == 400:
        return "invalid_request"
    return "other"


# Reasons where the coach is *temporarily* unavailable and a retry is the honest
# advice (credit outage, provider rate-limit/overload) vs a harder upstream fault.
# Drives the HTTP status a day-time caller returns when a synchronous Anthropic
# call fails (Batch 143): 503 says "try again shortly", 502 says "upstream broke".
#
# Batch 248 (AI238-04) adds ``timeout`` and ``server_error``. Both are transient by
# definition and both were landing on 502 — "upstream broke" — for the seven
# ``httpx.ReadTimeout``s of the 2026-08-30 outage, which is the wrong advice about
# the wrong thing.
_RETRYABLE_ANTHROPIC_REASONS = frozenset(
    {"billing", "rate_limit", "overloaded", "timeout", "server_error"}
)

# The subset worth *automatically* re-attempting inside one call. ``billing`` is
# excluded deliberately: a credit outage does not clear in eight seconds, and
# retrying it three times turns one failure into three identical ones in the log
# while Mark waits three times as long for the same answer.
#
# Batch 341 (AI329-05) adds ``transport``: the request never landed, so it cannot
# have been billed, and a dropped connection is the most retryable failure there is.
_AUTO_RETRY_REASONS = frozenset(
    {"rate_limit", "overloaded", "server_error", "timeout", "transport"}
)

# Three attempts, ~1s then ~2s apart.
#
# **The retry budget is the whole call, not each attempt**, and that is the load-
# bearing part. Batch 234 derived ``anthropic_read_timeout_seconds`` from
# ``anthropic_max_tokens``; Batch 232 derived the generation lease from *that*
# (read + 120s) and made ``validate_timeout_ordering()`` refuse to boot unless the
# lease expires before Batch 144's 720s stale-after guard. Three attempts each
# given the full read budget would be 3x550s = 1650s against a 670s lease — a
# retry outliving its own lease, handing the artifact scope to another worker
# mid-flight, which is precisely the class of defect Batch 232 exists to remove.
#
# So a deadline is set once and each attempt gets what is left of it. A fast 529
# leaves nearly the whole budget for the real attempt; a read timeout that burns
# the budget gets no retry, correctly, because there is no time left to have one.
_MAX_ANTHROPIC_ATTEMPTS = 3
_RETRY_BACKOFF_SECONDS = 1.0
# Below this there is no point starting another attempt — connect alone is 10s.
_MIN_ATTEMPT_SECONDS = 15.0


def anthropic_http_status(reason: str) -> int:
    """HTTP status for a failed *in-request* Anthropic call (Batch 143).

    503 for a transient/retryable outage (billing/rate-limit/overload), 502 for a
    hard upstream failure — never a bare 500, so the web client parses a real JSON
    body instead of the plain-text ``Internal Server Error`` that broke it on
    2026-07-20/21.
    """
    return 503 if reason in _RETRYABLE_ANTHROPIC_REASONS else 502


def anthropic_user_message(reason: str) -> str:
    """A short, honest, retryable user-facing line for a failed Anthropic call.

    Deliberately generic — the provider's billing/credit prose never reaches the
    user; the classified ``reason`` is what goes to the logs and the admin alert.
    """
    if reason in _RETRYABLE_ANTHROPIC_REASONS:
        return "The coach is briefly unavailable. Please try again in a moment."
    return "The coach couldn't answer just now. Please try again in a moment."


def _usage_int(usage: dict[str, Any], key: str) -> int | None:
    value = usage.get(key)
    return value if isinstance(value, int) else None


def _thinking_tokens(usage: dict[str, Any]) -> int | None:
    """The thinking share of ``output_tokens``, when the provider reports it.

    Batch 233: ``max_tokens`` caps thinking and text together, and on Sonnet 5 at
    ``high`` effort thinking is the overwhelming majority of the budget — a real
    morning brief measured 16,157 output tokens of which **14,610 were thinking**
    and only ~1,547 were the prose Mark reads. Without this field a future session
    reading the logs sees a single large ``output_tokens`` and cannot tell whether
    the ceiling is under pressure from a longer brief or from a deeper think, which
    are fixed in opposite ways.
    """
    details = usage.get("output_tokens_details")
    if not isinstance(details, dict):
        return None
    return _usage_int(details, "thinking_tokens")


def thinking_tokens(usage: dict[str, Any]) -> int | None:
    """The public form of :func:`_thinking_tokens`, for the brief's eval (Batch 369.4)."""

    return _thinking_tokens(usage)


def text_from_content(content: Any) -> str:
    """The prose out of a response's content blocks, and nothing else.

    Batch 233.3: with thinking on, ``content`` also carries ``thinking`` blocks,
    and with Batch 257's tools it also carries ``tool_use`` blocks. This filter
    has always selected ``type == "text"`` and so skips both — the reasoning can
    never be concatenated into Mark's brief, and neither can a tool call. Pinned
    by a test, because it is the one place adaptive thinking could have leaked
    into user-facing prose and it is safe by design rather than by accident.

    Takes the serialized (``to_dict``) form rather than SDK block objects so the
    single-call path and the tool loop share one definition of "the answer".
    """
    text_parts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    text_parts.append(text)
    return "\n\n".join(text_parts).strip()


def _log_usage(raw: dict[str, Any], *, model_name: str) -> None:
    usage = raw.get("usage")
    if not isinstance(usage, dict):
        return
    log.info(
        "anthropic_usage",
        model_name=model_name,
        input_tokens=_usage_int(usage, "input_tokens"),
        output_tokens=_usage_int(usage, "output_tokens"),
        thinking_tokens=_thinking_tokens(usage),
        cache_creation_input_tokens=_usage_int(usage, "cache_creation_input_tokens"),
        cache_read_input_tokens=_usage_int(usage, "cache_read_input_tokens"),
    )


#: The token counts a stored usage record carries.
USAGE_COUNTERS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)


def add_usage(counters: dict[str, int], usage: Mapping[str, Any]) -> None:
    """Add one call's token counts into running job ``counters`` (Batch 341)."""
    for key in USAGE_COUNTERS:
        value = usage.get(key)
        if isinstance(value, int):
            counters[key] = counters.get(key, 0) + value


def _usage_summary(raw: Mapping[str, Any]) -> dict[str, int]:
    """Counts for one paid call, suitable for summing across a chat tool loop."""
    usage = raw.get("usage")
    if not isinstance(usage, dict):
        return {}
    counts = {key: value for key in USAGE_COUNTERS if (value := _usage_int(usage, key)) is not None}
    if (thinking := _thinking_tokens(usage)) is not None:
        counts["thinking_tokens"] = thinking
    return counts


def usage_summary(message: Mapping[str, Any]) -> dict[str, int]:
    """The token counts of one provider message, including a Message Batches result's."""
    return _usage_summary(message)


def anthropic_error_from_http_status(exc: APIStatusError) -> AnthropicApiError:
    """Parse + log an Anthropic non-2xx into a classified error (Batch 141).

    ``httpx``'s ``raise_for_status`` discarded the response body, so the *reason*
    (e.g. "Your credit balance is too low…") never reached the logs — recovering it
    on 2026-07-21 needed a manual out-of-band API call. The SDK keeps the parsed
    body on the exception (``exc.body``), so Batch 257 reads it from there instead
    of re-parsing the response; the provider's ``error.type`` / ``error.message``
    still reach the log, and the classification is byte-for-byte the same function
    it always was. The API key is never logged: it travels only in the request
    ``x-api-key`` header and is never echoed in a response body.

    The SDK raises a *subclass* per status (``RateLimitError``, ``BadRequestError``,
    …), but this deliberately keeps classifying from the status code and body
    rather than the exception class: the credit-exhaustion outage arrives as a
    ``BadRequestError`` and is only distinguishable by its message, so catching the
    subclass would re-introduce exactly the blind spot Batch 141 closed.
    """
    status_code = exc.status_code
    error_type: str | None = None
    error_message: str | None = None
    body: object | None = exc.body
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            raw_type = err.get("type")
            raw_message = err.get("message")
            error_type = raw_type if isinstance(raw_type, str) else None
            error_message = raw_message if isinstance(raw_message, str) else None
    reason = classify_anthropic_error(
        status_code, error_type=error_type, error_message=error_message
    )
    log.error(
        "anthropic_api_error",
        status_code=status_code,
        reason=reason,
        anthropic_type=error_type,
        anthropic_message=error_message,
    )
    detail = error_message or f"Anthropic API returned HTTP {status_code}."
    return AnthropicApiError(
        detail, reason=reason, status_code=status_code, anthropic_type=error_type
    )


def anthropic_error_from_transport(exc: APIConnectionError) -> AnthropicApiError:
    """Classify a transport failure that never became an HTTP response (Batch 248).

    AI238-04, and the oldest AI-layer defect in the repo. A single `client.post`
    guarded only by `except httpx.HTTPStatusError` lets every `httpx` transport
    exception escape uncaught: `main.py` registers one exception handler and it is
    not this, so a timeout reached the *user* as a bare 500 with a plain-text body
    the web client cannot parse — the exact regression Batch 143 closed for the
    HTTP-status path — and reached the *operator* as nothing at all.

    On 2026-08-30 that was seven `httpx.ReadTimeout`s between 08:59 and 09:23,
    every one classified `other`, every one a retryable failure card that failed
    again on retry. Batch 234 raised the read budget so the immediate cause is
    gone; this closes the illegibility, which is what made the outage impossible
    to read *while it was happening*.

    A timeout is not the same event as a connection refusal, and the reason slug
    keeps them apart: `timeout` is "we may already have been billed for an answer
    we hung up on" (Batch 234's finding), `transport` is "the request never
    landed". Batch 257: the SDK models that split as `APITimeoutError` inheriting
    from `APIConnectionError`, so the same two slugs come out of an `isinstance`
    on the SDK's own types rather than on `httpx`'s.
    """
    reason = "timeout" if isinstance(exc, APITimeoutError) else "transport"
    log.error(
        "anthropic_transport_error",
        reason=reason,
        exception_type=type(exc).__name__,
        # `str(exc)` on an httpx transport error is the failure mode, never the
        # payload — the API key travels in a header and is not echoed here.
        detail=str(exc),
    )
    return AnthropicApiError(
        f"Anthropic request failed at the transport: {type(exc).__name__}.",
        reason=reason,
        # No response arrived, so there is no upstream status to report. 0 says
        # "never got one" rather than inventing a plausible-looking 5xx.
        status_code=0,
    )


def anthropic_client(*, api_key: str, read: float | None = None) -> AsyncAnthropic:
    """The SDK client every Anthropic call in this app goes through (Batch 257).

    ``max_retries=0`` is the load-bearing argument. The SDK retries 408/409/429
    and 5xx twice of its own accord, and :func:`_create_with_retry` below already
    retries the reasons a retry can fix against a budget that is *the whole call*.
    Leaving the SDK's default on would nest one inside the other — up to nine
    attempts against a budget Batch 232 sized for three, with the extra ones
    invisible to the ``anthropic_call_retrying`` log line and to the deadline that
    keeps a generation inside its lease.
    """
    return AsyncAnthropic(
        api_key=api_key,
        timeout=_timeout(read=read),
        max_retries=0,
    )


def anthropic_error_from_sdk(exc: APIError) -> AnthropicApiError:
    """Classify an SDK failure that is neither a status nor a connection error.

    ``other`` rather than a retryable slug: a response the SDK could not validate
    is not a transient network event, and re-asking for it produces the same
    unparseable answer while Mark waits three times as long — the reasoning that
    already excludes ``billing`` from :data:`_AUTO_RETRY_REASONS`. ``status_code``
    is 0 for the same reason it is on the transport path: there is no upstream
    status worth reporting, and inventing a plausible-looking 5xx is worse than
    saying so.
    """
    log.error(
        "anthropic_sdk_error",
        reason="other",
        exception_type=type(exc).__name__,
        detail=str(exc),
    )
    return AnthropicApiError(
        f"Anthropic call failed inside the SDK: {type(exc).__name__}.",
        reason="other",
        status_code=0,
    )


async def _create_with_retry(
    *,
    api_key: str,
    payload: dict[str, Any],
    model_name: str,
    deadline: float | None = None,
) -> Message:
    """Call Anthropic, re-attempting only the reasons a retry can actually fix.

    Batch 248 (AI238-04). Before this there was no retry anywhere in the app:
    ``_RETRYABLE_ANTHROPIC_REASONS`` only chose which sentence Mark saw, so a
    single 529 at 06:40 cost the whole morning until the 11:00 backstop.

    One change to one function covers all nine ``generate_anthropic_text``
    callers. See ``_MAX_ANTHROPIC_ATTEMPTS`` for why the budget is the call
    rather than the attempt.

    Batch 257 swapped the transport underneath for the SDK and changed nothing
    else here. ``payload`` stays a dict rather than becoming explicit keyword
    arguments *deliberately*: "a field is absent from the request unless a caller
    passes it" is the property Batch 233 built the rollback path on and pinned
    with a test, and a dict is the shape that keeps it directly inspectable.

    ``deadline`` (Batch 261) lets a caller that makes *several* calls toward one
    answer — the tool loop — share a single budget across all of them, the way
    ``_MAX_ANTHROPIC_ATTEMPTS`` already shares one budget across retries. Left
    ``None`` (every pre-261 caller, and the single-call path today), the deadline
    is computed fresh right here and the first attempt keeps ``read=None`` —
    exactly Batch 234's budget, unchanged down to the float. A caller that passes
    its own deadline gets a first attempt sized off *that* clock instead, so a
    second round starts with what is actually left rather than a fresh 550s.
    """

    budget = settings.anthropic_read_timeout_seconds
    shared_deadline = deadline is not None
    if deadline is None:
        deadline = time.monotonic() + budget
    last: AnthropicApiError | None = None

    for attempt in range(1, _MAX_ANTHROPIC_ATTEMPTS + 1):
        if attempt == 1 and not shared_deadline:
            # The common path: the first attempt gets the budget itself, so
            # nothing about Batch 234's behaviour changed.
            remaining: float | None = None
        else:
            remaining = deadline - time.monotonic()
            if remaining < _MIN_ATTEMPT_SECONDS:
                # Reached either on a shared deadline that a prior round already
                # spent down, or on a retry that would start after the same
                # deadline used to be checked only before sleeping. There is no
                # point starting an attempt with next to no read budget left.
                log.warning(
                    "anthropic_call_not_retried",
                    model_name=model_name,
                    attempt=attempt,
                    cause="budget_exhausted",
                    budget_seconds=budget,
                )
                raise (
                    last
                    if last is not None
                    else AnthropicApiError(
                        "Anthropic call budget was exhausted before this attempt could start.",
                        reason="timeout",
                        status_code=0,
                    )
                )
        try:
            async with anthropic_client(api_key=api_key, read=remaining) as client:
                # ``messages.create`` is overloaded on ``stream``, so a ``**dict``
                # expansion cannot be checked against it. The untyped local is the
                # cost of keeping the payload a dict (see the docstring); the
                # return is annotated, so everything downstream stays typed.
                create: Any = client.messages.create
                message: Message = await create(**payload)
                return message
        except APIStatusError as exc:
            error = anthropic_error_from_http_status(exc)
        except APIConnectionError as exc:
            error = anthropic_error_from_transport(exc)
        except APIError as exc:
            # The clause that keeps Batch 248's lesson true under the SDK. Its
            # hierarchy has two members outside the two above —
            # ``APIResponseValidationError`` and ``APIWebhookValidationError`` —
            # and without this they would escape ``generate_anthropic_text``
            # entirely, reaching Mark as the bare unparseable 500 that AI238-04
            # existed to remove and the operator as nothing at all. Exactly the
            # shape of the old bug, in a new library.
            error = anthropic_error_from_sdk(exc)
        last = error

        if error.reason not in _AUTO_RETRY_REASONS or attempt == _MAX_ANTHROPIC_ATTEMPTS:
            raise error
        delay = _RETRY_BACKOFF_SECONDS * (2 ** (attempt - 1))
        if deadline - time.monotonic() - delay < _MIN_ATTEMPT_SECONDS:
            log.warning(
                "anthropic_call_not_retried",
                model_name=model_name,
                reason=error.reason,
                attempt=attempt,
                cause="budget_exhausted",
                budget_seconds=budget,
            )
            raise error
        log.warning(
            "anthropic_call_retrying",
            model_name=model_name,
            reason=error.reason,
            attempt=attempt,
            max_attempts=_MAX_ANTHROPIC_ATTEMPTS,
            delay_seconds=delay,
            remaining_seconds=round(deadline - time.monotonic(), 1),
        )
        await asyncio.sleep(delay)

    # Unreachable: the loop either returns or raises on its final attempt. Kept so
    # the contract is total rather than relying on the reader to prove it.
    raise (
        last
        if last is not None
        else AnthropicApiError(
            "Anthropic call failed with no recorded error.", reason="other", status_code=0
        )
    )


#: Constraints Anthropic's structured-output grammar does not accept. Anthropic's
#: own SDK helpers strip these before sending and then validate the response
#: against the original model; this repo keeps a thin HTTP boundary, so it makes
#: the same split explicitly — the provider gets grammar-supported structure, and
#: ``model_validate`` retains every length/range constraint locally.
#:
#: Batch 253 (AI238-10) moved this out of ``longitudinal_analysis`` so the second
#: structured caller could not re-derive it.
UNSUPPORTED_SCHEMA_CONSTRAINTS = frozenset(
    {
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "uniqueItems",
        "pattern",
    }
)


def anthropic_schema(model: type[BaseModel]) -> dict[str, Any]:
    """A Pydantic model's JSON Schema in Anthropic's supported subset."""

    def transform(value: Any) -> Any:
        if isinstance(value, list):
            return [transform(item) for item in value]
        if not isinstance(value, dict):
            return value
        return {
            key: transform(item)
            for key, item in value.items()
            if key not in UNSUPPORTED_SCHEMA_CONSTRAINTS
        }

    schema = transform(model.model_json_schema(by_alias=True))
    if not isinstance(schema, dict):  # pragma: no cover - Pydantic always returns an object
        raise TypeError("Model JSON schema was not an object.")
    return schema


def build_messages_payload(
    *,
    model_name: str,
    max_tokens: int,
    system_prompt: AnthropicSystemPrompt,
    messages: list[dict[str, Any]],
    thinking: AnthropicThinking | None = None,
    effort: str | None = None,
    output_schema: dict[str, Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The one place a Messages request is assembled (Batch 257).

    Both callers in this module go through it, so the properties earlier batches
    fought for hold on the tool path for free rather than by being remembered:

    * **A field is absent unless passed** (Batch 233). ``thinking`` and
      ``output_config`` are the only wire-format difference between this app on
      Sonnet 5 and this app as it was on Sonnet 4.6, so the rollback stays a
      settings change rather than a code change.
    * **``effort`` and ``format`` are two keys of one ``output_config``** (Batch
      253, AI238-10). Assigning it wholesale for either silently drops the other,
      which for a structured caller turns a schema-constrained response back into
      prose with nothing failing until the parse does. ``test_batch253_hygiene``
      greps this module's source for that pattern, and it caught the tool loop
      re-introducing it.
    """
    payload: dict[str, Any] = {
        "model": model_name,
        "max_tokens": max_tokens,
        "system": system_prompt,
        "messages": messages,
    }
    if tools is not None:
        payload["tools"] = tools
    if tool_choice is not None:
        payload["tool_choice"] = tool_choice
    if thinking is not None:
        payload["thinking"] = thinking
    output_config: dict[str, Any] = {}
    if effort is not None:
        output_config["effort"] = effort
    if output_schema is not None:
        output_config["format"] = {"type": "json_schema", "schema": output_schema}
    if output_config:
        payload["output_config"] = output_config
    return payload


def _raise_on_refusal(stop_reason: str | None, error_cls: type[Exception]) -> None:
    """A refusal is a failed call, whatever text came before it (Batch 341, AI329-05).

    A ``refusal`` stop can carry the text written before the model stopped. Returned,
    it would be stored as a whole brief or answer with its end missing, the same harm
    as the ``max_tokens`` truncation above, so it fails the same way.
    """
    if stop_reason == "refusal":
        raise error_cls("Claude stopped with a refusal before completing.")


async def generate_anthropic_text(
    *,
    api_key: str,
    model_name: str,
    max_tokens: int,
    system_prompt: AnthropicSystemPrompt,
    user_prompt: str,
    error_cls: type[Exception],
    prior_messages: list[dict[str, str]] | None = None,
    thinking: AnthropicThinking | None = None,
    effort: str | None = None,
    output_schema: dict[str, Any] | None = None,
) -> AnthropicTextResult:
    """``prior_messages`` (optional) carries earlier user/assistant turns before
    ``user_prompt`` for a multi-turn conversation (Batch 119's brief follow-up
    chat); single-turn callers omit it and behave exactly as before. ``system_prompt``
    may be the original string form or an Anthropic system-block list when a caller
    needs a cache breakpoint.

    ``thinking`` and ``effort`` (Batch 233.3) are **absent from the payload unless
    passed**, so a caller that supplies neither produces a byte-identical request to
    the pre-233 one. That is the rollback path, and it is pinned by a test: the two
    fields are the only wire-format difference between running this app on Sonnet 5
    and running it as it was on Sonnet 4.6.

    A non-2xx from Anthropic raises :class:`AnthropicApiError` (with a classified
    ``reason``); a well-formed response that is unusable (max_tokens, no text, not a
    JSON object) still raises the caller's ``error_cls`` as before.
    """
    messages: list[dict[str, Any]] = [
        *(prior_messages or []),
        {"role": "user", "content": user_prompt},
    ]
    payload = build_messages_payload(
        model_name=model_name,
        max_tokens=max_tokens,
        system_prompt=system_prompt,
        messages=messages,
        thinking=thinking,
        effort=effort,
        output_schema=output_schema,
    )
    message = await _create_with_retry(api_key=api_key, payload=payload, model_name=model_name)
    raw = message.to_dict()

    if message.stop_reason == "max_tokens":
        raise error_cls("Claude response hit max_tokens before completing.")
    _raise_on_refusal(message.stop_reason, error_cls)

    output = text_from_content(raw.get("content"))
    if not output:
        raise error_cls("Claude response did not contain text output.")

    model = raw.get("model")
    resolved_model = model if isinstance(model, str) else model_name
    _log_usage(raw, model_name=resolved_model)
    return AnthropicTextResult(
        output_markdown=output,
        raw_response=raw,
        model_name=resolved_model,
        usage=_usage_summary(raw),
    )


# ---------------------------------------------------------------------------
# Batch 257 — the tool loop
# ---------------------------------------------------------------------------

#: API calls one answer may take, tool rounds included. Three rounds is two
#: chances to fetch and then answer; the cap exists because chat runs the model
#: call **in-request** (``ask_coach``), so every extra round trip is time Mark
#: spends watching a spinner.
MAX_TOOL_ROUNDS = 3

#: Tool calls one answer may execute, across all rounds. Parallel calls in one
#: round count individually — a round that asks for three lookups spends three.
MAX_TOOL_USES = 4

#: The one continuation an empty answer gets (Decision #514), in the words of
#: Anthropic's stop-reason guide: a new user message after the tool results.
EMPTY_ANSWER_CONTINUATION = "Please continue"

#: Batch 416: said inside the result of an answer's last lookup. Two answers spent both their
#: goes at looking things up and closed on the lookup they wanted next ("I'll check…"): the
#: last request goes out with lookups off, and nothing had told the model so. It has to
#: travel in the result itself: a text block after the results is a known cause of the empty
#: answers above (Anthropic's stop-reason guide).
LAST_LOOKUP_NOTE: Final = (
    "That was the last lookup for this answer. Write the answer now from what you have, and "
    "say what you could not check."
)

#: Batch 416: the least time a second go is started with. Half of his answers take under
#: 21 seconds and nine in ten under 56, and a second go has looked everything up already.
MIN_SECOND_GO_SECONDS: Final = 30.0

#: Batch 403 (Decision #525): the setting that turns thinking off, on the models known to
#: accept it. Claude Sonnet 5 does; Claude Sonnet 5.5 rejects ``disabled`` (its off setting is
#: ``between_tools``) and Claude Opus 5.5 cannot turn thinking off, so a model not listed keeps
#: #514's single retry. Inside a tool loop the API does not refuse the change: it runs that one
#: request without thinking ("mid-turn conflicts degrade gracefully", Anthropic's thinking
#: guide), which is the point.
THINKING_OFF: Final[dict[str, AnthropicThinking]] = {"claude-sonnet-5": {"type": "disabled"}}


def thinking_off_for(
    model_name: str, thinking: AnthropicThinking | None
) -> AnthropicThinking | None:
    """The thinking setting for an empty answer's last try, or ``None`` for no last try."""

    if thinking is not None and thinking.get("type") == "disabled":
        return None
    return THINKING_OFF.get(model_name)


async def generate_anthropic_text_with_tools(
    *,
    api_key: str,
    model_name: str,
    max_tokens: int,
    system_prompt: AnthropicSystemPrompt,
    user_prompt: str,
    error_cls: type[Exception],
    tools: list[dict[str, Any]],
    execute_tool: ToolExecutor,
    prior_messages: list[dict[str, Any]] | None = None,
    thinking: AnthropicThinking | None = None,
    effort: str | None = None,
    max_tool_rounds: int = MAX_TOOL_ROUNDS,
    max_tool_uses: int = MAX_TOOL_USES,
    check_answer: Callable[[str], str | None] | None = None,
    answer_within_seconds: float | None = None,
) -> AnthropicTextResult:
    """``generate_anthropic_text``, plus the loop that lets the model fetch.

    A manual loop rather than the SDK's ``tool_runner``, for two reasons that are
    about this app rather than about taste. The runner is beta and drives its own
    loop, so the shared-deadline retry every call here goes through — the one
    Batch 232 sized against the generation lease — would have to be rebuilt
    around it. And the runner would own the request shape, which is where
    ``thinking``/``effort``/``cache_control`` are decided. The caller owns each
    tool's authority: history lookups are read-only, while Batch 345's one
    pass-on tool emits a bounded admin alert through its own executor.

    Three rules the provider cares about, all load-bearing:

    * **Every** ``tool_result`` goes back in a **single** user message. Splitting
      them across messages trains the model out of asking for parallel calls,
      which is the one thing that keeps a two-lookup answer to one round trip.
    * The assistant turn is appended as the model's own ``content``, unedited —
      thinking blocks included. Re-serialising only the parts that look useful is
      how a harness silently invalidates its own history.
    * A failed tool returns ``is_error``; it is never dropped.

    The last round is sent with ``tool_choice: {"type": "none"}`` so the answer
    cannot be another lookup. That is cheap here on purpose: a ``tool_choice``
    change invalidates only the *messages* cache, and this path's breakpoints are
    both in ``system``.

    **An empty answer gets one continuation (Decision #514).** On 26 Nov 2026 a
    coach answer spent its three rounds and the last came back as thinking only:
    ``end_turn`` with two non-thinking tokens and no text, so Mark got an error
    instead of an answer. Anthropic's stop-reason guide names this shape ("exactly
    2-3 tokens with no content", typically after tool results) and its recovery:
    a continuation prompt in a new user message, never the empty response sent
    back. So an ``end_turn`` with no text sends :data:`EMPTY_ANSWER_CONTINUATION`
    once, tools off and thinking unchanged (thinking does not toggle inside a
    turn), under the same deadline; the empty response is not echoed.

    **A second empty answer gets one last try with thinking off (Decision #525).** On
    5 Dec 2026 the continuation came back as reasoning only too (3,118 of 3,121 output
    tokens thinking) and Mark got an error. So on a model that accepts it
    (:data:`THINKING_OFF`), and unless thinking is already off, the same messages are sent
    once more with thinking off and tools off. A third empty answer fails as before, so
    this never loops.

    **One deadline for the whole answer, not one per round (Batch 261).** Before
    this, every round called ``_create_with_retry`` with no deadline of its own,
    so each restarted the full ``anthropic_read_timeout_seconds`` budget — three
    rounds could take three times as long as the single-call path, in-request,
    with Mark watching. A single ``deadline`` computed once here and threaded
    into every round makes the *answer* bounded rather than each of its calls;
    the single-call path (``generate_anthropic_text``) never passes one and is
    unchanged.

    **The tool-use cap is enforced within a round, not just between them
    (Batch 261).** ``max_tool_uses`` is documented as the calls one answer may
    *execute*, but a round's calls used to run in full before the count was
    checked, so a round asking for more parallel lookups than the cap allows
    spent all of them and the cap only gated the round after. Excess calls in an
    over-budget round are now refused as ``is_error`` results the model can
    recover from — a dropped ``tool_use`` is a 400 on the next turn — rather
    than executed.

    **An answer the caller can see is wrong gets one second go (Batch 416).**
    ``check_answer`` returns what to tell the model about a fault in the text, or
    ``None``. A fault sends the answer back as its own turn with that note after it,
    tools off, once. The second answer is used only if it passes the same check;
    otherwise, and on any error, refusal or timeout, the first stands, so a check can
    cost time but never an answer. ``answer_within_seconds`` is how long the caller
    allows the whole answer, from its start: the second go gets what is left of it, and
    is not started with less than :data:`MIN_SECOND_GO_SECONDS`.
    """
    started = time.monotonic()
    messages: list[dict[str, Any]] = [
        *(prior_messages or []),
        {"role": "user", "content": user_prompt},
    ]
    tool_uses = 0
    api_calls = 0
    usage_totals: dict[str, int] = {}
    raw: dict[str, Any] = {}
    deadline = started + settings.anthropic_read_timeout_seconds

    async def send(
        tool_choice: dict[str, Any] | None, *, thinking_now: AnthropicThinking | None = None
    ) -> dict[str, Any]:
        """One paid call of this answer: under the shared deadline, counted, and
        loud on a cut-off or a refusal. Returns the serialized response."""
        nonlocal api_calls
        message = await _create_with_retry(
            api_key=api_key,
            payload=build_messages_payload(
                model_name=model_name,
                max_tokens=max_tokens,
                system_prompt=system_prompt,
                messages=messages,
                thinking=thinking_now if thinking_now is not None else thinking,
                effort=effort,
                tools=tools,
                tool_choice=tool_choice,
            ),
            model_name=model_name,
            deadline=deadline,
        )
        api_calls += 1
        response = message.to_dict()
        _log_usage(response, model_name=_resolved_model(response, model_name))
        for key, value in _usage_summary(response).items():
            usage_totals[key] = usage_totals.get(key, 0) + value
        if message.stop_reason == "max_tokens":
            raise error_cls("Claude response hit max_tokens before completing.")
        _raise_on_refusal(message.stop_reason, error_cls)
        return response

    for round_index in range(1, max_tool_rounds + 1):
        exhausted = tool_uses >= max_tool_uses or round_index == max_tool_rounds
        raw = await send({"type": "none"} if exhausted else None)

        calls = _tool_use_blocks(raw)
        if not calls:
            break

        messages.append({"role": "assistant", "content": raw.get("content", [])})
        allowed = calls[: max(0, max_tool_uses - tool_uses)]
        refused = calls[len(allowed) :]
        results = [
            (
                await execute_tool(
                    tool_use_id=str(call.get("id")),
                    name=str(call.get("name")),
                    payload=call.get("input"),
                )
            ).to_block()
            for call in allowed
        ] + [
            ToolResult(
                tool_use_id=str(call.get("id")),
                content="Tool-call budget for this answer is exhausted.",
                is_error=True,
            ).to_block()
            for call in refused
        ]
        tool_uses += len(allowed)
        if tool_uses >= max_tool_uses or round_index + 1 >= max_tool_rounds:
            results[-1] = _with_note(results[-1], LAST_LOOKUP_NOTE)
        log.info(
            "anthropic_tool_round",
            model_name=model_name,
            round=round_index,
            tools=[str(call.get("name")) for call in calls],
            errors=sum(1 for block in results if block.get("is_error")),
            refused=len(refused),
            tool_uses=tool_uses,
        )
        messages.append({"role": "user", "content": results})

    output = text_from_content(raw.get("content"))
    if not output and raw.get("stop_reason") == "end_turn":
        content = raw.get("content")
        log.warning(
            "anthropic_empty_answer",
            model_name=model_name,
            api_calls=api_calls,
            tool_uses=tool_uses,
            blocks=[
                str(block.get("type"))
                for block in (content if isinstance(content, list) else [])
                if isinstance(block, dict)
            ],
        )
        messages.append({"role": "user", "content": EMPTY_ANSWER_CONTINUATION})
        raw = await send({"type": "none"})
        output = text_from_content(raw.get("content"))
        log.info("anthropic_empty_answer_continued", model_name=model_name, answered=bool(output))
        off = thinking_off_for(model_name, thinking)
        if not output and raw.get("stop_reason") == "end_turn" and off is not None:
            raw = await send({"type": "none"}, thinking_now=off)
            output = text_from_content(raw.get("content"))
            log.info(
                "anthropic_empty_answer_thinking_off", model_name=model_name, answered=bool(output)
            )
    if not output:
        raise error_cls("Claude response did not contain text output.")
    if check_answer is not None and (note := check_answer(output)) is not None:
        allowed_seconds = (
            answer_within_seconds
            if answer_within_seconds is not None
            else settings.anthropic_read_timeout_seconds
        )
        left = allowed_seconds - (time.monotonic() - started)
        used = False
        if left >= MIN_SECOND_GO_SECONDS:
            messages.append({"role": "assistant", "content": raw.get("content", [])})
            messages.append({"role": "user", "content": note})
            try:
                async with asyncio.timeout(left):
                    again = await send({"type": "none"})
            except Exception as exc:
                # The first answer is worth more than none: he asked, and it was written.
                log.warning(
                    "anthropic_second_go_failed",
                    model_name=model_name,
                    error=type(exc).__name__,
                )
            else:
                second = text_from_content(again.get("content"))
                if second and check_answer(second) is None:
                    raw, output, used = again, second, True
        log.info(
            "anthropic_answer_checked",
            model_name=model_name,
            second_answer_used=used,
            seconds_left=round(left),
        )
    resolved_model = _resolved_model(raw, model_name)
    return AnthropicTextResult(
        output_markdown=output,
        raw_response=raw,
        model_name=resolved_model,
        tool_uses=tool_uses,
        api_calls=api_calls,
        usage=usage_totals,
    )


def _with_note(result: dict[str, Any], note: str) -> dict[str, Any]:
    """A tool result with the app's note after what the lookup found, in the same result."""
    found = result.get("content")
    blocks = [{"type": "text", "text": found}] if isinstance(found, str) and found else []
    return {**result, "content": [*blocks, {"type": "text", "text": note}]}


def _resolved_model(raw: dict[str, Any], fallback: str) -> str:
    model = raw.get("model")
    return model if isinstance(model, str) else fallback


def _tool_use_blocks(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """The ``tool_use`` blocks of one response, in the order the model asked.

    ``input`` arrives already parsed by the SDK; it is never string-matched. The
    4.6+ models vary their JSON escaping inside tool inputs, so matching on the
    serialized form is a bug that only shows up on some inputs.
    """
    content = raw.get("content")
    if not isinstance(content, list):
        return []
    return [item for item in content if isinstance(item, dict) and item.get("type") == "tool_use"]
