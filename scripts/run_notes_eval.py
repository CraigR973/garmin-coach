"""Run the notes reader over the labelled eval cases, and record every response (Batch 297).

PAID: every case is one Anthropic call per pass. Craig's go, 30 Sep 2026: up to $5 in
all, Sonnet 5 and Haiku 4.5, three passes each. ``--budget`` stops the run after the
pass that would take it over, so a run never spends more than its budget plus one pass.

Batch 303 (Craig's go, 2 Oct 2026: up to $5) re-ran it for the reader's v2 prompt on
the production model only: 125 cases, two passes, $2.23.

From the repo root, with production's key:

    PYTHONPATH=apps/api railway run --service api apps/api/.venv/bin/python \
        scripts/run_notes_eval.py --private-dir ~/garmin-spike/notes-eval \
        run --model claude-sonnet-5 --passes 2 --budget 4

then, at no cost, the same command with ``publish --model claude-sonnet-5`` and with
``report`` in place of ``run``.

Batch 338: Mark's own notes live in that private folder, never here. It holds every case
(``cases.json``), and all a private run writes stays in it. The folder must be outside any
Git checkout and open to its owner only. ``publish`` copies the readings of the invented
cases, and only those, into ``apps/api/tests/fixtures/notes_eval_recorded/<model>.json``,
which CI scores against the gate (``tools.notes_eval``): one paid run serves both.
Without ``--private-dir``, ``run`` and ``report`` use the invented cases alone.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.tools.notes_eval import (
    SOURCE_REAL,
    EvalCase,
    gate_failures,
    load_cases,
    recorded_passes,
    render_report,
    score_pass,
    stale_recording_reason,
)
from src.services.notes_reader import (
    PROMPT_VERSION,
    AnthropicNotesReaderClient,
    prompt_sha256,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "apps/api/tests/fixtures/notes_eval_2026_09.json"
RECORD_DIR = ROOT / "apps/api/tests/fixtures/notes_eval_recorded"


def _private_eval_paths(directory: Path) -> tuple[Path, Path, Path]:
    base = directory.resolve(strict=True)
    if not base.is_dir() or base.stat().st_mode & 0o077:
        raise ValueError(
            "The private eval directory must be accessible only to its owner."
        )
    if any((parent / ".git").exists() for parent in (base, *base.parents)):
        raise ValueError("The private eval directory must be outside any Git checkout.")
    cases, recordings, reports = (
        base / "cases.json",
        base / "recordings",
        base / "reports",
    )
    if any(path.is_symlink() for path in (cases, recordings, reports)):
        raise ValueError("Private eval inputs and outputs must not be symbolic links.")
    return cases, recordings, reports


def _eval_cases(fixture: Path) -> list[EvalCase]:
    cases = load_cases(fixture)
    if fixture == FIXTURE and any(case.source == SOURCE_REAL for case in cases):
        raise ValueError("Real cases require a private eval directory.")
    return cases


#: US dollars per million tokens, in and out (docs/claude-api-review.md, 31 Aug 2026).
PRICES: dict[str, tuple[float, float]] = {
    "claude-sonnet-5": (2.0, 10.0),
    "claude-haiku-4-5-20251001": (1.0, 5.0),
}


async def run(
    model: str,
    passes: int,
    budget: float,
    concurrency: int,
    reasoning: str,
    fixture: Path,
    record_dir: Path,
) -> None:
    cases = _eval_cases(fixture)
    price_in, price_out = PRICES[model]
    results: dict[str, list[Any]] = {case.id: [] for case in cases}
    ledger = {"inputTokens": 0, "outputTokens": 0, "costUsd": 0.0}
    gate = asyncio.Semaphore(concurrency)

    async def one(case_id: str, text: str) -> Any:
        async with gate:
            client = AnthropicNotesReaderClient(
                model_name=model, use_configured_reasoning=reasoning == "configured"
            )
            try:
                outcome: Any = await client.read(text)
            except Exception as exc:  # noqa: BLE001 — record the failure, keep going
                outcome = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            usage = client.last_usage
            tokens_in = int(usage.get("input_tokens") or 0)
            tokens_out = int(usage.get("output_tokens") or 0)
            ledger["inputTokens"] += tokens_in
            ledger["outputTokens"] += tokens_out
            ledger["costUsd"] += (
                tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out
            )
            return outcome

    done = 0
    for index in range(passes):
        outcomes = await asyncio.gather(*(one(case.id, case.text) for case in cases))
        for case, outcome in zip(cases, outcomes, strict=True):
            results[case.id].append(outcome)
        done = index + 1
        per_pass = ledger["costUsd"] / done
        print(f"pass {done}: ${ledger['costUsd']:.2f} so far (${per_pass:.2f} a pass)")
        if ledger["costUsd"] + per_pass > budget and done < passes:
            print(f"stopping: another pass would pass the ${budget:.2f} budget")
            break

    recording = {
        "model": model,
        "promptVersion": PROMPT_VERSION,
        # Batch 307: the words this run was sent, so CI can tell when they change.
        "promptSha256": prompt_sha256(),
        "reasoning": reasoning,
        "passes": done,
        "recordedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "usage": {**ledger, "costUsd": round(float(ledger["costUsd"]), 4)},
        "cases": results,
    }
    record_dir.mkdir(parents=True, exist_ok=True)
    out = record_dir / f"{model}.json"
    if out.is_symlink():
        raise ValueError("The recording file must not be a symbolic link.")
    out.write_text(json.dumps(recording, indent=1, ensure_ascii=False) + "\n")
    scores = [score_pass(cases, readings) for readings in recorded_passes(recording)]
    failures = gate_failures(scores)
    print(f"wrote {out.name}; gate {'met' if not failures else 'NOT MET'}")
    for failure in failures:
        print(f"  {failure}")


def report(fixture: Path, record_dir: Path, report_dir: Path) -> None:
    cases = _eval_cases(fixture)
    labelled_by = str(json.loads(fixture.read_text(encoding="utf-8"))["labelledBy"])
    runs = []
    not_rerun = []
    for path in sorted(record_dir.glob("*.json")):
        recording = json.loads(path.read_text(encoding="utf-8"))
        # Batch 303: a recording answers the prompt it was made under. One made under
        # an earlier prompt is named in the report, not scored against today's cases.
        if stale_recording_reason(recording) is not None:
            not_rerun.append(recording)
            continue
        runs.append(
            (
                recording,
                [
                    score_pass(cases, readings)
                    for readings in recorded_passes(recording)
                ],
            )
        )
    now = datetime.now(UTC)
    text = render_report(
        cases,
        runs,
        generated=now.strftime("Generated %-d %b %Y %H:%M UTC"),
        labelled_by=labelled_by,
        not_rerun=not_rerun,
    )
    report_dir.mkdir(parents=True, exist_ok=True)
    out = report_dir / f"notes-reader-eval-{now:%Y-%m-%d}.md"
    if out.is_symlink():
        raise ValueError("The report file must not be a symbolic link.")
    out.write_text(text + "\n")
    print(f"wrote {out.name}")


def publish(
    model: str,
    private_fixture: Path,
    private_recordings: Path,
    *,
    fixture: Path = FIXTURE,
    record_dir: Path = RECORD_DIR,
) -> None:
    """The invented cases' half of a private run, with no second paid run (Batch 338)."""
    public = {case.id: case for case in _eval_cases(fixture)}
    if any(case.source == SOURCE_REAL for case in public.values()):
        raise ValueError("A real case never leaves the private directory.")
    private = {case.id: case for case in load_cases(private_fixture)}
    if any(private.get(case_id) != case for case_id, case in public.items()):
        raise ValueError("The private directory's invented cases differ from these.")
    recording = json.loads(
        (private_recordings / f"{model}.json").read_text(encoding="utf-8")
    )
    missing = sorted(set(public) - set(recording["cases"]))
    if missing:
        raise ValueError(f"The private run has no reading for {', '.join(missing)}.")
    recording["cases"] = {
        case_id: readings
        for case_id, readings in recording["cases"].items()
        if case_id in public
    }
    out = record_dir / f"{model}.json"
    out.write_text(
        json.dumps(recording, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"wrote {out.name}: {len(recording['cases'])} invented cases")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-dir", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run")
    run_parser.add_argument("--model", required=True, choices=sorted(PRICES))
    run_parser.add_argument("--passes", type=int, default=3)
    run_parser.add_argument("--budget", type=float, required=True)
    run_parser.add_argument("--concurrency", type=int, default=5)
    run_parser.add_argument(
        "--reasoning", choices=("configured", "none"), default="configured"
    )
    sub.add_parser("report")
    publish_parser = sub.add_parser("publish")
    publish_parser.add_argument("--model", required=True, choices=sorted(PRICES))
    args = parser.parse_args()
    if args.command == "publish" and args.private_dir is None:
        parser.error("publish copies from a private run: pass --private-dir.")
    fixture, record_dir, report_dir = FIXTURE, RECORD_DIR, ROOT / "docs/reviews"
    if args.private_dir is not None:
        try:
            fixture, record_dir, report_dir = _private_eval_paths(
                args.private_dir.expanduser()
            )
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        if args.command != "publish":
            os.umask(0o077)
    if args.command == "publish":
        publish(args.model, fixture, record_dir)
    elif args.command == "run":
        asyncio.run(
            run(
                args.model,
                args.passes,
                args.budget,
                args.concurrency,
                args.reasoning,
                fixture,
                record_dir,
            )
        )
    else:
        report(fixture, record_dir, report_dir)
