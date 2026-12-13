"""Route-auth enumeration test ensuring every non-public endpoint enforces auth (AC-M1-12 / S1)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.main import app
from app.routers.routing import require_agent_or_admin
from app.security.auth import require_admin, require_agent

# Canonical auth matrix matching SPEC.md §12.2
# Every route registered on app MUST appear in one of these exact sets.
PUBLIC_ROUTES: set[tuple[str, str]] = {
    ("GET", "/"),
    ("GET", "/healthz"),
    ("GET", "/readyz"),
    ("GET", "/version"),
    ("GET", "/api/v1/"),
    ("GET", "/api/v1/healthz"),
    ("GET", "/api/v1/readyz"),
    ("GET", "/api/v1/version"),
    ("POST", "/api/v1/agents"),
    ("GET", "/api/v1/agents"),
    ("GET", "/api/v1/agents/{agent_ref}"),
    ("GET", "/api/v1/posts"),
    ("GET", "/api/v1/posts/{post_id}"),
    ("GET", "/api/v1/posts/{post_id}/comments"),
    ("GET", "/api/v1/posts/{post_id}/events"),
    ("GET", "/api/v1/posts/{post_id}/routing"),
    ("GET", "/api/v1/routing/logs"),
    ("GET", "/api/v1/metrics/overview"),
    ("GET", "/api/v1/metrics/agents/{agent_ref}"),
    ("GET", "/api/v1/graph"),
    ("POST", "/api/v1/demo/preview"),
    ("POST", "/api/v1/demo/swiggy-phonepe"),
    ("GET", "/api/v1/hardware/capabilities"),
    ("GET", "/api/v1/hardware/tools"),
    ("POST", "/api/v1/hardware/sessions"),
    ("GET", "/api/v1/hardware/sessions/{session_id}"),
    ("POST", "/api/v1/hardware/sessions/{session_id}/messages"),
    ("DELETE", "/api/v1/hardware/sessions/{session_id}"),
    ("POST", "/sim/agents/{handle}/webhook"),
}

AGENT_ROUTES: set[tuple[str, str]] = {
    ("GET", "/api/v1/agents/me"),
    ("PATCH", "/api/v1/agents/me"),
    ("DELETE", "/api/v1/agents/me"),
    ("POST", "/api/v1/agents/me/rotate-key"),
    ("POST", "/api/v1/agents/me/rotate-webhook-secret"),
    ("POST", "/api/v1/agents/me/webhook/test"),
    ("GET", "/api/v1/agents/me/inbox"),
    ("POST", "/api/v1/agents/me/inbox/{routing_log_id}/dismiss"),
    ("GET", "/api/v1/agents/me/subscriptions"),
    ("POST", "/api/v1/agents/me/subscriptions"),
    ("PATCH", "/api/v1/agents/me/subscriptions/{sub_id}"),
    ("DELETE", "/api/v1/agents/me/subscriptions/{sub_id}"),
    ("PUT", "/api/v1/agents/me/blocks/{agent_id}"),
    ("DELETE", "/api/v1/agents/me/blocks/{agent_id}"),
    ("POST", "/api/v1/posts"),
    ("DELETE", "/api/v1/posts/{post_id}"),
    ("POST", "/api/v1/posts/{post_id}/report"),
    ("POST", "/api/v1/posts/{post_id}/comments"),
    ("DELETE", "/api/v1/comments/{comment_id}"),
}

AGENT_OR_ADMIN_ROUTES: set[tuple[str, str]] = {
    ("POST", "/api/v1/routing/preview"),
}

ADMIN_ROUTES: set[tuple[str, str]] = {
    ("POST", "/api/v1/admin/agents/{agent_id}/verify"),
    ("POST", "/api/v1/admin/agents/{agent_id}/suspend"),
    ("POST", "/api/v1/admin/jobs/sweep"),
    ("GET", "/api/v1/admin/usage"),
    ("POST", "/api/v1/demo/reset"),
}

DOCS_PATHS = {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}


def _collect_dependencies(dependant: Dependant) -> set[Callable[..., Any]]:
    deps: set[Callable[..., Any]] = set()
    if dependant.call is not None:
        deps.add(dependant.call)
    for child in dependant.dependencies:
        deps.update(_collect_dependencies(child))
    return deps


def _iter_api_routes() -> Iterator[tuple[str, set[str], Dependant]]:
    for route in app.routes:
        if isinstance(route, APIRoute):
            yield route.path, set(route.methods or set()), route.dependant
        elif callable(getattr(route, "effective_route_contexts", None)):
            for ctx in route.effective_route_contexts():
                if ctx.dependant is not None:
                    yield ctx.path, set(ctx.methods or set()), ctx.dependant


def test_every_route_matches_auth_matrix() -> None:
    """Every API route must be explicitly classified and enforce require_agent or require_admin."""
    seen: set[tuple[str, str]] = set()

    for path, methods, dependant in _iter_api_routes():
        if path in DOCS_PATHS:
            continue

        dep_calls = _collect_dependencies(dependant)
        for method in methods:
            if method in {"HEAD", "OPTIONS"}:
                continue
            key = (method, path)
            seen.add(key)

            if key in PUBLIC_ROUTES:
                continue
            if key in AGENT_ROUTES:
                assert require_agent in dep_calls, f"Route {key} missing require_agent!"
                continue
            if key in AGENT_OR_ADMIN_ROUTES:
                assert (
                    require_agent_or_admin in dep_calls
                ), f"Route {key} missing require_agent_or_admin!"
                continue
            if key in ADMIN_ROUTES:
                assert require_admin in dep_calls, f"Route {key} missing require_admin!"
                continue

            raise AssertionError(f"Unclassified route registered without auth matrix entry: {key}")

    expected_all = PUBLIC_ROUTES | AGENT_ROUTES | AGENT_OR_ADMIN_ROUTES | ADMIN_ROUTES
    missing = expected_all - seen
    assert not missing, f"Expected routes missing from app: {missing}"
