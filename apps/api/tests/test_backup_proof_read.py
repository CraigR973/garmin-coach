"""Decision #515: the daily backup drill reads GitHub with a token, and says why it cannot.

On 28 Nov 2026 the drill failed at 05:00 UTC: GitHub answered its anonymous request
with ``403 rate limit exceeded`` (60 an hour per IP, and Railway's IP is shared). The
backup and the last restore proof were fine, but the drill called any read problem
"proof unavailable" and the job report alarmed. It now trusts the last proof it verified
until that proof is eight days old, and names the cause in a fixed code.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from src import scheduler
from src.config import settings
from src.models.operations import JobRun
from src.services import backup_proof
from src.services.backup_proof import (
    TRANSIENT_READ_FAILURES,
    ProofUnreadableError,
    carried_proof,
    check_offsite_proof,
)
from src.services.job_ledger_freshness import collect_watchdog_report
from src.services.job_runs import JobStatus

Handler = Callable[[httpx.Request], httpx.Response]
TOKEN = "t" * 24
NOW = datetime(2026, 12, 1, 5, 0, tzinfo=UTC)


def _runs(conclusion: str = "success") -> dict[str, Any]:
    started = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    return {
        "workflow_runs": [
            {
                "id": 77,
                "run_number": 3,
                "head_branch": "main",
                "event": "schedule",
                "head_repository": {"full_name": "CraigR973/garmin-coach"},
                "status": "completed",
                "conclusion": conclusion,
                "created_at": started,
                "updated_at": started,
            }
        ]
    }


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> Callable[[Handler], list[httpx.Request]]:
    """Answer the drill's GitHub request from a handler, recording each request."""

    def install(handler: Handler) -> list[httpx.Request]:
        seen: list[httpx.Request] = []
        real_client = httpx.AsyncClient

        def record(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return handler(request)

        monkeypatch.setattr(
            backup_proof.httpx,
            "AsyncClient",
            lambda **kwargs: real_client(transport=httpx.MockTransport(record), **kwargs),
        )
        return seen

    return install


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("token", "header"), [("", None), ("  ", None), (f" {TOKEN}\n", f"Bearer {TOKEN}")]
)
async def test_the_token_is_sent_only_when_it_is_set(
    monkeypatch: pytest.MonkeyPatch,
    github: Callable[[Handler], list[httpx.Request]],
    token: str,
    header: str | None,
) -> None:
    monkeypatch.setattr(settings, "backup_proof_github_token", token)
    seen = github(lambda _: httpx.Response(200, json=_runs()))
    counters = await check_offsite_proof()
    assert counters["verified_run_id"] == 77
    assert len(seen) == 1
    assert seen[0].headers.get("authorization") == header


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(403, headers={"x-ratelimit-remaining": "0"}), "rate_limited"),
        # What 28 Nov's drill got: the log shows only the reason phrase.
        (httpx.Response(403, extensions={"reason_phrase": b"rate limit exceeded"}), "rate_limited"),
        (httpx.Response(403, headers={"retry-after": "60"}), "rate_limited"),
        (httpx.Response(429), "rate_limited"),
        (httpx.Response(401), "token_rejected"),
        (httpx.Response(403, headers={"x-ratelimit-remaining": "4999"}), "forbidden"),
        (httpx.Response(404), "not_found"),
        (httpx.Response(301), "unexpected_status"),
        (httpx.Response(502), "github_error"),
        (httpx.Response(200, json={"unexpected": []}), "bad_response"),
        (httpx.Response(200, text="<html>not json"), "bad_response"),
    ],
)
async def test_a_read_that_fails_is_named_by_a_fixed_code(
    github: Callable[[Handler], list[httpx.Request]], response: httpx.Response, reason: str
) -> None:
    github(lambda _: response)
    with pytest.raises(ProofUnreadableError) as caught:
        await check_offsite_proof()
    assert caught.value.reason == reason
    # Only the code: no status text, body or header reaches the log or the email.
    assert str(caught.value) == reason


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout])
async def test_an_unreachable_github_is_named(
    github: Callable[[Handler], list[httpx.Request]], error: type[httpx.TransportError]
) -> None:
    def fail(_: httpx.Request) -> httpx.Response:
        raise error("private network detail")

    github(fail)
    with pytest.raises(ProofUnreadableError, match="^github_unreachable$"):
        await check_offsite_proof()


@pytest.mark.asyncio
async def test_a_failed_proof_is_a_verified_answer_not_a_read_problem(
    github: Callable[[Handler], list[httpx.Request]],
) -> None:
    """Nothing is carried past a newer failure GitHub can show us."""
    github(lambda _: httpx.Response(200, json=_runs(conclusion="failure")))
    with pytest.raises(RuntimeError, match="backup_restore_latest_run_failed") as caught:
        await check_offsite_proof()
    assert not isinstance(caught.value, ProofUnreadableError)


# --- carrying the last verified proof -------------------------------------------------


def _drill(at: datetime, status: str = "succeeded", **counters: int) -> JobRun:
    naive = at.replace(tzinfo=None)
    return JobRun(
        job_name="backup-drill",
        scheduled_window_start_utc=naive - timedelta(minutes=5),
        scheduled_window_end_utc=naive + timedelta(minutes=5),
        started_at_utc=naive,
        finished_at_utc=naive,
        status=status,
        counters=counters,
    )


async def _session_with(
    db_conn: AsyncConnection, *rows: JobRun
) -> async_sessionmaker[AsyncSession]:
    factory = async_sessionmaker(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )
    async with factory() as session:
        await session.execute(delete(JobRun).where(JobRun.job_name == "backup-drill"))
        session.add_all(rows)
        await session.commit()
    return factory


def _epoch(at: datetime) -> int:
    return int(at.timestamp())


@pytest.mark.asyncio
async def test_the_newest_verified_proof_is_carried_with_its_real_age(
    db_conn: AsyncConnection,
) -> None:
    proof = NOW - timedelta(days=3)
    factory = await _session_with(
        db_conn,
        _drill(NOW - timedelta(days=9), verified_run_id=1, proof_started_epoch=1),
        _drill(NOW - timedelta(days=1), verified_run_id=9, proof_started_epoch=_epoch(proof)),
        # The read that failed today is not a source of truth.
        _drill(NOW - timedelta(hours=1), status="failed"),
    )
    async with factory() as session:
        carried = await carried_proof(session, now=NOW)
    assert carried == {
        "verified_run_id": 9,
        "proof_started_epoch": _epoch(proof),
        "proof_age_seconds": 3 * 86400,
        "carried_forward": 1,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("age", "carried"),
    [
        (timedelta(days=8) - timedelta(seconds=1), True),
        (timedelta(days=8) + timedelta(seconds=1), False),
        (timedelta(seconds=-60), False),
    ],
)
async def test_a_proof_is_carried_only_inside_the_eight_days(
    db_conn: AsyncConnection, age: timedelta, carried: bool
) -> None:
    factory = await _session_with(
        db_conn,
        _drill(NOW - timedelta(hours=1), verified_run_id=5, proof_started_epoch=_epoch(NOW - age)),
    )
    async with factory() as session:
        assert (await carried_proof(session, now=NOW) is not None) is carried


@pytest.mark.asyncio
async def test_nothing_is_carried_without_a_verified_proof(db_conn: AsyncConnection) -> None:
    factory = await _session_with(
        db_conn,
        # A success that recorded no proof, and a failed run that looks like one.
        _drill(NOW - timedelta(hours=2)),
        _drill(
            NOW - timedelta(hours=1),
            status="failed",
            verified_run_id=4,
            proof_started_epoch=_epoch(NOW - timedelta(days=1)),
        ),
    )
    async with factory() as session:
        assert await carried_proof(session, now=NOW) is None


@pytest.mark.asyncio
async def test_a_carried_proof_keeps_the_watchdog_clear_until_eight_days(
    db_conn: AsyncConnection,
) -> None:
    """Carrying never extends the window: the original proof's own start still decides."""
    for days, unproved in ((7, False), (9, True)):
        started = NOW - timedelta(days=days)
        factory = await _session_with(
            db_conn,
            _drill(
                NOW - timedelta(minutes=5),
                verified_run_id=5,
                proof_started_epoch=_epoch(started),
                carried_forward=1,
            ),
        )
        async with factory() as session:
            problems = (await collect_watchdog_report(session, now_utc=NOW)).problems
        assert ("backup_restore_unproved" in problems) is unproved


# --- the job --------------------------------------------------------------------------

CARRIED = {
    "verified_run_id": 9,
    "proof_started_epoch": 1,
    "proof_age_seconds": 3 * 86400,
    "carried_forward": 1,
}


async def _run_job(
    reason: str, *, carried: dict[str, int] | None
) -> tuple[Any, MagicMock, MagicMock]:
    log, notify = MagicMock(), MagicMock()
    with (
        patch.object(
            scheduler, "check_offsite_proof", AsyncMock(side_effect=ProofUnreadableError(reason))
        ),
        patch.object(scheduler, "carried_proof", AsyncMock(return_value=carried)),
        patch.object(scheduler, "AsyncSessionLocal", _FakeSession),
        patch.object(scheduler, "log", log),
        patch.object(scheduler.operator_email, "notify", notify),
    ):
        result = await scheduler.run_backup_restore_drill()
    return result, log, notify


class _FakeSession:
    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", sorted(TRANSIENT_READ_FAILURES))
async def test_a_transient_read_failure_carries_the_proof_quietly(reason: str) -> None:
    """28 Nov's false alarm: GitHub could not be read, but the proof was still valid."""
    result, log, notify = await _run_job(reason, carried=CARRIED)
    assert result.status == JobStatus.succeeded
    assert result.counters == CARRIED
    log.warning.assert_called_once()
    assert log.warning.call_args.kwargs["reason"] == reason
    log.error.assert_not_called()
    notify.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason", ["token_rejected", "forbidden", "not_found", "bad_response", "unexpected_status"]
)
async def test_a_read_failure_that_will_not_heal_itself_emails_craig(reason: str) -> None:
    """The proof still counts, but someone has to fix the check inside the eight days."""
    result, _, notify = await _run_job(reason, carried=CARRIED)
    assert result.status == JobStatus.succeeded
    notify.assert_called_once()
    kind, summary = notify.call_args.args
    assert kind == "backup" and "cannot read GitHub" in summary
    assert notify.call_args.kwargs["details"] == {"reason": f"offsite_proof_{reason}"}


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["rate_limited", "token_rejected", "github_unreachable"])
async def test_no_proof_to_carry_fails_and_alerts_with_the_cause(reason: str) -> None:
    result, log, notify = await _run_job(reason, carried=None)
    assert result.status == JobStatus.failed
    assert result.reason == "backup_restore_drill_failed"
    assert result.exit_code == 1
    log.error.assert_called_once_with(
        "operator backup alert",
        kind="backup_restore_drill_failed",
        reason=f"offsite_proof_{reason}",
        alert_route="provider_log_or_external_monitor",
    )
    assert notify.call_args.kwargs["details"] == {"reason": f"offsite_proof_{reason}"}


@pytest.mark.asyncio
async def test_a_database_fault_while_carrying_is_not_a_pass() -> None:
    class _Broken:
        async def __aenter__(self) -> None:
            raise OSError("database is unreachable")

        async def __aexit__(self, *exc: object) -> None:
            return None

    with (
        patch.object(
            scheduler,
            "check_offsite_proof",
            AsyncMock(side_effect=ProofUnreadableError("rate_limited")),
        ),
        patch.object(scheduler, "AsyncSessionLocal", _Broken),
        patch.object(scheduler, "log", MagicMock()),
        patch.object(scheduler.operator_email, "notify", MagicMock()) as notify,
    ):
        result = await scheduler.run_backup_restore_drill()
    assert result.status == JobStatus.failed
    assert notify.call_args.kwargs["details"] == {"reason": "offsite_proof_rate_limited"}
