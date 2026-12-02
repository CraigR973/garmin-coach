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


REVIEWED_ADVISORIES: dict[str, ReviewedAdvisory] = {
    "GHSA-wrjc-x8rr-h8h6": ReviewedAdvisory(
        severity="moderate",
        reason=(
            "React Router 6 open-redirect bypass. This app uses client-side "
            "declarative routing and same-origin-normalized navigation targets; "
            "React Router 7 migration is tracked separately."
        ),
    ),
    "GHSA-337j-9hxr-rhxg": ReviewedAdvisory(
        severity="moderate",
        reason=(
            "React Router SSR hydration constructor injection. Not applicable to "
            "this Vite client-only declarative-mode app."
        ),
    ),
    "GHSA-x8j4-g9rr-8j87": ReviewedAdvisory(
        severity="high",
        reason=(
            "React Router 6 polynomial-time ReDoS in matchPath/matchRoutes trailing-slash "
            "handling; fixed only in 7.18.3 and 8.3.1, and 6.30.6, the last 6.x, is "
            "affected. This app matches routes only in the browser, on the path of the "
            "page the user opened, so a crafted link can at most stall that user's own "
            "tab; nothing matches routes on a server. Approved by Craig, 2 Dec 2026; "
            "revisit with the React Router 7 move."
        ),
    ),
    "GHSA-7m2v-44vx-v55w": ReviewedAdvisory(
        severity="moderate",
        reason=(
            "React Router 6 open redirect via a tab character in redirect() paths; fixed "
            "only in 7.18.3 and 8.3.1. This app never calls redirect(): it has no "
            "data-router loaders or actions and navigates with <Navigate> and navigate() "
            "to its own paths. Approved by Craig, 2 Dec 2026; revisit with the React "
            "Router 7 move."
        ),
    ),
}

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
