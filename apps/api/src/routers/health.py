import asyncio
from datetime import UTC, datetime

import structlog
from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from src.config import settings
from src.database import AsyncSessionLocal
from src.services import review_monitor
from src.services.job_ledger_freshness import collect_watchdog_report

router = APIRouter(prefix="/api/v1/health", tags=["health"])

log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)


@router.get("")
async def health() -> dict[str, str]:
    sha = settings.railway_git_commit_sha or "unknown"
    return {"status": "ok", "sha": sha}


@router.get("/ready")
async def ready(response: Response) -> dict[str, str]:
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
        return {"status": "ready", "db": "ok"}
    except Exception:
        log.warning("readiness check failed — db unreachable")
        response.status_code = 503
        return {"status": "not_ready", "db": "unreachable"}


@router.get("/jobs")
async def jobs(response: Response) -> dict[str, object]:
    """What the external watchdog reads (Batch 365.1, DS357-02).

    Read-only and unauthenticated, so it carries problem codes only: a stale or failing
    job's name, a refused provider, a failed brief's reason. No profile, value or time
    from his data. ``status`` is ``alert`` while any problem stands; a database it cannot
    reach is a 503, as ``/ready`` is.
    """
    try:
        async with AsyncSessionLocal() as session:
            report = await collect_watchdog_report(session)
    except Exception:
        log.warning("watchdog report failed — db unreachable")
        response.status_code = 503
        return {"status": "alert", "problems": ["db_unreachable"]}
    return {"status": report.status, "problems": list(report.problems)}


# Separate from /jobs. That route is an input to automatic rollback.
_polls = review_monitor.PollHistory()


def _result(response: Response, healthy: bool) -> dict[str, str]:
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok" if healthy else "alert"}


async def _check(request: Request, response: Response, job: str) -> dict[str, str]:
    _polls.observe(job, request.headers.get("user-agent", ""))
    try:
        async with asyncio.timeout(10), AsyncSessionLocal() as session:
            ok = await review_monitor.healthy(session, job, datetime.now(UTC).replace(tzinfo=None))
    except Exception:
        log.warning("review monitor unavailable")
        response.status_code = 503
        ok = False
    return _result(response, ok)


@router.get("/review")
async def review(request: Request, response: Response) -> dict[str, str]:
    return await _check(request, response, review_monitor.REVIEW)


@router.get("/digest")
async def digest(request: Request, response: Response) -> dict[str, str]:
    return await _check(request, response, review_monitor.DIGEST)


@router.get("/monitoring")
async def monitoring(response: Response) -> dict[str, str]:
    return _result(response, _polls.current())
