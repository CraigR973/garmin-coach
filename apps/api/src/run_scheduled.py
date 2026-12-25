"""Run a single scheduled job once and exit.

This is the entry point for an *external* scheduler (Railway Cron, GitHub
Actions, cron-job.org, or a manual ``railway run``) when the in-process
APScheduler cannot be relied on — e.g. the web container is not continuously
running, so wall-clock and interval jobs do not fire reliably (see
``docs/runbooks/scheduled-jobs-cron.md``).

Each job name maps to the same coroutine the in-process scheduler runs. The
shared typed result is persisted to ``job_runs``; degraded/failed runs exit 1 so
the external scheduler can alert from process state as well as logs.

Usage:
    python -m src.run_scheduled <job>

Jobs:
    hive-poll       poll Hive indoor temperature
    wake-check      poll Garmin sleep; fire the morning verdict once wake is stable
    morning-sync    weather + Garmin daily sync + morning analysis (wake backstop)
    activity-poll   poll Garmin for new activities + post-workout analysis
    baseline-refresh  recompute every active profile's metric baselines
    autopush        push approved workout proposals due soon
    intervals-rail  read the intervals.icu account: do rides still reach Zwift?
    weekly-review   generate the ending week's review and deliver it to coach chat
    longitudinal-analysis  collect/submit the monthly whole-history analyst run
    trend-narratives  write current month and season trend summaries
    coach-memory    after a day with chat, propose what the coach should remember
    state-change    notice one meaningful state transition and deliver it to coach chat
    evening-nudge   send the evening sleep-protocol nudge
    evening-alerts  bedtime thermal + source-freshness alerts
    backup          database backup
    backup-drill    verify the off-platform weekly restore proof is fresh
    egress-budget   flush the response-byte counter and stage a Supabase egress alert
    ledger-freshness  report any job whose newest job_runs row is overdue
    timeseries-retention  purge per-second samples older than the window (dry-run by default)
    job-runs-retention  keep 30 days of job_runs, and each job's newest run
    improvement-items-retention  wipe the words of loop items closed over 90 days ago
    weekly-ops-digest  email Craig the week's ops digest
    whats-changed-morning  tell Mark what What's changed's quiet hours held overnight
"""

from __future__ import annotations

import argparse
import asyncio

from src.config import settings
from src.logging_config import configure_logging
from src.observability import init_sentry
from src.scheduler import (
    run_activity_timeseries_retention,
    run_backup_restore_drill,
    run_conversation_learning,
    run_egress_budget_check,
    run_evening_monitoring_alerts,
    run_evening_sleep_nudge,
    run_fan_control,
    run_garmin_activity_poll,
    run_hive_temperature_poll,
    run_improvement_items_retention,
    run_job_runs_retention,
    run_live_ride_check,
    run_longitudinal_analysis,
    run_metric_baseline_refresh,
    run_morning_weather_sync,
    run_scheduled_backup,
    run_state_change_coach,
    run_trend_narratives,
    run_wake_check,
    run_weekly_ops_digest,
    run_weekly_review_delivery,
    run_whats_changed_morning,
    run_workout_autopush,
    run_zwift_rail_check,
)
from src.services.job_ledger_freshness import run_ledger_freshness_check
from src.services.job_runs import JobOperation, JobResult, run_tracked_job

JOBS: dict[str, JobOperation] = {
    "hive-poll": run_hive_temperature_poll,
    "wake-check": run_wake_check,
    "morning-sync": run_morning_weather_sync,
    "activity-poll": run_garmin_activity_poll,
    "baseline-refresh": run_metric_baseline_refresh,
    "autopush": run_workout_autopush,
    "intervals-rail": run_zwift_rail_check,
    "live-ride-check": run_live_ride_check,
    "weekly-review": run_weekly_review_delivery,
    "longitudinal-analysis": run_longitudinal_analysis,
    "trend-narratives": run_trend_narratives,
    "coach-memory": run_conversation_learning,
    "state-change": run_state_change_coach,
    "evening-nudge": run_evening_sleep_nudge,
    "evening-alerts": run_evening_monitoring_alerts,
    "fan-control": run_fan_control,
    "backup": run_scheduled_backup,
    "backup-drill": run_backup_restore_drill,
    "egress-budget": run_egress_budget_check,
    "timeseries-retention": run_activity_timeseries_retention,
    # Batch 387 — keeps 30 days and each job's newest run; the rows are archived.
    "job-runs-retention": run_job_runs_retention,
    # Batch 390 — wipes the words of loop items closed more than 90 days ago.
    "improvement-items-retention": run_improvement_items_retention,
    # Batch 391.5 — the weekly ops digest to Craig.
    "weekly-ops-digest": run_weekly_ops_digest,
    "whats-changed-morning": run_whats_changed_morning,
    # Batch 242.5: deliberately absent from ``create_scheduler`` — a watchdog
    # that rides the scheduler it watches goes down with it. External runner
    # only (Railway cron or a manual ``railway run``).
    "ledger-freshness": run_ledger_freshness_check,
}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run a single scheduled job once and exit.")
    parser.add_argument("job", choices=sorted(JOBS), help="The scheduled job to run once")
    return parser


async def _run(job: str) -> JobResult:
    return await run_tracked_job(job, JOBS[job])


def main() -> None:
    # The API gets Sentry from ``src.main``; this entrypoint never imports it, so
    # without this line every externally-run job — the Railway ``weekly-review``
    # cron, any manual ``railway run``, and Batch 242.5's external-only
    # ``ledger-freshness`` watchdog — reports to nobody. Verified in the deployed
    # image on 2026-09-12.
    # Batch 291: and without the API's logging setup structlog prints to stdout
    # and never reaches the standard logging that Sentry listens to, so every
    # error a job logged here (the watchdog, the weekly review's admin alerts)
    # still reported to nobody, with Sentry initialised. Found 4 Oct 2026.
    configure_logging(settings.log_level)
    init_sentry()
    args = _build_parser().parse_args()
    result = asyncio.run(_run(args.job))
    if result.exit_code:
        raise SystemExit(result.exit_code)


if __name__ == "__main__":
    main()
