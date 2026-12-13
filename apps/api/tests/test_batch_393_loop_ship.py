"""Batch 393 (G14 stage 5, Decision #529): the ship lane's checks, brakes and watch.

Everything here is pure or runs against a throwaway git repository: no network, no
production, no GitHub. The workflow that calls these is ``.github/workflows/loop-ship.yml``.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from src.tools import loop_ship
from src.tools.loop_ship import FileChange

ITEM = "1a2b3c4d-2e2f-4a3b-8c4d-5e6f7a8b9c0d"
OTHER = "9f8e7d6c-5b4a-4f3e-8d2c-1b0a9f8e7d6c"


def _change(
    path: str, *, status: str = "M", added: int = 3, deleted: int = 1, **texts: str
) -> FileChange:
    return FileChange(path, status, added, deleted, texts.get("old"), texts.get("new"))


def _fix(old: str = "x = 1\n", new: str = "x = 2\n") -> FileChange:
    return _change("apps/api/src/services/garmin_sync.py", old=old, new=new)


def _test(status: str = "A") -> FileChange:
    return _change("apps/api/tests/test_loop_fix.py", status=status, new="def test_x(): ...\n")


# -- The lane ------------------------------------------------------------------------------


def test_a_small_fix_with_its_test_is_in_the_lane() -> None:
    assert loop_ship.lane_problems([_fix(), _test()]) == []


def test_a_fix_needs_a_test_and_a_test_needs_a_fix() -> None:
    assert "no_test" in loop_ship.lane_problems([_fix()])
    assert "no_fix" in loop_ship.lane_problems([_test()])
    # Deleting a test is not writing one.
    assert "no_test" in loop_ship.lane_problems([_fix(), _test(status="D")])


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        (".github/workflows/ci.yml", "outside_lane"),
        ("apps/web/src/pages/HomePage.tsx", "outside_lane"),
        ("migrations/versions/047_x.py", "outside_lane"),
        ("apps/api/requirements.lock", "outside_lane"),
        ("AGENTS.md", "outside_lane"),
        ("apps/api/src/tools/loop_ship.py", "loop"),
        ("apps/api/src/routers/ops.py", "loop"),
        ("apps/api/src/services/whats_changed.py", "loop"),
        ("apps/api/src/models/operations.py", "schema"),
        ("apps/api/src/config.py", "settings"),
        ("apps/api/src/scheduler.py", "schedule"),
        ("apps/api/src/routers/auth.py", "access"),
        ("apps/api/src/services/backup_service.py", "data"),
        ("apps/api/src/services/symptom_check.py", "coaching"),
        ("apps/api/src/services/morning_verdict.py", "coaching"),
        ("apps/api/src/services/verdict_scaling.py", "coaching"),
        ("apps/api/src/services/todays_call.py", "coaching"),
        ("apps/api/src/services/coach_policy.py", "coaching"),
        ("apps/api/tests/conftest.py", "test_setup"),
    ],
)
def test_what_stays_out_of_the_lane(path: str, reason: str) -> None:
    problems = loop_ship.lane_problems([_fix(), _test(), _change(path, new="x = 1\n")])
    assert f"{reason}:{path}" in problems


def test_the_lane_caps_the_size_of_a_fix() -> None:
    many = [_change(f"apps/api/src/services/m{n}.py", new="x = 1\n") for n in range(5)]
    assert "too_many_files" in loop_ship.lane_problems([*many, _test()])
    big = _change("apps/api/src/services/garmin_sync.py", added=100, deleted=30, new="x = 1\n")
    assert "too_large" in loop_ship.lane_problems([big, _test()])
    huge_test = _change("apps/api/tests/test_big.py", status="A", added=401, deleted=0, new="")
    assert "tests_too_large" in loop_ship.lane_problems([_fix(), huge_test])


def test_binary_files_and_deletions_are_refused() -> None:
    binary = FileChange("apps/api/src/services/blob.py", "M", None, None, None, None)
    gone = _change("apps/api/src/services/old.py", status="D", old="x = 1\n")
    problems = loop_ship.lane_problems([_fix(), _test(), binary, gone])
    assert "binary:apps/api/src/services/blob.py" in problems
    assert "deletes:apps/api/src/services/old.py" in problems


def test_a_prompt_version_change_leaves_the_lane() -> None:
    old = 'PROMPT_VERSION = "morning-analysis-v71"\n'
    new = 'PROMPT_VERSION = "morning-analysis-v72"\n'
    problems = loop_ship.lane_problems([_fix(old, new), _test()])
    assert "prompt_version:apps/api/src/services/garmin_sync.py" in problems


def test_changed_words_leave_the_lane_but_moved_words_and_docstrings_do_not() -> None:
    old = 'def f():\n    """Old doc."""\n    return "Rest day today"\n'
    reworded = 'def f():\n    """Old doc."""\n    return "Take it easy today"\n'
    assert "words:apps/api/src/services/garmin_sync.py" in loop_ship.lane_problems(
        [_fix(old, reworded), _test()]
    )
    redocumented = 'def f():\n    """A new and longer doc string."""\n    return "Rest day today"\n'
    moved = 'GREETING = "Rest day today"\n\ndef f():\n    """Old doc."""\n    return GREETING\n'
    assert loop_ship.lane_problems([_fix(old, redocumented), _test()]) == []
    assert loop_ship.lane_problems([_fix(old, moved), _test()]) == []
    # A code, a format or a key is not words.
    codes = 'def f():\n    """Old doc."""\n    return "garmin_auth_refused", "%Y-%m-%d"\n'
    assert loop_ship.lane_problems([_fix(old.replace("Rest day today", "x"), codes), _test()]) == []


def test_words_inside_an_f_string_count() -> None:
    old = 'def f(n):\n    return f"{n} easy rides"\n'
    new = 'def f(n):\n    return f"{n} gentle rides"\n'
    assert "words:apps/api/src/services/garmin_sync.py" in loop_ship.lane_problems(
        [_fix(old, new), _test()]
    )


def test_unparseable_source_is_refused() -> None:
    problems = loop_ship.lane_problems([_fix("x = 1\n", "def (:\n"), _test()])
    assert "unparseable:apps/api/src/services/garmin_sync.py" in problems


# -- The pull request in the head commit -----------------------------------------------------


def _message(
    item: str = ITEM,
    trailer: str | None = ITEM,
    title: str = "fix(loop): sync retries a refused page",
) -> str:
    lines = [
        title,
        "",
        "## Item",
        item,
        "",
        "## Fault",
        "The activity poll gave up on the first refused page.",
        "",
        "## Change",
        "Retry the page once before giving up. Lane: fix alone.",
        "",
        "## Tests",
        "A failing test first; every gate green.",
        "",
    ]
    if trailer is not None:
        lines.append(f"Loop-Item: {trailer}")
    lines.append("Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>")
    return "\n".join(lines)


def test_a_well_formed_loop_commit_reads_as_its_pull_request() -> None:
    request = loop_ship.read_pull_request(_message())
    assert request.problems == ()
    assert request.item_id == ITEM
    assert request.title == "fix(loop): sync retries a refused page"
    assert request.body.startswith("## Item\n" + ITEM)


def test_the_commit_must_name_its_item_once_and_the_same_one() -> None:
    assert "trailer" in loop_ship.read_pull_request(_message(trailer=None)).problems
    assert "trailer_mismatch" in loop_ship.read_pull_request(_message(trailer=OTHER)).problems


def test_the_title_is_a_loop_fix_without_quotes() -> None:
    assert "title_prefix" in loop_ship.read_pull_request(_message(title="feat: x")).problems
    long_title = "fix(loop): " + "word " * 15
    assert "title_too_long" in loop_ship.read_pull_request(_message(title=long_title)).problems
    quoted = 'fix(loop): the "usual" line'
    assert "title_quote" in loop_ship.read_pull_request(_message(title=quoted)).problems


def test_the_body_is_checked_by_390s_template_rules() -> None:
    quoting = _message().replace(
        "The activity poll gave up on the first refused page.",
        '> He said "my ride never showed up in the app today"',
    )
    problems = loop_ship.read_pull_request(quoting).problems
    assert any("block quote" in problem for problem in problems)
    assert any("quoted passage" in problem for problem in problems)


def test_figures_are_refused_but_trailers_are_not_read_for_them() -> None:
    clean = loop_ship.read_pull_request(_message())
    assert loop_ship.figures_problems(clean.title, clean.body) == []
    with_figure = loop_ship.read_pull_request(
        _message().replace("first refused page.", "first refused page at 62 bpm.")
    )
    assert loop_ship.figures_problems(with_figure.title, with_figure.body) == ["figures"]


# -- The brakes ------------------------------------------------------------------------------


def _london(hour: int, minute: int = 0) -> datetime:
    # 9 Dec is GMT, so London time is UTC.
    return datetime(2026, 12, 9, hour, minute, tzinfo=UTC)


@pytest.mark.parametrize(
    ("hour", "minute", "allowed"),
    [
        (6, 0, False),
        (9, 30, False),
        (11, 0, False),
        (11, 29, False),
        (11, 30, True),
        (15, 0, True),
        (19, 59, True),
        (20, 0, False),
        (23, 0, False),
        (2, 0, False),
    ],
)
def test_merges_only_between_half_eleven_and_eight_london(
    hour: int, minute: int, allowed: bool
) -> None:
    problems = loop_ship.brake_problems(_london(hour, minute), [], current=True, baseline=[])
    assert ("outside_window" not in problems) is allowed


def test_the_window_follows_british_summer_time() -> None:
    # 1 Jul, 10:45 UTC is 11:45 BST: inside.
    summer = datetime(2027, 7, 1, 10, 45, tzinfo=UTC)
    assert loop_ship.brake_problems(summer, [], current=True, baseline=[]) == []


def test_at_most_three_loop_merges_in_seven_days() -> None:
    now = _london(14)
    recent = [now - timedelta(days=d) for d in (1, 3, 6)]
    assert "weekly_cap" in loop_ship.brake_problems(now, recent, current=True, baseline=[])
    aged = [now - timedelta(days=d) for d in (1, 3, 8)]
    assert loop_ship.brake_problems(now, aged, current=True, baseline=[]) == []


def test_a_branch_behind_main_or_production_down_is_held() -> None:
    now = _london(14)
    assert "behind_main" in loop_ship.brake_problems(now, [], current=False, baseline=[])
    for down in ("not_ready:http_503", "jobs_unreadable:http_0", "db_unreachable"):
        assert "production_down" in loop_ship.brake_problems(now, [], current=True, baseline=[down])
    # A standing problem is not "down": it becomes the watch's baseline.
    standing = ["degraded:morning-sync"]
    assert loop_ship.brake_problems(now, [], current=True, baseline=standing) == []


def test_loop_merges_are_read_from_main_s_log() -> None:
    log = (
        "2026-12-08T12:00:00+00:00\x00fix(loop): a\n\nLoop-Item: " + ITEM + "\n\x1e"
        "2026-12-07T12:00:00+00:00\x00docs: close Batch 406\n\x1e"
        "2026-12-06T12:00:00+00:00\x00revert(loop): b\n\nLoop-Revert: " + ITEM + "\n\x1e"
    )
    assert loop_ship.loop_merges(log) == [datetime(2026, 12, 8, 12, tzinfo=UTC)]


# -- The item -------------------------------------------------------------------------------


def _item(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": ITEM,
        "source": "review",
        "kind": "figure_mismatch",
        "state": "building",
        "lane": "fix_alone",
        "fingerprint": "figure_mismatch:abc",
        "proposal": {"wouldDo": "retry the page"},
        "closedUtc": None,
    }
    base.update(fields)
    return base


def test_a_building_fix_alone_item_may_ship() -> None:
    now = _london(14)
    assert loop_ship.item_problems(ITEM, [_item()], now) == []
    assert loop_ship.item_problems(ITEM, [], now) == ["item_missing"]


def test_items_outside_the_lane_or_waiting_for_mark_are_refused() -> None:
    now = _london(14)
    assert "lane:craig" in loop_ship.item_problems(ITEM, [_item(lane="craig")], now)
    assert "state:triaged" in loop_ship.item_problems(ITEM, [_item(state="triaged")], now)
    wording = loop_ship.item_problems(ITEM, [_item(kind="app_words")], now)
    assert "wording_waits_for_mark" in wording
    suggestion = loop_ship.item_problems(ITEM, [_item(source="suggestion")], now)
    assert "wording_waits_for_mark" in suggestion
    twice = loop_ship.item_problems(ITEM, [_item(proposal={"failures": 2})], now)
    assert "failures" in twice
    own_alert = loop_ship.item_problems(ITEM, [_item(source="alert", kind="loop_reverted")], now)
    assert "loop_alert" in own_alert


def test_a_fault_whose_fix_was_undone_this_month_goes_to_craig() -> None:
    now = _london(14)
    undone = _item(
        id=OTHER,
        state="undone",
        closedUtc=(now - timedelta(days=5)).replace(tzinfo=None).isoformat(),
    )
    assert "undone_before" in loop_ship.item_problems(ITEM, [_item(), undone], now)
    old = dict(undone, closedUtc=(now - timedelta(days=40)).replace(tzinfo=None).isoformat())
    assert loop_ship.item_problems(ITEM, [_item(), old], now) == []


def test_a_refused_attempt_goes_back_once_then_to_craig() -> None:
    now = _london(14)
    first = loop_ship.payload("refused", _item(), now, reasons=["ci:failure"])
    assert first["state"] == "proposed"
    assert first["proposal"]["failures"] == 1
    assert first["proposal"]["lastAttempt"]["reasons"] == ["ci:failure"]
    assert first["proposal"]["wouldDo"] == "retry the page"
    second = loop_ship.payload("refused", _item(proposal={"failures": 1}), now, reasons=["x"])
    assert second["state"] == "escalated"
    assert second["proposal"]["failures"] == 2


def test_a_hold_at_the_brakes_costs_no_attempt() -> None:
    held = loop_ship.payload("held", _item(proposal={"failures": 1}), _london(9), reasons=["x"])
    assert held["state"] == "proposed"
    assert held["proposal"]["failures"] == 1
    assert held["proposal"]["lastAttempt"]["result"] == "held"


def test_each_outcome_moves_the_item_and_keeps_its_proposal() -> None:
    now = _london(14)
    item = _item()
    shipped = loop_ship.payload("shipped", item, now, pr=12, sha="abc")
    assert shipped == {
        "state": "shipped",
        "proposal": {"wouldDo": "retry the page", "shippedBy": "loop", "pr": 12, "sha": "abc"},
    }
    assert loop_ship.payload("verified", item, now)["state"] == "verified"
    undone = loop_ship.payload(
        "undone", item, now, reasons=["failing:activity-poll"], pr=13, sha="def"
    )
    assert undone["state"] == "undone"
    assert undone["proposal"]["watch"]["problems"] == ["failing:activity-poll"]
    assert undone["proposal"]["failures"] == 1
    assert undone["proposal"]["revertPr"] == 13
    assert loop_ship.payload("unverified", item, now)["state"] == "escalated"
    assert loop_ship.payload("escalated", item, now, reasons=["words:x"])["state"] == "escalated"
    with pytest.raises(ValueError):
        loop_ship.payload("merged", item, now)


@pytest.mark.parametrize(
    ("reasons", "event"),
    [
        (["ci:failure"], "refused"),
        (["passes_on_main"], "refused"),
        (["too_large", "trailer"], "refused"),
        (["words:apps/api/src/services/x.py"], "escalated"),
        (["coaching:apps/api/src/services/todays_call.py", "too_large"], "escalated"),
        (["prompt_version:apps/api/src/services/x.py"], "escalated"),
        (["outside_lane:apps/web/src/App.tsx"], "escalated"),
    ],
)
def test_a_refusal_no_retry_can_cure_goes_straight_to_craig(reasons: list[str], event: str) -> None:
    assert loop_ship.gate_event(reasons) == event


@pytest.mark.parametrize(
    ("reasons", "event"),
    [
        ([], "none"),
        (["outside_window"], "held"),
        (["weekly_cap", "behind_main"], "held"),
        (["production_down"], "held"),
        (["lane:craig"], "escalated"),
        (["undone_before", "outside_window"], "escalated"),
        (["wording_waits_for_mark"], "escalated"),
        (["state:proposed"], "none"),
        (["item_missing"], "none"),
    ],
)
def test_what_a_refusal_before_the_merge_does_to_the_item(reasons: list[str], event: str) -> None:
    assert loop_ship.preflight_event(reasons) == event


class _Queue:
    """The queue's routes, in memory."""

    def __init__(self, *items: dict[str, Any]) -> None:
        self.items = list(items)
        self.calls: list[tuple[str, str, Any]] = []

    def __call__(self, method: str, path: str, body: Any) -> Any:
        self.calls.append((method, path, body))
        if method == "GET":
            return {"data": {"items": self.items}}
        return {"data": {}}


def test_moving_an_item_sends_its_whole_proposal() -> None:
    queue = _Queue(_item())
    state = loop_ship.move_item(queue, "shipped", ITEM, _london(14), pr=7, sha="abc")
    assert state == "shipped"
    method, path, body = queue.calls[-1]
    assert (method, path) == ("PATCH", f"/items/{ITEM}")
    assert body["proposal"]["wouldDo"] == "retry the page"
    assert body["proposal"]["pr"] == 7


def test_nothing_moves_for_a_missing_item_or_event_none() -> None:
    queue = _Queue(_item())
    assert loop_ship.move_item(queue, "none", ITEM, _london(14)) is None
    assert loop_ship.move_item(queue, "shipped", OTHER, _london(14)) is None
    assert all(method == "GET" for method, _, _ in queue.calls)


def test_only_a_branch_handed_back_for_another_try_is_cleared() -> None:
    # The retry pushes the same name and may not force-push, so a branch left behind
    # would refuse it and strand the item in building (found 13 Dec).
    own = loop_ship.loop_branch(ITEM)
    assert own == "claude/loop-1a2b3c4d"
    assert loop_ship.branch_to_clear(own, ITEM, "proposed") == own
    # Sent to Craig, the branch stays for him to look at; nothing retries a shipped item.
    assert loop_ship.branch_to_clear(own, ITEM, "escalated") is None
    assert loop_ship.branch_to_clear(own, ITEM, "shipped") is None
    assert loop_ship.branch_to_clear(own, ITEM, None) is None
    # Never another item's branch, a drill's, main, or a branch nobody named.
    assert loop_ship.branch_to_clear(loop_ship.loop_branch(OTHER), ITEM, "proposed") is None
    assert loop_ship.branch_to_clear("claude/loop-drill", ITEM, "proposed") is None
    assert loop_ship.branch_to_clear("main", ITEM, "proposed") is None
    assert loop_ship.branch_to_clear(None, ITEM, "proposed") is None
    assert loop_ship.branch_to_clear(own, "", "proposed") is None


@pytest.mark.parametrize(
    ("event", "failures", "cleared"),
    [
        ("refused", 0, True),
        ("held", 1, True),
        ("refused", 1, False),
        ("escalated", 0, False),
        ("shipped", 0, False),
    ],
)
def test_the_move_command_names_the_branch_to_clear_only_for_a_retry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, event: str, failures: int, cleared: bool
) -> None:
    queue = _Queue(_item(proposal={"failures": failures}))
    monkeypatch.setattr(loop_ship, "_ops_from", lambda args: queue)
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    branch = loop_ship.loop_branch(ITEM)
    args = ["move", "--event", event, "--item-id", ITEM, "--reasons", "x", "--branch", branch]
    assert loop_ship.main(args) == 0
    written = out.read_text().splitlines()
    assert ("clear_branch=" + (branch if cleared else "")) in written
    assert any(line.startswith("state=") for line in written)


def test_a_handed_back_branch_is_deleted_only_after_the_queue_hears() -> None:
    workflow = (loop_ship.REPO_ROOT / ".github/workflows/loop-ship.yml").read_text()
    settle = workflow.split("\n  settle:\n", 1)[1].split("\n  ship:\n", 1)[0]
    ship = workflow.split("\n  ship:\n", 1)[1].split("\n  watch:\n", 1)[0]
    for job in (settle, ship):
        assert "contents: write" in job
        move = job.index('--branch "$BRANCH"')
        delete = job.index('gh api -X DELETE "repos/$GITHUB_REPOSITORY/git/refs/heads/$CLEAR"')
        assert move < delete
        # Only the commit the lane judged: a branch that moved since is left alone.
        assert '[ "$current" = "$HEAD_SHA" ]' in job[move:]
    # The name reaches the shell only through env, as every untrusted value does.
    for line in workflow.splitlines():
        if "${{" in line and "outputs.clear_branch" in line:
            assert line.strip().startswith("CLEAR:"), line


def test_the_routine_never_leaves_an_item_stranded_in_building() -> None:
    # A building item stops every later run, so one a run cannot finish goes back to the
    # queue: a refused push, or an earlier run that broke off before pushing.
    rules = " ".join((loop_ship.REPO_ROOT / "docs/agent-commands/loop-fix.md").read_text().split())
    assert "## Handing an item back" in rules
    assert "If the push is refused, do not try again and never force-push" in rules
    assert "git ls-remote --heads origin claude/loop-<id8>" in rules
    assert '"takenAt": "<now in UTC>"' in rules
    assert '"push_refused"' in rules and "`never_pushed`" in rules
    assert "`escalated` once `failures` reaches two" in rules


def test_alerts_are_a_closed_list() -> None:
    queue = _Queue()
    loop_ship.raise_alert(queue, "loop_reverted", ITEM)
    assert queue.calls == [("POST", "/alerts", {"code": "loop_reverted", "itemId": ITEM})]
    loop_ship.raise_alert(queue, "loop_gate_unreadable", "")
    assert queue.calls[-1][2] == {"code": "loop_gate_unreadable", "itemId": None}
    with pytest.raises(ValueError):
        loop_ship.raise_alert(queue, "anything_else", ITEM)


def test_the_queue_client_needs_its_token() -> None:
    with pytest.raises(SystemExit):
        loop_ship.ops_client("https://example.invalid", "")


# -- The watch ------------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.moment = _london(14)

    def now(self) -> datetime:
        return self.moment

    def sleep(self, seconds: float) -> None:
        self.moment += timedelta(seconds=seconds)


def _watch(
    polls: Sequence[Sequence[str]],
    *,
    baseline: Sequence[str] = (),
    heads: Sequence[str] | None = None,
    moved: Sequence[str] = (),
) -> tuple[int, dict[str, Any]]:
    clock = _Clock()
    seen = iter(polls)
    head_seq = iter(heads or [])

    def problems() -> list[str]:
        return list(next(seen, []))

    def main_head() -> str:
        return next(head_seq, "merge")

    return loop_ship.watch(
        problems=problems,
        main_head=main_head,
        changed_since=lambda head: list(moved),
        merge_sha="merge",
        baseline=baseline,
        deadline=clock.now() + timedelta(hours=6),
        interval_seconds=300,
        now=clock.now,
        sleep=clock.sleep,
    )


def test_six_quiet_hours_clear_the_change() -> None:
    code, detail = _watch([[]] * 80)
    assert code == loop_ship.EXIT_PASS
    assert detail["polls"] == 72


def test_a_new_problem_seen_twice_running_means_revert() -> None:
    code, detail = _watch([[], ["failing:activity-poll"], ["failing:activity-poll"]])
    assert code == loop_ship.EXIT_REVERT
    assert detail["problems"] == ["failing:activity-poll"]


def test_a_blip_seen_once_does_not_revert() -> None:
    code, _ = _watch([["not_ready:http_0"], [], ["not_ready:http_0"], []])
    assert code == loop_ship.EXIT_PASS


def test_a_problem_already_there_before_the_merge_does_not_revert() -> None:
    standing = ["degraded:morning-sync"]
    code, _ = _watch([standing, standing, standing], baseline=standing)
    assert code == loop_ship.EXIT_PASS


def test_another_commit_on_main_ends_the_watch_unless_it_is_only_docs() -> None:
    code, detail = _watch([[]] * 5, heads=["merge", "other"], moved=["apps/api/src/x.py"])
    assert code == loop_ship.EXIT_NOT_ATTRIBUTABLE
    assert detail["reason"] == "main_moved"
    code, _ = _watch([[]] * 80, heads=["merge", "other"], moved=["STATUS.md", "docs/x.md"])
    assert code == loop_ship.EXIT_PASS


# -- Against a real git repository ------------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "apps/api/src/services").mkdir(parents=True)
    (root / "apps/api/tests").mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    _git(root, "config", "user.email", "loop@example.invalid")
    _git(root, "config", "user.name", "Loop test")
    (root / "apps/api/src/__init__.py").write_text("")
    (root / "apps/api/src/services/__init__.py").write_text("")
    (root / "apps/api/src/services/pace.py").write_text(
        "def minutes(seconds):\n    return seconds // 60\n"
    )
    (root / "apps/api/pyproject.toml").write_text("[tool.pytest.ini_options]\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "start")
    return root


def _branch_with_fix(root: Path) -> str:
    _git(root, "checkout", "-q", "-b", "claude/loop-11111111")
    (root / "apps/api/src/services/pace.py").write_text(
        "def minutes(seconds):\n    return round(seconds / 60)\n"
    )
    (root / "apps/api/tests/test_pace.py").write_text(
        "from src.services.pace import minutes\n\n\n"
        "def test_rounds_to_the_nearest_minute():\n    assert minutes(90) == 2\n"
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", _message())
    head = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "main")
    return head


def test_changes_are_read_with_both_sides_of_each_file(repo: Path) -> None:
    head = _branch_with_fix(repo)
    files = {f.path: f for f in loop_ship.read_changes(repo, "main", head)}
    assert set(files) == {"apps/api/src/services/pace.py", "apps/api/tests/test_pace.py"}
    assert files["apps/api/tests/test_pace.py"].status == "A"
    assert files["apps/api/tests/test_pace.py"].old is None
    assert "round" in (files["apps/api/src/services/pace.py"].new or "")
    assert loop_ship.lane_problems(list(files.values())) == []
    assert loop_ship.up_to_date(repo, "main", head)


def test_a_branch_cut_before_main_moved_is_behind(repo: Path) -> None:
    head = _branch_with_fix(repo)
    (repo / "README.md").write_text("moved\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs: moved")
    assert not loop_ship.up_to_date(repo, "main", head)


def test_the_new_test_must_fail_on_main(repo: Path) -> None:
    head = _branch_with_fix(repo)
    tests = ["apps/api/tests/test_pace.py"]
    assert loop_ship.prove_failing_first(repo, "main", head, tests) == []
    # The worktree is cleaned away.
    assert "loop-prove" not in _git(repo, "worktree", "list")


def test_a_test_that_already_passes_on_main_proves_nothing(repo: Path) -> None:
    _git(repo, "checkout", "-q", "-b", "claude/loop-22222222")
    (repo / "apps/api/tests/test_pace.py").write_text(
        "from src.services.pace import minutes\n\n\n"
        "def test_whole_minutes():\n    assert minutes(120) == 2\n"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "test only")
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    tests = ["apps/api/tests/test_pace.py"]
    assert loop_ship.prove_failing_first(repo, "main", head, tests) == ["passes_on_main"]
    assert loop_ship.prove_failing_first(repo, "main", head, []) == ["no_test"]


def test_the_gate_reads_the_commit_and_says_pass(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    head = _branch_with_fix(repo)
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    args = ["--repo", str(repo), "gate", "--base", "main", "--head", head, "--ci", "success"]
    assert loop_ship.main(args) == 0
    written = out.read_text()
    assert "verdict=pass" in written
    assert f"item_id={ITEM}" in written


def test_the_gate_refuses_a_red_ci_without_running_the_proof(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    head = _branch_with_fix(repo)
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    proved: list[str] = []
    monkeypatch.setattr(loop_ship, "prove_failing_first", lambda *a, **k: proved.append("x") or [])
    args = ["--repo", str(repo), "gate", "--base", "main", "--head", head, "--ci", "failure"]
    assert loop_ship.main(args) == 0
    assert "verdict=refused" in out.read_text()
    assert "reasons=ci:failure" in out.read_text()
    assert proved == []


def test_the_workflow_runs_the_checks_from_main_only() -> None:
    workflow = (loop_ship.REPO_ROOT / ".github/workflows/loop-ship.yml").read_text()
    # workflow_run always runs the copy on the default branch; every job checks the
    # tooling out from main too, so a branch never judges itself.
    assert "workflow_run:" in workflow
    assert workflow.count("uses: actions/checkout@v4") == workflow.count("ref: main") == 5
    assert "vars.LOOP_SHIP_ENABLED == 'true'" in workflow
    # The gate runs the branch's tests: it holds no secret and cannot write.
    gate = workflow.split("\n  gate:\n", 1)[1].split("\n  settle:\n", 1)[0]
    assert "secrets." not in gate
    assert "contents: read" in gate
    assert "persist-credentials: false" in gate
    # Untrusted text (branch names, titles) reaches the shell only through env.
    for line in workflow.splitlines():
        if "${{" in line and "github.event.workflow_run.head_branch" in line:
            assert line.strip().startswith("BRANCH:"), line


# -- The revert drill -------------------------------------------------------------------------


def _commit(root: Path, path: str, text: str, message: str) -> str:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)
    return _git(root, "rev-parse", "HEAD")


def test_the_drill_takes_back_only_one_docs_only_commit_on_main(repo: Path) -> None:
    start = _git(repo, "rev-parse", "HEAD")
    docs = _commit(repo, "docs/runbooks/drill.md", "A drill marker.\n", "docs: drill marker")
    code = _commit(repo, "apps/api/src/services/pace.py", "x = 1\n", "fix: pace")
    assert loop_ship.drill_problems(repo, docs, "main") == []
    assert loop_ship.drill_problems(repo, code, "main") == ["not_docs_only"]
    assert loop_ship.drill_problems(repo, start, "main") == ["not_a_single_commit"]
    assert loop_ship.drill_problems(repo, "0" * 40, "main") == ["unknown_commit"]
    _git(repo, "checkout", "-q", "-b", "side")
    side = _commit(repo, "docs/side.md", "Side.\n", "docs: side")
    _git(repo, "checkout", "-q", "main")
    assert loop_ship.drill_problems(repo, side, "main") == ["not_on_main"]
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    merge = _git(repo, "rev-parse", "HEAD")
    assert loop_ship.drill_problems(repo, merge, "main") == ["not_a_single_commit"]


def test_the_drill_check_fails_its_step_for_anything_else(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    docs = _commit(repo, "docs/drill.md", "A drill marker.\n", "docs: drill marker")
    base = ["--repo", str(repo), "drill-check", "--main", "main", "--sha"]
    assert loop_ship.main([*base, docs]) == 0
    assert "ok=true" in out.read_text()
    code = _commit(repo, "apps/api/src/services/pace.py", "x = 1\n", "fix: pace")
    assert loop_ship.main([*base, code]) == 1
    assert "reasons=not_docs_only" in out.read_text()


def test_the_drill_runs_only_by_hand_and_only_after_its_check() -> None:
    workflow = (loop_ship.REPO_ROOT / ".github/workflows/loop-ship.yml").read_text()
    gate = workflow.split("\n  gate:\n", 1)[1].split("\n  settle:\n", 1)[0]
    # A dispatch has no workflow_run, so the gate (and the jobs after it) never run.
    assert "github.event.workflow_run.event == 'push'" in gate
    drill = workflow.split("\n  drill:\n", 1)[1]
    assert "if: github.event_name == 'workflow_dispatch'" in drill
    assert drill.index("drill-check") < drill.index("uses: ./.github/actions/loop-revert")
    watch = workflow.split("\n  watch:\n", 1)[1].split("\n  drill:\n", 1)[0]
    assert "uses: ./.github/actions/loop-revert" in watch


def test_the_revert_action_takes_its_inputs_only_through_env() -> None:
    action = (loop_ship.REPO_ROOT / ".github/actions/loop-revert/action.yml").read_text()
    script = action.split("      run: |\n", 1)[1]
    assert "${{" not in script
    assert "Loop-Revert: $ITEM_ID" in script and "Loop-Drill: $MERGE_SHA" in script
