"""Mark's What's changed page (Batch 393, G14 stage 5, Decision #529).

Every change the app made to itself, newest first, in fixed words from
``services/whats_changed``. Read-only, and the same list for every signed-in user: the
changes are the app's, not anyone's data.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth import CurrentUser
from src.database import get_db
from src.rate_limit import limiter, per_user_key
from src.services import whats_changed

router = APIRouter(prefix="/api/v1", tags=["changes"])

Db = Annotated[AsyncSession, Depends(get_db)]


@router.get("/changes")
@limiter.limit("60/minute", key_func=per_user_key)
async def read_changes(request: Request, user: CurrentUser, db: Db) -> dict[str, Any]:
    found = await whats_changed.entries(db, timezone_name=user.timezone)
    return {
        "data": {
            "title": whats_changed.PAGE_TITLE,
            "intro": whats_changed.PAGE_INTRO,
            "empty": whats_changed.PAGE_EMPTY,
            "entries": [
                {
                    "id": entry.id,
                    "date": entry.date,
                    "what": entry.what,
                    "why": entry.why,
                    "undone": entry.undone,
                    "shippedUtc": entry.shipped_utc.replace(tzinfo=UTC).isoformat(),
                }
                for entry in found
            ],
        },
        "meta": {"generatedAtUtc": datetime.now(UTC).isoformat()},
        "errors": [],
    }
