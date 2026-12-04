from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from unittest.mock import patch


def _load_module():
    path = Path(__file__).resolve().parents[3] / "scripts" / "monitor_deploy_freshness.py"
    spec = importlib.util.spec_from_file_location("monitor_deploy_freshness", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["monitor_deploy_freshness"] = module
    spec.loader.exec_module(module)
    return module


monitor = _load_module()


class _Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def monotonic(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds


def test_monitor_retries_stale_path_until_both_match() -> None:
    clock = _Clock()
    seen = {"railway": 0, "vercel": 0}

    def fetch(name: str, url: str, timeout: float):
        seen[name] += 1
        sha = "old" if name == "vercel" and seen[name] == 1 else "expected"
        return monitor.HealthObservation(name, url, sha)

    fresh, observations = monitor.poll_until_fresh(
        "expected",
        [("railway", "https://railway/health"), ("vercel", "https://vercel/health")],
        timeout_seconds=30,
        interval_seconds=5,
        fetch=fetch,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )

    assert fresh is True
    assert {item.sha for item in observations} == {"expected"}
    assert seen == {"railway": 2, "vercel": 2}


def test_simulated_stale_sha_emits_alert_and_exits_nonzero(monkeypatch, capsys) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    stale = [
        monitor.HealthObservation("railway", "https://railway/health", "old"),
        monitor.HealthObservation("vercel", "https://vercel/health", "old"),
    ]
    with patch.object(monitor, "poll_until_fresh", return_value=(False, stale)):
        exit_code = monitor.main(
            [
                "--expected-sha",
                "expected",
                "--endpoint",
                "railway=https://railway/health",
                "--endpoint",
                "vercel=https://vercel/health",
                "--timeout-seconds",
                "0",
            ]
        )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "::error title=Stale production deployment::" in captured.out
    assert "expected SHA expected" in captured.err


# -- Batch 400: a newer deploy that contains the commit is live, not stale -----------------

import json  # noqa: E402
import urllib.error  # noqa: E402

import pytest  # noqa: E402

EXPECTED = "a" * 40
NEWER = "b" * 40
OLDER = "c" * 40
PATHS = [("railway", "https://railway/health"), ("vercel", "https://vercel/health")]
WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "deploy-freshness.yml"


def _serving(**served: str):
    def fetch(name: str, url: str, timeout: float):
        return monitor.HealthObservation(name, url, served[name])

    return fetch


def test_a_newer_commit_that_contains_the_expected_one_passes_at_once() -> None:
    """29 of the 30 failed runs before 2 Dec 2026 were this: a second push inside the 15
    minutes, already live on both hosts, with the expected commit in it."""

    clock = _Clock()
    asked: list[tuple[str, str]] = []

    def contains(expected: str, served: str) -> bool:
        asked.append((expected, served))
        return served == NEWER

    fresh, observations = monitor.poll_until_fresh(
        EXPECTED,
        PATHS,
        timeout_seconds=900,
        interval_seconds=15,
        fetch=_serving(railway=NEWER, vercel=EXPECTED),
        contains=contains,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert fresh is True
    assert clock.value == 0
    assert asked == [(EXPECTED, NEWER)]
    assert [item.sha for item in observations] == [NEWER, EXPECTED]


def test_a_path_still_behind_is_waited_for() -> None:
    clock = _Clock()
    polls = {"vercel": 0}

    def fetch(name: str, url: str, timeout: float):
        if name == "railway":
            return monitor.HealthObservation(name, url, NEWER)
        polls["vercel"] += 1
        return monitor.HealthObservation(name, url, OLDER if polls["vercel"] == 1 else EXPECTED)

    fresh, _ = monitor.poll_until_fresh(
        EXPECTED,
        PATHS,
        timeout_seconds=60,
        interval_seconds=15,
        fetch=fetch,
        contains=lambda expected, served: served == NEWER,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert fresh is True
    assert polls["vercel"] == 2


@pytest.mark.parametrize("answer", [False, None])
def test_an_older_unrelated_or_unknowable_commit_still_fails(answer: bool | None) -> None:
    """A stuck production (the dropped-webhook incident) must still fail after the deadline."""

    clock = _Clock()
    fresh, _ = monitor.poll_until_fresh(
        EXPECTED,
        PATHS,
        timeout_seconds=30,
        interval_seconds=15,
        fetch=_serving(railway=OLDER, vercel=OLDER),
        contains=lambda expected, served: answer,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert fresh is False
    assert clock.value == 30


def test_with_no_way_to_ask_only_the_expected_commit_counts() -> None:
    clock = _Clock()
    fresh, _ = monitor.poll_until_fresh(
        EXPECTED,
        PATHS,
        timeout_seconds=15,
        interval_seconds=15,
        fetch=_serving(railway=NEWER, vercel=NEWER),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert fresh is False


class _Response:
    def __init__(self, body: object) -> None:
        self.status = 200
        self._body = json.dumps(body).encode()

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


@pytest.mark.parametrize(
    "status, answer",
    [("ahead", True), ("identical", True), ("behind", False), ("diverged", False), ("odd", None)],
)
def test_github_says_whether_the_served_commit_contains_the_expected_one(
    status: str, answer: bool | None
) -> None:
    seen: list[object] = []

    def urlopen(request, timeout: float):
        seen.append(request)
        return _Response({"status": status})

    with patch.object(monitor.urllib.request, "urlopen", urlopen):
        contains = monitor.github_contains("owner/repo", "secret-token", 10)
        assert contains(EXPECTED, NEWER) is answer
    request = seen[0]
    assert request.full_url == (
        f"https://api.github.com/repos/owner/repo/compare/{EXPECTED}...{NEWER}"
    )
    assert request.get_header("Authorization") == "Bearer secret-token"


def test_github_is_asked_once_for_each_commit_it_answers() -> None:
    calls: list[int] = []

    def urlopen(request, timeout: float):
        calls.append(1)
        return _Response({"status": "ahead"})

    with patch.object(monitor.urllib.request, "urlopen", urlopen):
        contains = monitor.github_contains("owner/repo", None, 10)
        assert contains(EXPECTED, NEWER) is True
        assert contains(EXPECTED, NEWER) is True
    assert calls == [1]


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.HTTPError("https://api.github.com", 403, "rate limited", {}, None),  # type: ignore[arg-type]
        urllib.error.URLError("offline"),
        TimeoutError("slow"),
    ],
)
def test_a_failed_question_is_unknown_and_asked_again(failure: Exception) -> None:
    calls: list[int] = []

    def urlopen(request, timeout: float):
        calls.append(1)
        raise failure

    with patch.object(monitor.urllib.request, "urlopen", urlopen):
        contains = monitor.github_contains("owner/repo", None, 10)
        assert contains(EXPECTED, NEWER) is None
        assert contains(EXPECTED, NEWER) is None
    assert calls == [1, 1]


@pytest.mark.parametrize("served", ["unknown", "B" * 40, "b" * 39, "--upload-pack=x", ""])
def test_a_served_value_that_is_not_a_commit_is_never_sent(served: str) -> None:
    def urlopen(request, timeout: float):
        raise AssertionError("GitHub was asked")

    with patch.object(monitor.urllib.request, "urlopen", urlopen):
        assert monitor.github_contains("owner/repo", None, 10)(EXPECTED, served) is None


@pytest.mark.parametrize("repository", ["", "owner", "owner/repo/extra", "owner/re po"])
def test_a_repository_that_is_not_owner_and_name_is_refused(repository: str) -> None:
    with pytest.raises(ValueError):
        monitor.github_contains(repository, None, 10)


def _main(*extra: str) -> int:
    return monitor.main(
        [
            "--expected-sha",
            EXPECTED,
            "--endpoint",
            "railway=https://railway/health",
            "--endpoint",
            "vercel=https://vercel/health",
            *extra,
        ]
    )


def test_main_passes_a_newer_deploy_and_says_so(monkeypatch, capsys) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "secret-token")
    served = [
        monitor.HealthObservation("railway", "https://railway/health", NEWER),
        monitor.HealthObservation("vercel", "https://vercel/health", EXPECTED),
    ]

    def contains(expected: str, sha: str) -> bool:
        return sha == NEWER

    with (
        patch.object(monitor, "github_contains", return_value=contains) as built,
        patch.object(monitor, "poll_until_fresh", return_value=(True, served)) as poll,
    ):
        exit_code = _main("--repository", "owner/repo")

    captured = capsys.readouterr()
    assert exit_code == 0
    built.assert_called_once_with("owner/repo", "secret-token", 10.0)
    assert poll.call_args.kwargs["contains"] is contains
    assert f"railway: sha={NEWER} (newer, contains the expected commit)" in captured.out
    assert "or a newer one that contains it" in captured.out
    assert "secret-token" not in captured.out + captured.err


@pytest.mark.parametrize(
    "answer, words",
    [
        (False, "does not contain the expected commit"),
        (None, "could not tell whether it contains the expected commit"),
    ],
)
def test_main_names_why_a_commit_did_not_count(
    answer: bool | None, words: str, monkeypatch, capsys
) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    served = [
        monitor.HealthObservation("railway", "https://railway/health", OLDER),
        monitor.HealthObservation("vercel", "https://vercel/health", EXPECTED),
    ]
    with (
        patch.object(monitor, "github_contains", return_value=lambda expected, sha: answer),
        patch.object(monitor, "poll_until_fresh", return_value=(False, served)),
    ):
        exit_code = _main("--repository", "owner/repo")
    assert exit_code == 1
    assert f"railway: sha={OLDER} ({words})" in capsys.readouterr().out


def test_main_takes_the_repository_from_the_runner(monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/from-runner")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    served = [monitor.HealthObservation(name, url, EXPECTED) for name, url in PATHS]
    with (
        patch.object(monitor, "github_contains", return_value=lambda e, s: None) as built,
        patch.object(monitor, "poll_until_fresh", return_value=(True, served)),
    ):
        assert _main() == 0
    built.assert_called_once_with("owner/from-runner", None, 10.0)


def test_main_without_a_repository_checks_the_exact_commit_only(monkeypatch) -> None:
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    served = [monitor.HealthObservation(name, url, EXPECTED) for name, url in PATHS]
    with patch.object(monitor, "poll_until_fresh", return_value=(True, served)) as poll:
        assert _main() == 0
    assert poll.call_args.kwargs["contains"] is None


def test_the_workflow_hands_the_check_its_repository_and_read_only_token() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "GITHUB_TOKEN: ${{ github.token }}" in text
    assert '--repository "${{ github.repository }}"' in text
    assert "contents: read" in text
    assert "write" not in text.split("permissions:", 1)[1].split("jobs:", 1)[0]
