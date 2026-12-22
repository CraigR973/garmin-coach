"""Batch 391. Coverage, private filing and delivery, using only synthetic data."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from src import scheduler
from src.config import settings
from src.database import get_db
from src.main import app
from src.models.coaching import BriefMessage, Feedback, ManualEntry
from src.models.operations import ImprovementItem, JobRun
from src.routers import ops
from src.services import (
    coach_policy,
    weekly_digest,
)
from src.services import (
    daily_review as review,
)
from src.services import (
    improvement_items as items,
)
from tests.test_batch_390_improvement_queue import NOW, READ, WRITE, _factory, _seed_feed
from tests.test_batch_391_weekly_digest import _FakeSession, _healthy

EMPTY = dict(
    reads=0,
    packets=0,
    chats=0,
    answers=0,
    ratings=0,
    checkIns=0,
    findings=0,
    skipped=0,
    blocked=0,
    weekly=False,
)


def test_instruction_registry_and_all_floors() -> None:
    text = (Path(__file__).resolve().parents[3] / "docs/agent-commands/loop-review.md").read_text()
    for code in (*review.KINDS, *review.ACTIONS, *review.TOPICS, *review.EVENT_KEYS):
        assert code in text
    for floor in coach_policy.FLOORS:
        assert f"`{floor.key}`" in text
    assert "POST /review-report" in text and "No notifications" in text


@pytest.mark.parametrize(
    "over",
    [
        {"summary": "private"},
        {"kind": "private"},
        {"topic": "private"},
        {"eventType": "private"},
        {"eventId": "private"},
        {"slot": True},
        {"slot": 31},
        {"sourceRefs": {}},
        {"words": {"loop": " "}},
        {"words": {"loop": "ok", "extra": "private"}},
        {"fingerprint": "point:x"},
    ],
)
def test_no_custom_filing_channels(over: dict) -> None:
    base = dict(
        source="review",
        kind="other",
        topic="time",
        eventType="chat",
        eventId=uuid.uuid4(),
        words={"loop": "private"},
    )
    with pytest.raises(ValidationError):
        review.ItemIn.model_validate(base | over)


def test_no_custom_action_or_report_text() -> None:
    for over in ({"action": "custom"}, {"why": "private"}, {"confidence": "private"}):
        with pytest.raises(ValidationError):
            review.Triage.model_validate(dict(action="correct", confidence="high") | over)
    for over in (
        {"words": "private"},
        {"answers": True},
        {"chats": -1},
        {"weekly": 1},
        {"reads": "12"},
    ):
        with pytest.raises(ValidationError):
            review.Report.model_validate(EMPTY | over)


@pytest.mark.asyncio
async def test_count_actual_events_with_overlap_private_exclusions_and_tied_pages(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    end = review.cutoff(NOW.date())
    now = end + timedelta(minutes=8)
    monkeypatch.setattr(items, "_now", lambda: now)
    async with _factory(db_conn)() as session:
        user, recent, _ = await _seed_feed(session)
        recent.analysis_type = "post_flexibility"
        recent.created_at = end - timedelta(hours=26)
        for model, field in (
            (Feedback, "created_utc"),
            (ManualEntry, "entry_at_utc"),
            (BriefMessage, "created_utc"),
        ):
            obj = (await session.scalars(select(model))).one()
            setattr(obj, field, NOW)
        turns = [
            BriefMessage(
                user_id=user.id,
                analysis_id=recent.id,
                role="assistant",
                content="reply",
                created_utc=NOW if i < 6 else end,
            )
            for i in range(7)
        ]
        session.add_all(turns)
        alert = (await session.scalars(select(ImprovementItem))).one()
        alert.state = "triaged"
        await session.flush()
        await items.record(
            session,
            source="suggestion",
            kind="other",
            summary="private",
            fingerprint="point:synthetic",
            source_refs={"answerId": turns[0].id, "analysisId": recent.id},
            now=NOW,
        )
        with pytest.raises(LookupError):
            await review.event_detail(
                session,
                review.ItemIn(
                    source="review",
                    kind="other",
                    topic="chat",
                    eventType="chat",
                    eventId=turns[0].id,
                    words={"loop": "private"},
                ),
            )
        finding = review.ItemIn(
            source="review",
            kind="app_words",
            topic="display",
            eventType="read",
            eventId=recent.id,
            words={"loop": "private"},
        )
        assert (await review.event_detail(session, finding))["analysis_type"] == "post_flexibility"
        events = []
        cursor = None
        for _ in range(30):
            page = await items.build_feed(
                session, since=end - timedelta(hours=26), until=end, cursor=cursor, limit=1
            )
            events.extend(page["events"])
            if not page["more"]:
                break
            cursor = items.FeedCursor.decode(page["nextCursor"])
        chats = [e for e in events if e["type"] == "chat"]
        assert len(chats) == 6
        assert {e["id"] for e in chats if e["role"] == "assistant"} == {
            str(t.id) for t in turns[1:6]
        }
        assert [e["correctionText"] for e in events if e["type"] == "rating"] == [None]
        assert [e["hasPacket"] for e in events if e["type"] == "read"] == [True]
        counts = dict(reads=1, packets=1, chats=6, answers=5, ratings=1, checkIns=1, findings=0)
        assert await review.expected(session, end, now) == counts
        report = review.Report.model_validate(EMPTY | counts)
        assert await review.record_report(session, report, now) == "succeeded"
        with pytest.raises(ValueError, match="already reported"):
            await review.record_report(session, report, now)
        run = (await session.scalars(select(JobRun).where(JobRun.job_name == review.JOB))).one()
        assert run.counters["expected_packets"] == 1 and run.counters["pending"] == 0
        assert all(type(n) is int for n in run.counters.values())
        digest = await weekly_digest.collect(session, now=now + timedelta(hours=1))
        assert digest.reviews[NOW.date()] == "succeeded"
        assert list(digest.reviews.values()).count("missing") == 6
        assert "all clear" not in weekly_digest.compose(digest)[0]


@pytest.mark.parametrize(
    "over",
    [
        {"blocked": 1},
        {"skipped": 1},
        {"reads": 1},
        {"packets": 1},
        {"findings": 1},
        {"weekly": True},
    ],
)
async def test_review_cannot_report_clean_on_mismatch(db_conn: AsyncConnection, over: dict) -> None:
    async with _factory(db_conn)() as session:
        end = review.cutoff(NOW.date())
        report = review.Report.model_validate(EMPTY | over)
        with pytest.raises(ValueError, match="not due"):
            await review.record_report(session, report, end - timedelta(seconds=1))
        assert await review.record_report(session, report, end) == "degraded"


@pytest.mark.parametrize(
    "weekly,pending,status",
    [(False, False, "degraded"), (True, False, "succeeded"), (True, True, "degraded")],
)
async def test_sunday_with_a_real_filing(
    db_conn: AsyncConnection, weekly: bool, pending: bool, status: str
) -> None:
    async with _factory(db_conn)() as session:
        end = review.cutoff(date(2026, 3, 29))
        assert end.hour == 20
        for _ in range(2):
            key = await items.record(
                session, source="review", kind="other", summary="test", fingerprint="same", now=end
            )
        if not pending:
            await items.update_item(session, key, state="triaged", lane="craig", now=end)
            await session.flush()
        report = review.Report.model_validate(EMPTY | dict(weekly=weekly, findings=1))
        assert await review.record_report(session, report, end) == status


async def test_seven_due_days_across_clock_change(db_conn: AsyncConnection) -> None:
    async with _factory(db_conn)() as session:
        for end in [datetime(2026, 3, 29, 18), datetime(2026, 10, 25, 19)]:
            digest = await weekly_digest.collect(session, now=end)
            assert len(digest.reviews) == 7 and set(digest.reviews.values()) == {"missing"}
            assert end.date() not in digest.reviews


async def test_long_digest_keeps_all_findings_and_reports_partial_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = _healthy()
    data.findings = [
        dict(
            id=str(uuid.uuid4()),
            summary="private",
            action="align",
            kind="app_words",
            lane="mark",
            state="triaged",
            detail={"reason": "private"},
        )
        for _ in range(190)
    ]
    data.findings[0].update(kind="private", action="private", state="private", lane="private")
    parts = weekly_digest.messages(data)
    body = "".join(part for _, part in parts)
    assert body == weekly_digest.compose(data)[1] and "private" not in body
    assert body.count("Align displays") == 189 and "Action unrecorded" in body
    assert len(parts) > 2 and all(len(part) <= 5000 for _, part in parts)
    assert all(title.endswith(f"({i}/{len(parts)})") for i, (title, _) in enumerate(parts, 1))
    assert "hive-poll: 600 runs" in body and "Daily proof check" in body
    assert "No failed main CI deployments found." in body
    monkeypatch.setattr(_FakeSession, "commit", AsyncMock(), raising=False)
    monkeypatch.setattr(scheduler, "AsyncSessionLocal", _FakeSession)
    monkeypatch.setattr(scheduler.whats_changed, "weekly_push", AsyncMock(return_value=0))
    monkeypatch.setattr(weekly_digest, "collect", AsyncMock(return_value=data))
    monkeypatch.setattr(scheduler.operator_email, "route_ready", lambda: True)
    monkeypatch.setattr(scheduler.deployed_ci, "check", AsyncMock(return_value=data.ci))
    send = AsyncMock(side_effect=[True, False])
    monkeypatch.setattr(scheduler.operator_email, "send", send)
    result = await scheduler.run_weekly_ops_digest()
    assert send.await_count == 2 and result.status.value == "failed"
    assert result.counters == {"sent": 1, "parts": len(parts)}


def test_zero_runs_and_stale_backup_checks_are_visible() -> None:
    data = _healthy()
    del data.runs["proposal-expiry"]
    data.latest["backup"].started_at_utc -= timedelta(days=3)
    data.latest["backup-drill"].started_at_utc -= timedelta(days=3)
    data.latest["backup-drill"].counters["proof_started_epoch"] = 1
    subject, body = weekly_digest.compose(data)
    assert "all clear" not in subject
    assert "No runs recorded: proposal-expiry" in body
    assert "Nightly backup overdue" in body and "Daily proof check overdue" in body
    assert "Offsite restore proof: not confirmed" in body


async def test_scheduled_feed_and_report_over_http(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 24, 21, 38, tzinfo=UTC)

    factory = _factory(db_conn)

    async def override() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, override)
    monkeypatch.setattr(items, "_now", lambda: Clock.now().replace(tzinfo=None))
    monkeypatch.setattr(settings, "ops_feed_read_token", READ)
    monkeypatch.setattr(settings, "ops_feed_write_token", WRITE)
    read = {"Authorization": f"Bearer {READ}"}
    write = {"Authorization": f"Bearer {WRITE}"}
    async with factory() as session:
        for minute in (29, 30):
            await items.record(
                session,
                source="alert",
                kind="backup",
                summary="alert",
                fingerprint=str(uuid.uuid4()),
                now=datetime(2026, 11, 24, 21, minute),
            )
        await session.commit()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test/api/v1/ops/"
    ) as http:
        # FastAPI resolves the postponed since: datetime annotation lazily. Build the
        # route with the real type even when this is the first HTTP test in the suite.
        assert (await http.get("review-feed")).status_code == 401
        monkeypatch.setattr(ops, "datetime", Clock)
        for period in ("daily", "weekly"):
            response = await http.get("review-feed", headers=read, params={"period": period})
            assert response.status_code == 200
            assert len(response.json()["data"]["events"]) == 1
        refused = await http.post(
            "review-report", headers=write, json=EMPTY | {"summary": "secret"}
        )
        assert refused.status_code == 422 and "secret" not in refused.text
        result = await http.post("review-report", headers=write, json=EMPTY)
        assert result.status_code == 200 and result.json()["data"] == {"status": "degraded"}
        assert (await http.post("review-report", headers=write, json=EMPTY)).status_code == 409
