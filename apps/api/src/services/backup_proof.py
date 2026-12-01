"""Read the public result of the real off-platform drill, never a scheduler skip.

Decision #515. GitHub allows 60 anonymous API requests an hour per IP and Railway's
outbound IP is shared, so on 28 Nov 2026 the daily read was refused ("403 rate limit
exceeded") while the backup and the restore proof were both fine. The read now sends
``BACKUP_PROOF_GITHUB_TOKEN`` when it is set, and a read that fails says why in a fixed
code (:class:`ProofUnreadableError`) rather than one vague "unavailable". Until the proof
that was last verified is eight days old, the drill trusts it (:func:`carried_proof`):
GitHub being unreadable is not evidence the restore is unproven.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, Final

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.models.operations import JobRun

WORKFLOW = "backup-restore.yml"
REPOSITORY = "CraigR973/garmin-coach"
MAX_PROOF_AGE = timedelta(days=8)
JOB_NAME: Final = "backup-drill"

#: Reasons that come and go on their own. Any other one needs a person inside the
#: eight days, so it emails Craig even while the carried proof still counts.
TRANSIENT_READ_FAILURES: Final = frozenset({"rate_limited", "github_unreachable", "github_error"})


class ProofUnreadableError(Exception):
    """GitHub could not be read, so nothing is known about its newest run.

    ``reason`` is a fixed code and is also the message: safe to log and email, never a
    response body, a header or the token.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def proof_counters(runs: list[dict[str, Any]], *, now: datetime) -> dict[str, int]:
    eligible = [
        r
        for r in runs
        if r.get("head_branch") == "main"
        and r.get("event") in {"schedule", "workflow_dispatch"}
        and r.get("head_repository", {}).get("full_name", "").lower() == REPOSITORY.lower()
    ]
    completed = [r for r in eligible if r.get("status") == "completed"]
    if not completed:
        raise RuntimeError("backup_restore_proof_missing")
    newest = max(completed, key=lambda r: r["run_number"])
    if newest.get("conclusion") != "success":
        raise RuntimeError("backup_restore_latest_run_failed")
    finished = datetime.fromisoformat(newest["updated_at"].replace("Z", "+00:00"))
    # created_at, not updated_at: rerunning an ancient archive check must not extend proof.
    started = datetime.fromisoformat(newest["created_at"].replace("Z", "+00:00"))
    age = now - started
    if not timedelta(0) <= age <= MAX_PROOF_AGE or finished > now:
        raise RuntimeError("backup_restore_proof_stale_or_future")
    return {
        "verified_run_id": int(newest["id"]),
        "proof_age_seconds": int(age.total_seconds()),
        "proof_started_epoch": int(started.timestamp()),
    }


def _read_failure(response: httpx.Response) -> str:
    """The fixed code for a response that is not a list of runs.

    GitHub answers an exceeded limit with 403 or 429; the remaining count, a
    ``retry-after`` header or the reason phrase tells it from a refusal.
    """
    status = response.status_code
    limited = (
        response.headers.get("x-ratelimit-remaining") == "0"
        or "retry-after" in response.headers
        or "rate limit" in response.reason_phrase.lower()
    )
    if status == 429 or (status == 403 and limited):
        return "rate_limited"
    if status >= 500:
        return "github_error"
    return {401: "token_rejected", 403: "forbidden", 404: "not_found"}.get(
        status, "unexpected_status"
    )


async def check_offsite_proof() -> dict[str, int]:
    headers = {"Accept": "application/vnd.github+json"}
    token = settings.backup_proof_github_token.strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(
                f"https://api.github.com/repos/{REPOSITORY}/actions/workflows/{WORKFLOW}/runs",
                params={"branch": "main", "per_page": 30},
                headers=headers,
            )
    except httpx.TransportError as exc:
        raise ProofUnreadableError("github_unreachable") from exc
    if not response.is_success:
        raise ProofUnreadableError(_read_failure(response))
    try:
        runs = response.json()["workflow_runs"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ProofUnreadableError("bad_response") from exc
    return proof_counters(runs, now=datetime.now(UTC))


async def carried_proof(session: AsyncSession, *, now: datetime) -> dict[str, int] | None:
    """The last proof the drill itself verified, while it is inside the eight days.

    Read from the drill's own newest success. A carried success records the same
    ``proof_started_epoch``, so carrying never extends the window: the proof's own start
    still decides, here and in the watchdog.
    """
    newest = await session.scalars(
        select(JobRun.counters)
        .where(JobRun.job_name == JOB_NAME, JobRun.status == "succeeded")
        .order_by(JobRun.started_at_utc.desc())
        .limit(10)
    )
    for counters in newest:
        run_id = counters.get("verified_run_id")
        epoch = counters.get("proof_started_epoch")
        if not isinstance(run_id, int) or not isinstance(epoch, int):
            continue
        age = now - datetime.fromtimestamp(epoch, tz=UTC)
        if not timedelta(0) <= age <= MAX_PROOF_AGE:
            return None
        return {
            "verified_run_id": run_id,
            "proof_started_epoch": epoch,
            "proof_age_seconds": int(age.total_seconds()),
            "carried_forward": 1,
        }
    return None
