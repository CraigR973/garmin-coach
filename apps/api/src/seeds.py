"""Small admin-only seed helpers.

These functions are intentionally boring: private users are created directly by
an operator, not through a public signup flow.
"""

import asyncio
import os

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import AsyncSessionLocal
from src.models.profile import Profile, UserRole

MARK_DISPLAY_NAME = "Mark"
MARK_TIMEZONE = "Europe/London"
KILMARNOCK_LATITUDE = 55.61
KILMARNOCK_LONGITUDE = -4.5


def build_mark_profile(*, garmin_user_profile_pk: int, hive_home_id: str) -> Profile:
    return Profile(
        display_name=MARK_DISPLAY_NAME,
        role=UserRole.admin,
        timezone=MARK_TIMEZONE,
        garmin_user_profile_pk=garmin_user_profile_pk,
        hive_home_id=hive_home_id,
        latitude=KILMARNOCK_LATITUDE,
        longitude=KILMARNOCK_LONGITUDE,
        is_active=True,
    )


async def seed_mark_profile(
    db: AsyncSession, *, garmin_user_profile_pk: int | None = None, hive_home_id: str | None = None
) -> Profile:
    """Create or update Mark's private admin profile."""

    result = await db.execute(
        select(Profile).where(
            Profile.display_name == MARK_DISPLAY_NAME,
            Profile.deleted_at.is_(None),
        )
    )
    profile = result.scalar_one_or_none()
    if profile is None:
        if hive_home_id is None:
            raise ValueError("Set SEED_HIVE_HOME_ID when creating the profile.")
        if garmin_user_profile_pk is None:
            raise ValueError("Set SEED_GARMIN_USER_PROFILE_PK when creating the profile.")
        profile = build_mark_profile(
            garmin_user_profile_pk=garmin_user_profile_pk, hive_home_id=hive_home_id
        )
        db.add(profile)
    else:
        profile.role = UserRole.admin
        profile.timezone = MARK_TIMEZONE
        if garmin_user_profile_pk is not None:
            profile.garmin_user_profile_pk = garmin_user_profile_pk
        if hive_home_id is not None:
            profile.hive_home_id = hive_home_id
        profile.latitude = KILMARNOCK_LATITUDE
        profile.longitude = KILMARNOCK_LONGITUDE
        profile.is_active = True
    await db.commit()
    await db.refresh(profile)
    return profile


async def _main() -> None:
    hive_home_id = os.environ.get("SEED_HIVE_HOME_ID", "").strip() or None
    raw_garmin_profile = os.environ.get("SEED_GARMIN_USER_PROFILE_PK", "").strip()
    garmin_user_profile_pk = None
    if raw_garmin_profile:
        if not raw_garmin_profile.isascii() or not raw_garmin_profile.isdecimal():
            raise ValueError("SEED_GARMIN_USER_PROFILE_PK must be a positive integer.")
        garmin_user_profile_pk = int(raw_garmin_profile)
        if garmin_user_profile_pk == 0:
            raise ValueError("SEED_GARMIN_USER_PROFILE_PK must be a positive integer.")
    async with AsyncSessionLocal() as db:
        profile = await seed_mark_profile(
            db, garmin_user_profile_pk=garmin_user_profile_pk, hive_home_id=hive_home_id
        )
        print(f"Seeded profile {profile.display_name} ({profile.id})")


if __name__ == "__main__":
    asyncio.run(_main())
