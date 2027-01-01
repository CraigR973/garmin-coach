"""What of the stored morning the brief's model is shown (Batch 396).

The model was handed two things it must not use and then told not to use them:

* **the age band of a sleep stage.** Since Batch 369.3 (Craig, 3 Nov 2026) a stage is judged
  against his own usual range only, but the packet still carried the band in four places, and
  ``METRIC_STATEMENT_RULE`` (shared with Trends) asks for "both of its halves and their
  numbers" of a statement whose first half is the band. 14 of the 21 briefs from 11 Nov to
  1 Dec set a stage against it;
* **the mean beside every median.** His usual is the median. On 29 Nov the brief printed the
  mean, rounded a point above it, next to the gap measured from the median.

Neither reaches the model now. The stored packet is untouched: the metrics table, Trends, the
coach and the daily reviewer read what they read before, and the prompt's words are the same.

Batch 399 adds one thing the model is told: last night's total for the stage percentages
(measured sleep, deep + light + REM + awake), after the basis it is asked to state
(``ageComparison.sleepStagePctBasis``, the same sentence as a stage row's ``basis``). The
prompt asks for that total, and the morning held no figure for it: on 2 Dec 2026 the brief
gave the time asleep, which leaves the awake minutes out.

Batch 425 adds another: beside each thing on record that came after a dip in his 7-day HRV had
begun, a line saying so, as the reads after exercise have had since Batch 421. The count it is
worked out from stays out of the view.

Pure: no database, no model call.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from src.services.age_norms import SLEEP_STAGE_PCT_BASIS_NOTE
from src.services.dumbbell_line import PACKET_KEY as DUMBBELL_PACKET_KEY
from src.services.metric_statements import personal_statement
from src.services.return_floor_line import LONG_PACKET_KEY
from src.services.ride_read_facts import hrv_low_since, told_what_came_after
from src.services.verdict_grading import HRV_LOW_MORNINGS

#: ``ageComparison.sleepRows`` that are stages; sleep length and restless moments are not.
STAGE_KEYS: Final = frozenset(
    {"deep_sleep_pct", "light_sleep_pct", "rem_sleep_pct", "awake_sleep_pct"}
)
_STAGE_FIELDS: Final = ("metricKey", "label", "value", "unit")
_HRV_WEEK: Final = "hrv_7_day_avg_ms"
#: Batch 399: said after the stage basis, with the stored ``sleep.measuredSleepMin``.
_TOTAL_SENTENCE: Final = "Last night that total was {minutes} minutes."


def _total_sentence(packet: Mapping[str, Any]) -> str | None:
    sleep = packet.get("sleep")
    total = sleep.get("measuredSleepMin") if isinstance(sleep, Mapping) else None
    if not isinstance(total, int) or isinstance(total, bool) or total <= 0:
        return None
    return _TOTAL_SENTENCE.format(minutes=total)


def stage_basis(packet: Mapping[str, Any]) -> str | None:
    """The stage basis the model reads, with last night's total; None without a total."""

    sentence = _total_sentence(packet)
    return None if sentence is None else f"{SLEEP_STAGE_PCT_BASIS_NOTE} {sentence}"


def _with_total(basis: Any, sentence: str) -> Any:
    if not isinstance(basis, str) or not basis.strip() or sentence in basis:
        return basis
    return f"{basis} {sentence}"


def _without(value: Mapping[str, Any], *names: str) -> dict[str, Any]:
    return {key: item for key, item in value.items() if key not in names}


def _comparison(row: Any) -> Any:
    """A baseline comparison: the median is his usual, so the mean beside it goes."""

    if not isinstance(row, Mapping):
        return row
    return _without(row, "baselineMean") if row.get("baselineMedian") is not None else dict(row)


def _metric_row(row: Any) -> Any:
    return _without(_comparison(row), "ageFrame") if isinstance(row, Mapping) else row


def _band(key: str, row: Any) -> Any:
    if not isinstance(row, Mapping):
        return row
    # HRV_USUAL_RULE: his usual HRV is acutePhysiology.overnightHrv.usualMs; this median and
    # mean are working, never his usual.
    if key == _HRV_WEEK:
        return _without(row, "median", "mean")
    return _without(row, "mean") if row.get("median") is not None else dict(row)


def _stage_row(row: Any) -> Any:
    if not isinstance(row, Mapping) or row.get("metricKey") not in STAGE_KEYS:
        return row
    return {name: row[name] for name in _STAGE_FIELDS if name in row}


def _age_comparison(value: Any) -> Any:
    if not isinstance(value, Mapping):
        return value
    view = _without(value, "sleepBandBasis")
    if isinstance(view.get("sleepRows"), list):
        view["sleepRows"] = [_stage_row(row) for row in view["sleepRows"]]
    return view


def _yesterday(value: Any) -> Any:
    if not isinstance(value, Mapping):
        return value
    cost = value.get("wholeDayCost")
    baselines = cost.get("baselines") if isinstance(cost, Mapping) else None
    if not isinstance(cost, Mapping) or not isinstance(baselines, Mapping):
        return value
    compared = {name: _comparison(row) for name, row in baselines.items()}
    return {**value, "wholeDayCost": {**cost, "baselines": compared}}


def without_low_mornings(packet: Mapping[str, Any]) -> dict[str, Any]:
    """The stored morning less the count a dip's first day is worked out from (Batch 424).

    The reads after exercise work the day out from it. The brief is given the line that comes of
    it instead (Batch 425), and the chat neither: it has its own signed-off rule for a dip and
    what is on record."""

    verdict = packet.get("verdict")
    graded = verdict.get("graded") if isinstance(verdict, Mapping) else None
    references = graded.get("references") if isinstance(graded, Mapping) else None
    if not isinstance(references, Mapping) or HRV_LOW_MORNINGS not in references:
        return dict(packet)
    assert isinstance(verdict, Mapping) and isinstance(graded, Mapping)
    kept = _without(references, HRV_LOW_MORNINGS)
    return {**packet, "verdict": {**verdict, "graded": {**graded, "references": kept}}}


def morning_model_view(packet: Mapping[str, Any]) -> dict[str, Any]:
    """The stored morning as the brief's model reads it. ``packet`` is never changed."""

    view = without_low_mornings(packet)
    # Batch 405: whether his dumbbells are on his watch is for the app's own line.
    view.pop(DUMBBELL_PACKET_KEY, None)
    # Batch 420: the sessions already carry the long ride at the length he is sent; the line
    # that says why is the app's.
    view.pop(LONG_PACKET_KEY, None)
    # Batch 425: what on record came after the dip had begun says so.
    record = view.get("recordedDisruptions")
    if isinstance(record, Mapping):
        view["recordedDisruptions"] = told_what_came_after(record, hrv_low_since(packet))
    rows = view.get("metricsVsBaselines")
    if isinstance(rows, list):
        view["metricsVsBaselines"] = [_metric_row(row) for row in rows]
    bands = view.get("personalBaselines")
    if isinstance(bands, Mapping):
        view["personalBaselines"] = {key: _band(key, row) for key, row in bands.items()}
    statements = view.get("metricStatements")
    if isinstance(statements, list):
        halves = [personal_statement(item) for item in statements if isinstance(item, Mapping)]
        view["metricStatements"] = [half for half in halves if half is not None]
    if "ageComparison" in view:
        view["ageComparison"] = _age_comparison(view["ageComparison"])
    if "yesterdayLoad" in view:
        view["yesterdayLoad"] = _yesterday(view["yesterdayLoad"])
    sentence = _total_sentence(packet)
    if sentence is not None:
        comparison = view.get("ageComparison")
        if isinstance(comparison, dict) and "sleepStagePctBasis" in comparison:
            basis = _with_total(comparison["sleepStagePctBasis"], sentence)
            view["ageComparison"] = {**comparison, "sleepStagePctBasis": basis}
        if isinstance(view.get("metricsVsBaselines"), list):
            view["metricsVsBaselines"] = [
                {**row, "basis": _with_total(row["basis"], sentence)}
                if isinstance(row, Mapping)
                and row.get("metricKey") in STAGE_KEYS
                and "basis" in row
                else row
                for row in view["metricsVsBaselines"]
            ]
    return view
