"""Shared pytest fixtures.

Tests that require a live Postgres database depend on the ``db_engine``
fixture.  They skip automatically when ``DATABASE_URL`` is not set so the
default unit-test job stays hermetic.  CI provides a Postgres service plus
``alembic upgrade head`` before running these tests.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine


@pytest.fixture(autouse=True)
def reset_rate_limits() -> None:
    """Reset in-memory rate-limit storage before every test for hermetic runs."""
    from src.rate_limit import limiter
    from src.services.workload_budget import reset_workload_budgets

    limiter._storage.reset()
    reset_workload_budgets()


@pytest.fixture(autouse=True)
def no_improvement_recording(monkeypatch: pytest.MonkeyPatch) -> None:
    """Batch 390: the loop's queue records nothing unless a test switches it on.

    Alerts, corrections, disputes and pass-ons all record an item, on their own session;
    left on, every test that raises one would reach for a database it may not have.
    """
    from src.services import improvement_items

    monkeypatch.setattr(improvement_items, "RECORDING_ENABLED", False)


DATABASE_URL = os.environ.get("DATABASE_URL")


@pytest_asyncio.fixture(loop_scope="session", scope="session")
async def db_engine() -> AsyncIterator[AsyncEngine]:
    """The engine every Postgres-backed test shares, with the schema set on every connection.

    ``src/database.py`` sets it the same way. A test that sets it on its own session sets it
    on one connection: a commit gives that connection back, and the pool may hand the session
    another that never had it. One test passed in CI and failed on a Mac for that reason.
    """
    if not DATABASE_URL:
        pytest.skip("DATABASE_URL not set — Postgres-backed tests skipped")
    engine = create_async_engine(
        DATABASE_URL,
        future=True,
        connect_args={"server_settings": {"search_path": "coach,public"}},
    )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(loop_scope="session")
async def db_conn(db_engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """Open a fresh connection per test and roll back on exit.

    Each test runs inside an auto-begun transaction.  Rolling back keeps
    the suite hermetic even when tests insert rows.
    """
    async with db_engine.connect() as conn:
        await conn.execute(text("SET search_path TO coach, public"))
        await conn.execute(text("UPDATE profiles SET deleted_at = now() WHERE deleted_at IS NULL"))
        try:
            yield conn
        finally:
            await conn.rollback()
