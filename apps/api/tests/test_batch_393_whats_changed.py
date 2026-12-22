"""Batch 393 (G14 stage 5, Decision #529): Mark hears about every change.

A queue item that ships becomes an entry on What's changed, in fixed words; a change he
would notice is pushed at once, the technical ones on Sundays; a change taken back out
after he heard of it is told too. Craig's digest lists every shipped change, and the
ship lane's alerts reach him as emails.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from src import scheduler
from src.auth import get_current_user
from src.config import settings
from src.database import get_db
from src.main import app
from src.models.operations import ImprovementItem
from src.models.profile import Profile, UserRole
from src.routers import ops
from src.services import (
    admin_alerts,
    brief_check,
    improvement_items,
    operator_email,
    weekly_digest,
    whats_changed,
)
from src.services.weekly_digest import DigestData, compose
from src.services.whats_changed import Entry
from src.tools import loop_ship

NOW = datetime(2026, 12, 9, 14, 0)
LONDON = ZoneInfo("Europe/London")
WRITE = "w" * 40
READ = "r" * 40


def _item(**fields: Any) -> ImprovementItem:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "source": "review",
        "kind": "figure_mismatch",
        "fingerprint": f"fp:{uuid.uuid4()}",
        "state": "shipped",
        "lane": "fix_alone",
        "summary": "Morning brief names a usual that does not match the packet",
        "detail": {"analysis_type": "morning", "subject_date": "2026-12-07"},
        "source_refs": {},
        "occurrences": 1,
        "first_seen_utc": NOW - timedelta(days=2),
        "last_seen_utc": NOW - timedelta(days=2),
        "updated_utc": NOW,
        "shipped_utc": NOW,
    }
    values.update(fields)
    return ImprovementItem(**values)


# -- The words ------------------------------------------------------------------------------


@pytest.mark.parametrize("sentence", whats_changed.every_sentence())
def test_every_sentence_is_plain_words(sentence: str) -> None:
    assert not brief_check._ENGINE_WORDS.search(sentence)
    assert not brief_check._APP_PHRASES.search(sentence)
    assert not brief_check._COLOUR_CASED.search(sentence)
    # No field names, no codes, no figures: the only braces are the fixed placeholders.
    bare = re.sub(r"\{(surface|job|date|count)\}", "", sentence)
    assert not re.search(r"\b[a-z]+_[a-z_]+\b|\b[a-z]+[A-Z][A-Za-z]*\b|[{}\d]", bare), sentence


def test_every_filled_in_surface_and_job_reads_as_plain_words() -> None:
    for name in (*whats_changed.SURFACES.values(), *whats_changed.JOB_SURFACES.values()):
        assert not brief_check._APP_PHRASES.search(name)
        assert not re.search(r"[_\d]", name), name


@pytest.mark.parametrize(
    ("fields", "what", "why"),
    [
        (
            {},
            "A figure in your morning brief now matches your watch data.",
            "The app's daily check spotted it on 7 Dec.",
        ),
        (
            {"kind": "surface_disagreement", "detail": {"analysis_type": "post_workout"}},
            "Your ride read now gives the same figure as the rest of the app.",
            "The app's daily check spotted it on 7 Dec.",
        ),
        (
            {"kind": "unanswered", "detail": {}, "source_refs": {"messageId": "m"}},
            "The coach chat now answers the question you asked.",
            "The app's daily check spotted it on 7 Dec.",
        ),
        (
            {"source": "correction", "kind": "feedback_summary"},
            "What you pointed out about your morning brief is fixed.",
            "You raised it on 7 Dec.",
        ),
        (
            {"source": "pass_on", "kind": "coach_feedback", "detail": {}},
            "What you pointed out about your app is fixed.",
            "You raised it with the coach on 7 Dec.",
        ),
        (
            {"source": "suggestion", "kind": "repeat_question"},
            "The change the app suggested for your morning brief is done.",
            "The app's weekly check suggested it on 7 Dec.",
        ),
        (
            {"source": "job_outcome", "kind": "activity-poll", "detail": {}},
            "A fault behind the scenes with your sessions coming in from Garmin is fixed.",
            "The app's own monitoring spotted it on 7 Dec.",
        ),
        (
            {"source": "alert", "kind": "something_new", "detail": {}},
            "A fault behind the scenes with the app's work in the background is fixed.",
            "The app's own monitoring spotted it on 7 Dec.",
        ),
    ],
)
def test_an_entry_says_what_changed_and_who_found_it(
    fields: dict[str, Any], what: str, why: str
) -> None:
    entry = whats_changed.describe(_item(**fields), LONDON)
    assert (entry.date, entry.what, entry.why, entry.undone) == ("9 Dec", what, why, None)


def test_a_change_taken_back_out_says_so() -> None:
    entry = whats_changed.describe(
        _item(state="undone", closed_utc=NOW + timedelta(hours=3)), LONDON
    )
    assert entry.undone == (
        "Taken back out on 9 Dec: it caused a problem, so things are back as they were."
    )


def test_dates_are_his_local_day() -> None:
    # 23:30 UTC on 30 Jun is 1 Jul in London (BST).
    assert whats_changed.day_label(datetime(2027, 6, 30, 23, 30), LONDON) == "1 Jul"
    assert whats_changed.day_label(datetime(2026, 12, 9, 23, 30), LONDON) == "9 Dec"


def test_he_is_told_at_once_of_what_he_would_see_or_asked_for() -> None:
    assert whats_changed.noticeable(_item())
    assert whats_changed.noticeable(_item(source="correction", kind="feedback_summary"))
    assert whats_changed.noticeable(_item(source="suggestion", kind="other"))
    assert not whats_changed.noticeable(_item(source="job_outcome", kind="morning-sync"))
    assert not whats_changed.noticeable(_item(source="alert", kind="generation_failure"))


def test_counts_are_words() -> None:
    assert whats_changed.count_words(1) == "one fault"
    assert whats_changed.count_words(3) == "three faults"
    assert whats_changed.count_words(12) == "12 faults"


# -- Telling him ----------------------------------------------------------------------------


class _Pushes:
    def __init__(self, sent: int = 1) -> None:
        self.bodies: list[str] = []
        self.sent = sent

    async def __call__(self, session: Any, body: str, now: datetime) -> int:
        self.bodies.append(body)
        return self.sent


@pytest.mark.asyncio
async def test_a_change_he_would_notice_is_pushed_at_once_and_marked_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pushes = _Pushes()
    monkeypatch.setattr(whats_changed, "_push_everyone", pushes)
    item = _item()
    assert await whats_changed.on_moved(AsyncMock(), item, "shipped", now=NOW) == 1
    assert pushes.bodies == ["A figure in your morning brief now matches your watch data."]
    assert item.notified_utc == NOW
    # Told once only.
    assert await whats_changed.on_moved(AsyncMock(), item, "shipped", now=NOW) == 0


@pytest.mark.asyncio
async def test_a_push_that_did_not_go_out_leaves_it_for_sunday(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(whats_changed, "_push_everyone", _Pushes(sent=0))
    item = _item()
    await whats_changed.on_moved(AsyncMock(), item, "shipped", now=NOW)
    assert item.notified_utc is None


@pytest.mark.asyncio
async def test_a_technical_fix_waits_for_sunday(monkeypatch: pytest.MonkeyPatch) -> None:
    pushes = _Pushes()
    monkeypatch.setattr(whats_changed, "_push_everyone", pushes)
    item = _item(source="job_outcome", kind="morning-sync", detail={})
    assert await whats_changed.on_moved(AsyncMock(), item, "shipped", now=NOW) == 0
    assert pushes.bodies == [] and item.notified_utc is None


@pytest.mark.asyncio
async def test_an_undo_is_told_only_if_he_heard_of_the_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pushes = _Pushes()
    monkeypatch.setattr(whats_changed, "_push_everyone", pushes)
    unheard = _item(state="undone")
    assert await whats_changed.on_moved(AsyncMock(), unheard, "undone", now=NOW) == 0
    heard = _item(state="undone", notified_utc=NOW - timedelta(hours=2))
    assert await whats_changed.on_moved(AsyncMock(), heard, "undone", now=NOW) == 1
    assert pushes.bodies == [whats_changed.UNDO_PUSH]


# -- The ship lane's alerts reach Craig ------------------------------------------------------


def test_the_lane_and_the_app_agree_on_the_alerts() -> None:
    assert loop_ship.ALERT_CODES == admin_alerts.LOOP_ALERT_KINDS
    for code in admin_alerts.LOOP_ALERT_KINDS:
        assert code in admin_alerts.KINDS
        assert admin_alerts.EMAIL_SUBJECTS[code]


@pytest.fixture
def ops_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ops_feed_read_token", READ)
    monkeypatch.setattr(settings, "ops_feed_write_token", WRITE)


@pytest.mark.asyncio
async def test_an_alert_needs_the_write_token_and_a_known_code(
    ops_tokens: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        ops, "admin_alert", lambda logger, event, *, kind, **fields: raised.append((kind, fields))
    )
    item = str(uuid.uuid4())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        body = {"code": "loop_reverted", "itemId": item}
        read = await http.post(
            "/api/v1/ops/alerts", json=body, headers={"Authorization": f"Bearer {READ}"}
        )
        assert read.status_code == 401
        write = {"Authorization": f"Bearer {WRITE}"}
        accepted = await http.post("/api/v1/ops/alerts", json=body, headers=write)
        assert accepted.status_code == 202, accepted.text
        unknown = await http.post("/api/v1/ops/alerts", json={"code": "anything"}, headers=write)
        assert unknown.status_code == 422
    assert raised == [("loop_reverted", {"artifact": item})]


# -- The queue, the page and Sunday (Postgres) -------------------------------------------------


def _factory(db_conn: AsyncConnection) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )


async def _profile(session: AsyncSession) -> Profile:
    user = Profile(
        id=uuid.uuid4(),
        display_name=f"Changes {uuid.uuid4().hex[:8]}",
        role=UserRole.admin,
        timezone="Europe/London",
        is_active=True,
    )
    session.add(user)
    await session.flush()
    return user


@pytest.mark.asyncio
async def test_shipping_stamps_the_item_once(db_conn: AsyncConnection) -> None:
    async with _factory(db_conn)() as session:
        item_id = await improvement_items.record(
            session,
            source="review",
            kind="figure_mismatch",
            summary="A usual in the brief does not match the packet",
            fingerprint=f"review:{uuid.uuid4()}",
        )
        for state in ("triaged", "proposed", "approved", "building"):
            await improvement_items.update_item(session, item_id, state=state, now=NOW)
        row = await improvement_items.update_item(session, item_id, state="shipped", now=NOW)
        assert row.shipped_utc == NOW and row.closed_utc is None
        later = NOW + timedelta(hours=6)
        row = await improvement_items.update_item(session, item_id, state="verified", now=later)
        assert row.shipped_utc == NOW and row.closed_utc == later
        assert improvement_items.serialize_item(row)["shippedUtc"] == NOW.isoformat()
        assert improvement_items.serialize_item(row)["fingerprint"].startswith("review:")


@pytest.mark.asyncio
async def test_a_new_proposal_never_lowers_the_failure_count(db_conn: AsyncConnection) -> None:
    async with _factory(db_conn)() as session:
        item_id = await improvement_items.record(
            session,
            source="review",
            kind="figure_mismatch",
            summary="A usual in the brief does not match the packet",
            fingerprint=f"review:{uuid.uuid4()}",
        )
        sent = {"wouldDo": "Fix the usual", "failures": 1}
        row = await improvement_items.update_item(session, item_id, proposal=sent)
        assert row.proposal == sent
        row = await improvement_items.update_item(session, item_id, proposal={"wouldDo": "x"})
        assert row.proposal == {"wouldDo": "x", "failures": 1}
        row = await improvement_items.update_item(session, item_id, proposal={"failures": 0})
        assert row.proposal == {"failures": 1}
        row = await improvement_items.update_item(session, item_id, proposal={"failures": True})
        assert row.proposal == {"failures": 1}
        row = await improvement_items.update_item(session, item_id, proposal={"failures": 2})
        assert row.proposal == {"failures": 2}


@pytest.mark.asyncio
async def test_moving_an_item_to_shipped_or_undone_tells_mark_once(
    db_conn: AsyncConnection, ops_tokens: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []

    async def on_moved(session: Any, item: ImprovementItem, state: str, **_: Any) -> int:
        told.append(state)
        return 1

    monkeypatch.setattr(whats_changed, "on_moved", on_moved)
    factory = _factory(db_conn)
    async with factory() as session:
        item_id = await improvement_items.record(
            session,
            source="review",
            kind="figure_mismatch",
            summary="A usual in the brief does not match the packet",
            fingerprint=f"review:{uuid.uuid4()}",
        )
        for state in ("triaged", "proposed", "approved", "building"):
            await improvement_items.update_item(session, item_id, state=state, now=NOW)
        await session.commit()

    async def db_override() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db_override
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            write = {"Authorization": f"Bearer {WRITE}"}
            path = f"/api/v1/ops/items/{item_id}"
            shipped = await http.patch(path, headers=write, json={"state": "shipped"})
            assert shipped.status_code == 200, shipped.text
            assert shipped.json()["data"]["item"]["shippedUtc"] is not None
            again = await http.patch(path, headers=write, json={"state": "shipped"})
            assert again.status_code == 200
            undone = await http.patch(path, headers=write, json={"state": "undone"})
            assert undone.status_code == 200
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert told == ["shipped", "undone"]


@pytest.mark.asyncio
async def test_the_page_lists_shipped_changes_newest_first(db_conn: AsyncConnection) -> None:
    factory = _factory(db_conn)
    async with factory() as session:
        user = await _profile(session)
        older = _item(shipped_utc=NOW - timedelta(days=3))
        newer = _item(
            source="job_outcome",
            kind="activity-poll",
            detail={},
            state="undone",
            shipped_utc=NOW - timedelta(hours=8),
            closed_utc=NOW - timedelta(hours=4),
        )
        never = _item(state="building", shipped_utc=None)
        session.add_all([older, newer, never])
        await session.commit()

    async def db_override() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db_override
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            page = await http.get("/api/v1/changes")
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)
    assert page.status_code == 200, page.text
    data = page.json()["data"]
    assert data["title"] == "What's changed"
    listed = [entry for entry in data["entries"] if entry["id"] in {str(older.id), str(newer.id)}]
    assert [entry["id"] for entry in listed] == [str(newer.id), str(older.id)]
    assert listed[0]["undone"].startswith("Taken back out on 9 Dec")
    assert str(never.id) not in {entry["id"] for entry in data["entries"]}


@pytest.mark.asyncio
async def test_sunday_gathers_the_week_s_untold_changes_into_one_push(
    db_conn: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[str] = []

    async def send(session: Any, user_id: Any, title: str, body: str, **_: Any) -> int:
        sent.append(body)
        return 1

    monkeypatch.setattr(whats_changed, "send_notification", send)
    async with _factory(db_conn)() as session:
        await _profile(session)
        untold = [
            _item(source="job_outcome", kind="morning-sync", detail={}),
            _item(state="verified", shipped_utc=NOW - timedelta(days=5)),
        ]
        told = _item(notified_utc=NOW - timedelta(days=1))
        undone = _item(state="undone", closed_utc=NOW)
        stale = _item(shipped_utc=NOW - timedelta(days=20))
        session.add_all([*untold, told, undone, stale])
        await session.flush()
        pushed = await whats_changed.weekly_push(session, now=NOW + timedelta(hours=1))
        assert pushed >= 1
        assert sent[0] == "This week the app fixed two faults. Tap to see what."
        assert all(row.notified_utc is not None for row in untold)
        assert stale.notified_utc is None and undone.notified_utc is None
        sent.clear()
        assert await whats_changed.weekly_push(session, now=NOW + timedelta(hours=2)) == 0
        assert sent == []


@pytest.mark.asyncio
async def test_the_sunday_job_pushes_even_when_the_digest_cannot_be_emailed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pushed = AsyncMock(return_value=1)
    monkeypatch.setattr(whats_changed, "weekly_push", pushed)
    monkeypatch.setattr(operator_email, "route_ready", lambda: False)

    class _Session:
        async def __aenter__(self) -> _Session:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def commit(self) -> None:
            return None

    monkeypatch.setattr(scheduler, "AsyncSessionLocal", _Session)
    result = await scheduler.run_weekly_ops_digest()
    assert result.status == "skipped"
    pushed.assert_awaited_once()


# -- Craig's digest --------------------------------------------------------------------------


def _change(**fields: Any) -> dict[str, Any]:
    change: dict[str, Any] = {
        "id": "1a2b3c4d-0000-4000-8000-000000000000",
        "summary": "Morning brief names a usual that does not match the packet",
        "kind": "figure_mismatch",
        "detail": {},
        "state": "verified",
        "shipped_utc": NOW,
        "by_loop": True,
        "pr": 480,
        "revert_pr": None,
        "problems": [],
    }
    change.update(fields)
    return change


def test_the_digest_lists_each_shipped_change() -> None:
    data = DigestData(week_start=NOW - timedelta(days=7), week_end=NOW)
    data.changes = [_change(), _change(by_loop=False, pr=None, state="shipped")]
    subject, body = compose(data)
    assert "CHANGES SHIPPED" in body
    assert "9 Dec: Figure mismatch" in body
    assert "Morning brief names a usual" not in body
    assert "(item 1a2b3c4d, loop, PR #480; verified)" in body
    assert "by hand; shipped)" in body
    assert "changes undone" not in subject


def test_the_digest_flags_a_change_taken_back_out() -> None:
    data = DigestData(week_start=NOW - timedelta(days=7), week_end=NOW)
    data.changes = [_change(state="undone", problems=["failing:activity-poll"], revert_pr=481)]
    subject, body = compose(data)
    assert "UNDONE after failing:activity-poll, revert PR #481" in body
    assert "things to look at" in subject


def test_the_digest_says_when_nothing_shipped() -> None:
    _, body = compose(DigestData(week_start=NOW - timedelta(days=7), week_end=NOW))
    assert "CHANGES SHIPPED (Mark sees each on What's changed)\n- None this week." in body


@pytest.mark.asyncio
async def test_the_digest_collects_the_week_s_shipped_changes(db_conn: AsyncConnection) -> None:
    async with _factory(db_conn)() as session:
        shipped = _item(proposal={"shippedBy": "loop", "pr": 480})
        undone = _item(
            state="undone",
            proposal={
                "shippedBy": "loop",
                "pr": 481,
                "revertPr": 482,
                "watch": {"problems": ["failing:activity-poll"]},
            },
        )
        old = _item(shipped_utc=NOW - timedelta(days=10))
        session.add_all([shipped, undone, old])
        await session.flush()
        data = await weekly_digest.collect(session, now=NOW + timedelta(hours=1))
    by_id = {change["id"]: change for change in data.changes}
    assert by_id[str(shipped.id)]["by_loop"] and by_id[str(shipped.id)]["pr"] == 480
    assert by_id[str(undone.id)]["problems"] == ["failing:activity-poll"]
    assert by_id[str(undone.id)]["revert_pr"] == 482
    assert str(old.id) not in by_id


def test_an_entry_is_a_plain_record() -> None:
    entry = Entry("x", NOW, "9 Dec", "w", "y", None)
    assert entry.date == "9 Dec"
