import json
import sys
import types
import uuid
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection, async_sessionmaker

from src.models.coaching import (
    DAILY_METRIC_PHASE_MORNING as MORNING,
)
from src.models.coaching import (
    DAILY_METRIC_PHASE_SETTLED as SETTLED,
)
from src.models.coaching import Activity, ActivityTimeSeries, DailyMetric, Sleep
from src.models.profile import Profile, UserRole
from src.services.garmin_sync import (
    GarminActivityPayloads,
    GarminConnectClient,
    GarminCredentials,
    GarminDailyPayloads,
    GarminLoginError,
    GarminSyncService,
    GarminTransientError,
    parse_activity_summary_fields,
    parse_activity_timeseries_fields,
    parse_daily_metric_fields,
    parse_metric_descriptor_keys,
    parse_sleep_fields,
)
from tests.garmin_fixture_ids import GARMIN_TEST_ACTIVITY_ID, GARMIN_TEST_PROFILE_PK

FIXTURES = Path(__file__).parent / "fixtures" / "garmin"


def load_fixture(name: str) -> object:
    return json.loads((FIXTURES / name).read_text())


def daily_payloads() -> GarminDailyPayloads:
    return GarminDailyPayloads(
        training_readiness=load_fixture("training_readiness.json"),
        sleep=load_fixture("sleep.json"),
        hrv=load_fixture("hrv.json"),
        body_battery=load_fixture("body_battery.json"),
        rhr=load_fixture("rhr.json"),
        weigh_ins=load_fixture("weigh_ins.json"),
        max_metrics_vo2=load_fixture("max_metrics_vo2.json"),
        training_status=load_fixture("training_status.json"),
        stress=load_fixture("stress.json"),
    )


def test_parse_daily_metric_fields_from_representative_garmin_fixtures() -> None:
    fields = parse_daily_metric_fields(date(2026, 6, 18), daily_payloads())

    assert fields["readiness_score"] == 43
    assert fields["readiness_level"] == "POOR"
    assert fields["readiness_sleep_score"] == 71
    assert fields["recovery_time_min"] == 690
    assert fields["acute_load"] == 342.5
    assert fields["training_status"] == "PRODUCTIVE_9"
    assert fields["hrv_last_night_avg_ms"] == 51
    assert fields["hrv_weekly_avg_ms"] == 54
    assert fields["hrv_status"] == "BALANCED"
    assert fields["hrv_baseline_low_ms"] == 43
    assert fields["hrv_baseline_high_ms"] == 61
    assert fields["resting_heart_rate_bpm"] == 56
    assert fields["stress_avg"] == 21
    assert fields["body_battery_charged"] == 51
    assert fields["body_battery_drained"] == 17
    assert fields["body_battery_end"] == 69
    assert fields["weight_kg"] == pytest.approx(73.5)
    assert fields["vo2max"] == pytest.approx(47.25)
    assert fields["raw_payload"]["training_readiness"]["recoveryTime"] == 690


def test_parse_sleep_fields_from_representative_garmin_fixture() -> None:
    fields = parse_sleep_fields(load_fixture("sleep.json"))

    assert fields["calendar_date"] == date(2026, 6, 18)
    assert fields["sleep_start_utc"] == datetime(2026, 6, 17, 22, 50)
    assert fields["sleep_end_utc"] == datetime(2026, 6, 18, 5, 15)
    assert fields["score"] == 71
    # age_adjusted_score is no longer baked at sync (was a flat +4). It is a real
    # age-band recompute needing profile age/sex, done at analysis time and
    # written back to the row there (Batch 61 #135), so sync omits it entirely.
    assert "age_adjusted_score" not in fields
    assert fields["qualifier"] == "FAIR"
    assert fields["duration_sec"] == 23100
    assert fields["rem_sleep_sec"] == 4800
    assert fields["average_spo2_pct"] == 96.5
    assert fields["lowest_spo2_pct"] == 90
    assert fields["average_respiration"] == 14.25
    assert fields["resting_heart_rate_bpm"] == 53
    assert fields["avg_overnight_hrv_ms"] == 51
    assert fields["hrv_status"] == "BALANCED"
    assert fields["restless_moments_count"] == 19


def test_parse_activity_summary_and_timeseries_channels() -> None:
    activity = load_fixture("activities.json")[0]  # type: ignore[index]
    details = load_fixture("activity_details.json")
    expected_channels = load_fixture("activity_metric_channels.json")

    summary = parse_activity_summary_fields(activity)
    rows = parse_activity_timeseries_fields(details)  # type: ignore[arg-type]

    assert summary["garmin_activity_id"] == GARMIN_TEST_ACTIVITY_ID
    assert summary["garmin_activity_uuid"] == "00000000-0000-4000-8000-000000000011"
    assert summary["activity_type"] == "indoor_cycling"
    assert summary["start_utc"] == datetime(2026, 6, 18, 14, 30)
    assert summary["avg_power_watts"] == 158
    assert summary["normalized_power_watts"] == 172
    assert summary["aerobic_training_effect"] == pytest.approx(2.6)
    assert summary["avg_cadence_rpm"] == pytest.approx(87.25)
    assert summary["exclude_from_recovery"] is False
    assert parse_metric_descriptor_keys(details) == expected_channels  # type: ignore[arg-type]

    assert len(rows) == 2
    assert rows[0]["sample_index"] == 0
    assert rows[0]["timestamp_utc"] == datetime(2026, 6, 18, 14, 30)
    assert rows[0]["power_watts"] == 160
    assert rows[0]["heart_rate_bpm"] == 128
    assert rows[0]["cadence_rpm"] == 86
    assert rows[1]["respiration"] == 26.25
    assert rows[1]["performance_condition"] == -2
    assert rows[1]["available_stamina"] == 95
    assert rows[1]["potential_stamina"] == 97


def _force_tty(monkeypatch: pytest.MonkeyPatch, *, interactive: bool) -> None:
    """Pin whether a human could answer Garmin's MFA prompt.

    pytest replaces stdin with a non-tty capture object, so without this every
    credentialed-login test would take Batch 267's refusal path by accident
    rather than on purpose.
    """
    monkeypatch.setattr(
        "src.services.garmin_sync._interactive_mfa_available",
        lambda: interactive,
    )


def test_garmin_login_error_does_not_expose_credentials(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class BrokenGarmin:
        def __init__(self, email: str, password: str) -> None:
            self.email = email
            self.password = password

        def login(self, tokenstore: str) -> None:  # noqa: ARG002
            raise RuntimeError(f"bad login for {self.email} with {self.password}")

    _force_tty(monkeypatch, interactive=True)
    credentials = GarminCredentials(
        email="mark@example.com",
        password="super-secret-password",
        tokenstore=tmp_path / "garmin",
    )
    client = GarminConnectClient(credentials)

    with pytest.raises(GarminLoginError) as exc_info:
        client._fresh_login(BrokenGarmin, str(credentials.tokenstore))

    message = str(exc_info.value)
    assert "super-secret-password" not in message
    assert "mark@example.com" not in message


def test_garmin_rate_limit_never_escalates_to_a_credentialed_login(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Batch 267: the 2026-09-20 sequence, replayed.

    Garmin 429s the token login. Before the fix that fell through to a full
    password login, whose MFA challenge Garmin answered by emailing Mark a code.
    """
    from garminconnect.exceptions import GarminConnectTooManyRequestsError

    credentialed: list[str] = []

    class RateLimitedGarmin:
        def __init__(self, email: str = "", password: str = "", **_kw: object) -> None:
            if email or password:
                credentialed.append(email)

        def login(self, _tokenstore: str) -> None:
            raise GarminConnectTooManyRequestsError(
                "Mobile login returned 429 — IP rate limited by Garmin"
            )

    monkeypatch.setitem(
        sys.modules,
        "garminconnect",
        types.SimpleNamespace(Garmin=RateLimitedGarmin),
    )
    _force_tty(monkeypatch, interactive=True)
    client = GarminConnectClient(
        GarminCredentials(
            email="mark@example.com",
            password="super-secret-password",
            tokenstore=tmp_path / "garmin",
            tokenstore_b64="x" * 600,
        )
    )

    with pytest.raises(GarminTransientError):
        client.login()

    assert credentialed == []


def test_garmin_credentialed_login_refuses_without_a_terminal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Batch 267: off a TTY the MFA prompt is unreachable, so the login never starts."""
    prompted: list[str] = []
    constructed: list[str] = []

    class MfaGarmin:
        def __init__(self, email: str = "", password: str = "", **_kw: object) -> None:
            constructed.append(email)

        def login(self, _tokenstore: str) -> None:
            raise AssertionError("a credentialed login must not be attempted")

    monkeypatch.setattr(
        "src.services.garmin_sync._read_mfa_code",
        lambda: prompted.append("asked") or "000000",
    )
    _force_tty(monkeypatch, interactive=False)
    credentials = GarminCredentials(
        email="mark@example.com",
        password="super-secret-password",
        tokenstore=tmp_path / "garmin",
    )
    client = GarminConnectClient(credentials)

    with pytest.raises(GarminLoginError) as exc_info:
        client._fresh_login(MfaGarmin, str(credentials.tokenstore))

    assert prompted == []
    assert constructed == []
    assert "GARMIN_TOKENSTORE_B64" in str(exc_info.value)


def test_garmin_genuine_rejection_still_reaches_a_fresh_login(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Batch 267 narrows the fallback; it does not remove it."""
    credentialed: list[str] = []

    class RejectingGarmin:
        def __init__(self, email: str = "", password: str = "", **_kw: object) -> None:
            self.email = email
            if email:
                credentialed.append(email)

        def login(self, _tokenstore: str) -> None:
            if not self.email:
                raise RuntimeError("token rejected")

    monkeypatch.setitem(
        sys.modules,
        "garminconnect",
        types.SimpleNamespace(Garmin=RejectingGarmin),
    )
    _force_tty(monkeypatch, interactive=True)
    client = GarminConnectClient(
        GarminCredentials(
            email="mark@example.com",
            password="super-secret-password",
            tokenstore=tmp_path / "garmin",
            tokenstore_b64="x" * 600,
        )
    )

    assert isinstance(client.login(), RejectingGarmin)
    assert credentialed == ["mark@example.com"]


def test_garmin_login_uses_token_blob_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    calls: list[str] = []

    class TokenGarmin:
        def login(self, tokenstore: str) -> None:
            calls.append(tokenstore)

    monkeypatch.setitem(
        sys.modules,
        "garminconnect",
        types.SimpleNamespace(Garmin=TokenGarmin),
    )

    credentials = GarminCredentials(
        email="",
        password="",
        tokenstore=tmp_path / "garmin",
        tokenstore_b64="x" * 600,
    )
    client = GarminConnectClient(credentials)

    assert isinstance(client.login(), TokenGarmin)
    assert calls == ["x" * 600]


class _StubGarmin:
    """Underlying garminconnect stub recording which activities got a detail call."""

    def __init__(self, summaries: list[dict[str, object]]) -> None:
        self._summaries = summaries
        self.detail_calls: list[int] = []
        self.split_calls: list[int] = []

    def get_activities_by_date(self, _start: str, _end: str) -> list[dict[str, object]]:
        return self._summaries

    def get_activity_details(self, activity_id: int, **_kw: object) -> dict[str, object]:
        self.detail_calls.append(activity_id)
        return {"activityId": activity_id}

    def get_activity_splits(self, activity_id: int) -> dict[str, object]:
        self.split_calls.append(activity_id)
        return {
            "activityId": activity_id,
            "lapDTOs": [{"lapIndex": 1, "elapsedDuration": 600}],
        }


def _client_with_stub(stub: _StubGarmin) -> GarminConnectClient:
    client = GarminConnectClient(
        GarminCredentials(
            email="", password="", tokenstore=Path("/tmp/x"), tokenstore_b64="x" * 600
        )
    )
    client._client = stub  # bypass login()
    return client


_MIXED_SUMMARIES = [
    {"activityId": 1, "activityType": {"typeKey": "indoor_cycling"}},
    {"activityId": 2, "activityType": {"typeKey": "walking"}},
    {"activityId": 3, "activityType": {"typeKey": "breathwork"}},
    {"activityId": 4, "activityType": {"typeKey": "strength_training"}},
]


def test_fetch_activity_payloads_filters_details_by_type() -> None:
    stub = _StubGarmin(_MIXED_SUMMARIES)
    payloads = _client_with_stub(stub).fetch_activity_payloads(
        date(2025, 6, 1), date(2025, 6, 30), detail_types={"indoor_cycling", "walking"}
    )

    # All summaries are kept; only matching types incur a get_activity_details call.
    assert [s["activityId"] for s in payloads.summaries] == [1, 2, 3, 4]
    assert sorted(stub.detail_calls) == [1, 2]
    assert set(payloads.details_by_activity_id) == {1, 2}
    assert stub.split_calls == [1]
    assert set(payloads.splits_by_activity_id) == {1}


def test_fetch_activity_payloads_default_fetches_all_details() -> None:
    stub = _StubGarmin(_MIXED_SUMMARIES)
    payloads = _client_with_stub(stub).fetch_activity_payloads(date(2025, 6, 1), date(2025, 6, 30))

    assert sorted(stub.detail_calls) == [1, 2, 3, 4]  # detail_types=None => all types
    assert set(payloads.details_by_activity_id) == {1, 2, 3, 4}
    assert stub.split_calls == [1]


def test_fetch_activity_payloads_skips_all_details_when_excluded() -> None:
    stub = _StubGarmin(_MIXED_SUMMARIES)
    payloads = _client_with_stub(stub).fetch_activity_payloads(
        date(2025, 6, 1), date(2025, 6, 30), include_details=False, detail_types={"indoor_cycling"}
    )

    assert stub.detail_calls == []  # include_details=False short-circuits the filter
    assert stub.split_calls == []
    assert payloads.details_by_activity_id == {}
    assert payloads.splits_by_activity_id == {}
    assert len(payloads.summaries) == 4  # summaries still returned


@pytest.mark.asyncio
async def test_garmin_sync_upserts_without_duplicate_rows(db_conn: AsyncConnection) -> None:
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    user_id = uuid.uuid4()
    activity_payloads = GarminActivityPayloads(
        summaries=load_fixture("activities.json"),  # type: ignore[arg-type]
        details_by_activity_id={
            GARMIN_TEST_ACTIVITY_ID: load_fixture("activity_details.json"),  # type: ignore[dict-item]
        },
    )

    async with session_factory() as session:
        session.add(
            Profile(
                id=user_id,
                display_name="Garmin Sync Test",
                garmin_user_profile_pk=GARMIN_TEST_PROFILE_PK,
                role=UserRole.admin,
                timezone="Europe/London",
                is_active=True,
            )
        )
        await session.flush()

        service = GarminSyncService(session)
        await service.sync_daily(
            user_id, date(2026, 6, 18), daily_payloads(), phase=MORNING, commit=False
        )
        await service.sync_activities(user_id, activity_payloads, commit=False)
        await service.sync_daily(
            user_id, date(2026, 6, 18), daily_payloads(), phase=MORNING, commit=False
        )
        await service.sync_activities(user_id, activity_payloads, commit=False)

        metrics = (
            (await session.execute(select(DailyMetric).where(DailyMetric.user_id == user_id)))
            .scalars()
            .all()
        )
        sleeps = (
            (await session.execute(select(Sleep).where(Sleep.user_id == user_id))).scalars().all()
        )
        activities = (
            (await session.execute(select(Activity).where(Activity.user_id == user_id)))
            .scalars()
            .all()
        )
        samples = (
            (
                await session.execute(
                    select(ActivityTimeSeries).where(
                        ActivityTimeSeries.activity_id == activities[0].id
                    )
                )
            )
            .scalars()
            .all()
        )

    assert len(metrics) == 1
    assert len(sleeps) == 1
    assert len(activities) == 1
    assert len(samples) == 2


@pytest.mark.asyncio
async def test_completed_july_31_resync_settles_beside_the_wake_snapshot(
    db_conn: AsyncConnection,
) -> None:
    """Batch 180 + 205 together: the finished day lands beside the wake row.

    Batch 180 repaired a partial local-day aggregate by letting the closed-day
    re-sync overwrite the morning snapshot in place. Batch 205 keeps that repair
    — the settled row still carries the finished 28/70/16 — while the wake row
    it used to destroy survives with 12/1/92, because the verdict was computed
    from that one.
    """
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    user_id = uuid.uuid4()
    subject_date = date(2026, 7, 31)
    partial = GarminDailyPayloads(
        stress={
            "calendarDate": "2026-07-31",
            "startTimestampLocal": "2026-07-31T00:00:00.0",
            "endTimestampLocal": "2026-07-31T08:44:00.0",
            "avgStressLevel": 12,
        },
        body_battery=[
            {
                "date": "2026-07-31",
                "charged": 81,
                "drained": 1,
                "startTimestampLocal": "2026-07-31T00:00:00.0",
                "endTimestampLocal": "2026-07-31T08:44:00.0",
                "bodyBatteryValuesArray": [[1785477600000, 24], [1785480240000, 86]],
            }
        ],
    )
    completed = GarminDailyPayloads(
        stress=load_fixture("stress_2026-07-31_complete.json"),
        body_battery=load_fixture("body_battery_2026-07-31_complete.json"),
    )

    async with session_factory() as session:
        session.add(
            Profile(
                id=user_id,
                display_name="July 31 daily repair",
                garmin_user_profile_pk=GARMIN_TEST_PROFILE_PK,
                role=UserRole.admin,
                timezone="Europe/London",
                is_active=True,
            )
        )
        await session.flush()
        service = GarminSyncService(session)
        await service.sync_daily(user_id, subject_date, partial, phase=MORNING, commit=False)
        await service.sync_daily(user_id, subject_date, completed, phase=SETTLED, commit=False)

        rows = (
            (
                await session.execute(
                    select(DailyMetric).where(
                        DailyMetric.user_id == user_id,
                        DailyMetric.calendar_date == subject_date,
                    )
                )
            )
            .scalars()
            .all()
        )

    by_phase = {row.phase: row for row in rows}
    assert set(by_phase) == {MORNING, SETTLED}

    settled = by_phase[SETTLED]
    assert settled.stress_avg == 32
    assert settled.body_battery_drained == 57
    assert settled.body_battery_end == 27

    # The wake snapshot is no longer collateral damage of the repair.
    morning = by_phase[MORNING]
    assert morning.stress_avg == 12
    assert morning.body_battery_drained == 1
    assert morning.body_battery_end == 86


@pytest.mark.asyncio
async def test_sync_activities_strips_raw_metrics_for_high_volume_types(
    db_conn: AsyncConnection,
) -> None:
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    user_id = uuid.uuid4()
    details = {
        "metricDescriptors": [
            {"key": "directPower", "metricsIndex": 0},
            {"key": "directHeartRate", "metricsIndex": 1},
        ],
        "activityDetailMetrics": [{"metrics": [200.0, 150.0]}, {"metrics": [205.0, 151.0]}],
    }
    payloads = GarminActivityPayloads(
        summaries=[
            {"activityId": 111, "activityType": {"typeKey": "indoor_cycling"}},
            {"activityId": 222, "activityType": {"typeKey": "road_biking"}},
        ],
        details_by_activity_id={111: details, 222: details},
        splits_by_activity_id={
            111: {
                "activityId": 111,
                "lapDTOs": [{"lapIndex": 1, "elapsedDuration": 600}],
            }
        },
    )

    async with session_factory() as session:
        session.add(
            Profile(
                id=user_id,
                display_name="Strip Test",
                garmin_user_profile_pk=GARMIN_TEST_PROFILE_PK,
                role=UserRole.admin,
                timezone="Europe/London",
                is_active=True,
            )
        )
        await session.flush()
        await GarminSyncService(session).sync_activities(user_id, payloads, commit=False)

        by_type: dict[str, list[ActivityTimeSeries]] = {}
        for act in (
            (await session.execute(select(Activity).where(Activity.user_id == user_id)))
            .scalars()
            .all()
        ):
            ts = (
                (
                    await session.execute(
                        select(ActivityTimeSeries).where(ActivityTimeSeries.activity_id == act.id)
                    )
                )
                .scalars()
                .all()
            )
            by_type[act.activity_type] = ts

    # indoor_cycling: typed channels kept, redundant raw_metrics dropped on write
    assert by_type["indoor_cycling"]
    assert all(r.raw_metrics == {} for r in by_type["indoor_cycling"])
    assert all(r.power_watts is not None for r in by_type["indoor_cycling"])
    # road_biking (outdoor): raw_metrics preserved so GPS/elevation survive
    assert by_type["road_biking"]
    assert all(r.raw_metrics != {} for r in by_type["road_biking"])
    assert by_type["road_biking"][0].raw_metrics["directPower"] == 200.0


@pytest.mark.asyncio
async def test_sync_activities_keeps_captured_splits_in_raw_summary(
    db_conn: AsyncConnection,
) -> None:
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    user_id = uuid.uuid4()
    summary = {"activityId": 333, "activityType": {"typeKey": "indoor_cycling"}}
    splits = {
        "activityId": 333,
        "lapDTOs": [
            {"lapIndex": 1, "elapsedDuration": 600},
            {"lapIndex": 2, "elapsedDuration": 900},
        ],
    }

    async with session_factory() as session:
        session.add(
            Profile(
                id=user_id,
                display_name="Lap Capture Test",
                garmin_user_profile_pk=GARMIN_TEST_PROFILE_PK,
                role=UserRole.admin,
                timezone="Europe/London",
                is_active=True,
            )
        )
        await session.flush()
        service = GarminSyncService(session)
        await service.sync_activities(
            user_id,
            GarminActivityPayloads(
                summaries=[summary],
                splits_by_activity_id={333: splits},
            ),
            commit=False,
        )
        activity = await session.scalar(select(Activity).where(Activity.garmin_activity_id == 333))
        assert activity is not None
        assert activity.raw_summary["activitySplits"] == splits

        # An optional splits-endpoint miss on a later poll must not erase the
        # boundaries already captured.
        await service.sync_activities(
            user_id,
            GarminActivityPayloads(summaries=[summary]),
            commit=False,
        )
        assert activity.raw_summary["activitySplits"] == splits


@pytest.mark.asyncio
async def test_repeat_poll_leaves_stored_samples_untouched(db_conn: AsyncConnection) -> None:
    """The hourly poll must not rewrite a settled sample stream.

    The activity poll re-reads a rolling multi-day window every hour, so the
    same details payload arrives ~96 times before the activity drops out of
    range. Each pass used to DELETE and re-INSERT every sample, amplifying
    writes on the largest table in the database by that factor.
    """
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    user_id = uuid.uuid4()
    details = {
        "metricDescriptors": [
            {"key": "directPower", "metricsIndex": 0},
            {"key": "directHeartRate", "metricsIndex": 1},
        ],
        "activityDetailMetrics": [{"metrics": [200.0, 150.0]}, {"metrics": [205.0, 151.0]}],
    }
    payloads = GarminActivityPayloads(
        summaries=[{"activityId": 444, "activityType": {"typeKey": "road_biking"}}],
        details_by_activity_id={444: details},
    )

    async with session_factory() as session:
        session.add(
            Profile(
                id=user_id,
                display_name="Repeat Poll Test",
                garmin_user_profile_pk=GARMIN_TEST_PROFILE_PK,
                role=UserRole.admin,
                timezone="Europe/London",
                is_active=True,
            )
        )
        await session.flush()
        service = GarminSyncService(session)

        first = await service.sync_activities(user_id, payloads, commit=False)
        activity = await session.scalar(select(Activity).where(Activity.garmin_activity_id == 444))
        assert activity is not None
        stored_ids = set(
            (
                await session.execute(
                    select(ActivityTimeSeries.id).where(
                        ActivityTimeSeries.activity_id == activity.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert first.timeseries_samples_synced == 2
        assert len(stored_ids) == 2

        second = await service.sync_activities(user_id, payloads, commit=False)
        after_ids = set(
            (
                await session.execute(
                    select(ActivityTimeSeries.id).where(
                        ActivityTimeSeries.activity_id == activity.id
                    )
                )
            )
            .scalars()
            .all()
        )

    # Same primary keys, not merely the same count: a delete-and-reinsert would
    # mint fresh ids even though the row count looked identical.
    assert after_ids == stored_ids
    assert second.timeseries_samples_synced == 0


@pytest.mark.asyncio
async def test_details_payload_without_samples_does_not_wipe_stored_stream(
    db_conn: AsyncConnection,
) -> None:
    """A thin details response must not delete a stream we already captured."""
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    user_id = uuid.uuid4()
    summary = {"activityId": 555, "activityType": {"typeKey": "road_biking"}}
    full_details = {
        "metricDescriptors": [{"key": "directPower", "metricsIndex": 0}],
        "activityDetailMetrics": [{"metrics": [210.0]}, {"metrics": [215.0]}],
    }
    # Truthy, so it still reaches the import path, but carries no samples.
    empty_details = {
        "metricDescriptors": [{"key": "directPower", "metricsIndex": 0}],
        "activityDetailMetrics": [],
    }

    async with session_factory() as session:
        session.add(
            Profile(
                id=user_id,
                display_name="Thin Details Test",
                garmin_user_profile_pk=GARMIN_TEST_PROFILE_PK,
                role=UserRole.admin,
                timezone="Europe/London",
                is_active=True,
            )
        )
        await session.flush()
        service = GarminSyncService(session)

        await service.sync_activities(
            user_id,
            GarminActivityPayloads(summaries=[summary], details_by_activity_id={555: full_details}),
            commit=False,
        )
        await service.sync_activities(
            user_id,
            GarminActivityPayloads(
                summaries=[summary], details_by_activity_id={555: empty_details}
            ),
            commit=False,
        )

        activity = await session.scalar(select(Activity).where(Activity.garmin_activity_id == 555))
        assert activity is not None
        samples = (
            (
                await session.execute(
                    select(ActivityTimeSeries).where(ActivityTimeSeries.activity_id == activity.id)
                )
            )
            .scalars()
            .all()
        )

    assert len(samples) == 2


@pytest.mark.asyncio
async def test_extended_session_rewrites_despite_equal_sample_count(
    db_conn: AsyncConnection,
) -> None:
    """A ride polled mid-session and again when finished must still update.

    Details are requested with maxchart=2000, so a long ride is downsampled to
    the same number of points whether it is half done or complete. Count alone
    would call those equal and freeze the partial stream in place.
    """
    session_factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    user_id = uuid.uuid4()
    summary = {"activityId": 666, "activityType": {"typeKey": "road_biking"}}

    def details_ending_at(last_iso: str, mid_iso: str) -> dict[str, object]:
        return {
            "metricDescriptors": [
                {"key": "directTimestamp", "metricsIndex": 0},
                {"key": "directPower", "metricsIndex": 1},
            ],
            "activityDetailMetrics": [
                {"metrics": ["2026-08-01T10:00:00", 200.0]},
                {"metrics": [mid_iso, 210.0]},
                {"metrics": [last_iso, 220.0]},
            ],
        }

    mid_session = details_ending_at("2026-08-01T10:30:00", "2026-08-01T10:15:00")
    completed = details_ending_at("2026-08-01T12:00:00", "2026-08-01T11:00:00")

    async with session_factory() as session:
        session.add(
            Profile(
                id=user_id,
                display_name="Extended Session Test",
                garmin_user_profile_pk=GARMIN_TEST_PROFILE_PK,
                role=UserRole.admin,
                timezone="Europe/London",
                is_active=True,
            )
        )
        await session.flush()
        service = GarminSyncService(session)

        await service.sync_activities(
            user_id,
            GarminActivityPayloads(summaries=[summary], details_by_activity_id={666: mid_session}),
            commit=False,
        )
        second = await service.sync_activities(
            user_id,
            GarminActivityPayloads(summaries=[summary], details_by_activity_id={666: completed}),
            commit=False,
        )

        activity = await session.scalar(select(Activity).where(Activity.garmin_activity_id == 666))
        assert activity is not None
        latest = await session.scalar(
            select(func.max(ActivityTimeSeries.timestamp_utc)).where(
                ActivityTimeSeries.activity_id == activity.id
            )
        )

    # Same row count both times, but the finished ride must have replaced the
    # mid-session snapshot rather than being skipped as "unchanged".
    assert second.timeseries_samples_synced == 3
    assert latest is not None
    assert latest.hour == 12
