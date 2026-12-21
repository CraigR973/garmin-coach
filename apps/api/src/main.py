import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress

import structlog
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sentry_sdk.integrations.fastapi import FastApiIntegration
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from src.config import docs_urls, settings
from src.logging_config import configure_logging
from src.middleware import (
    CorrelationIdMiddleware,
    EgressBudgetMiddleware,
    SecurityHeadersMiddleware,
)
from src.observability import init_sentry
from src.rate_limit import limiter
from src.routers import (
    auth,
    bedroom,
    block_generator,
    breathwork_brief,
    brief_chat,
    changes,
    coach_chat,
    coaching_state,
    daily_loop,
    disputes,
    experiments,
    fan,
    feedback,
    ftp_test,
    handover,
    health,
    holiday,
    insights,
    me,
    notifications,
    ops,
    plan_actions,
    restructure,
    reviews,
    sleep,
    strength_brief,
    suggestions,
    trends,
    tts,
    walking_brief,
    workout_delivery,
)
from src.scheduler import create_scheduler
from src.services import suggestion_dispatch
from src.services.generation_requests import (
    GENERATION_IN_PROGRESS_DETAIL,
    GenerationRequestInProgress,
    timeout_ordering,
    validate_timeout_ordering,
)

configure_logging(settings.log_level)

log: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)


# Moved to ``src.observability`` so the job runner gets it too — living here, it
# only ever initialised for ``uvicorn src.main:app``, and the Railway
# ``weekly-review`` cron had the DSN set with nothing to act on it.
init_sentry(integrations=[FastApiIntegration()])


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    log.info("api starting", environment=settings.environment)
    # Batch 232.2: fail closed before serving if the paid-call, statement and
    # lease budgets have been tuned out of order. They are set by three different
    # batches and one of them is env-tunable, so the relationship has to be
    # asserted somewhere that runs — not left in a comment that Batch 234 could
    # invalidate without noticing.
    validate_timeout_ordering()
    log.info("generation timeout budgets ordered", ordering=timeout_ordering().describe())
    scheduler = create_scheduler()
    app.state.scheduler = scheduler
    if settings.scheduler_enabled:
        scheduler.start()
        log.info("scheduler started")
    dispatcher = None
    if settings.scheduler_enabled and suggestion_dispatch.configured():
        dispatcher = asyncio.create_task(suggestion_dispatch.worker())
    try:
        yield
    finally:
        if dispatcher:
            dispatcher.cancel()
            with suppress(asyncio.CancelledError):
                await dispatcher
        if scheduler.running:
            scheduler.shutdown(wait=False)
            log.info("scheduler stopped")


# Docs/OpenAPI are disabled in production (private app — don't expose the schema
# anonymously); kept in dev/staging. (Review finding P3-7.)
_docs = docs_urls(settings.environment)
app = FastAPI(
    title="Garmin Coach API",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=_docs["docs_url"],
    redoc_url=_docs["redoc_url"],
    openapi_url=_docs["openapi_url"],
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]


async def _generation_in_progress_handler(_request: Request, _exc: Exception) -> JSONResponse:
    """Batch 251 (CR236-06): the one place a claimed scope becomes a 409.

    ``GenerationRequestInProgress`` is a domain exception, not an ``HTTPException``.
    The two scheduler jobs and the background task that catch it have no client to
    answer; the routes that let it escape do, and this is where they answer.
    """
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": GENERATION_IN_PROGRESS_DETAIL},
    )


app.add_exception_handler(GenerationRequestInProgress, _generation_in_progress_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(CorrelationIdMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(EgressBudgetMiddleware)

app.include_router(health.router)
# Batch 390: the loop's private feed; every route answers 404 until its token is set.
app.include_router(ops.router)
app.include_router(auth.router)
app.include_router(me.router)
app.include_router(notifications.router)
app.include_router(coaching_state.router)
app.include_router(coaching_state.read_router)
app.include_router(daily_loop.router)
app.include_router(feedback.router)
app.include_router(brief_chat.router)
app.include_router(coach_chat.router)
app.include_router(fan.router)
app.include_router(bedroom.router)
app.include_router(workout_delivery.router)
app.include_router(plan_actions.router)
app.include_router(restructure.router)
app.include_router(holiday.router)
app.include_router(block_generator.router)
app.include_router(insights.router)
app.include_router(experiments.router)
app.include_router(strength_brief.router)
app.include_router(walking_brief.router)
app.include_router(breathwork_brief.router)
app.include_router(reviews.router)
app.include_router(disputes.router)
app.include_router(trends.router)
app.include_router(handover.router)
app.include_router(changes.router)
app.include_router(suggestions.router)
app.include_router(tts.router)
app.include_router(sleep.router)
app.include_router(ftp_test.router)
