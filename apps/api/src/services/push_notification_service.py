"""Web Push delivery service.

send_notification() is the single entry point for all push delivery.
It respects preferences (global_mute, quiet hours), calls pywebpush for each
active PushSubscription, and auto-disables subscriptions that accumulate
3 consecutive send failures. A caller may name quiet hours of its own
(``quiet_default``) for when he has set none: What's changed does (Batch 411).
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, time
from functools import partial
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from pywebpush import WebPushException, webpush  # type: ignore[import-untyped,unused-ignore]
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.models.notification import NotificationPreferences, PushSubscription

log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

_FAIL_THRESHOLD = 3


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _local_now(timezone_name: str, now_utc: datetime | None = None) -> datetime:
    now = now_utc or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    try:
        timezone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        timezone = ZoneInfo("UTC")
    return now.astimezone(timezone).replace(tzinfo=None)


#: Quiet hours as two local times, start then end; an overnight window wraps midnight.
QuietWindow = tuple[time, time]


def _in_window(window: QuietWindow, t: time) -> bool:
    start, end = window
    if start <= end:
        return start <= t < end
    # Overnight window (e.g. 23:00 – 07:00)
    return t >= start or t < end


def quiet_window(
    prefs: NotificationPreferences | None, default: QuietWindow | None = None
) -> QuietWindow | None:
    """His own quiet hours when he has set both ends, else the caller's default.

    Batch 411: a row with no quiet hours is not a choice of none. Opening the settings
    page writes one (``GET /notifications/preferences``), so treating a row as a choice
    would end a caller's default the first time he looked.
    """
    if (
        prefs is not None
        and prefs.quiet_hours_start is not None
        and prefs.quiet_hours_end is not None
    ):
        return prefs.quiet_hours_start.time(), prefs.quiet_hours_end.time()
    return default


def _is_quiet(prefs: NotificationPreferences, now: datetime) -> bool:
    """Return True if local now falls within the configured quiet hours."""
    window = quiet_window(prefs)
    return window is not None and _in_window(window, now.time())


async def _preferences(session: AsyncSession, user_id: UUID) -> NotificationPreferences | None:
    result = await session.execute(
        select(NotificationPreferences).where(NotificationPreferences.user_id == user_id)
    )
    prefs: NotificationPreferences | None = result.scalar_one_or_none()
    return prefs


async def is_quiet_for(
    session: AsyncSession,
    user_id: UUID,
    *,
    timezone_name: str,
    at_utc: datetime,
    quiet_default: QuietWindow | None = None,
) -> bool:
    """Were his quiet hours (or the caller's default) on at ``at_utc``, in his own zone?"""

    window = quiet_window(await _preferences(session, user_id), quiet_default)
    return window is not None and _in_window(window, _local_now(timezone_name, at_utc).time())


def _send_push_sync(subscription_data: dict[str, Any], payload: str) -> None:
    """Blocking push send — run in a thread executor."""
    webpush(
        subscription_info=subscription_data,
        data=payload,
        vapid_private_key=settings.vapid_private_key,
        vapid_claims={"sub": f"mailto:{settings.vapid_contact_email}"},
        content_encoding="aes128gcm",
    )


#: Batch 366 (UX362-02): the three kinds of push he can switch off, each a column on
#: ``notification_preferences``. A push with no kind (missing data, the test push) is
#: switched off only by the global mute.
PUSH_KIND_READS = "reads"
PUSH_KIND_BEDROOM = "bedroom"
PUSH_KIND_REVIEWS = "reviews"
PUSH_KINDS: dict[str, str] = {
    PUSH_KIND_READS: "push_reads",
    PUSH_KIND_BEDROOM: "push_bedroom",
    PUSH_KIND_REVIEWS: "push_reviews",
}


def kind_enabled(prefs: NotificationPreferences, kind: str | None) -> bool:
    column = PUSH_KINDS.get(kind or "")
    return column is None or bool(getattr(prefs, column))


async def send_notification(
    session: AsyncSession,
    user_id: UUID,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
    tag: str | None = None,
    timezone_name: str = "UTC",
    now_utc: datetime | None = None,
    kind: str | None = None,
    quiet_default: QuietWindow | None = None,
) -> int:
    """Deliver a push notification to all active subscriptions for user_id.

    Returns the count of successfully sent pushes. Skips delivery when
    preferences block it. Auto-disables subscriptions after _FAIL_THRESHOLD
    consecutive failures. ``quiet_default`` holds the push in those hours when he
    has set no quiet hours of his own; his own, once set, are the ones that hold it.
    """
    if not settings.vapid_private_key or not settings.vapid_public_key:
        log.debug("VAPID keys not configured — skipping push", user_id=str(user_id))
        return 0

    now = now_utc.replace(tzinfo=None) if now_utc is not None else _utc_now()
    local_current = _local_now(timezone_name, now)

    # ── Check preferences ─────────────────────────────────────────────────────
    prefs = await _preferences(session, user_id)

    suppressed = False
    if prefs is not None:
        suppressed = prefs.global_mute or not kind_enabled(prefs, kind)
    window = quiet_window(prefs, quiet_default)
    if window is not None and _in_window(window, local_current.time()):
        suppressed = True

    if suppressed:
        log.debug("notification suppressed by preferences", user_id=str(user_id))
        return 0

    # ── Fetch active subscriptions ────────────────────────────────────────────
    subs_result = await session.execute(
        select(PushSubscription).where(
            PushSubscription.user_id == user_id,
            PushSubscription.is_active.is_(True),
        )
    )
    subscriptions = list(subs_result.scalars().all())

    if not subscriptions:
        return 0

    payload_obj: dict[str, Any] = {"title": title, "body": body, "data": data or {}}
    if tag is not None:
        payload_obj["tag"] = tag
    payload = json.dumps(payload_obj)
    sent = 0

    loop = asyncio.get_event_loop()
    for sub in subscriptions:
        sub_info: dict[str, Any] = {
            "endpoint": sub.subscription.get("endpoint", ""),
            "keys": sub.subscription.get("keys", {}),
        }
        try:
            await loop.run_in_executor(None, partial(_send_push_sync, sub_info, payload))
            sub.failed_send_count = 0
            sub.last_used_at = now
            sent += 1
        except WebPushException as exc:
            log.warning(
                "push send failed",
                user_id=str(user_id),
                subscription_id=str(sub.id),
                error=str(exc),
            )
            sub.failed_send_count = (sub.failed_send_count or 0) + 1
            if sub.failed_send_count >= _FAIL_THRESHOLD:
                sub.is_active = False
                log.info(
                    "push subscription auto-disabled",
                    subscription_id=str(sub.id),
                    fail_count=sub.failed_send_count,
                )
        except Exception as exc:
            log.error("unexpected push error", error=str(exc))

    return sent
