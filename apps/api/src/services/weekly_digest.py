"""The weekly ops digest to Craig (Batch 391.5, takes 337.10; Decision #513).

One digest every Sunday evening, through Batch 378's route: what the daily reviewer
found and would have done, the week's alerts and Mark's points by count, every job's
runs and failures, the backup and its offsite proof, the database against the free
plan's limits, and how long until intervals.icu would pause the Zwift rail. It says
"all clear" when nothing needs looking at, so a missing digest is itself a signal.

Only trusted codes, counts and app-owned labels reach the relay.
"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.operations import ImprovementItem, JobRun
from src.services import daily_review, deployed_ci, operator_email
from src.services.backup_proof import REPOSITORY
from src.services.improvement_items import STATES
from src.services.job_ledger_freshness import MAX_AGE

_LONDON: Final = ZoneInfo("Europe/London")
# Proposal expiry has a schedule but no watchdog tolerance. The reviewer runs externally.
EXPECTED_JOBS: Final = frozenset(MAX_AGE) | {"proposal-expiry", daily_review.JOB}
STORAGE_BUDGET_MB: Final = 500
EGRESS_BUDGET_GB: Final = 5
INTERVALS_DORMANT_AFTER_DAYS: Final = 90
JOB_REPORT_URL: Final = "https://api-production-e2bc7.up.railway.app/api/v1/health/jobs"
#: Batch 415 (Craig's yes, 28 Dec 2026): the states in which nobody is working on a point.
#: Left out: with Mark for his answer, being built, and shipped.
WAITING_STATES: Final = frozenset({"new", "triaged", "proposed", "escalated", "approved"})
WAITING_WORDS: Final = {
    "correction": "A correction Mark wrote",
    "pass_on": "Mark asked the coach to pass something on",
    "dispute": "A figure Mark disputed",
    "alert": "An alert",
    "job_outcome": "A job that failed or ran short",
}
LANE_WORDS: Final = {
    "fix_alone": "fix alone",
    "mark": "Mark's yes",
    "evidence": "evidence",
    "craig": "you",
    None: "no lane yet",
}


@dataclass
class DigestData:
    week_start: datetime
    week_end: datetime
    findings: list[dict[str, Any]] = field(default_factory=list)
    alerts: Counter[str] = field(default_factory=Counter)
    mark_points: Counter[str] = field(default_factory=Counter)
    runs: Counter[str] = field(default_factory=Counter)
    unhealthy: dict[str, Counter[str]] = field(default_factory=dict)
    open_items: int = 0
    #: Batch 415: every open point nobody is on that the week's findings do not list.
    waiting: list[dict[str, Any]] = field(default_factory=list)
    reviews: dict[date, str] = field(default_factory=dict)
    #: Batch 393: the week's shipped changes (What's changed), loop-made or by hand.
    changes: list[dict[str, Any]] = field(default_factory=list)
    latest: dict[str, JobRun] = field(default_factory=dict)
    ci: deployed_ci.Evidence = field(default_factory=deployed_ci.Evidence)


async def collect(session: AsyncSession, *, now: datetime | None = None) -> DigestData:
    """The seven days to ``now`` (UTC, naive)."""

    end = now or datetime.now(UTC).replace(tzinfo=None)
    start = (_local(end) - timedelta(days=7)).astimezone(UTC).replace(tzinfo=None)
    data = DigestData(week_start=start, week_end=end)

    items = await session.scalars(
        select(ImprovementItem)
        .where(ImprovementItem.last_seen_utc >= start, ImprovementItem.first_seen_utc < end)
        .order_by(ImprovementItem.first_seen_utc, ImprovementItem.id)
    )
    for item in items:
        if item.fingerprint.startswith("point:") and item.state == "escalated":
            data.findings.append(
                {
                    "id": str(item.id),
                    "action": "consult",
                    "kind": "pattern",
                    "detail": {},
                    "lane": "craig",
                    "state": item.state,
                }
            )
        if item.fingerprint.startswith("point:"):
            if item.first_seen_utc >= start:
                data.mark_points[item.source] += 1
            continue
        if item.source in ("review", "suggestion") and item.first_seen_utc >= start:
            data.findings.append(
                {
                    "id": str(item.id),
                    "action": (item.proposal or {}).get("action"),
                    "kind": item.kind,
                    "detail": item.detail or {},
                    "lane": item.lane,
                    "state": item.state,
                }
            )
        elif item.source in ("alert", "job_outcome"):
            data.alerts[item.kind] += item.occurrences
        elif item.source in ("correction", "pass_on", "dispute") and item.first_seen_utc >= start:
            data.mark_points[item.source] += 1
    shipped = await session.scalars(
        select(ImprovementItem)
        .where(ImprovementItem.shipped_utc >= start, ImprovementItem.shipped_utc < end)
        .order_by(ImprovementItem.shipped_utc)
    )
    for item in shipped:
        proposal = item.proposal or {}
        raw_watch = proposal.get("watch")
        watch: dict[str, Any] = raw_watch if isinstance(raw_watch, dict) else {}
        data.changes.append(
            {
                "id": str(item.id),
                "action": proposal.get("action"),
                "kind": item.kind,
                "detail": item.detail or {},
                "state": item.state,
                "shipped_utc": item.shipped_utc,
                "by_loop": proposal.get("shippedBy") == "loop",
                "pr": proposal.get("pr"),
                "revert_pr": proposal.get("revertPr"),
                "problems": watch.get("problems")
                if isinstance(watch.get("problems"), list)
                else [],
            }
        )
    data.open_items = len(
        list(
            await session.scalars(
                select(ImprovementItem.id).where(ImprovementItem.closed_utc.is_(None))
            )
        )
    )

    listed = {finding["id"] for finding in data.findings}
    waiting = await session.scalars(
        select(ImprovementItem)
        .where(
            ImprovementItem.closed_utc.is_(None),
            ImprovementItem.state.in_(WAITING_STATES),
            ImprovementItem.first_seen_utc < end,
        )
        .order_by(ImprovementItem.first_seen_utc, ImprovementItem.id)
    )
    data.waiting = [
        {
            "id": str(item.id),
            "source": item.source,
            "action": (item.proposal or {}).get("action"),
            "kind": item.kind,
            "detail": item.detail or {},
            "lane": item.lane,
            "state": item.state,
            "first_seen_utc": item.first_seen_utc,
        }
        for item in waiting
        if str(item.id) not in listed
    ]

    for offset in range(8):
        day = _local(end).date() - timedelta(days=offset)
        due = daily_review.cutoff(day) + timedelta(minutes=45)
        if start <= due < end:
            data.reviews[day] = "missing"
    runs = await session.scalars(
        select(JobRun).where(JobRun.started_at_utc >= start, JobRun.started_at_utc < end)
    )
    for run in runs:
        data.runs[run.job_name] += 1
        if run.job_name == daily_review.JOB:
            day = _local(run.started_at_utc).date()
            if day in data.reviews:
                data.reviews[day] = run.status
        if run.status in ("degraded", "failed"):
            data.unhealthy.setdefault(run.job_name, Counter())[run.status] += 1
    for job in ("backup", "backup-drill", "egress-budget", "intervals-rail"):
        latest = await session.scalar(
            select(JobRun)
            .where(JobRun.job_name == job, JobRun.started_at_utc < end)
            .order_by(JobRun.started_at_utc.desc())
            .limit(1)
        )
        if latest is not None:
            data.latest[job] = latest
    return data


def _local(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC).astimezone(_LONDON)


def _day(moment: datetime) -> str:
    return f"{_local(moment).day} {_local(moment):%b}"


def _when(moment: datetime) -> str:
    return f"{_day(moment)}, {_local(moment):%H:%M}"


def _count(counters: dict[str, Any], key: str) -> int | None:
    value = counters.get(key)
    return int(value) if isinstance(value, int | float) else None


def _item_id(item: Mapping[str, Any]) -> str:
    try:
        return str(uuid.UUID(str(item.get("id"))))[:8]
    except ValueError:
        return "unknown"


def _state(item: Mapping[str, Any]) -> str:
    value = str(item.get("state"))
    return value if value in STATES else "unknown"


def _pr(value: object) -> str:
    return f", PR #{value}" if re.fullmatch(r"[1-9][0-9]{0,8}", str(value)) else ""


def _change_line(change: Mapping[str, Any]) -> str:
    how = "loop" + _pr(change.get("pr")) if change["by_loop"] else "by hand"
    line = f"{_day(change['shipped_utc'])}: {_finding_line(change)} (item {_item_id(change)}, {how}"
    if change["state"] == "undone":
        problems = [
            str(v)
            for v in change["problems"]
            if re.fullmatch(r"(?:stale|failing|degraded):[a-z-]+", str(v))
            and str(v).split(":")[1] in MAX_AGE
        ]
        reason = ", ".join(problems[:5]) or "a new problem"
        revert = _pr(change.get("revert_pr")).replace(", PR", ", revert PR")
        return f"{line}; UNDONE after {reason}{revert})"
    return f"{line}; {_state(change)})"


def _finding_line(finding: Mapping[str, Any]) -> str:
    # Legacy summaries, proposals and detail values can contain quotes. Never interpolate them.
    kind = daily_review.KINDS.get(str(finding.get("kind")), "Queue item")
    action = daily_review.ACTIONS.get(str(finding.get("action")), "Action unrecorded")
    topic = str((finding.get("detail") or {}).get("reason"))
    suffix = f" ({topic})" if topic in daily_review.TOPICS else ""
    return f"{kind}{suffix} — {action}"


def _waiting_line(item: Mapping[str, Any]) -> str:
    """One waiting point by its code, its kind and how long it has waited: never its words."""

    said = WAITING_WORDS.get(str(item.get("source"))) or _finding_line(item)
    lane = LANE_WORDS.get(item.get("lane"), "unknown")
    return (
        f"{_item_id(item)} {said}, waiting since {_day(item['first_seen_utc'])} "
        f"({lane}, {_state(item)})"
    )


def messages(data: DigestData) -> list[tuple[str, str]]:
    """The relay also slices at 5000 JS code units. All generated labels are BMP."""
    subject, body = compose(data)
    parts: list[str] = []
    current = ""
    for line in body.splitlines(keepends=True):
        if len(current) + len(line) > operator_email.BODY_MAX and current:
            parts.append(current)
            current = ""
        while len(line) > operator_email.BODY_MAX:
            parts.append(line[: operator_email.BODY_MAX])
            line = line[operator_email.BODY_MAX :]
        current += line
    if current:
        parts.append(current)
    if len(parts) == 1:
        return [(subject, body)]
    return [(f"{subject} ({i}/{len(parts)})", part) for i, part in enumerate(parts, 1)]


def compose(data: DigestData) -> tuple[str, str]:
    """The subject and body. Things to look at: failures, new alerts and findings, backups."""

    attention: list[str] = []
    lines: list[str] = [
        f"Week: {_day(data.week_start)} to {_day(data.week_end)} (London)",
        "",
        "THE DAILY REVIEW (shadow mode: it changes nothing)",
    ]
    if data.reviews:
        lines.append(
            "- Review reports: "
            + ", ".join(
                f"{day.day} {day:%b} {status}" for day, status in sorted(data.reviews.items())
            )
        )
        if any(status != "succeeded" for status in data.reviews.values()):
            attention.append("review coverage")
    if data.findings:
        lanes = Counter(LANE_WORDS.get(f["lane"], "unknown") for f in data.findings)
        lines.append(
            f"- {len(data.findings)} findings: "
            + ", ".join(
                f"{count} {lane}"
                for lane, count in sorted(lanes.items(), key=lambda kv: (-kv[1], kv[0].lower()))
            )
        )
        for finding in data.findings:
            lane = LANE_WORDS.get(finding["lane"], "unknown")
            lines.append(
                f"  • {_item_id(finding)} {_finding_line(finding)} ({lane}, {_state(finding)})"
            )
        attention.append("findings")
    else:
        lines.append("- No findings this week.")
    lines.append(f"- Open items in the queue: {data.open_items}")

    # Batch 415: the findings above are only this week's, so an older one dropped out of sight
    # with nobody on it.
    lines += ["", "NOBODY IS ON THESE (besides this week's findings)"]
    if data.waiting:
        lines += [f"  • {_waiting_line(item)}" for item in data.waiting]
        if any(item["first_seen_utc"] < data.week_start for item in data.waiting):
            attention.append("points nobody is on")
    else:
        lines.append("- None.")

    lines += ["", "CHANGES SHIPPED (Mark sees each on What's changed)"]
    if data.changes:
        for change in data.changes:
            lines.append(f"  • {_change_line(change)}")
        if any(change["state"] == "undone" for change in data.changes):
            attention.append("changes undone")
    else:
        lines.append("- None this week.")

    lines += ["", "ALERTS"]
    if data.alerts:
        for kind, count in sorted(data.alerts.items()):
            lines.append(f"- {kind}: {count}")
        attention.append("alerts")
    else:
        lines.append("- None.")

    points = data.mark_points
    lines += [
        "",
        "MARK'S POINTS",
        f"- Written corrections: {points['correction']}; pass-ons: {points['pass_on']}; "
        f"disputes: {points['dispute']}",
        f"- Direct suggestions: {points['suggestion']}",
    ]

    lines += ["", "JOBS", f"- {sum(data.runs.values())} runs across {len(data.runs)} jobs."]
    for name in sorted(set(data.runs) | EXPECTED_JOBS):
        if name not in data.unhealthy:
            lines.append(f"- {name}: {data.runs[name]} runs")
    missing = sorted(name for name in EXPECTED_JOBS if not data.runs[name])
    if missing:
        lines.append("- No runs recorded: " + ", ".join(missing))
        attention.append("missing jobs")
    if data.unhealthy:
        for job, statuses in sorted(data.unhealthy.items()):
            detail = ", ".join(f"{count} {status}" for status, count in sorted(statuses.items()))
            lines.append(f"- {job}: {detail} of {data.runs[job]}")
        attention.append("jobs")
    else:
        lines.append("- None failed or degraded.")

    lines += ["", "BACKUPS"]
    backup = data.latest.get("backup")
    if backup is None:
        lines.append("- Nightly backup: no run recorded.")
        attention.append("backup")
    else:
        lines.append(f"- Nightly backup: {backup.status} at {_when(backup.started_at_utc)}.")
        if data.week_end - backup.started_at_utc > MAX_AGE["backup"]:
            lines.append("- Nightly backup overdue.")
            attention.append("backup")
        elif backup.status != "succeeded":
            attention.append("backup")
    drill = data.latest.get("backup-drill")
    if drill is not None:
        lines.append(f"- Daily proof check: {drill.status} at {_when(drill.started_at_utc)}.")
    else:
        lines.append("- Daily proof check: no run recorded.")
    if drill is not None and data.week_end - drill.started_at_utc > MAX_AGE["backup-drill"]:
        lines.append("- Daily proof check overdue.")
        attention.append("overdue proof check")
    proof_age = _count(drill.counters, "proof_age_seconds") if drill else None
    if (
        drill is not None
        and (proof_time := _count(drill.counters, "proof_started_epoch")) is not None
    ):
        proof_age = int(data.week_end.replace(tzinfo=UTC).timestamp()) - proof_time
    elif proof_age is not None and drill is not None:
        proof_age += max(0, int((data.week_end - drill.started_at_utc).total_seconds()))
    if (
        drill is None
        or drill.status != "succeeded"
        or proof_age is None
        or proof_age > 8 * 86400
        or proof_age < 0
    ):
        lines.append("- Offsite restore proof: not confirmed this week.")
        attention.append("restore proof")
    else:
        carried = drill.counters.get("carried_forward")
        lines.append(
            f"- Offsite restore proof: {proof_age // 86400} days old (limit 8)"
            + (", relied on while GitHub could not be read." if carried else ".")
        )

    lines += ["", "DATABASE"]
    egress = data.latest.get("egress-budget")
    if egress is not None:
        size = _count(egress.counters, "all_databases_bytes")
        month = _count(egress.counters, "egress_bytes_month")
        if size is not None:
            lines.append(f"- Storage: {size / 1e6:.0f} MB of {STORAGE_BUDGET_MB} MB.")
        if month is not None:
            lines.append(f"- Egress this month: {month / 1e9:.2f} GB of {EGRESS_BUDGET_GB} GB.")
        if (_count(egress.counters, "storage_stage_ordinal") or 0) or (
            _count(egress.counters, "alert_stage_ordinal") or 0
        ):
            attention.append("database limits")
    else:
        lines.append("- No measurement recorded.")
        attention.append("database limits")

    rail = data.latest.get("intervals-rail")
    login = _count(rail.counters, "last_login_epoch") if rail else None
    lines += ["", "ZWIFT DELIVERY"]
    if login:
        days_since = (
            data.week_end.replace(tzinfo=UTC) - datetime.fromtimestamp(login, tz=UTC)
        ).days
        left = INTERVALS_DORMANT_AFTER_DAYS - days_since
        lines.append(
            f"- Mark last signed in to intervals.icu {days_since} days ago; "
            f"its free account pauses in {left} days unless he signs in."
        )
        if left <= 14:
            attention.append("intervals.icu")
    else:
        lines.append("- No intervals.icu reading this week.")
        attention.append("intervals.icu")

    lines += [
        "",
        "FAILED CI IN PRODUCTION",
        f"- Main CI attempts checked this week: {data.ci.checked}.",
    ]
    for incident in data.ci.incidents:
        lines.append(
            f"- {incident.sha[:12]} reached {', '.join(incident.hosts)}. Failed CI: "
            f"https://github.com/{REPOSITORY}/actions/runs/{incident.run}/attempts/{incident.attempt}"
        )
    if data.ci.incomplete:
        lines.append(
            "- Incomplete GitHub evidence. Check main CI and production deployment histories."
        )
    elif not data.ci.incidents:
        lines.append("- No failed main CI deployments found.")
    if data.ci.incomplete or data.ci.incidents:
        attention.append("production CI")
    lines += ["", f"Job report: {JOB_REPORT_URL}"]
    if attention:
        things = "thing" if len(attention) == 1 else "things"
        subject = f"[Garmin Coach] Weekly digest: {len(attention)} {things} to look at"
    else:
        subject = "[Garmin Coach] Weekly digest: all clear"
    return subject, "\n".join(lines)
