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
from app.routers.admin import router as admin_router
from app.routers.agents import router as agents_router
from app.routers.demo import router as demo_router
from app.routers.hardware import router as hardware_router
from app.routers.metrics import router as metrics_router
from app.routers.posts import router as posts_router
from app.routers.routing import router as routing_router
from app.routers.system import router as system_router
from app.security.auth import get_rate_limiter
from app.security.errors import error_payload, register_exception_handlers
from app.services.webhooks.verify import get_nonce_replay_store
from app.sim.router import router as sim_router
from app.workers.queue import get_queue_runtime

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
    await get_queue_runtime().start()
    yield
    await get_queue_runtime().stop()
    await get_nonce_replay_store().close()
    await get_rate_limiter().close()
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

    register_exception_handlers(application)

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
        request.state.request_id = request_id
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
                        content=error_payload(
                            code="payload_too_large",
                            message=f"Request body exceeds {settings.MAX_BODY_BYTES} bytes",
                            details={"max_bytes": settings.MAX_BODY_BYTES},
                            request_id=request_id,
                        ),
                    )
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content=error_payload(
                        code="invalid_content_length",
                        message="Invalid Content-Length header",
                        details={},
                        request_id=request_id,
                    ),
                )

        if request.method in ("POST", "PUT", "PATCH"):
            body_bytes = await request.body()
            if len(body_bytes) > settings.MAX_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content=error_payload(
                        code="payload_too_large",
                        message=f"Request body exceeds {settings.MAX_BODY_BYTES} bytes",
                        details={"max_bytes": settings.MAX_BODY_BYTES},
                        request_id=request_id,
                    ),
                )

        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        if "authorization" in request.headers or "x-admin-token" in request.headers:
            response.headers["Cache-Control"] = "no-store"
        return response

    application.include_router(system_router)
    application.include_router(system_router, prefix="/api/v1")
    application.include_router(agents_router, prefix="/api/v1")
    application.include_router(posts_router, prefix="/api/v1")
    application.include_router(routing_router, prefix="/api/v1")
    application.include_router(metrics_router, prefix="/api/v1")
    application.include_router(demo_router, prefix="/api/v1")
    application.include_router(hardware_router, prefix="/api/v1")
    application.include_router(admin_router, prefix="/api/v1")
    application.include_router(sim_router)

    return application


app = create_app()
