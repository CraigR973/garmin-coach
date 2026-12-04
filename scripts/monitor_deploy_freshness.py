#!/usr/bin/env python3
"""Poll production health paths until both serve the expected Git SHA.

Designed for a post-merge GitHub Actions job. A stale or unreachable endpoint
after the bounded timeout exits 1, making the workflow itself the operator
alert for a dropped Railway/Vercel deployment webhook.

Batch 400: a path serving a newer commit that contains the expected one is live
too. 29 of the 30 failed runs before 2 Dec 2026 were exactly that: a second push
landed inside the 15 minutes and both hosts were already serving it. GitHub's
compare API answers the question (:func:`github_contains`); an older, unrelated
or unknowable commit still waits and then fails, naming which.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class HealthObservation:
    name: str
    url: str
    sha: str | None
    error: str | None = None


FetchHealth = Callable[[str, str, float], HealthObservation]
#: Does the served commit (second) contain the expected one (first)? None when unknown.
Contains = Callable[[str, str], bool | None]

_COMMIT = re.compile(r"[0-9a-f]{40}")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
#: ``compare/{expected}...{served}``: "ahead" or "identical" exactly when ``served``
#: contains ``expected``; "behind" or "diverged" when it does not.
_CONTAINS = {"ahead": True, "identical": True, "behind": False, "diverged": False}


def fetch_health(
    name: str, url: str, request_timeout_seconds: float
) -> HealthObservation:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "garmin-coach-deploy-monitor/1",
        },
    )
    try:
        with urllib.request.urlopen(
            request, timeout=request_timeout_seconds
        ) as response:
            body = json.loads(response.read())
            if response.status != 200:
                return HealthObservation(name, url, None, f"HTTP {response.status}")
            if body.get("status") != "ok":
                return HealthObservation(
                    name, url, None, f"status={body.get('status')!r}"
                )
            sha = body.get("sha")
            if not isinstance(sha, str) or not sha:
                return HealthObservation(name, url, None, "missing sha")
            return HealthObservation(name, url, sha)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return HealthObservation(name, url, None, f"{type(exc).__name__}: {exc}")


def github_contains(
    repository: str, token: str | None, request_timeout_seconds: float
) -> Contains:
    """Ask GitHub whether a served commit contains the expected one (Batch 400).

    Each pair GitHub answers is asked once. A failed or odd answer is unknown (None)
    and is asked again on the next poll. A served value that is not a full lowercase
    commit hash is never sent. The token is sent in a header, never printed.
    """

    if not _REPOSITORY.fullmatch(repository):
        raise ValueError(f"repository must be owner/name, not {repository!r}")
    answers: dict[tuple[str, str], bool] = {}

    def contains(expected: str, served: str) -> bool | None:
        if not (_COMMIT.fullmatch(expected) and _COMMIT.fullmatch(served)):
            return None
        if (expected, served) in answers:
            return answers[(expected, served)]
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "garmin-coach-deploy-monitor/1",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repository}/compare/{expected}...{served}",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(
                request, timeout=request_timeout_seconds
            ) as response:
                body = json.loads(response.read())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            return None
        answer = _CONTAINS.get(body.get("status")) if isinstance(body, dict) else None
        if answer is not None:
            answers[(expected, served)] = answer
        return answer

    return contains


def _live(
    item: HealthObservation, expected_sha: str, contains: Contains | None
) -> bool:
    if item.sha == expected_sha:
        return True
    if item.sha is None or contains is None:
        return False
    return contains(expected_sha, item.sha) is True


def _describe(
    item: HealthObservation, expected_sha: str, contains: Contains | None
) -> str:
    if item.sha is None:
        return f"error={item.error}"
    if item.sha == expected_sha or contains is None:
        return f"sha={item.sha}"
    answer = contains(expected_sha, item.sha)
    if answer is True:
        return f"sha={item.sha} (newer, contains the expected commit)"
    if answer is False:
        return f"sha={item.sha} (does not contain the expected commit)"
    return f"sha={item.sha} (could not tell whether it contains the expected commit)"


def poll_until_fresh(
    expected_sha: str,
    endpoints: Sequence[tuple[str, str]],
    *,
    timeout_seconds: float,
    interval_seconds: float,
    request_timeout_seconds: float = 10,
    fetch: FetchHealth = fetch_health,
    contains: Contains | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[bool, list[HealthObservation]]:
    """Return once every endpoint serves the expected commit, or a newer one that
    contains it (when ``contains`` can tell), or after the bounded deadline."""

    deadline = monotonic() + timeout_seconds
    latest: list[HealthObservation] = []
    while True:
        latest = [fetch(name, url, request_timeout_seconds) for name, url in endpoints]
        if all(_live(item, expected_sha, contains) for item in latest):
            return True, latest
        remaining = deadline - monotonic()
        if remaining <= 0:
            return False, latest
        sleep(min(interval_seconds, remaining))


def _parse_endpoint(value: str) -> tuple[str, str]:
    name, separator, url = value.partition("=")
    if not separator or not name or not url.startswith(("https://", "http://")):
        raise argparse.ArgumentTypeError(
            "endpoint must be NAME=https://host/api/v1/health"
        )
    return name, url


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fail unless every production health path reaches an expected Git SHA."
    )
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument(
        "--repository",
        help="owner/name, to ask GitHub whether a newer commit contains the expected one "
        "(default: $GITHUB_REPOSITORY; without either, only the exact commit counts)",
    )
    parser.add_argument(
        "--endpoint",
        action="append",
        required=True,
        type=_parse_endpoint,
        help="Repeatable NAME=URL health endpoint",
    )
    parser.add_argument("--timeout-seconds", type=float, default=900)
    parser.add_argument("--interval-seconds", type=float, default=15)
    parser.add_argument("--request-timeout-seconds", type=float, default=10)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.timeout_seconds < 0 or args.interval_seconds <= 0:
        _build_parser().error("timeout must be >= 0 and interval must be > 0")

    repository = args.repository or os.environ.get("GITHUB_REPOSITORY") or ""
    contains: Contains | None = None
    if repository:
        try:
            contains = github_contains(
                repository,
                os.environ.get("GITHUB_TOKEN") or None,
                args.request_timeout_seconds,
            )
        except ValueError as exc:
            _build_parser().error(str(exc))

    print(
        f"[deploy-freshness] expected={args.expected_sha} "
        f"timeout={args.timeout_seconds:g}s"
    )
    fresh, observations = poll_until_fresh(
        args.expected_sha,
        args.endpoint,
        timeout_seconds=args.timeout_seconds,
        interval_seconds=args.interval_seconds,
        request_timeout_seconds=args.request_timeout_seconds,
        contains=contains,
    )
    for item in observations:
        detail = _describe(item, args.expected_sha, contains)
        print(f"[deploy-freshness] {item.name}: {detail} ({item.url})")
    if fresh:
        if all(item.sha == args.expected_sha for item in observations):
            print(
                "[deploy-freshness] PASS: both production paths serve the expected SHA"
            )
        else:
            print(
                "[deploy-freshness] PASS: both production paths serve the expected commit "
                "or a newer one that contains it"
            )
        return 0

    message = (
        f"Production did not reach expected SHA {args.expected_sha} within "
        f"{args.timeout_seconds:g}s"
    )
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::error title=Stale production deployment::{message}")
    print(f"[deploy-freshness] FAIL: {message}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
