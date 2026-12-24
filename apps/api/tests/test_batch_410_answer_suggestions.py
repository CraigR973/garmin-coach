"""Batch 410: Craig can answer a suggestion the app handed to him.

When the suggestion task cannot show Mark an example of a coaching or health change, the
app hands the suggestion to Craig: the round is ``needs_review``, the item ``escalated`` in
Craig's lane, and no ``ownerApproval``. Nothing could close it. The ops feed's write token
belongs to the loop agent and must still be refused on it (Mark's requests are never the
agent's to approve); only the operator command, run as Craig, answers it: shipped, naming
the batch and pull request that made the change, or left, with a one-line reason.

Real Postgres and ASGI with synthetic profiles, invented words and no external traffic.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.auth import get_current_user
from src.config import settings
from src.database import get_db
from src.models.coaching import Analysis
from src.models.operations import ImprovementItem, SuggestionRound
from src.models.profile import Profile
from src.routers import changes, ops, suggestions
from src.services import suggestion_dispatch as task
from src.services import suggestions as service
from src.services import whats_changed
from src.tools import answer_suggestion as tool

ROOT = "/api/v1/suggestions"
OPS = {"Authorization": "Bearer ops-test"}
NOTE = "Invented note: please change how the plan picks up again."
#: The interpreter's draft carries a figure, so the task cannot show Mark an example and
#: hands the suggestion over: the path Mark's own coaching suggestions took.
DRAFT = {
    "intent": "coaching",
    "area": "activity",
    "finding": "Week 7 came back harder than the last one ridden.",
    "change": "Step the plan back after a break.",
    "before": "The plan resumes at its next step.",
    "after": "The plan resumes from the last session ridden.",
}
REASON = "Invented reason: the plan already does this after a break."


@pytest.fixture
async def stack(db_conn, monkeypatch):
    factory = async_sessionmaker(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )
    monkeypatch.setattr(task, "AsyncSessionLocal", factory)
    for key, value in dict(
        suggestions_enabled=True,
        anthropic_api_key="test-api",
        suggestion_trigger_token="trigger-test",
        suggestion_task_id="trig_test",
        suggestion_callback_token="task-test",
        ops_feed_read_token="ops-test",
        ops_feed_write_token="ops-test",
    ).items():
        monkeypatch.setattr(settings, key, value)
    async with factory.begin() as db:
        owner = Profile(id=uuid.uuid4(), display_name=str(uuid.uuid4()))
        db.add(owner)
    app = FastAPI()
    for router in (suggestions.router, ops.router, changes.router):
        app.include_router(router)

    async def session():
        async with factory() as db:
            yield db

    app.dependency_overrides[get_db] = session
    app.dependency_overrides[get_current_user] = lambda: owner
    pushes: list[str] = []

    async def push(_session, body, _now):
        pushes.append(body)
        return 1

    monkeypatch.setattr(whats_changed, "_push_everyone", push)

    def provider(req):
        if req.url.path.endswith("/fire"):
            return httpx.Response(200, json={"claude_code_session_id": "session_test"})
        return httpx.Response(
            200,
            json={
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": json.dumps(DRAFT)}],
            },
        )

    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
        httpx.AsyncClient(transport=httpx.MockTransport(provider)) as fake,
    ):
        yield SimpleNamespace(client=client, fake=fake, owner=owner, factory=factory, pushes=pushes)


async def handed_over(s) -> str:
    """A coaching suggestion the task could not show Mark, by the app's own path."""

    async with s.factory.begin() as db:
        item_id = await service.intake(
            db, s.owner.id, "pass_on", uuid.uuid4(), NOTE, ref=uuid.uuid4(), summary="x"
        )
    assert await task.dispatch(s.fake)
    async with s.factory.begin() as db:
        claimed = await task.claim(db, item_id)
    reply = task.Reply(
        roundId=uuid.UUID(claimed["roundId"]),
        intent="coaching",
        route="craig",
        finding="The plan felt hard after a break.",
        change="Step the plan back after a break.",
        before="The plan resumes at its next step.",
        after="The plan resumes from the last session ridden.",
    )
    async with s.factory.begin() as db:
        await task.propose(db, item_id, reply)
    async with s.factory() as db:
        item, row = await service.current(db, item_id)
        assert (row.status, item.state, item.lane) == ("needs_review", "escalated", "craig")
        assert not item.source_refs.get("ownerApproval")
    return str(item_id)


async def thread(s, item_id: str) -> dict:
    items = (await s.client.get(ROOT)).json()["data"]["items"]
    return next(i for i in items if i["id"] == item_id)


async def answer(s, argv: list[str]) -> tuple[int, dict]:
    async with s.factory() as db:
        return await tool.run(db, argv)


@pytest.mark.parametrize(
    "patch",
    [
        {"state": "shipped"},
        {"state": "dismissed"},
        {"state": "verified"},
        {"state": "approved"},
        {"state": "building"},
        {"state": "triaged", "lane": "fix_alone"},
        {"lane": "fix_alone"},
    ],
)
async def test_the_ops_token_is_refused_and_only_the_command_closes_it(stack, patch):
    s = stack
    item_id = await handed_over(s)
    url = "/api/v1/ops/items/" + item_id
    assert (await s.client.patch(url, json=patch, headers=OPS)).status_code in {409, 422}
    async with s.factory() as db:
        item = await db.get(ImprovementItem, uuid.UUID(item_id))
        assert item is not None and (item.state, item.lane) == ("escalated", "craig")

    code, result = await answer(
        s, ["--item", item_id[:8], "--shipped", "--batch", "408", "--pr", "499", "--commit"]
    )
    assert code == 0, result
    assert result["committed"] is True
    async with s.factory() as db:
        item, row = await service.current(db, uuid.UUID(item_id))
        assert item.state == "shipped" and item.shipped_utc is not None
        assert item.closed_utc is None and item.lane == "craig"
        assert not item.source_refs.get("ownerApproval")
        assert row.status == "answered"
    # Shipped, it is still never the agent's to move on.
    for state in ("verified", "undone", "dismissed"):
        response = await s.client.patch(url, json={"state": state}, headers=OPS)
        assert response.status_code == 409


async def test_shipped_shows_live_on_his_thread_and_on_what_s_changed(stack):
    s = stack
    item_id = await handed_over(s)
    before = await thread(s, item_id)
    assert (before["status"], before["coaching"]) == ("needs_review", True)

    code, result = await answer(
        s, ["--item", item_id, "--shipped", "--batch", "408", "--pr", "499", "--commit"]
    )
    assert code == 0, result
    after = await thread(s, item_id)
    assert after["status"] == "shipped"
    assert "answer" not in after
    assert NOTE == after["note"]
    entries = (await s.client.get("/api/v1/changes")).json()["data"]["entries"]
    (entry,) = [e for e in entries if e["id"] == item_id]
    # A point he passed on through the chat is about his app, not the chat itself.
    assert entry["what"] == "What you pointed out about your app is fixed."
    assert entry["why"].startswith("You raised it with the coach on ")
    # He is told once, in the page's own words.
    assert s.pushes == ["What you pointed out about your app is fixed."]
    async with s.factory() as db:
        item = await db.get(ImprovementItem, uuid.UUID(item_id))
        assert item is not None and item.notified_utc is not None
        assert item.source_refs["batch"] == "408" and item.source_refs["pr"] == "499"
    # His own decision buttons stay refused on an answered round.
    decision = {"version": 1, "action": "approve"}
    assert (await s.client.post(f"{ROOT}/{item_id}/decision", json=decision)).status_code == 409


async def test_left_shows_craig_s_answer_and_closes_the_item(stack):
    s = stack
    item_id = await handed_over(s)
    code, result = await answer(s, ["--item", item_id, "--left", "--reason", REASON, "--commit"])
    assert code == 0, result
    shown = await thread(s, item_id)
    assert shown["status"] == "answered"
    assert shown["answer"] == REASON
    async with s.factory() as db:
        item, row = await service.current(db, uuid.UUID(item_id))
        assert item.state == "dismissed" and item.closed_utc is not None
        assert item.shipped_utc is None
        assert row.status == "answered" and row.answered_utc is not None
    entries = (await s.client.get("/api/v1/changes")).json()["data"]["entries"]
    assert all(e["id"] != item_id for e in entries)
    assert s.pushes == []


async def test_a_dry_run_writes_nothing_and_tells_no_one(stack):
    s = stack
    item_id = await handed_over(s)
    code, result = await answer(
        s, ["--item", item_id, "--shipped", "--batch", "408", "--pr", "499"]
    )
    assert code == 0, result
    assert result["committed"] is False
    (planned,) = result["items"]
    assert planned["itemId"] == item_id
    assert planned["before"] == {
        "itemState": "escalated",
        "itemLane": "craig",
        "roundStatus": "needs_review",
    }
    assert planned["after"]["itemState"] == "shipped"
    async with s.factory() as db:
        item, row = await service.current(db, uuid.UUID(item_id))
        assert (item.state, row.status, item.shipped_utc) == ("escalated", "needs_review", None)
        audits = await db.scalars(select(Analysis).where(Analysis.analysis_type == tool.AUDIT_TYPE))
        assert list(audits) == []
    assert s.pushes == []
    assert (await thread(s, item_id))["status"] == "needs_review"


async def test_each_answer_leaves_an_audit_row_without_his_words(stack):
    s = stack
    shipped = await handed_over(s)
    left = await handed_over_again(s)
    for argv in (
        ["--item", shipped, "--shipped", "--batch", "408", "--pr", "499", "--commit"],
        ["--item", left, "--left", "--reason", REASON, "--commit"],
    ):
        code, result = await answer(s, argv)
        assert code == 0, result
    async with s.factory() as db:
        audits = {
            row.context_packet["itemId"]: row
            for row in await db.scalars(
                select(Analysis).where(Analysis.analysis_type == tool.AUDIT_TYPE)
            )
        }
    assert set(audits) == {shipped, left}
    ship = audits[shipped]
    assert ship.user_id == s.owner.id
    assert ship.prompt_version == tool.AUDIT_PROMPT_VERSION
    assert ship.context_packet["outcome"] == "shipped"
    assert ship.context_packet["batch"] == "408" and ship.context_packet["pr"] == 499
    assert ship.context_packet["answeredBy"] == "operator"
    assert ship.context_packet["before"]["roundStatus"] == "needs_review"
    leave = audits[left]
    assert leave.context_packet["outcome"] == "left"
    assert leave.context_packet["reasonGiven"] is True
    # Neither his note nor Craig's reason is kept outside the round, which the 90-day
    # wipe clears with the rest of the words.
    dumped = json.dumps([ship.context_packet, leave.context_packet])
    assert NOTE not in dumped and REASON not in dumped


async def handed_over_again(s) -> str:
    """A second handed-over suggestion, with a different note (the intake folds repeats)."""

    async with s.factory.begin() as db:
        item_id = await service.intake(
            db, s.owner.id, "pass_on", uuid.uuid4(), NOTE + " Again.", ref=uuid.uuid4()
        )
    assert await task.dispatch(s.fake)
    async with s.factory.begin() as db:
        claimed = await task.claim(db, item_id)
    reply = task.Reply(
        roundId=uuid.UUID(claimed["roundId"]),
        intent="coaching",
        route="craig",
        finding="The plan felt hard after a break.",
        change="Step the plan back after a break.",
        before="The plan resumes at its next step.",
        after="The plan resumes from the last session ridden.",
    )
    async with s.factory.begin() as db:
        await task.propose(db, item_id, reply)
    return str(item_id)


async def _seed(s, *, state: str, lane: str, status: str, refs: dict | None = None) -> str:
    now = service.now()
    async with s.factory.begin() as db:
        item = ImprovementItem(
            id=uuid.uuid4(),
            user_id=s.owner.id,
            source="suggestion",
            kind="owner_request",
            fingerprint=f"point:{uuid.uuid4()}",
            state=state,
            lane=lane,
            summary="A change requested in the app",
            detail={},
            source_refs=refs or {},
            occurrences=1,
            first_seen_utc=now,
            last_seen_utc=now,
            updated_utc=now,
        )
        db.add(item)
        await db.flush()
        db.add(
            SuggestionRound(
                item_id=item.id,
                user_id=s.owner.id,
                request_id=uuid.uuid4(),
                version=1,
                status=status,
                intent="coaching",
                private={"note": NOTE},
                created_utc=now,
                started_utc=now - timedelta(hours=1),
            )
        )
    return str(item.id)


@pytest.mark.parametrize(
    ("state", "lane", "status", "refs"),
    [
        # Still with Mark: his own decision is pending.
        ("with_mark", "mark", "ready", None),
        # Mark said yes: the owner approval exists, so this is not a hand-over.
        ("escalated", "craig", "approved", {"ownerApproval": "x"}),
        ("escalated", "craig", "needs_review", {"ownerApproval": "x"}),
        # Not in Craig's lane, or not escalated to him.
        ("escalated", "mark", "needs_review", None),
        ("triaged", "craig", "needs_review", None),
        # A stalled start: a late callback can still complete it.
        ("escalated", "craig", "interpreting", None),
        ("escalated", "craig", "delayed", None),
        # Already answered.
        ("shipped", "craig", "answered", None),
        ("dismissed", "craig", "answered", None),
    ],
)
async def test_only_a_suggestion_handed_to_craig_can_be_answered(stack, state, lane, status, refs):
    s = stack
    item_id = await _seed(s, state=state, lane=lane, status=status, refs=refs)
    code, result = await answer(s, ["--item", item_id, "--left", "--reason", REASON, "--commit"])
    assert code == 2
    assert "refused" in result
    async with s.factory() as db:
        item, row = await service.current(db, uuid.UUID(item_id))
        assert (item.state, row.status) == (state, status)


async def test_one_refusal_answers_none_of_the_items_given(stack):
    s = stack
    good = await handed_over(s)
    bad = await _seed(s, state="with_mark", lane="mark", status="ready")
    code, result = await answer(
        s, ["--item", good, "--item", bad, "--left", "--reason", REASON, "--commit"]
    )
    assert code == 2 and "refused" in result
    async with s.factory() as db:
        item, row = await service.current(db, uuid.UUID(good))
        assert (item.state, row.status) == ("escalated", "needs_review")


async def test_a_queue_item_that_is_not_a_suggestion_is_never_found(stack):
    s = stack
    now = service.now()
    async with s.factory.begin() as db:
        other = ImprovementItem(
            id=uuid.uuid4(),
            user_id=s.owner.id,
            source="review",
            kind="figure_mismatch",
            fingerprint=f"fp:{uuid.uuid4()}",
            state="escalated",
            lane="craig",
            summary="A finding",
            detail={},
            source_refs={},
            occurrences=1,
            first_seen_utc=now,
            last_seen_utc=now,
            updated_utc=now,
        )
        db.add(other)
    code, result = await answer(
        s, ["--item", str(other.id), "--left", "--reason", REASON, "--commit"]
    )
    assert code == 2 and "refused" in result


@pytest.mark.parametrize(
    "argv",
    [
        ["--shipped"],
        ["--shipped", "--batch", "408"],
        ["--shipped", "--pr", "499"],
        ["--shipped", "--batch", "four", "--pr", "499"],
        ["--shipped", "--batch", "408", "--pr", "0"],
        ["--left"],
        ["--left", "--reason", "   "],
        ["--left", "--reason", "Two lines.\nNot one."],
        ["--left", "--reason", "x" * (tool.REASON_MAX_CHARS + 1)],
        ["--shipped", "--batch", "408", "--pr", "499", "--reason", REASON],
        ["--left", "--reason", REASON, "--batch", "408"],
    ],
)
def test_the_answer_must_be_whole(argv):
    with pytest.raises(SystemExit):
        tool.parse(["--item", str(uuid.uuid4()), *argv])


def test_the_coaching_hand_over_is_flagged_for_its_own_line():
    stamp = datetime(2026, 1, 5, 9, 0)
    item = ImprovementItem(
        id=uuid.uuid4(),
        source="pass_on",
        fingerprint=f"point:{uuid.uuid4()}",
        state="escalated",
        lane="craig",
        source_refs={},
    )
    for intent, coaching in (("coaching", True), ("health", True), ("other", False), (None, False)):
        row = SuggestionRound(
            version=1,
            status="needs_review",
            intent=intent,
            private={"note": NOTE},
            created_utc=stamp,
        )
        shown = service.view(item, row)
        assert (shown["status"], shown["coaching"]) == ("needs_review", coaching)
