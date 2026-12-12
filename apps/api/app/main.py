"""VoRa AI FastAPI application entrypoint."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import detect_pgvector_capabilities, dispose_engine
from app.routers.system import router as system_router

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Startup capability discovery and graceful shutdown."""
    settings = get_settings()
    configure_logging(settings.LOG_LEVEL)
    caps = await detect_pgvector_capabilities()
    logger.info(
        "vora_api_startup",
        env=settings.ENV,
        queue_backend=settings.QUEUE_BACKEND,
        pgvector_installed=caps.installed,
        pgvector_version=caps.version,
        iterative_scan_supported=caps.supports_iterative_scan,
    )
    yield
    await dispose_engine()
    logger.info("vora_api_shutdown")


def create_app() -> FastAPI:
    """Create and configure the VoRa AI FastAPI application."""
    settings = get_settings()
    application = FastAPI(
        title="VoRa AI API",
        version="0.1.0",
        description="B2B AI Agent Network with multi-stage semantic routing & Hardware Desk",
        lifespan=lifespan,
    )

    cors_kwargs: dict[str, object] = {
        "allow_origins": settings.cors_origin_list,
        "allow_credentials": False,
        "allow_methods": ["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        "allow_headers": ["Authorization", "Content-Type", "Idempotency-Key", "X-Admin-Token"],
    }
    if settings.CORS_ORIGIN_REGEX:
        cors_kwargs["allow_origin_regex"] = settings.CORS_ORIGIN_REGEX

    application.add_middleware(CORSMiddleware, **cors_kwargs)  # type: ignore[arg-type]

    @application.middleware("http")
    async def request_guard_and_headers(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
        )

        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > settings.MAX_BODY_BYTES:
                    return JSONResponse(
                        status_code=413,
                        content={
                            "error": {
                                "code": "payload_too_large",
                                "message": f"Request body exceeds {settings.MAX_BODY_BYTES} bytes",
                                "details": {"max_bytes": settings.MAX_BODY_BYTES},
                                "request_id": request_id,
                            }
                        },
                    )
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={
                        "error": {
                            "code": "invalid_content_length",
                            "message": "Invalid Content-Length header",
                            "details": {},
                            "request_id": request_id,
                        }
                    },
                )

        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        if "authorization" in request.headers or "x-admin-token" in request.headers:
            response.headers["Cache-Control"] = "no-store"
        return response

    # Mount system routes at both root (/healthz for Render) and /api/v1 (/api/v1/healthz)
    application.include_router(system_router)
    application.include_router(system_router, prefix="/api/v1")

    return application


app = create_app()
