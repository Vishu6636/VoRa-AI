"""System liveness, readiness, and version endpoints."""

from __future__ import annotations

from typing import Any

import redis.asyncio as redis_async
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.db.session import check_db_health

router = APIRouter(tags=["system"])


@router.get("/")
async def root() -> dict[str, str]:
    """Friendly root metadata endpoint."""
    settings = get_settings()
    return {
        "service": settings.APP_NAME,
        "status": "ok",
        "docs": "/docs",
        "health": "/healthz",
    }


async def _check_redis() -> dict[str, Any]:
    """Check Upstash/Redis connectivity when REDIS_URL is configured."""
    settings = get_settings()
    if not settings.REDIS_URL or "example.upstash.io" in settings.REDIS_URL:
        return {"ok": False, "configured": False, "mode": settings.QUEUE_BACKEND}
    client = redis_async.Redis.from_url(
        settings.REDIS_URL, decode_responses=True, socket_timeout=3
    )
    try:
        pong = await client.ping()
        return {"ok": bool(pong), "configured": True, "mode": settings.QUEUE_BACKEND}
    except Exception as exc:
        return {"ok": False, "configured": True, "error": type(exc).__name__}
    finally:
        await client.aclose()


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Fast liveness endpoint for Render health checks and frontend cold-start wake-up."""
    settings = get_settings()
    return {
        "status": "ok",
        "service": settings.APP_NAME,
        "env": settings.ENV,
    }


@router.get("/readyz")
async def readyz() -> JSONResponse:
    """Readiness probe checking PostgreSQL, pgvector, Alembic state, and Redis."""
    settings = get_settings()
    db_status = await check_db_health()
    redis_status = await _check_redis()

    is_ready = bool(db_status.get("ok")) and (
        settings.QUEUE_BACKEND == "inline"
        or bool(redis_status.get("ok"))
        or not redis_status.get("configured")
    )
    status_code = 200 if is_ready else 503
    return JSONResponse(
        status_code=status_code,
        content={
            "status": "ready" if is_ready else "degraded",
            "db": db_status,
            "redis": redis_status,
            "queue_backend": settings.QUEUE_BACKEND,
        },
    )


@router.get("/version")
async def version() -> dict[str, str]:
    """Return service build and routing configuration version metadata."""
    settings = get_settings()
    return {
        "service": settings.APP_NAME,
        "git_sha": settings.GIT_SHA,
        "config_version": settings.CONFIG_VERSION,
        "env": settings.ENV,
    }
