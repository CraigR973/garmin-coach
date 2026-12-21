"""Separate device and task credentials. The task cannot read a thread or decide."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth import CurrentUser
from src.config import settings
from src.database import get_db
from src.rate_limit import limiter, per_user_key
from src.routers.ops import _envelope, _token_gate
from src.services import suggestion_dispatch as task
from src.services import suggestions as service

Db = Annotated[AsyncSession, Depends(get_db)]
task_gate = _token_gate("suggestion_callback_token")


def enabled(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    if not settings.suggestions_enabled:
        raise HTTPException(404)


def configured() -> None:
    if not task.configured():
        raise HTTPException(404)


router = APIRouter(prefix="/api/v1/suggestions", dependencies=[Depends(enabled)])
machine = [Depends(configured), Depends(task_gate)]


class Create(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    requestId: UUID
    note: str = Field(min_length=1, max_length=1800)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: int = Field(ge=1)
    action: Literal["revise", "leave", "approve"]
    note: str | None = Field(default=None, max_length=1200)


@router.get("")
@limiter.limit("60/minute", key_func=per_user_key)
async def listing(request: Request, user: CurrentUser, db: Db) -> dict[str, Any]:
    return _envelope({"items": await service.threads(db, user.id)})


@router.post("")
@limiter.limit("15/minute", key_func=per_user_key)
async def create(request: Request, payload: Create, user: CurrentUser, db: Db) -> dict[str, Any]:
    item_id = await service.intake(db, user.id, "suggestion", payload.requestId, payload.note)
    await db.commit()
    return _envelope({"id": str(item_id)})


@router.post("/{item_id}/decision")
@limiter.limit("20/minute", key_func=per_user_key)
async def decide(
    request: Request, item_id: UUID, payload: Decision, user: CurrentUser, db: Db
) -> dict[str, Any]:
    await service.answer(db, user.id, item_id, payload.version, payload.action, payload.note)
    await db.commit()
    return _envelope({"id": str(item_id)})


@router.post("/{item_id}/claim", dependencies=machine)
@limiter.limit("15/minute")
async def claim(request: Request, item_id: UUID, db: Db) -> dict[str, Any]:
    data = await task.claim(db, item_id)
    await db.commit()
    return _envelope(data)


@router.post("/{item_id}/proposal", dependencies=machine)
@limiter.limit("15/minute")
async def proposal(request: Request, item_id: UUID, payload: task.Reply, db: Db) -> dict[str, Any]:
    await task.propose(db, item_id, payload)
    await db.commit()
    return _envelope({"id": str(item_id)})
