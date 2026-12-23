"""Every private API route must retain an explicit authentication dependency."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi.routing import APIRoute

from src.auth import get_current_user, require_admin
from src.main import app
from src.routers import ops, suggestions

#: Batch 390 (Decision #512): the loop's private feed is not a user route. Each of its
#: routes is gated by its own machine token (read or write), and answers 404 while unset.
MACHINE_TOKEN_GATES: set[Callable[..., Any]] = {
    ops.read_gate,
    ops.write_gate,
    suggestions.task_gate,
}

PUBLIC_ROUTES = {
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1/health/ready"),
    # Batch 365.1: the watchdog's report, problem codes only, read with no secret.
    ("GET", "/api/v1/health/jobs"),
    # Batch 391: UptimeRobot and the watchdog read these with no secret. Each answers only
    # a fixed ok or alert, and none of them feeds the rollback watch.
    ("GET", "/api/v1/health/review"),
    ("GET", "/api/v1/health/digest"),
    ("GET", "/api/v1/health/monitoring"),
    ("POST", "/api/v1/auth/activate"),
    ("GET", "/api/v1/push/vapid-public-key"),
}


def _dependency_calls(route: APIRoute) -> set[Callable[..., Any]]:
    calls: set[Callable[..., Any]] = set()
    stack = list(route.dependant.dependencies)
    while stack:
        dependency = stack.pop()
        if dependency.call is not None:
            calls.add(dependency.call)
        stack.extend(dependency.dependencies)
    return calls


def _api_routes() -> list[APIRoute]:
    routes: list[APIRoute] = []
    for included in app.routes:
        router = getattr(included, "original_router", None)
        if router is None:
            continue
        routes.extend(route for route in router.routes if isinstance(route, APIRoute))
    return routes


def test_every_non_public_route_declares_current_or_admin_user() -> None:
    observed_public: set[tuple[str, str]] = set()
    unprotected: list[str] = []
    for route in _api_routes():
        dependencies = _dependency_calls(route)
        authenticated = (
            get_current_user in dependencies
            or require_admin in dependencies
            or bool(MACHINE_TOKEN_GATES & dependencies)
        )
        for method in route.methods:
            key = (method, route.path)
            if key in PUBLIC_ROUTES:
                observed_public.add(key)
            elif not authenticated:
                unprotected.append(f"{method} {route.path}")

    assert observed_public == PUBLIC_ROUTES
    assert unprotected == []
