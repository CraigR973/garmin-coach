"""What was ridden of each planned step (Batch 414, item e77ef602). Pure.

The planned clock lays every step out whether or not he rode it. A ride that stopped before
its cool-down was read as if the cool-down had been ridden, and a short outdoor ride with no
power meter was summed up as "0 on target, 0 over, 0 under". Each step now carries the
seconds recorded inside it, and the summary says when there was nothing to grade.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.services.fixed_power import fixed_power_check
from src.services.ride_intervals import segment_ride_intervals, step_ridden, summarize_execution

# FTP 100, so a step held at N watts reads exactly N% FTP.
_FTP = 100


@dataclass
class _Sample:
    sample_index: int
    elapsed_sec: float | None
    power_watts: float | None
    heart_rate_bpm: float | None = None
    cadence_rpm: float | None = None
    moving_duration_sec: float | None = None


def _trace(*segments: tuple[int, float | None]) -> list[_Sample]:
    """Per-second samples from ``(seconds, power)`` segments."""

    samples: list[_Sample] = []
    for seconds, power in segments:
        for _ in range(seconds):
            index = len(samples)
            samples.append(_Sample(index, float(index), power, 120.0, 88.0))
    return samples


def _step(label: str, seconds: int, pct: int, *, phase: str = "interval") -> dict[str, Any]:
    return {
        "label": label,
        "phase": phase,
        "kind": "steady",
        "durationSec": seconds,
        "powerStartPct": pct,
        "powerEndPct": pct,
    }


def _ir(*steps: dict[str, Any]) -> dict[str, Any]:
    return {"version": 1, "steps": list(steps)}


_PLAN = _ir(
    _step("Warm-up", 600, 55, phase="warmup"),
    _step("Block 1", 1200, 72),
    _step("Block 2", 1200, 72),
    _step("Cool-down", 600, 50, phase="cooldown"),
)


def test_a_ride_that_stopped_early_carries_what_was_recorded_of_each_step() -> None:
    intervals = segment_ride_intervals(_trace((600, 55), (1200, 72), (720, 72)), _PLAN, _FTP)

    assert [item["recordedSec"] for item in intervals] == [600, 1200, 720, 0]
    assert [item["plannedSec"] for item in intervals] == [600, 1200, 1200, 600]
    # The step's own length is untouched: the page and the progress signal read it.
    assert [item["durationSec"] for item in intervals] == [600, 1200, 1200, 600]
    assert [step_ridden(item) for item in intervals] == ["whole", "whole", "part", "none"]


def test_the_phrases_give_both_lengths_when_a_step_was_cut_short() -> None:
    intervals = segment_ride_intervals(_trace((600, 55), (1200, 72), (720, 72)), _PLAN, _FTP)
    execution = summarize_execution(intervals, whole_ride_avg_power_watts=68)

    whole, short = execution["workIntervals"]
    assert whole.startswith("20 min Block 1: target 72% FTP, held 72.0% FTP")
    assert short.startswith("12 of 20 min Block 2: target 72% FTP, held 72.0% FTP")


def test_a_work_step_with_nothing_recorded_is_said_to_be_not_ridden() -> None:
    intervals = segment_ride_intervals(_trace((600, 55), (1200, 72)), _PLAN, _FTP)
    execution = summarize_execution(intervals, whole_ride_avg_power_watts=66)

    assert execution["workIntervals"][1] == "20 min Block 2: not ridden"
    assert execution["notRiddenCount"] == 1
    assert execution["ungradedCount"] == 0
    assert execution["summary"] == (
        "2 work interval(s): 1 on target, 0 over, 0 under, 1 not ridden; no fade."
    )


def test_a_few_seconds_into_a_step_is_not_a_step_ridden() -> None:
    intervals = segment_ride_intervals(_trace((600, 55), (1200, 72), (6, 72)), _PLAN, _FTP)

    assert intervals[2]["recordedSec"] == 6
    assert step_ridden(intervals[2]) == "none"


def test_a_ride_with_no_power_says_so_and_counts_nothing_against_the_target() -> None:
    intervals = segment_ride_intervals(_trace((640, None)), _PLAN, _FTP)
    execution = summarize_execution(intervals, whole_ride_avg_power_watts=None)

    assert execution["summary"] == (
        "2 work interval(s), and no power was recorded, so none of them can be graded."
    )
    assert "0 on target" not in execution["summary"]
    assert execution["workIntervals"] == [
        "20 min Block 1: not ridden",
        "20 min Block 2: not ridden",
    ]
    # "0 of 2 on target" would be a figure for something nobody measured.
    assert "provenance" not in execution
    # The keys other readers ask for are still there.
    assert (execution["workIntervalCount"], execution["onTargetCount"]) == (2, 0)


def test_a_step_ridden_without_a_power_meter_says_no_power_was_recorded() -> None:
    intervals = segment_ride_intervals(_trace((600, None), (1200, None)), _PLAN, _FTP)
    execution = summarize_execution(intervals, whole_ride_avg_power_watts=None)

    assert execution["workIntervals"][0] == (
        "20 min Block 1: target 72% FTP, no power recorded, average heart rate 120 bpm"
    )


def test_a_whole_ride_reads_as_it_always_did() -> None:
    trace = _trace((600, 55), (1200, 72), (1200, 72), (600, 50))
    intervals = segment_ride_intervals(trace, _PLAN, _FTP)
    execution = summarize_execution(intervals, whole_ride_avg_power_watts=66)

    assert [step_ridden(item) for item in intervals] == ["whole"] * 4
    assert execution["summary"] == "2 work interval(s): 2 on target, 0 over, 0 under; no fade."
    assert execution["notRiddenCount"] == 0
    assert execution["provenance"][0]["value"] == 2


def test_seconds_lost_at_the_end_are_not_a_step_cut_short() -> None:
    trace = _trace((600, 55), (1200, 72), (1200, 72), (578, 50))
    intervals = segment_ride_intervals(trace, _PLAN, _FTP)

    assert intervals[3]["recordedSec"] == 578
    assert step_ridden(intervals[3]) == "whole"


def test_the_moving_clock_is_the_one_measured_when_the_trace_carries_it() -> None:
    """A pause must not count as time ridden: he stopped 100 s, then rode on."""

    samples = _trace((600, 55), (1200, 72), (600, 72))
    for sample in samples:
        assert sample.elapsed_sec is not None
        sample.moving_duration_sec = sample.elapsed_sec
        if sample.sample_index >= 900:
            sample.elapsed_sec += 100
    intervals = segment_ride_intervals(samples, _PLAN, _FTP)

    assert [item["recordedSec"] for item in intervals] == [600, 1200, 600, 0]


def test_the_fixed_power_check_counts_only_the_minutes_he_rode() -> None:
    plan = _ir(_step("Zone 2", 2700, 66), _step("Cool-down", 600, 50, phase="cooldown"))

    ridden = fixed_power_check(segment_ride_intervals(_trace((1500, 66)), plan, _FTP))
    assert ridden is not None and ridden["minutes"] == 25.0

    too_short = segment_ride_intervals(_trace((900, 66)), plan, _FTP)
    assert fixed_power_check(too_short) is None


def test_steps_stored_before_this_batch_still_read() -> None:
    """The reviews and the progress signal read rides stored with no recorded seconds."""

    stored = segment_ride_intervals(_trace((600, 55), (1500, 66)), _ir(_step("Z2", 2100, 66)), _FTP)
    for item in stored:
        del item["recordedSec"], item["plannedSec"]

    assert step_ridden(stored[0]) == "whole"
    check = fixed_power_check(stored)
    assert check is not None and check["minutes"] == 35.0
