"""Decision #532. Exercise the read-only GitHub client, scheduler inputs and safe mail."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from src.services import deployed_ci as ci
from src.services.weekly_digest import compose
from tests.test_batch_391_weekly_digest import _healthy

SHA = "3c14310024acc2fa6452430083257a8733f35ac2"
RUN = 48969461468
END = datetime(2026, 12, 13, 19)
START = END - timedelta(days=7)
WHEN = "2026-12-12T11:35:56Z"
BASE = "/repos/CraigR973/garmin-coach/"
WORKFLOW = "actions/workflows/ci.yml/runs"
API = "garmin-coach / production"
WEB = "Production"


def _run(**changes: Any) -> dict[str, Any]:
    return dict(
        {
            "head_sha": SHA,
            "path": ".github/workflows/ci.yml",
            "id": RUN,
            "event": "workflow_dispatch",
            "head_branch": "main",
            "head_repository": {"full_name": "CraigR973/garmin-coach"},
            "created_at": WHEN,
            "updated_at": "2026-12-12T11:41:53Z",
            "status": "completed",
            "conclusion": "failure",
            "run_attempt": 1,
        },
        **changes,
    )


def _fixture() -> dict[str, Any]:
    routes: dict[str, Any] = {
        WORKFLOW: {"total_count": 1, "workflow_runs": [_run()]},
        "deployments": [],
    }
    for host, bot, deploy, states in (
        (API, 68434857, 8494624108, [("inactive", "11:40:44"), ("success", "11:35:54")]),
        (WEB, 35613825, 8494637688, [("success", "11:36:39")]),
    ):
        common = {"environment": host, "creator": {"id": bot}}
        routes["deployments"].append(
            dict(
                common,
                id=deploy,
                sha=SHA,
                created_at="2026-12-12T11:35:27Z",
                production_environment=False,
            )
        )
        routes[f"deployments/{deploy}/statuses"] = [
            dict(
                common,
                state=state,
                id=i + 1,
                created_at=f"2026-12-12T{stamp}Z",
                deployment_url=f"https://api.github.com{BASE}deployments/{deploy}",
            )
            for i, (state, stamp) in enumerate(states)
        ]
    return routes


@pytest.fixture
def routes(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    data = _fixture()

    def serve(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "api.github.com"
        assert request.headers["Authorization"] == "Bearer test-only"
        assert request.url.path.startswith(BASE)
        path = request.url.path.removeprefix(BASE)
        if path == WORKFLOW:
            assert request.url.params["branch"] == "main"
        if path == "deployments":
            assert request.url.params["sha"] == SHA
        if request.url.params.get("page", "1") != "1":
            path += "/second"
        result = data[path]
        if isinstance(result, Exception):
            raise result
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, json=result)

    real = httpx.AsyncClient
    monkeypatch.setattr(ci.settings, "backup_proof_github_token", "test-only")
    monkeypatch.setattr(
        ci.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(serve), **kw)
    )
    return data


@pytest.mark.asyncio
async def test_real_dispatch_superseded_before_ci_failed(routes: dict[str, Any]) -> None:
    digest = _healthy()
    digest.ci = await ci.check(START, END)
    assert digest.ci == ci.Evidence(1, [ci.Incident(RUN, 1, SHA, ("Railway", "Vercel"))], False)
    subject, body = compose(digest)
    assert "all clear" not in subject and "3c14310024ac reached Railway, Vercel" in body
    assert "/actions/runs/48969461468/attempts/1" in body


@pytest.mark.asyncio
async def test_green_rerun_and_a_second_page_do_not_hide_the_first_attempt(
    routes: dict[str, Any],
) -> None:
    link = {"link": '<https://untrusted.invalid/leak>; rel="next"'}
    routes[WORKFLOW] = httpx.Response(
        200,
        headers=link,
        json={"total_count": 2, "workflow_runs": [_run(id=1, conclusion="success")]},
    )
    routes[WORKFLOW + "/second"] = {
        "total_count": 2,
        "workflow_runs": [_run(event="push", run_attempt=2, conclusion="success")],
    }
    routes[f"actions/runs/{RUN}/attempts/1"] = _run(event="push")
    path = "deployments/8494624108/statuses"
    states = routes[path]
    routes[path] = httpx.Response(200, headers=link, json=states[:1])
    routes[path + "/second"] = states[1:]
    result = await ci.check(START, END)
    assert result == ci.Evidence(3, [ci.Incident(RUN, 1, SHA, ("Railway", "Vercel"))], False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    ["creator", "status", "sha", "preview", "inactive", "pending", "future", "url", "unreadable"],
)
async def test_only_the_proven_host_is_named(routes: dict[str, Any], bad: str) -> None:
    deploy = routes["deployments"][0]
    statuses = routes["deployments/8494624108/statuses"]
    if bad == "creator":
        deploy["creator"] = {"id": 35613825}
    if bad == "status":
        statuses[1]["creator"] = {"id": 42}
    if bad == "sha":
        deploy["sha"] = SHA[:12] + "0" * 28
    if bad == "preview":
        deploy["environment"] = "Preview"
    if bad == "inactive":
        statuses.pop()
    if bad == "pending":
        statuses[1]["state"] = "queued"
    if bad == "future":
        statuses[1]["created_at"] = "2026-12-13T19:00:00Z"
    if bad == "unreadable":
        routes["deployments/8494624108/statuses"] = httpx.Response(404)
    if bad == "url":
        statuses[1]["deployment_url"] = "https://untrusted.invalid"
    assert await ci.check(START, END) == ci.Evidence(
        1, [ci.Incident(RUN, 1, SHA, ("Vercel",))], True
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [403, 302, 500, "timeout", "truncated", "invalid", "absent", "pending", "cancelled", "attempt"],
)
async def test_unknown_never_all_clear_or_raw_text(routes: dict[str, Any], bad: int | str) -> None:
    if isinstance(bad, int):
        routes[WORKFLOW] = httpx.Response(
            bad, text="sensitive", headers={"location": "https://untrusted.invalid"}
        )
    elif bad == "timeout":
        routes[WORKFLOW] = httpx.ReadTimeout("sensitive")
    elif bad == "truncated":
        routes[WORKFLOW]["total_count"] = 2
    elif bad == "invalid":
        routes[WORKFLOW]["workflow_runs"] = [_run(head_sha="sensitive")]
    elif bad == "absent":
        routes["deployments"] = []
    elif bad == "attempt":
        routes[WORKFLOW]["workflow_runs"] = [_run(run_attempt=2, conclusion="success")]
        routes[f"actions/runs/{RUN}/attempts/1"] = _run(id=999)
    else:
        routes[WORKFLOW]["workflow_runs"] = [_run(conclusion=bad)]
    data = _healthy()
    data.ci = await ci.check(START, END)
    subject, body = compose(data)
    assert "all clear" not in subject and "Incomplete GitHub evidence" in body
    assert "sensitive" not in body and "No failed" not in body and "test-only" not in body


@pytest.mark.asyncio
async def test_scope_and_definitive_failed_deploys(routes: dict[str, Any]) -> None:
    runs = [
        _run(event="pull_request", id=1),
        _run(path="other", id=2),
        _run(head_repository={"full_name": "other"}, id=3),
        _run(head_branch="feat/other", id=4),
        _run(event="push"),
    ]
    routes[WORKFLOW] = {"total_count": len(runs), "workflow_runs": runs}
    for host in [8494624108, 8494637688]:
        routes[f"deployments/{host}/statuses"][-1]["state"] = "failure"
    assert await ci.check(START, END) == ci.Evidence(1, [], False)


@pytest.mark.asyncio
async def test_cutoff_uses_later_event_in_half_open_utc_week(routes: dict[str, Any]) -> None:
    boundary = datetime(2026, 12, 12, 11, 41, 53)
    assert (await ci.check(START, boundary)).incomplete
    assert (await ci.check(boundary, END)).incidents[0].hosts == ("Railway", "Vercel")
    assert await ci.check(boundary + timedelta(seconds=1), END) == ci.Evidence(0, [], False)
    routes["deployments/8494637688/statuses"][0]["created_at"] = "2026-12-13T00:00:00Z"
    assert (await ci.check(boundary + timedelta(seconds=1), END)).incidents[0].hosts == ("Vercel",)


def test_silent_review_measures_first_feed_to_report_only() -> None:
    rules = (Path(__file__).resolve().parents[3] / "docs/agent-commands/loop-review.md").read_text()
    assert "No assistant messages" in rules and "Never write temporary files" in rules
    assert "exactly one unformatted JSON line" in rules and "feedSeconds" in rules
    snippet = rules.split("```python\n")[1].split("```")[0]
    from textwrap import dedent

    scope: dict[str, Any] = {}
    exec(dedent(snippet), scope)
    measure = scope["feed_seconds"]
    assert measure("2026-12-22T21:32:30.621+00:00", "2026-12-22T21:35:00.641Z") == 150
    assert measure("2026-10-25T01:59:59+01:00", "2026-10-25T01:00:01Z") == 2
    for bad in (None, "invalid", "2026-12-12T11:36:02", "2026-12-12T11:30:00Z"):
        assert measure(WHEN, bad) is None
