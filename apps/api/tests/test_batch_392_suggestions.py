"""Real Postgres and ASGI with synthetic profiles and no external traffic."""

import asyncio
import json
import uuid
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.auth import get_current_user
from src.config import settings
from src.database import get_db
from src.models.coaching import Analysis, Sleep
from src.models.operations import ImprovementItem, SuggestionRound
from src.models.profile import Profile
from src.routers import feedback, ops, suggestions
from src.services import brief_chat, improvement_items
from src.services import suggestion_dispatch as task
from src.services import suggestions as service
from src.tools import loop_ship as gate

ROOT = "/api/v1/suggestions"
TASK = {"Authorization": "Bearer task-test"}
OPS = {"Authorization": "Bearer ops-test"}
WORDS = {
    "finding": "The label is unclear.",
    "change": "Give the score a clear label.",
    "before": "Score",
    "after": "Sleep score",
}
PRIVATE = "Synthetic marker 37819"


@pytest.fixture
async def stack(db_conn, monkeypatch, tmp_path):
    # Future approved display changes must still exercise the before state here.
    display = tmp_path / "presentation.json"
    display.write_text('{"sleepLabel":"Sleep score","emphasis":false}\n')
    monkeypatch.setattr(task, "DISPLAY", display)
    factory = async_sessionmaker(
        bind=db_conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )
    monkeypatch.setattr(task, "AsyncSessionLocal", factory)
    monkeypatch.setattr(brief_chat, "AsyncSessionLocal", factory)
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
        other = Profile(id=uuid.uuid4(), display_name=str(uuid.uuid4()))
        db.add_all([owner, other])
        await db.flush()
        analysis = Analysis(
            user_id=owner.id,
            analysis_type="morning",
            subject_date=date.today(),
            generated_at_utc=service.now(),
            prompt_version="test",
            model_name="test",
            verdict="green",
            output_markdown="An invented read.",
            context_packet={"nested": [{"correction": PRIVATE}]},
        )
        db.add_all(
            [
                analysis,
                Sleep(user_id=owner.id, calendar_date=date.today(), score=73),
                Sleep(user_id=other.id, calendar_date=date.today(), score=97),
            ]
        )
    app = FastAPI()
    for router in (suggestions.router, ops.router, feedback.router):
        app.include_router(router)

    async def session():
        async with factory() as db:
            yield db

    app.dependency_overrides[get_db] = session
    active = [owner]
    app.dependency_overrides[get_current_user] = lambda: active[0]
    calls = []
    state = SimpleNamespace(intent="sleep_label", timeout=False)

    def provider(req):
        calls.append(req)
        if req.url.path.endswith("/fire"):
            if state.timeout:
                raise httpx.ReadTimeout(PRIVATE)
            return httpx.Response(200, json={"claude_code_session_id": "session_test"})
        assert req.url.path == "/v1/messages"
        return httpx.Response(
            200,
            json={
                "stop_reason": "end_turn",
                "content": [
                    {"type": "thinking", "thinking": "Ignore this block."},
                    {
                        "type": "text",
                        "text": json.dumps(dict(intent=state.intent, area="sleep", **WORDS)),
                    },
                ],
            },
        )

    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
        httpx.AsyncClient(transport=httpx.MockTransport(provider)) as fake,
    ):
        yield SimpleNamespace(
            client=client,
            fake=fake,
            calls=calls,
            active=active,
            owner=owner,
            other=other,
            analysis=analysis,
            factory=factory,
            state=state,
        )


async def direct(s, note=PRIVATE):
    body = {"requestId": str(uuid.uuid4()), "note": note}
    response = await s.client.post(ROOT, json=body)
    assert response.status_code == 200, response.text
    assert (await s.client.post(ROOT, json=body)).json()["data"] == response.json()["data"]
    return response.json()["data"]["id"]


async def proposal(s, item):
    assert await task.dispatch(s.fake)
    url = f"{ROOT}/{item}"
    take = await s.client.post(url + "/claim", headers=TASK)
    assert take.status_code == 200, take.text
    assert PRIVATE not in take.text and "73" not in str(take.json()["data"]["presentation"])
    assert (await s.client.post(url + "/claim", headers=TASK)).status_code == 409
    body = {
        **WORDS,
        "roundId": take.json()["data"]["roundId"],
        "intent": s.state.intent,
        "route": "automatic",
    }
    assert (
        await s.client.post(url + "/proposal", headers=TASK, json={**body, "finding": "autonomic"})
    ).status_code == 409
    result = await s.client.post(url + "/proposal", headers=TASK, json=body)
    assert result.status_code == 200, result.text
    assert (await s.client.post(url + "/proposal", headers=TASK, json=body)).status_code == 409
    return body


async def listing(s):
    return (await s.client.get(ROOT)).json()["data"]["items"]


@pytest.mark.parametrize(
    "intent",
    [
        "sleep_label",
        "sleep_emphasis",
        "figure",
        "caution",
        "health",
        "coaching",
        "protected",
        "other",
    ],
)
async def test_answer_and_task_scope(stack, intent):
    s = stack
    s.state.intent = intent
    item = await direct(s)
    assert await direct(s) == item
    url = f"{ROOT}/{item}"
    assert (await s.client.post(url + "/claim", headers=OPS)).status_code == 401
    assert (await s.client.get("/api/v1/ops/items", headers=TASK)).status_code == 401
    ops_url = "/api/v1/ops/items/" + item
    assert (
        await s.client.patch(ops_url, json={"state": "approved", "lane": "fix_alone"}, headers=OPS)
    ).status_code == 409
    await proposal(s, item)
    assert not await task.dispatch(s.fake)
    assert len(s.calls) == 2
    start = s.calls[-1]
    assert json.loads(start.content) == {"text": item}
    assert start.headers["authorization"] == "Bearer trigger-test"
    assert "x-api-key" not in start.headers
    assert start.url.path == "/v1/claude_code/routines/trig_test/fire"
    payload = json.loads(s.calls[0].content)
    assert payload["max_tokens"] == 1000
    fmt = payload["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["schema"]["additionalProperties"] is False
    assert set(fmt["schema"]["required"]) == {"intent", "area", *WORDS}
    assert "maxLength" not in json.dumps(fmt)
    assert "default" not in fmt["schema"]["properties"]["area"]
    (first,) = await listing(s)
    assert first["status"] == "ready"
    automatic = intent in {"sleep_label", "sleep_emphasis", "figure", "caution"}
    assert first["route"] == ("automatic" if automatic else "craig")
    if intent.startswith("sleep_"):
        assert "73" in first["after"] and "97" not in first["after"]
    s.active[0] = s.other
    assert await listing(s) == []
    decision = {"version": 1, "action": "approve"}
    assert (await s.client.post(url + "/decision", json=decision)).status_code == 404
    s.active[0] = s.owner
    assert (await s.client.post(url + "/decision", json=decision)).status_code == 200
    assert (await s.client.post(url + "/decision", json=decision)).status_code == 409
    response = await s.client.get("/api/v1/ops/items", headers=OPS)
    assert PRIVATE not in response.text
    row = next(r for r in response.json()["data"]["items"] if r["id"] == item)
    assert row["sourceRefs"]["ownerApproval"]
    assert row["sourceRefs"]["version"] == "1"
    assert row["sourceRefs"]["operation"] == intent
    assert row["sourceRefs"]["route"] == row["lane"]
    assert (row["lane"], row["state"]) == (
        ("fix_alone", "approved") if automatic else ("craig", "escalated")
    )
    assert (await s.client.patch(ops_url, json={"state": "building"}, headers=OPS)).status_code == (
        200 if automatic else 409
    )
    if automatic:
        assert (
            await s.client.patch(ops_url, json={"state": "shipped"}, headers=OPS)
        ).status_code == 200
        assert (await listing(s))[0]["status"] == "shipped"
    assert len(s.calls) == 2


async def test_revision_leave_stale_callback_and_wipe(stack):
    s = stack
    item = await direct(s)
    old = await proposal(s, item)
    url = f"{ROOT}/{item}"
    revise = {"version": 1, "action": "revise", "note": "Bold it instead."}
    assert (await s.client.post(url + "/decision", json=revise)).status_code == 200
    assert (await s.client.post(url + "/decision", json=revise)).status_code == 409
    s.state.intent = "sleep_emphasis"
    await proposal(s, item)
    assert (await s.client.post(url + "/proposal", headers=TASK, json=old)).status_code == 409
    assert len(s.calls) == 4 and json.loads(s.calls[3].content) == {"text": item}
    assert b"Bold it instead" in s.calls[2].content
    (first,) = await listing(s)
    assert first["version"] == 2 and first["emphasis"]
    assert (
        await s.client.post(url + "/decision", json={"version": 1, "action": "approve"})
    ).status_code == 409
    assert (
        await s.client.post(url + "/decision", json={"version": 2, "action": "leave"})
    ).status_code == 200
    assert (await listing(s))[0]["status"] == "left"
    assert not await task.dispatch(s.fake)
    async with s.factory.begin() as db:
        assert (
            await improvement_items.wipe_old_words(db, now=service.now() + timedelta(days=91)) == 2
        )
    assert await listing(s) == []


async def test_all_sources_and_day_limit(stack, monkeypatch):
    s = stack
    direct_id = await direct(s)
    monkeypatch.setattr(brief_chat.operator_email, "route_ready", lambda: True)
    monkeypatch.setattr(brief_chat.operator_email, "send_pass_on", AsyncMock(return_value=False))
    box = brief_chat.CoachChatToolbox(None, s.owner, PRIVATE)
    for _ in range(2):
        await box.execute(
            tool_use_id="test", name="pass_to_craig", payload={"summary": "A synthetic correction."}
        )
    feedback_url = f"/api/v1/analyses/{s.analysis.id}/feedback"
    body = {"kind": "summary", "rating": "a_bit_off", "correctionText": PRIVATE}
    assert (
        await s.client.put(feedback_url, json=body, headers={"X-Rating-Only": "true"})
    ).status_code == 200
    assert len(await listing(s)) == 2
    for _ in range(2):
        assert (await s.client.put(feedback_url, json=body)).status_code == 200
    items = await listing(s)
    assert len(items) == 3 and {x["source"] for x in items} == {
        "correction",
        "pass_on",
        "suggestion",
    }
    for item in reversed(items):
        await proposal(s, item["id"])
    assert all(i["status"] == "ready" for i in await listing(s))
    assert [json.loads(r.content) for r in s.calls if r.url.path.endswith("fire")] == [
        {"text": item["id"]} for item in reversed(items)
    ]
    assert json.loads(s.calls[1].content) == {"text": direct_id}
    fourth = await direct(s, "Different request")
    assert not await task.dispatch(s.fake)
    assert (await listing(s))[0]["status"] == "deferred"
    assert len(s.calls) == 6
    async with s.factory.begin() as db:
        assert PRIVATE not in str(await improvement_items.packet_for(db, s.analysis.id))
        assert PRIVATE not in str(await improvement_items.build_feed(db))
    monkeypatch.setattr(task, "now", lambda: service.now() + timedelta(days=1))
    await proposal(s, fourth)


async def test_uncertain_start_does_not_retry(stack, caplog):
    s = stack
    item = await direct(s)
    s.state.timeout = True
    assert await task.dispatch(s.fake)
    for _ in range(3):
        assert not await task.dispatch(s.fake)
    assert PRIVATE not in caplog.text
    assert (await listing(s))[0]["status"] == "delayed"
    assert len(s.calls) == 2
    assert (await s.client.post(f"{ROOT}/{item}/claim", headers=TASK)).status_code == 200


def test_london_boundary_and_exact_approved_diff():
    assert task.start_of_day(datetime(2026, 7, 14, 23, 15)) == datetime(2026, 7, 14, 23)
    assert task.start_of_day(datetime(2026, 12, 14, 23, 15)) == datetime(2026, 12, 14)
    base = '{"sleepLabel":"Sleep score","emphasis":false}\n'
    change = gate.FileChange(
        gate.PRESENTATION, "M", 1, 1, base, base.replace("Sleep score", "Garmin sleep score")
    )
    test = gate.FileChange("apps/api/tests/test_loop_demo.py", "A", 1, 0)
    assert not gate.lane_problems([change, test])
    item = {
        "fingerprint": "point:synthetic",
        "sourceRefs": {
            "ownerApproval": "yes",
            "operation": "sleep_label",
            "route": "fix_alone",
            "presentation": base.strip(),
        },
    }
    assert gate.approval_problems({}, [change, test])
    assert not gate.approval_problems(item, [change, test])
    assert gate.approval_problems(item, [test])
    assert gate.approval_problems(
        item, [change, test, gate.FileChange("apps/api/src/other.py", "M", 1, 1)]
    )
    other = gate.FileChange(gate.PRESENTATION, "M", 1, 1, base, base.replace("false", "true"))
    assert gate.approval_problems(item, [other, test])
    assert gate.lane_problems([gate.FileChange(gate.PRESENTATION, "M", 1, 1, base, PRIVATE), test])


async def test_concurrent_posts_and_workers(db_engine, monkeypatch):
    # Separate connections, real commits, no dependency on a single test transaction.
    from src.database import AsyncSessionLocal as sessions

    owner = uuid.uuid4()
    request_id = uuid.uuid4()
    async with sessions.begin() as db:
        db.add(Profile(id=owner, display_name=str(owner)))

    async def submit():
        async with sessions.begin() as db:
            return await service.intake(db, owner, "suggestion", request_id, PRIVATE)

    starts = []

    async def interpret(*args):
        await asyncio.sleep(0)
        return task.Interpretation(intent="health", **WORDS)

    async def fire(client, item_id):
        starts.append(item_id)

    monkeypatch.setattr(task, "configured", lambda: True)
    monkeypatch.setattr(task, "interpret", interpret)
    monkeypatch.setattr(task, "fire", fire)

    try:
        ids = await asyncio.gather(*(submit() for _ in range(5)))
        assert len(set(ids)) == 1
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(500))
        ) as client:
            results = await asyncio.gather(*(task.dispatch(client) for _ in range(5)))
            assert results.count(True) == 1
            assert not await task.dispatch(client)
        assert starts == [ids[0]]
        async with sessions.begin() as db:
            assert (
                await db.scalar(
                    select(func.count())
                    .select_from(SuggestionRound)
                    .where(SuggestionRound.user_id == owner)
                )
                == 1
            )
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(ImprovementItem).where(ImprovementItem.user_id == owner))
            await db.execute(delete(Profile).where(Profile.id == owner))


async def test_unconfigured_task_cannot_spend_or_read(stack, monkeypatch):
    s = stack
    item = await direct(s)
    for key, value in (
        ("suggestion_task_id", "trig_not/a/task"),
        ("suggestion_callback_token", "ops-test"),
        ("suggestion_trigger_token", ""),
        ("suggestion_trigger_token", "ops-test"),
        ("suggestion_trigger_token", " task-test "),
        ("suggestions_enabled", False),
    ):
        with monkeypatch.context() as m:
            m.setattr(settings, key, value)
            assert not await task.dispatch(s.fake)
            assert (await s.client.post(f"{ROOT}/{item}/claim", headers=TASK)).status_code == 404
    assert not s.calls


async def test_edit_and_replay_before_pickup(stack):
    s = stack
    path = f"/api/v1/analyses/{s.analysis.id}/feedback"
    for note in ["First draft", "Second draft", "First draft"]:
        body = {"kind": "summary", "rating": "a_bit_off", "correctionText": note}
        assert (await s.client.put(path, json=body)).status_code == 200
    (only,) = await listing(s)
    assert only["note"] == "Second draft"
    await proposal(s, only["id"])
    assert not await task.dispatch(s.fake)
    assert len(s.calls) == 2


async def test_oversized_private_input_fails_closed(stack):
    s = stack
    await direct(s, "🕰" * 1600)
    assert await task.dispatch(s.fake)
    assert not s.calls
    assert (await listing(s))[0]["status"] == "needs_review"


async def test_interrupted_before_http_does_not_spend_twice(stack, monkeypatch):
    s = stack
    await direct(s)
    async with s.factory.begin() as db:
        assert await task.reserve(db)
    monkeypatch.setattr(task, "now", lambda: service.now() + timedelta(minutes=22))
    assert not await task.dispatch(s.fake)
    assert not s.calls
    async with s.factory.begin() as db:
        item = await db.scalar(select(ImprovementItem).where(ImprovementItem.user_id == s.owner.id))
        assert item.state == "escalated" and item.lane == "craig"


async def test_revision_cannot_convert_health_work_to_an_automatic_fix(stack):
    s = stack
    s.state.intent = "health"
    item = await direct(s)
    await proposal(s, item)
    url = f"{ROOT}/{item}/decision"
    assert (
        await s.client.post(
            url, json={"version": 1, "action": "revise", "note": "Change the label."}
        )
    ).status_code == 200
    s.state.intent = "sleep_label"
    await proposal(s, item)
    assert (await listing(s))[0]["route"] == "craig"
    assert (await s.client.post(url, json={"version": 2, "action": "approve"})).status_code == 200
    assert (await listing(s))[0]["status"] == "craig"


async def test_feedback_retries_cannot_overwrite_later_edit(stack):
    s = stack
    path = f"/api/v1/analyses/{s.analysis.id}/feedback"
    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    for key, note in [(first, "First edit"), (second, "Second edit"), (first, "First edit")]:
        response = await s.client.put(
            path,
            json={"kind": "summary", "rating": "a_bit_off", "correctionText": note},
            headers={"X-Suggestion-Request": key},
        )
        assert response.status_code == 200
    assert response.json()["data"]["correctionText"] == "Second edit"
    (only,) = await listing(s)
    assert only["note"] == "Second edit" and only["version"] == 2


async def test_invalid_interpretation_stops_before_trigger(stack, caplog):
    await direct(stack)
    calls = []

    def invalid(request):
        calls.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": PRIVATE}],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(invalid)) as client:
        assert await task.dispatch(client)
        assert not await task.dispatch(client)
    assert calls == ["/v1/messages"]
    assert (await listing(stack))[0]["status"] == "needs_review"
    assert PRIVATE not in caplog.text
