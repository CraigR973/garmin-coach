"""Gate pnpm audit results with reviewed advisory exceptions."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class ReviewedAdvisory:
    severity: str
    reason: str


#: Batch 401 (Decision #522): empty since the move to React Router 7.18.6, which fixes the last
#: four (GHSA-wrjc-x8rr-h8h6, GHSA-337j-9hxr-rhxg, GHSA-x8j4-g9rr-8j87, GHSA-7m2v-44vx-v55w).
#: Add an entry only for an advisory reviewed and approved as not applicable, with its reason.
REVIEWED_ADVISORIES: dict[str, ReviewedAdvisory] = {}

FAIL_SEVERITIES = {"high", "critical"}


def _run_pnpm_audit() -> dict[str, object]:
    proc = subprocess.run(
        ["pnpm", "audit", "--prod", "--json"],
        check=False,
        capture_output=True,
        text=True,
    )
    output = proc.stdout.strip()
    if not output:
        if proc.returncode == 0:
            return {"advisories": {}}
        raise SystemExit(proc.stderr.strip() or "pnpm audit produced no JSON output")
    try:
        return json.loads(output)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"pnpm audit produced invalid JSON: {exc}") from exc


def main() -> None:
    audit = _run_pnpm_audit()
    advisories = audit.get("advisories", {})
    if not isinstance(advisories, dict):
        raise SystemExit("pnpm audit JSON did not contain an advisories object")

    failures: list[str] = []
    reviewed: list[str] = []
    for advisory in advisories.values():
        if not isinstance(advisory, dict):
            continue
        ghsa = str(advisory.get("github_advisory_id") or advisory.get("id"))
        severity = str(advisory.get("severity", "")).lower()
        title = str(advisory.get("title", "untitled advisory"))
        exception = REVIEWED_ADVISORIES.get(ghsa)
        if exception and severity == exception.severity:
            reviewed.append(f"{ghsa} ({severity}): {title} -- {exception.reason}")
            continue
        if severity in FAIL_SEVERITIES or exception is None:
            failures.append(f"{ghsa} ({severity}): {title}")

    for line in reviewed:
        print(f"reviewed JS advisory exception: {line}")

    if failures:
        for line in failures:
            print(f"unreviewed JS advisory: {line}", file=sys.stderr)
        raise SystemExit(1)

    print("JS dependency audit passed")


if __name__ == "__main__":
    main()
