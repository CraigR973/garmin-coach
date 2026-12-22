"""Sunday evidence for failed main CI attempts that reached production (Decision #532).

GitHub lists the latest attempt and the latest deployment state first. A green rerun
or a superseded deployment does not erase an earlier failure or success.
"""

import asyncio
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from src.config import settings
from src.services.backup_proof import REPOSITORY

_API = f"https://api.github.com/repos/{REPOSITORY}"
# Production deployments on this repository have production_environment=false.
_HOSTS = {("Production", 35613825): "Vercel", ("garmin-coach / production", 68434857): "Railway"}
_RED = {"failure", "timed_out", "startup_failure", "action_required"}
_PAGE = 100
_READ_ERRORS = (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError, OverflowError)
Row = dict[str, Any]


@dataclass(frozen=True)
class Incident:
    run: int
    attempt: int
    sha: str
    hosts: tuple[str, ...]


@dataclass
class Evidence:
    checked: int = 0
    incidents: list[Incident] = field(default_factory=list)
    incomplete: bool = True


def _number(value: Any) -> int:
    if type(value) is not int or value < 1:
        raise ValueError
    return value


def _utc(value: str) -> datetime:
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError
    return instant.astimezone(UTC).replace(tzinfo=None)


async def _pages(client: httpx.AsyncClient, path: str, **params: str) -> list[Row]:
    """Only request our fixed paths. Never follow a supplied link with the token."""
    rows: list[Row] = []
    total = None
    for page in range(1, 11):
        response = await client.get(path, params={**params, "per_page": _PAGE, "page": page})
        response.raise_for_status()
        chunk = response.json()
        if path.startswith("actions/"):
            if total is None:
                total = chunk["total_count"]
            if type(total) is not int or total != chunk["total_count"] or total > 1000:
                raise ValueError
            chunk = chunk["workflow_runs"]
        if not isinstance(chunk, list) or len(chunk) > _PAGE:
            raise ValueError
        rows.extend(chunk)
        if "next" not in response.links and (len(chunk) < _PAGE or len(rows) == total):
            if total is not None and len(rows) != total:
                raise ValueError
            if len({_number(row["id"]) for row in rows}) != len(rows):
                raise ValueError
            return rows
    raise ValueError


async def _deployments(
    client: httpx.AsyncClient, sha: str, end: datetime
) -> tuple[dict[str, datetime], bool]:
    successes: dict[str, datetime] = {}
    resolved: set[str] = set()
    unavailable = False
    for deployment in await _pages(client, "deployments", sha=sha):
        if deployment["sha"] != sha or _utc(deployment["created_at"]) >= end:
            continue
        bot = _number(deployment["creator"]["id"])
        env = deployment["environment"]
        host = _HOSTS.get((env, bot))
        if not host:
            continue
        path = f"deployments/{_number(deployment['id'])}"
        try:
            statuses = await _pages(client, f"{path}/statuses")
        except _READ_ERRORS:
            # Keep the evidence from the other provider if this history is missing.
            unavailable = True
            continue
        for status in statuses:
            if (
                status["creator"]["id"] != bot
                or status["environment"] != env
                or status["deployment_url"] != f"{_API}/{path}"
            ):
                continue
            when = _utc(status["created_at"])
            if when >= end:
                continue
            if status["state"] == "success":
                successes[host] = max(when, successes.get(host, when))
                resolved.add(host)
            elif status["state"] in {"failure", "error"}:
                resolved.add(host)
    return successes, not unavailable and len(resolved) == len(_HOSTS)


def _main(row: Row) -> bool:
    return (
        row["head_branch"] == "main"
        and row["event"] in ("push", "workflow_dispatch")
        and row["head_repository"]["full_name"] == REPOSITORY
        and row["path"] == ".github/workflows/ci.yml"
    )


async def _scan(
    client: httpx.AsyncClient, start: datetime, end: datetime, evidence: Evidence
) -> None:
    # Include runs started before Sunday and older attempts rerun during the week.
    since = (start - timedelta(days=31)).isoformat(timespec="seconds")
    until = end.isoformat(timespec="seconds")
    runs = await _pages(
        client, "actions/workflows/ci.yml/runs", branch="main", created=f"{since}Z..{until}Z"
    )
    partial = False
    saw_main = False
    deployments: dict[str, tuple[dict[str, datetime], bool]] = {}
    for run in runs:
        if not _main(run) or _utc(run["created_at"]) >= end:
            continue
        saw_main = True
        run_id, latest = _number(run["id"]), _number(run["run_attempt"])
        sha = run["head_sha"]
        if not re.fullmatch("[0-9a-f]{40}", sha) or latest > 100:
            raise ValueError
        for attempt in range(1, latest + 1):
            row = run
            if attempt != latest:
                response = await client.get(f"actions/runs/{run_id}/attempts/{attempt}")
                response.raise_for_status()
                row = response.json()
                if (
                    not _main(row)
                    or row["id"] != run_id
                    or row["head_sha"] != sha
                    or row["run_attempt"] != attempt
                    or row["event"] != run["event"]
                ):
                    raise ValueError
            finished = _utc(row["updated_at"])
            if row["status"] != "completed" or finished >= end:
                partial = True
                continue
            if finished >= start:
                evidence.checked += 1
            if row["conclusion"] == "success":
                continue
            if row["conclusion"] not in _RED:
                partial |= finished >= start
                continue
            if sha not in deployments:
                deployments[sha] = await _deployments(client, sha, end)
            successes, resolved = deployments[sha]
            # The evidence becomes actionable at the later event. Include a fresh redeploy.
            hosts = tuple(
                sorted(host for host, when in successes.items() if max(when, finished) >= start)
            )
            if hosts:
                evidence.incidents.append(Incident(run_id, attempt, sha, hosts))
            if finished >= start or hosts:
                partial |= not resolved
    evidence.incomplete = partial or not saw_main


async def check(start: datetime, end: datetime) -> Evidence:
    """Best effort, naive UTC. Nothing read from GitHub should prevent Sunday's email."""
    result = Evidence()
    headers = {"Accept": "application/vnd.github+json"}
    token = settings.backup_proof_github_token.strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with (
            asyncio.timeout(30),
            httpx.AsyncClient(base_url=_API + "/", headers=headers, timeout=6) as client,
        ):
            await _scan(client, start, end, result)
    except _READ_ERRORS:
        result.incomplete = True
    return result
