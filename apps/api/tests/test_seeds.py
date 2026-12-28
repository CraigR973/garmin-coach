from unittest.mock import AsyncMock, MagicMock

import pytest

from src.models.profile import UserRole
from src.seeds import (
    KILMARNOCK_LATITUDE,
    KILMARNOCK_LONGITUDE,
    MARK_DISPLAY_NAME,
    MARK_TIMEZONE,
    build_mark_profile,
    seed_mark_profile,
)
from tests.garmin_fixture_ids import GARMIN_TEST_PROFILE_PK


def test_build_mark_profile_sets_admin_metadata_without_a_pin() -> None:
    profile = build_mark_profile(
        garmin_user_profile_pk=GARMIN_TEST_PROFILE_PK, hive_home_id="fixture-home"
    )

    assert profile.display_name == MARK_DISPLAY_NAME
    assert profile.role == UserRole.admin
    assert profile.timezone == MARK_TIMEZONE
    assert profile.garmin_user_profile_pk == GARMIN_TEST_PROFILE_PK
    assert profile.hive_home_id == "fixture-home"
    assert profile.latitude == KILMARNOCK_LATITUDE
    assert profile.longitude == KILMARNOCK_LONGITUDE
    assert profile.is_active is True


async def test_reseeding_retains_the_private_hive_home_by_default() -> None:
    db = AsyncMock()
    profile = build_mark_profile(
        garmin_user_profile_pk=GARMIN_TEST_PROFILE_PK, hive_home_id="fixture-existing-home"
    )
    db.execute.return_value = MagicMock(scalar_one_or_none=MagicMock(return_value=profile))

    assert await seed_mark_profile(db) is profile
    assert profile.hive_home_id == "fixture-existing-home"
    assert profile.garmin_user_profile_pk == GARMIN_TEST_PROFILE_PK
    db.commit.assert_awaited_once()


async def test_creating_the_profile_requires_the_private_hive_home() -> None:
    db = AsyncMock()
    db.execute.return_value = MagicMock(scalar_one_or_none=MagicMock(return_value=None))

    with pytest.raises(ValueError, match="SEED_HIVE_HOME_ID"):
        await seed_mark_profile(db)

    db.commit.assert_not_awaited()


async def test_creating_the_profile_requires_the_private_garmin_profile_id() -> None:
    db = AsyncMock()
    db.execute.return_value = MagicMock(scalar_one_or_none=MagicMock(return_value=None))

    with pytest.raises(ValueError, match="SEED_GARMIN_USER_PROFILE_PK"):
        await seed_mark_profile(db, hive_home_id="fixture-home")

    db.commit.assert_not_awaited()
