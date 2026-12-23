"""Batch 391. Exercise real ledger reads and the public/rollback boundaries offline."""

import runpy
import sys
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src.main import app
from src.models.operations import JobRun
from src.routers import health
from src.services import daily_review
from src.services import review_monitor as monitor
from src.services.job_ledger_freshness import WatchdogReport
from src.services.job_runs import scheduled_window
from src.tools import loop_ship
from tests.test_batch_390_improvement_queue import _factory

REVIEW, DIGEST = monitor.REVIEW, monitor.DIGEST
SUNDAY = date(2026, 12, 27)
TOTALS = dict(reads=2, packets=1, chats=3, answers=2, ratings=0, checkIns=1, findings=3)
GOOD = dict(TOTALS, weekly=1, pending=0, skipped=0, blocked=0)
GOOD.update({f"expected_{k}": v for k, v in TOTALS.items()})
SENT = dict(sent=2, parts=2, ci_incomplete=0, ci_checked=0, ci_failed_deployments=0)
BASE = "/api/v1/health/"


@pytest.mark.parametrize("key", list(GOOD))
def test_each_review_counter_required_and_checked(key: str) -> None:
    assert monitor.complete(REVIEW, SUNDAY, "succeeded", GOOD)
    for value in (None, True, -1, "0", GOOD[key] + 1):
        assert not monitor.complete(REVIEW, SUNDAY, "succeeded", GOOD | {key: value})
    assert not monitor.complete(
        REVIEW, SUNDAY, "succeeded", {k: v for k, v in GOOD.items() if k != key}
    )


@pytest.mark.parametrize(
    "value",
    [
        None,
        [],
        GOOD | dict(weekly=0),
        GOOD | dict(packets=31, expected_packets=31, reads=31, expected_reads=31),
        GOOD | dict(answers=4, expected_answers=4),
        GOOD | dict(packets=3, expected_packets=3),
    ],
)
def test_sunday_requires_pattern_and_possible_totals(value: object) -> None:
    assert not monitor.complete(REVIEW, SUNDAY, "succeeded", value)


@pytest.mark.parametrize(
    "change",
    [
        dict(parts=0, sent=0),
        dict(sent=1),
        dict(sent=3),
        dict(sent=False),
        dict(parts=None),
        dict(ci_checked=None),
        dict(ci_failed_deployments=-1),
        dict(ci_incomplete=1),
        dict(ci_incomplete=False),
        dict(ci_incomplete=None),
    ],
)
def test_digest_needs_all_parts_and_complete_evidence(change: dict) -> None:
    assert not monitor.complete(DIGEST, SUNDAY, "succeeded", SENT | change)
    assert monitor.complete(DIGEST, SUNDAY, "succeeded", SENT)
    assert monitor.complete(DIGEST, SUNDAY, "succeeded", SENT | dict(ci_failed_deployments=1))


@pytest.mark.parametrize("status", ["degraded", "failed", "skipped", "unknown"])
def test_status_overrides_counters(status: str) -> None:
    for job, counters in [(REVIEW, GOOD), (DIGEST, SENT)]:
        assert not monitor.complete(job, SUNDAY, status, counters)


async def add(
    session: AsyncSession,
    job: str,
    at: datetime,
    counts: dict,
    status: str = "succeeded",
    duration: int = 0,
) -> None:
    lo, hi = scheduled_window(job, at)
    session.add(
        JobRun(
            job_name=job,
            scheduled_window_start_utc=lo,
            scheduled_window_end_utc=hi,
            started_at_utc=at,
            finished_at_utc=at + timedelta(minutes=duration),
            status=status,
            counters=counts,
        )
    )
    await session.flush()


async def test_first_contracts_and_real_report(db_conn: AsyncConnection) -> None:
    async with _factory(db_conn)() as session:
        now = datetime(2026, 12, 22, 22, 15)
        assert await monitor.healthy(session, REVIEW, now - timedelta(seconds=1))
        assert not await monitor.healthy(session, REVIEW, now)
        report = daily_review.Report(**dict.fromkeys(TOTALS, 0), weekly=False, blocked=0, skipped=0)
        await daily_review.record_report(session, report, now + timedelta(minutes=1))
        assert await monitor.healthy(session, REVIEW, now + timedelta(minutes=1))
        await add(session, REVIEW, now + timedelta(minutes=2), GOOD | dict(weekly=0))
        assert not await monitor.healthy(session, REVIEW, now + timedelta(hours=3))
        await add(session, DIGEST, datetime(2026, 12, 20, 19), dict(sent=1))
        assert await monitor.healthy(session, DIGEST, datetime(2026, 12, 27, 20, 14, 59))
        assert not await monitor.healthy(session, DIGEST, datetime(2026, 12, 27, 20, 15))


@pytest.mark.parametrize(
    ("day", "offset"),
    [
        (date(2027, 3, 28), 1),
        (date(2027, 10, 31), 0),
        (date(2027, 7, 4), 1),
        (SUNDAY, 0),
    ],
)
async def test_london_clocks_and_late_recovery(
    db_conn: AsyncConnection, day: date, offset: int
) -> None:
    midnight = datetime.combine(day, datetime.min.time())
    digest = midnight + timedelta(hours=20 - offset, minutes=15)
    review = digest + timedelta(hours=2)
    async with _factory(db_conn)() as session:
        saturday = day - timedelta(days=1)
        await add(session, REVIEW, daily_review.cutoff(saturday), GOOD | dict(weekly=0))
        if day != SUNDAY:
            await add(session, DIGEST, midnight - timedelta(days=7) + timedelta(hours=21), SENT)
        await add(session, DIGEST, digest - timedelta(minutes=76), SENT)
        assert await monitor.healthy(session, DIGEST, digest - timedelta(microseconds=1))
        assert not await monitor.healthy(session, DIGEST, digest)
        assert await monitor.healthy(session, REVIEW, digest)
        # A Sunday digest cannot stand in for the later pattern pass.
        await add(session, DIGEST, digest + timedelta(minutes=1), SENT)
        assert await monitor.healthy(session, DIGEST, review)
        assert await monitor.healthy(session, REVIEW, review - timedelta(microseconds=1))
        assert not await monitor.healthy(session, REVIEW, review)
        assert not await monitor.healthy(session, REVIEW, review + timedelta(hours=4))
        await add(session, REVIEW, review + timedelta(minutes=5), GOOD)
        assert await monitor.healthy(session, REVIEW, review + timedelta(hours=4))


async def test_failed_then_recovered_and_sunday_pattern(db_conn: AsyncConnection) -> None:
    async with _factory(db_conn)() as session:
        start = datetime(2026, 12, 27, 19)
        await add(session, DIGEST, start, dict(parts=2, sent=1), "failed")
        assert not await monitor.healthy(session, DIGEST, start)
        await add(session, DIGEST, start + timedelta(hours=4), SENT, duration=65)
        assert not await monitor.healthy(session, DIGEST, start + timedelta(hours=5))
        assert await monitor.healthy(session, DIGEST, start + timedelta(hours=6))
        await add(session, REVIEW, start + timedelta(hours=3), GOOD | dict(weekly=0))
        monday = datetime(2026, 12, 28, 21, 32)
        assert not await monitor.healthy(session, REVIEW, monday)
        await add(session, REVIEW, monday, GOOD | dict(weekly=0))
        assert await monitor.healthy(session, REVIEW, monday)
        assert not await monitor.healthy(session, REVIEW, monday + timedelta(days=1, hours=1))


async def test_external_traffic_and_safe_responses(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = 0
    monkeypatch.setattr(monitor, "monotonic", lambda: clock)
    monkeypatch.setattr(health, "_polls", monitor.PollHistory())
    check = AsyncMock(return_value=True)
    monkeypatch.setattr(monitor, "healthy", check)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:

        async def probe(route: str, expected: str, agent: str = "GitHub", code: int = 200) -> None:
            r = await client.get(BASE + route, headers={"user-agent": agent})
            assert r.status_code == code and r.headers["cache-control"] == "no-store"
            assert r.text == '{"status":"' + expected + '"}'

        await probe("monitoring", "ok")
        clock = 1799
        await probe("review", "ok", "Mozilla/5.0 (compatible; UptimeRobot/2.0)")
        await probe("digest", "ok")
        clock = 1800
        await probe("monitoring", "alert")
        check.return_value = False
        await probe("digest", "alert", "uptimerobot")
        await probe("monitoring", "ok")
        check.side_effect = RuntimeError("private details")
        await probe("review", "alert", code=503)
        clock = 3599
        await probe("monitoring", "alert")
        assert check.await_count == 4


async def test_monitor_failures_cannot_enter_ship_watch(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setattr(
        health, "collect_watchdog_report", AsyncMock(return_value=WatchdogReport(()))
    )
    monkeypatch.setattr(monitor, "healthy", AsyncMock(return_value=False))
    monkeypatch.setattr(
        health, "_polls", SimpleNamespace(current=lambda: False, observe=lambda *_: None)
    )
    replies = {"ready": (200, {"db": "ok"})}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        for name in ("jobs", "review", "digest", "monitoring"):
            r = await client.get(BASE + name)
            replies[name] = (r.status_code, r.json())
    assert replies["jobs"] == (200, {"status": "ok", "problems": []})
    paths = []

    def fetch(url: str, timeout: float):
        name = url.rsplit("/", 1)[1]
        paths.append(name)
        return replies[name]

    root = loop_ship.REPO_ROOT
    watchdog = loop_ship.load_watchdog(root)
    monkeypatch.setattr(watchdog, "fetch_json", fetch)
    monkeypatch.setitem(sys.modules, "watchdog", watchdog)
    command = runpy.run_path(str(root / "scripts/check_review_monitor.py"))["main"]
    assert command() == 1
    assert paths == ["review", "digest", "monitoring"]
    assert capsys.readouterr().out.count("needs attention") == 3
    paths.clear()
    start = datetime(2026, 12, 27, 22, 15, tzinfo=UTC)
    times = iter(start + timedelta(minutes=i) for i in range(3))
    result, _ = loop_ship.watch(
        problems=lambda: watchdog.problems("https://test", fetch=fetch),
        main_head=lambda: "same",
        changed_since=lambda _: [],
        merge_sha="same",
        baseline=[],
        deadline=start + timedelta(minutes=2),
        interval_seconds=60,
        now=lambda: next(times),
        sleep=lambda _: None,
    )
    assert result == loop_ship.EXIT_PASS
    assert paths == ["ready", "jobs"] * 2
    for name in ("review", "digest", "monitoring"):
        replies[name] = (200, {"status": "ok"})
    assert command() == 0
    replies["review"] = (200, {"status": "ok", "extra": "private"})
    assert command() == 1
    assert "private" not in capsys.readouterr().out
    workflow = (root / ".github/workflows/watchdog.yml").read_text()
    assert "python scripts/check_review_monitor.py" in workflow
    assert "check_review_monitor" not in (root / ".github/workflows/loop-ship.yml").read_text()
