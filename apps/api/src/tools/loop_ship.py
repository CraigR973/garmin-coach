"""The self-improving loop's ship lane: what a loop fix must pass to merge (Batch 393).

G14 stage 5, Decision #529. A scheduled Claude run (``docs/agent-commands/loop-fix.md``)
writes a failing test and the fix for one queue item and pushes a ``claude/loop-<item>``
branch. It cannot open or merge a pull request, and ``main`` takes changes only through
one (a GitHub ruleset, Craig's step). The ``Loop ship lane`` workflow runs this module
from ``main``, so a branch can never change the rules it is judged by:

- ``gate``: CI passed on the push; the head commit's message is the pull request (390.6's
  template, quoting nothing, no figures, a ``Loop-Item`` trailer naming the item); the diff
  stays inside the lane (``lane_problems``); the new tests fail on ``main`` (``prove``).
- ``preflight``: the item may ship (``item_problems``); the brakes allow it
  (``brake_problems``); production is up, and what it already reports is the baseline.
- ``watch``: six hours of production after the deploy. A problem that was not in the
  baseline, seen twice running, means revert; another commit landing on ``main``
  (beyond the docs) means the watch can no longer tell whose problem it is.
- ``move`` and ``alert``: each outcome reaches the queue (and, through the app, Mark
  and Craig), with the item's proposal kept whole. When an item goes back for another
  try, ``move`` names its branch for the workflow to delete (``branch_to_clear``).

Standard library only (the figures check in ``gate`` imports the app lazily), so the
jobs that hold the queue's token install nothing. Every command reports through
``$GITHUB_OUTPUT`` and exits 0 unless something broke; the outcome is in its outputs.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time as clock
import urllib.request
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any, Final
from zoneinfo import ZoneInfo

from src.tools import loop_pr_body

REPO_ROOT: Final = Path(__file__).resolve().parents[4]

EXIT_PASS: Final = 0
EXIT_REFUSED: Final = 1
EXIT_REVERT: Final = 3
EXIT_NOT_ATTRIBUTABLE: Final = 4

# -- The lane (Decision #529: its first version) -------------------------------------------

SOURCE_ROOT: Final = "apps/api/src/"
TESTS_ROOT: Final = "apps/api/tests/"
SOURCE_FILES_MAX: Final = 4
SOURCE_LINES_MAX: Final = 120
TEST_LINES_MAX: Final = 400

#: Never in the lane, even under ``apps/api/src``. First match wins; the reason is a code.
OUT_OF_LANE: Final[tuple[tuple[str, str], ...]] = (
    # The loop itself and what Craig and Mark are told: the lane never changes its own rules.
    ("apps/api/src/tools/loop_*", "loop"),
    ("apps/api/src/*suggestion*", "loop"),
    ("apps/api/src/routers/feedback.py", "loop"),
    ("apps/api/src/services/brief_chat.py", "loop"),
    ("apps/api/src/routers/ops.py", "loop"),
    ("apps/api/src/routers/changes.py", "loop"),
    ("apps/api/src/services/improvement_items.py", "loop"),
    ("apps/api/src/services/whats_changed.py", "loop"),
    ("apps/api/src/services/weekly_digest.py", "loop"),
    ("apps/api/src/services/admin_alerts.py", "loop"),
    ("apps/api/src/services/operator_email.py", "loop"),
    ("apps/api/src/services/push_notification_service.py", "loop"),
    # Schema, settings, schedules and access: each needs Craig.
    ("apps/api/src/models/*", "schema"),
    ("apps/api/src/config.py", "settings"),
    ("apps/api/src/database.py", "settings"),
    ("apps/api/src/main.py", "settings"),
    ("apps/api/src/scheduler.py", "schedule"),
    ("apps/api/src/run_scheduled.py", "schedule"),
    ("apps/api/src/rate_limit.py", "access"),
    ("apps/api/src/*auth*", "access"),
    ("apps/api/src/*admin*", "access"),
    ("apps/api/src/*device*", "access"),
    # Anything that deletes data.
    ("apps/api/src/*backup*", "data"),
    ("apps/api/src/*retention*", "data"),
    ("apps/api/src/*purge*", "data"),
    ("apps/api/src/*delet*", "data"),
    # Coaching and health decisions: 394's evidence gate, and until then Craig.
    ("apps/api/src/services/symptom_*", "coaching"),
    ("apps/api/src/services/*verdict*", "coaching"),
    ("apps/api/src/services/graded_*", "coaching"),
    ("apps/api/src/services/todays_call.py", "coaching"),
    ("apps/api/src/services/coach_policy.py", "coaching"),
    ("apps/api/src/services/plan_*", "coaching"),
    ("apps/api/src/services/next_plan.py", "coaching"),
    ("apps/api/src/services/*progression*", "coaching"),
    ("apps/api/src/services/personal_baselines.py", "coaching"),
    ("apps/api/src/services/chronic_patterns.py", "coaching"),
    ("apps/api/src/services/recorded_disruptions.py", "coaching"),
    ("apps/api/src/services/medicines_check.py", "coaching"),
    ("apps/api/src/services/age_norms.py", "coaching"),
    ("apps/api/src/services/hrv_recalibration.py", "coaching"),
    ("apps/api/src/services/rem_interventions.py", "coaching"),
    ("apps/api/src/services/weekly_restructure.py", "coaching"),
    ("apps/api/src/services/sleep_projection.py", "coaching"),
    # The set-up every test shares.
    ("*conftest.py", "test_setup"),
)

#: Two words or more: a string a person reads (prompt text, the app's words, a message).
_PROSE: Final = re.compile(r"[A-Za-z]{2,}\s+[A-Za-z]{2,}")


@dataclass(frozen=True)
class FileChange:
    """One file the branch changes, with its text on ``main`` and on the branch."""

    path: str
    status: str
    added: int | None
    deleted: int | None
    old: str | None = None
    new: str | None = None


def prose_strings(source: str) -> Counter[str]:
    """Every string literal a person would read, docstrings aside (they never run)."""

    tree = ast.parse(source)
    documentation = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }
    return Counter(
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in documentation
        and _PROSE.search(node.value)
    )


def _prompt_version_lines(text: str | None) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if "PROMPT_VERSION" in line]


def _out_of_lane(path: str) -> str | None:
    for pattern, reason in OUT_OF_LANE:
        if fnmatch.fnmatchcase(path, pattern):
            return reason
    return None


PRESENTATION = "apps/api/src/presentation.json"


def presentation_operation(change: FileChange) -> str | None:
    """Only one canonical data edit, never executable web code or arbitrary copy."""
    if (
        change.path != PRESENTATION
        or change.status != "M"
        or change.added != 1
        or change.deleted != 1
    ):
        return None
    for label in ("Sleep score", "Garmin sleep score"):
        for bold in ("true", "false"):
            base = '{"sleepLabel":"' + label + '","emphasis":' + bold + "}\n"
            if change.old != base:
                continue
            if label == "Sleep score" and change.new == base.replace(
                "Sleep score", "Garmin sleep score"
            ):
                return "sleep_label"
            if bold == "false" and change.new == base.replace("false", "true"):
                return "sleep_emphasis"
    return None


def approval_problems(item: Mapping[str, Any], files: Sequence[FileChange]) -> list[str]:
    """Re-read the protected owner receipt from the app in the trusted preflight job."""
    presentation = [f for f in files if f.path == PRESENTATION]
    if not str(item.get("fingerprint", "")).startswith("point:"):
        return ["owner_required"] if presentation else []
    refs = item.get("sourceRefs") or {}
    if not refs.get("ownerApproval") or refs.get("route") != "fix_alone":
        return ["owner_required"]
    op = refs.get("operation")
    if (
        op in {"figure", "caution"}
        and not presentation
        and refs.get("area") in {"sleep", "morning", "activity", "weekly", "chat"}
    ):
        return []
    if (
        len(presentation) != 1
        or op not in {"sleep_label", "sleep_emphasis"}
        or presentation_operation(presentation[0]) != op
        or (presentation[0].old or "").strip() != refs.get("presentation")
        or any(f.path != PRESENTATION and not f.path.startswith(TESTS_ROOT) for f in files)
    ):
        return ["approval_mismatch"]
    return []


def lane_problems(files: Sequence[FileChange]) -> list[str]:
    """Every way the branch leaves the lane (empty means it stays inside)."""

    found: list[str] = []
    sources = [f for f in files if f.path.startswith(SOURCE_ROOT)]
    tests = [f for f in files if f.path.startswith(TESTS_ROOT)]
    for change in files:
        if presentation_operation(change):
            if len(sources) != 1:
                found.append("mixed_presentation")
            continue
        in_roots = change.path.startswith((SOURCE_ROOT, TESTS_ROOT))
        if not in_roots or not change.path.endswith(".py"):
            found.append(f"outside_lane:{change.path}")
            continue
        reason = _out_of_lane(change.path)
        if reason is not None:
            found.append(f"{reason}:{change.path}")
        if change.added is None or change.deleted is None:
            found.append(f"binary:{change.path}")
        if change.status == "D":
            found.append(f"deletes:{change.path}")
    if not any(t.status in {"A", "M"} for t in tests):
        found.append("no_test")
    if not sources:
        found.append("no_fix")
    if len(sources) > SOURCE_FILES_MAX:
        found.append("too_many_files")
    if sum((f.added or 0) + (f.deleted or 0) for f in sources) > SOURCE_LINES_MAX:
        found.append("too_large")
    if sum((f.added or 0) + (f.deleted or 0) for f in tests) > TEST_LINES_MAX:
        found.append("tests_too_large")
    for change in sources:
        if change.new is None or presentation_operation(change):
            continue
        if _prompt_version_lines(change.old) != _prompt_version_lines(change.new):
            found.append(f"prompt_version:{change.path}")
        try:
            before = prose_strings(change.old or "")
            after = prose_strings(change.new)
        except SyntaxError:
            found.append(f"unparseable:{change.path}")
            continue
        if before != after:
            found.append(f"words:{change.path}")
    return list(dict.fromkeys(found))


# -- The pull request, read from the head commit -------------------------------------------

TITLE_PREFIX: Final = "fix(loop): "
TITLE_MAX: Final = 72
_TRAILER: Final = re.compile(r"^Loop-Item:\s*([0-9a-f-]{36})\s*$", re.MULTILINE)
_ITEM_ID: Final = re.compile(r"^## Item\s*$\n(?:\s*<!--.*-->\s*$\n|\s*$\n)*\s*(\S+)", re.MULTILINE)
_GIT_TRAILER: Final = re.compile(r"^[A-Z][A-Za-z-]+: \S.*$")


@dataclass(frozen=True)
class PullRequest:
    title: str
    body: str
    item_id: str | None
    problems: tuple[str, ...]


def read_pull_request(message: str) -> PullRequest:
    """The pull request a loop commit carries: its subject is the title, the rest the body."""

    lines = message.replace("\r\n", "\n").strip("\n").split("\n")
    title = lines[0].strip()
    body = "\n".join(lines[1:]).strip("\n")
    found: list[str] = []
    if not title.startswith(TITLE_PREFIX) or len(title) <= len(TITLE_PREFIX):
        found.append("title_prefix")
    if len(title) > TITLE_MAX:
        found.append("title_too_long")
    if any(mark in title for mark in ('"', "“", "”", "`")):
        found.append("title_quote")
    found.extend(loop_pr_body.problems(body))
    trailers = _TRAILER.findall(body)
    item_id = trailers[0] if len(trailers) == 1 else None
    if item_id is None:
        found.append("trailer")
    else:
        named = _ITEM_ID.search(body)
        if named is None or named.group(1) != item_id:
            found.append("trailer_mismatch")
    return PullRequest(title, body, item_id, tuple(dict.fromkeys(found)))


def prose_without_trailers(title: str, body: str) -> str:
    """The title and body a person reads, without the closing git trailers.

    Only the last block of ``Key: value`` lines is dropped (``Loop-Item``,
    ``Co-Authored-By``), so a ``Note: …`` line in the text is still read.
    """

    lines = body.split("\n")
    end = len(lines)
    while end and (not lines[end - 1].strip() or _GIT_TRAILER.match(lines[end - 1].strip())):
        end -= 1
    return "\n".join([title, *lines[:end]])


def figures_problems(title: str, body: str) -> list[str]:
    """Figures in a public commit are refused, as the queue refuses them (Batch 396)."""

    from src.services.improvement_items import figures_in  # the app, installed in ``gate``

    return ["figures"] if figures_in(prose_without_trailers(title, body)) else []


# -- Git ------------------------------------------------------------------------------------


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def _show(repo: Path, ref: str, path: str) -> str | None:
    result = subprocess.run(
        ["git", "-C", str(repo), "show", f"{ref}:{path}"], capture_output=True, text=True
    )
    return result.stdout if result.returncode == 0 else None


def read_changes(repo: Path, base: str, head: str) -> list[FileChange]:
    """What the branch changes against ``base``, renames read as a delete and an add."""

    span = f"{base}...{head}"
    statuses: dict[str, str] = {}
    for line in git(repo, "diff", "--name-status", "--no-renames", span).splitlines():
        status, _, path = line.partition("\t")
        statuses[path] = status[:1]
    files: list[FileChange] = []
    for line in git(repo, "diff", "--numstat", "--no-renames", span).splitlines():
        added, deleted, path = line.split("\t", 2)
        status = statuses.get(path, "M")
        files.append(
            FileChange(
                path=path,
                status=status,
                added=None if added == "-" else int(added),
                deleted=None if deleted == "-" else int(deleted),
                old=None if status == "A" else _show(repo, base, path),
                new=None if status == "D" else _show(repo, head, path),
            )
        )
    return files


def up_to_date(repo: Path, base: str, head: str) -> bool:
    """Does the branch already hold ``main``'s head? Then its CI tested what will land."""

    result = subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", base, head])
    return result.returncode == 0


# -- Failing first --------------------------------------------------------------------------

Runner = Callable[[Sequence[str], Path, Mapping[str, str]], int]


def _run_pytest(command: Sequence[str], cwd: Path, env: Mapping[str, str]) -> int:
    proc = subprocess.run(list(command), cwd=cwd, env=dict(env), timeout=1500)
    return proc.returncode


def prove_failing_first(
    repo: Path, base: str, head: str, tests: Sequence[str], *, run: Runner = _run_pytest
) -> list[str]:
    """The branch's new tests, run against ``main``'s code, must fail (pytest exit 1).

    Exit 0 means they pass without the fix, so they prove nothing; any other code (a
    collection error, no tests) is not the failure the fix answers.
    """

    if not tests:
        return ["no_test"]
    work = Path(tempfile.mkdtemp(prefix="loop-prove-")) / "main"
    git(repo, "worktree", "add", "--detach", str(work), base)
    try:
        git(work, "checkout", head, "--", *tests)
        api = work / "apps" / "api"
        relative = [str(Path(test).relative_to("apps/api")) for test in tests]
        env = {**os.environ, "PYTHONPATH": str(api)}
        code = run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *relative], api, env)
    finally:
        git(repo, "worktree", "remove", "--force", str(work))
    if code == 1:
        return []
    return ["passes_on_main" if code == 0 else f"errors_on_main:{code}"]


# -- The brakes -----------------------------------------------------------------------------

LONDON: Final = ZoneInfo("Europe/London")
#: Merge only 11:30-20:00 London: after the morning (brief, nudge, the 11:00 sync), and
#: early enough that the six-hour watch ends before 02:00.
MERGE_WINDOW: Final = (time(11, 30), time(20, 0))
MERGES_PER_WEEK: Final = 3
WEEK: Final = timedelta(days=7)
#: Production down before the merge: never merge into it.
DOWN_PROBLEMS: Final = ("not_ready:", "jobs_unreadable:", "db_unreachable")


def loop_merges(log: str) -> list[datetime]:
    """When each loop fix merged, from ``git log --format=%cI%x00%B%x1e``."""

    merged: list[datetime] = []
    for record in log.split("\x1e"):
        stamp, _, message = record.strip("\n").partition("\x00")
        if stamp and _TRAILER.search(message):
            merged.append(datetime.fromisoformat(stamp).astimezone(UTC))
    return merged


def brake_problems(
    now: datetime, merges: Sequence[datetime], *, current: bool, baseline: Sequence[str]
) -> list[str]:
    found: list[str] = []
    local = now.astimezone(LONDON).time()
    if not MERGE_WINDOW[0] <= local < MERGE_WINDOW[1]:
        found.append("outside_window")
    if sum(1 for merged in merges if now - merged < WEEK) >= MERGES_PER_WEEK:
        found.append("weekly_cap")
    if not current:
        found.append("behind_main")
    if any(problem.startswith(DOWN_PROBLEMS) for problem in baseline):
        found.append("production_down")
    return found


# -- The item -------------------------------------------------------------------------------

#: Weekly findings are not owner approvals. Only exact catalogue changes may add words.
WORDING_KINDS: Final = frozenset({"app_words"})
#: Two failed attempts on one item go to Craig (393.3).
FAILURES_MAX: Final = 2
UNDONE_LOOKBACK: Final = timedelta(days=30)
#: Gate reasons that no retry can cure: the fix needs something outside the lane.
OUTSIDE_LANE_REASONS: Final = frozenset(
    {reason for _, reason in OUT_OF_LANE} | {"outside_lane", "prompt_version", "words"}
)
BRAKE_REASONS: Final = frozenset({"outside_window", "weekly_cap", "behind_main", "production_down"})


def _utc(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def failures(item: Mapping[str, Any]) -> int:
    """How many of the loop's attempts at this item failed (CI, the gate, a revert)."""

    proposal = item.get("proposal")
    raw = proposal.get("failures", 0) if isinstance(proposal, Mapping) else 0
    return raw if isinstance(raw, int) and raw >= 0 else 0


def find_item(items: Sequence[Mapping[str, Any]], item_id: str) -> Mapping[str, Any] | None:
    return next((item for item in items if item.get("id") == item_id), None)


def item_problems(item_id: str, items: Sequence[Mapping[str, Any]], now: datetime) -> list[str]:
    item = find_item(items, item_id)
    if item is None:
        return ["item_missing"]
    found: list[str] = []
    if item.get("lane") != "fix_alone":
        found.append(f"lane:{item.get('lane')}")
    if item.get("state") != "building":
        found.append(f"state:{item.get('state')}")
    owner = str(item.get("fingerprint", "")).startswith("point:")
    if owner and not (item.get("sourceRefs") or {}).get("ownerApproval"):
        found.append("owner_required")
    if item.get("kind") in WORDING_KINDS or (item.get("source") == "suggestion" and not owner):
        found.append("wording_waits_for_mark")
    if str(item.get("kind") or "").startswith("loop_"):
        # The lane's own alerts (a revert, a failed deploy) are Craig's, never its own work.
        found.append("loop_alert")
    if failures(item) >= FAILURES_MAX:
        found.append("failures")
    fingerprint = item.get("fingerprint")
    for other in items:
        if other is item or other.get("state") != "undone":
            continue
        closed = _utc(other.get("closedUtc"))
        same = other.get("fingerprint") == fingerprint
        if owner and str(other.get("fingerprint", "")).startswith("point:"):
            op = (item.get("sourceRefs") or {}).get("operation")
            same = same or (
                op is not None and op == (other.get("sourceRefs") or {}).get("operation")
            )
        if same and closed and now - closed < UNDONE_LOOKBACK:
            found.append("undone_before")
    return list(dict.fromkeys(found))


def gate_event(reasons: Sequence[str]) -> str:
    """A refused branch goes back for another try, or to Craig when no try can cure it."""

    codes = {reason.split(":", 1)[0] for reason in reasons}
    return "escalated" if codes & OUTSIDE_LANE_REASONS else "refused"


def preflight_event(reasons: Sequence[str]) -> str:
    """What a refusal before the merge does to the item.

    ``none``: it is not this run's to move (missing, or moved since the run took it);
    ``escalated``: the loop should not ship it at all; ``held``: a brake, so it goes
    back to wait with no failure counted.
    """

    codes = {reason.split(":", 1)[0] for reason in reasons}
    if codes & {"item_missing", "state"}:
        return "none"
    if codes - BRAKE_REASONS:
        return "escalated"
    return "held" if codes else "none"


def payload(
    event: str,
    item: Mapping[str, Any],
    now: datetime,
    *,
    reasons: Sequence[str] = (),
    pr: int | None = None,
    sha: str | None = None,
) -> dict[str, Any]:
    """The queue update for one outcome. The proposal is sent whole, so it is merged here."""

    proposal = dict(item.get("proposal") or {})
    stamp = now.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds")
    attempt = {"result": event, "reasons": list(reasons), "at": stamp}
    if event == "refused":
        proposal["failures"] = failures(item) + 1
        proposal["lastAttempt"] = attempt
        state = "escalated" if proposal["failures"] >= FAILURES_MAX else "proposed"
        return {"state": state, "proposal": proposal}
    if event == "held":
        proposal["lastAttempt"] = attempt
        return {"state": "proposed", "proposal": proposal}
    if event in {"escalated", "unverified"}:
        proposal["lastAttempt"] = attempt
        return {"state": "escalated", "proposal": proposal}
    if event == "shipped":
        proposal.update({"shippedBy": "loop", "pr": pr, "sha": sha})
        return {"state": "shipped", "proposal": proposal}
    if event == "verified":
        proposal["watch"] = {"result": "clear", "at": stamp}
        return {"state": "verified", "proposal": proposal}
    if event == "undone":
        proposal["failures"] = failures(item) + 1
        proposal["watch"] = {"result": "reverted", "problems": list(reasons), "at": stamp}
        proposal.update({"revertPr": pr, "revertSha": sha})
        return {"state": "undone", "proposal": proposal}
    raise ValueError(f"unknown event {event!r}")


def loop_branch(item_id: str) -> str:
    """The one branch the fix routine may push for an item (``loop-fix.md``, rule 1)."""

    return f"claude/loop-{item_id[:8]}"


def branch_to_clear(branch: str | None, item_id: str, state: str | None) -> str | None:
    """The branch the workflow deletes once its item goes back for another try.

    The retry pushes the same name and may never force-push, so a branch left behind
    refuses it and strands the item in ``building`` (found 13 Dec, before any run). Only
    the branch the lane judged, only under the item's own name, and only for ``proposed``:
    an item sent to Craig keeps its branch for him to look at, and nothing retries one
    that shipped.
    """

    if state != "proposed" or not branch or not item_id:
        return None
    return branch if branch == loop_branch(item_id) else None


# -- The queue ------------------------------------------------------------------------------

#: The alerts the workflow may raise; the app emails Craig for each (``admin_alerts``).
ALERT_CODES: Final = frozenset(
    {
        "loop_gate_unreadable",
        "loop_ship_failed",
        "loop_deploy_unverified",
        "loop_reverted",
        "loop_revert_failed",
        "loop_watch_unattributable",
        "loop_watch_failed",
    }
)

Ops = Callable[[str, str, Mapping[str, Any] | None], Any]


def ops_client(base_url: str, token: str, *, timeout: float = 30.0) -> Ops:
    """The queue's token-gated routes. The token rides in a header and is never printed."""

    if not token:
        raise SystemExit("OPS_TOKEN is not set: add the OPS_FEED_WRITE_TOKEN repository secret")

    def call(method: str, path: str, body: Mapping[str, Any] | None) -> Any:
        request = urllib.request.Request(
            f"{base_url.rstrip('/')}/api/v1/ops{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "garmin-coach-loop-ship/1",
            },
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8") or "{}")

    return call


def read_items(ops: Ops) -> list[Mapping[str, Any]]:
    data = ops("GET", "/items?state=all&limit=300", None)
    rows = data.get("data", {}).get("items", []) if isinstance(data, Mapping) else []
    return [row for row in rows if isinstance(row, Mapping)]


def move_item(
    ops: Ops,
    event: str,
    item_id: str,
    now: datetime,
    *,
    reasons: Sequence[str] = (),
    pr: int | None = None,
    sha: str | None = None,
) -> str | None:
    """Send one outcome to the queue; returns the item's new state (None: nothing to move)."""

    if event == "none":
        return None
    item = find_item(read_items(ops), item_id)
    if item is None:
        return None
    body = payload(event, item, now, reasons=reasons, pr=pr, sha=sha)
    ops("PATCH", f"/items/{item_id}", body)
    return str(body["state"])


def raise_alert(ops: Ops, code: str, item_id: str | None) -> None:
    if code not in ALERT_CODES:
        raise ValueError(f"unknown alert {code!r}")
    ops("POST", "/alerts", {"code": code, "itemId": item_id or None})


# -- The watch ------------------------------------------------------------------------------

WATCH_HOURS: Final = 6


def load_watchdog(repo: Path) -> ModuleType:
    """``scripts/watchdog.py``: the watch reads production exactly as the watchdog does."""

    spec = importlib.util.spec_from_file_location("loop_watchdog", repo / "scripts/watchdog.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/watchdog.py not found")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def docs_only(paths: Sequence[str]) -> bool:
    return all(path.startswith("docs/") or path.endswith(".md") for path in paths)


def drill_problems(repo: Path, sha: str, main_ref: str = "origin/main") -> list[str]:
    """The revert drill may take back only a single docs-only commit already on ``main``.

    So it proves the revert path (branch, pull request, merge under the ruleset, deploy,
    Craig's email) and can never take back a change to the app.
    """

    try:
        full = git(repo, "rev-parse", "--verify", f"{sha}^{{commit}}").strip()
    except subprocess.CalledProcessError:
        return ["unknown_commit"]
    if not up_to_date(repo, full, main_ref):
        return ["not_on_main"]
    if len(git(repo, "rev-list", "--parents", "-n", "1", full).split()) != 2:
        return ["not_a_single_commit"]
    paths = git(repo, "diff", "--name-only", f"{full}^", full).splitlines()
    if not paths or not docs_only(paths):
        return ["not_docs_only"]
    return []


def watch(
    *,
    problems: Callable[[], Sequence[str]],
    main_head: Callable[[], str],
    changed_since: Callable[[str], Sequence[str]],
    merge_sha: str,
    baseline: Sequence[str],
    deadline: datetime,
    interval_seconds: float,
    now: Callable[[], datetime],
    sleep: Callable[[float], None],
) -> tuple[int, dict[str, Any]]:
    """Watch production until ``deadline``; say when to revert, and when it cannot tell."""

    known = set(baseline)
    previous: set[str] = set()
    polls = 0
    while now() < deadline:
        head = main_head()
        if head != merge_sha and not docs_only(changed_since(head)):
            return EXIT_NOT_ATTRIBUTABLE, {"reason": "main_moved", "polls": polls}
        new = set(problems()) - known
        polls += 1
        repeated = new & previous
        if repeated:
            return EXIT_REVERT, {"problems": sorted(repeated), "polls": polls}
        previous = new
        sleep(interval_seconds)
    return EXIT_PASS, {"polls": polls}


# -- The command line -----------------------------------------------------------------------


def _output(**values: str) -> None:
    """Hand values to later workflow steps (``$GITHUB_OUTPUT``) and print them."""

    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            for name, value in values.items():
                handle.write(f"{name}={value}\n")
    print(json.dumps(values, sort_keys=True))


def _ops_from(args: argparse.Namespace) -> Ops:
    return ops_client(args.base_url, os.environ.get("OPS_TOKEN", "").strip())


def _message(repo: Path, head: str) -> str:
    return git(repo, "log", "-1", "--format=%B", head)


def _reasons(raw: str | None) -> list[str]:
    return [reason for reason in (raw or "").split(",") if reason]


def cmd_gate(args: argparse.Namespace) -> int:
    repo = Path(args.repo)
    request = read_pull_request(_message(repo, args.head))
    reasons: list[str] = [] if args.ci == "success" else [f"ci:{args.ci}"]
    reasons.extend(request.problems)
    if not request.problems and args.figures:
        reasons.extend(figures_problems(request.title, request.body))
    files = read_changes(repo, args.base, args.head)
    reasons.extend(lane_problems(files))
    if not reasons:
        tests = [f.path for f in files if f.path.startswith(TESTS_ROOT) and f.status != "D"]
        reasons.extend(prove_failing_first(repo, args.base, args.head, tests))
    _output(
        verdict="pass" if not reasons else "refused",
        event="none" if not reasons else gate_event(reasons),
        reasons=",".join(reasons),
        item_id=request.item_id or "",
    )
    return EXIT_PASS


def cmd_body(args: argparse.Namespace) -> int:
    request = read_pull_request(_message(Path(args.repo), args.head))
    Path(args.body_out).write_text(request.body + "\n", encoding="utf-8")
    Path(args.title_out).write_text(request.title, encoding="utf-8")
    return EXIT_PASS if not request.problems else EXIT_REFUSED


def cmd_preflight(args: argparse.Namespace) -> int:
    repo = Path(args.repo)
    now = datetime.now(UTC)
    items = read_items(_ops_from(args))
    baseline = list(load_watchdog(repo).problems(args.base_url))
    log = git(repo, "log", args.base, "--since=8 days ago", "--format=%cI%x00%B%x1e")
    reasons = item_problems(args.item_id, items, now)
    item = find_item(items, args.item_id)
    if item is not None:
        reasons.extend(approval_problems(item, read_changes(repo, args.base, args.head)))
    reasons.extend(
        brake_problems(
            now,
            loop_merges(log),
            current=up_to_date(repo, args.base, args.head),
            baseline=baseline,
        )
    )
    _output(
        ok="true" if not reasons else "false",
        event=preflight_event(reasons),
        reasons=",".join(reasons),
        baseline=json.dumps(baseline, separators=(",", ":")),
    )
    return EXIT_PASS


def cmd_move(args: argparse.Namespace) -> int:
    state = move_item(
        _ops_from(args),
        args.event,
        args.item_id,
        datetime.now(UTC),
        reasons=_reasons(args.reasons),
        pr=args.pr,
        sha=args.sha,
    )
    _output(
        item=args.item_id,
        event=args.event,
        state=state or "",
        clear_branch=branch_to_clear(args.branch, args.item_id, state) or "",
    )
    return EXIT_PASS


def cmd_alert(args: argparse.Namespace) -> int:
    raise_alert(_ops_from(args), args.code, args.item_id)
    print(json.dumps({"alert": args.code, "item": args.item_id or None}))
    return EXIT_PASS


def cmd_watch(args: argparse.Namespace) -> int:
    repo = Path(args.repo)
    watchdog = load_watchdog(repo)
    merged_at = _utc(args.merged_at) or datetime.now(UTC)
    started = datetime.now(UTC)
    deadline = min(
        merged_at + timedelta(hours=WATCH_HOURS),
        started + timedelta(minutes=args.budget_minutes),
    )

    def main_head() -> str:
        return git(repo, "ls-remote", "origin", "refs/heads/main").split("\t", 1)[0].strip()

    def changed_since(head: str) -> list[str]:
        git(repo, "fetch", "--quiet", "origin", "main")
        return git(repo, "diff", "--name-only", args.merge_sha, head).split()

    code, detail = watch(
        problems=lambda: list(watchdog.problems(args.base_url)),
        main_head=main_head,
        changed_since=changed_since,
        merge_sha=args.merge_sha,
        baseline=json.loads(args.baseline or "[]"),
        deadline=deadline,
        interval_seconds=args.interval_seconds,
        now=lambda: datetime.now(UTC),
        sleep=clock.sleep,
    )
    outcomes = {EXIT_PASS: "clear", EXIT_REVERT: "revert", EXIT_NOT_ATTRIBUTABLE: "unattributable"}
    _output(outcome=outcomes[code], problems=",".join(detail.get("problems", [])))
    return EXIT_PASS


def cmd_drill_check(args: argparse.Namespace) -> int:
    reasons = drill_problems(Path(args.repo), args.sha, args.main)
    _output(ok="true" if not reasons else "false", reasons=",".join(reasons))
    return EXIT_PASS if not reasons else EXIT_REFUSED


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=str(REPO_ROOT))
    parser.add_argument("--base-url", default="https://api-production-e2bc7.up.railway.app")
    commands = parser.add_subparsers(dest="command", required=True)

    gate = commands.add_parser("gate")
    gate.add_argument("--base", required=True)
    gate.add_argument("--head", required=True)
    gate.add_argument("--ci", required=True)
    gate.add_argument("--figures", action="store_true")
    gate.set_defaults(handler=cmd_gate)

    body = commands.add_parser("body")
    body.add_argument("--head", required=True)
    body.add_argument("--body-out", required=True)
    body.add_argument("--title-out", required=True)
    body.set_defaults(handler=cmd_body)

    preflight = commands.add_parser("preflight")
    preflight.add_argument("--base", required=True)
    preflight.add_argument("--head", required=True)
    preflight.add_argument("--item-id", required=True)
    preflight.set_defaults(handler=cmd_preflight)

    move = commands.add_parser("move")
    move.add_argument(
        "--event",
        required=True,
        choices=[
            "none",
            "refused",
            "held",
            "escalated",
            "unverified",
            "shipped",
            "verified",
            "undone",
        ],
    )
    move.add_argument("--item-id", required=True)
    move.add_argument("--reasons")
    move.add_argument("--pr", type=int)
    move.add_argument("--sha")
    move.add_argument("--branch", help="the branch judged; named back if it is to be deleted")
    move.set_defaults(handler=cmd_move)

    alert = commands.add_parser("alert")
    alert.add_argument("--code", required=True, choices=sorted(ALERT_CODES))
    alert.add_argument("--item-id")
    alert.set_defaults(handler=cmd_alert)

    watching = commands.add_parser("watch")
    watching.add_argument("--merge-sha", required=True)
    watching.add_argument("--merged-at", required=True)
    watching.add_argument("--baseline", default="[]")
    watching.add_argument("--budget-minutes", type=float, default=345)
    watching.add_argument("--interval-seconds", type=float, default=300)
    watching.set_defaults(handler=cmd_watch)

    drill = commands.add_parser("drill-check")
    drill.add_argument("--sha", required=True)
    drill.add_argument("--main", default="origin/main")
    drill.set_defaults(handler=cmd_drill_check)

    args = parser.parse_args(argv)
    handler: Callable[[argparse.Namespace], int] = args.handler
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
