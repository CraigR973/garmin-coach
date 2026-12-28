"""Batch 270 — a two-day Garmin recalibration must not restructure a build week.

A ``rearrange_proposal`` once fired on a cluster of three Reds and proposed moving Mark's
VO2 session, though **two of its three days were the band excursion Batch 271 detects**:
Garmin's floor rose for exactly two days while his own reading held. He declined it.

The nights are the invented series of ``tests/moved_band.py``, the same shape: two Reds of
the band's making, then two genuine ones.
"""

from __future__ import annotations

from datetime import date, timedelta

from src.services.chronic_patterns import (
    BAND_ARTIFACT_EXCLUSION_LIMIT,
    CHRONIC_ACTION_RED_THRESHOLD,
    RecoveryDay,
    RedDayEvidence,
    _qualify_red_morning,
    _red_day_evidence,
)
from tests.moved_band import CRASH, FLOOR_RAISED, FLOOR_STILL_RAISED, SERIES, STILL_LOW

AS_OF = CRASH
#: The three Reds a proposal would fire on.
CLUSTER = (FLOOR_RAISED, FLOOR_STILL_RAISED, CRASH)


def _recovery_days() -> list[RecoveryDay]:
    return [
        RecoveryDay(
            calendar_date=day,
            hrv_7_day_avg_ms=weekly,
            hrv_last_night_avg_ms=overnight,
            hrv_status="unbalanced" if overnight < floor or weekly < floor else "balanced",
            hrv_baseline_low_ms=floor,
            hrv_baseline_high_ms=ceiling,
            resting_heart_rate_bpm=52,
        )
        for day, overnight, weekly, floor, ceiling in SERIES
    ]


def _evidence() -> dict[date, RedDayEvidence]:
    return _red_day_evidence(_recovery_days(), manual_rows=[], baselines={})


def _counted(days: tuple[date, ...], evidence: dict[date, RedDayEvidence]) -> int:
    remaining = BAND_ARTIFACT_EXCLUSION_LIMIT
    counted = 0
    for day in reversed(days):
        q = _qualify_red_morning(
            day,
            evidence.get(day),
            as_of=AS_OF,
            allow_acute_exclusion=True,
            allow_training_debt_exclusion=True,
            allow_band_artifact_exclusion=remaining > 0,
        )
        if q.classification == "garmin_band_artifact":
            remaining -= 1
        if q.counts_toward_cluster:
            counted += 1
    return counted


def test_the_two_excursion_days_are_classified_as_artifacts() -> None:
    evidence = _evidence()
    assert evidence[FLOOR_RAISED].band_artifact is True
    assert evidence[FLOOR_STILL_RAISED].band_artifact is True
    assert evidence[FLOOR_RAISED].band_artifact_reason is not None


def test_the_genuine_reds_are_not_artifacts() -> None:
    """Overnight 48 and 50 against a floor of 57 that did not move."""
    evidence = _evidence()
    assert evidence[CRASH].band_artifact is False
    assert evidence[STILL_LOW].band_artifact is False


def test_the_cluster_no_longer_reaches_the_rearrange_threshold() -> None:
    """Three Reds counted 3 and fired a proposal; they must now count 1."""
    counted = _counted(CLUSTER, _evidence())
    assert counted == 1
    assert counted < CHRONIC_ACTION_RED_THRESHOLD


def test_two_genuine_reds_still_fire() -> None:
    """The rail this batch must not weaken."""
    counted = _counted((CRASH, STILL_LOW), _evidence())
    assert counted == 2
    assert counted >= CHRONIC_ACTION_RED_THRESHOLD


def test_an_artifact_and_a_genuine_red_together_do_not_fire() -> None:
    counted = _counted((FLOOR_STILL_RAISED, CRASH), _evidence())
    assert counted == 1
    assert counted < CHRONIC_ACTION_RED_THRESHOLD


def test_the_artifact_budget_is_its_own_and_is_capped() -> None:
    """It must not draw on the shared acute/training-debt allowance, and it must
    not be unbounded — a window of all-artifact Reds is likelier a detector fault
    than a vendor event, and should surface rather than be absorbed."""
    evidence = _evidence()
    artifact_days = tuple(day for day, e in sorted(evidence.items()) if e.band_artifact)
    for day in artifact_days:
        capped = _qualify_red_morning(
            day,
            evidence[day],
            as_of=AS_OF,
            allow_acute_exclusion=True,
            allow_training_debt_exclusion=True,
            allow_band_artifact_exclusion=False,
        )
        assert capped.counts_toward_cluster is True
        assert capped.classification == "band_artifact_exclusion_cap_reached"


def test_the_artifact_does_not_spend_a_shared_exclusion() -> None:
    """An artifact day that also carries an acute check-in tag stays an artifact.

    Otherwise a mis-measured Red would consume the one allowance reserved for a
    Red whose strain was real and whose cause was merely explained.
    """
    evidence = _evidence()
    tagged = RedDayEvidence(
        calendar_date=FLOOR_RAISED,
        hrv_ms=evidence[FLOOR_RAISED].hrv_ms,
        hrv_status="unbalanced",
        hrv_floor_ms=58.0,
        check_in_reasons=("alcohol",),
        band_artifact=True,
        band_artifact_reason="floor moved, reading held",
    )
    q = _qualify_red_morning(
        FLOOR_RAISED,
        tagged,
        as_of=AS_OF,
        allow_acute_exclusion=True,
        allow_training_debt_exclusion=True,
        allow_band_artifact_exclusion=True,
    )
    assert q.classification == "garmin_band_artifact"
    assert q.counts_toward_cluster is False


def test_the_reason_is_inspectable_in_the_packet() -> None:
    evidence = _evidence()
    q = _qualify_red_morning(
        FLOOR_RAISED,
        evidence[FLOOR_RAISED],
        as_of=AS_OF,
        allow_acute_exclusion=True,
        allow_training_debt_exclusion=True,
    )
    packet = q.to_packet()
    assert packet["garminBandArtifact"]["detected"] is True
    assert packet["garminBandArtifact"]["reason"]
    assert packet["classification"] == "garmin_band_artifact"


def test_a_day_with_no_evidence_still_counts() -> None:
    """Unchanged behaviour: an unexplained Red is not made to vanish."""
    q = _qualify_red_morning(
        AS_OF - timedelta(days=1),
        None,
        as_of=AS_OF,
        allow_acute_exclusion=True,
        allow_training_debt_exclusion=True,
    )
    assert q.counts_toward_cluster is True
    assert q.classification == "unexplained_red"
