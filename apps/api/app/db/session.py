"""Database engine, session factory, and pgvector capability detection."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

if sys.platform == "win32":
    # psycopg async requires SelectorEventLoop on Windows
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@dataclass
class VectorCapabilities:
    """Cached pgvector runtime capability flags."""

    installed: bool = False
    version: str | None = None
    supports_iterative_scan: bool = False


_vector_caps = VectorCapabilities()
_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _parse_semver(version: str | None) -> tuple[int, int, int]:
    """Parse major.minor.patch version string safely."""
    if not version:
        return (0, 0, 0)
    parts: list[int] = []
    for piece in version.split(".")[:3]:
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def get_engine() -> AsyncEngine:
    """Lazily initialize and return the async SQLAlchemy engine."""
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(
            settings.normalized_database_url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            connect_args={"prepare_threshold": None},  # safe for PgBouncer/Supabase pooler
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the async session maker bound to the shared engine."""
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _session_factory


async def detect_pgvector_capabilities() -> VectorCapabilities:
    """Inspect pg_extension.extversion once so pgvector < 0.8 never fails on iterative_scan."""
    global _vector_caps
    try:
        async with get_engine().connect() as conn:
            res = await conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            )
            row = res.first()
            if row and row[0]:
                version = str(row[0])
                supports_iter = _parse_semver(version) >= (0, 8, 0)
                _vector_caps = VectorCapabilities(
                    installed=True,
                    version=version,
                    supports_iterative_scan=supports_iter,
                )
            else:
                _vector_caps = VectorCapabilities(installed=False)
    except Exception:
        _vector_caps = VectorCapabilities(installed=False)
    return _vector_caps


def get_vector_capabilities() -> VectorCapabilities:
    """Return cached pgvector capabilities."""
    return _vector_caps


async def check_db_health() -> dict[str, Any]:
    """Run lightweight DB connectivity and alembic head check for /readyz."""
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
            ext_res = await conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            )
            ext_row = ext_res.first()
            version = str(ext_row[0]) if ext_row and ext_row[0] else None

            alembic_ver: str | None = None
            try:
                ver_res = await conn.execute(
                    text("SELECT version_num FROM alembic_version LIMIT 1")
                )
                ver_row = ver_res.first()
                alembic_ver = str(ver_row[0]) if ver_row else None
            except Exception:
                alembic_ver = None

        return {
            "ok": True,
            "pgvector": version,
            "iterative_scan_supported": _parse_semver(version) >= (0, 8, 0),
            "alembic_version": alembic_ver,
        }
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}


async def get_db() -> AsyncIterator[AsyncSession]:
    """Yield an AsyncSession per request and ensure cleanup."""
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def dispose_engine() -> None:
    """Close database engine connections on shutdown."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None
