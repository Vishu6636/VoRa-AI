"""Worker DB session helper honoring test get_db dependency overrides cleanly."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db, get_session_factory


@asynccontextmanager
async def open_worker_session() -> AsyncIterator[AsyncSession]:
    """Open an AsyncSession, honoring FastAPI dependency overrides during tests."""
    from app.main import app

    override = app.dependency_overrides.get(get_db)
    if override is not None:
        agen = cast(AsyncIterator[AsyncSession], override())
        session = await anext(agen)
        try:
            yield session
        finally:
            try:
                await anext(agen)
            except StopAsyncIteration:
                pass
            except Exception:
                await _safe_aclose(agen)
        return

    factory = get_session_factory()
    async with factory() as session:
        yield session


async def _safe_aclose(agen: Any) -> None:
    close_fn = getattr(agen, "aclose", None)
    if callable(close_fn):
        await close_fn()
