"""PostgreSQL integration & CLI tests for M4 Hardware Desk REST API and hwq CLI."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.session import get_db
from app.main import app
from app.security.auth import reset_rate_limiter

_TEMP_SCHEMA = "vora_m4_test"


def _is_ci_local_postgres(url: str) -> bool:
    return "localhost" in url or "127.0.0.1" in url


def _should_run_pg_tests() -> bool:
    settings = get_settings()
    if os.environ.get("RUN_PG_INTEGRATION") == "1":
        return True
    return bool(
        os.environ.get("CI") == "true"
        and _is_ci_local_postgres(settings.normalized_database_url)
    )


pytestmark = pytest.mark.skipif(
    not _should_run_pg_tests(),
    reason="PostgreSQL integration tests run in CI or with RUN_PG_INTEGRATION=1",
)


@pytest_asyncio.fixture(scope="module")
async def m4_session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Provision clean isolated PostgreSQL schema for Hardware Desk API tests."""
    settings = get_settings()
    url = settings.normalized_database_url
    use_temp_schema = not _is_ci_local_postgres(url)

    if use_temp_schema:
        admin_engine = create_async_engine(url, connect_args={"prepare_threshold": None})
        migration_sql = (
            Path(__file__).resolve().parents[1]
            / "alembic"
            / "versions"
            / "0002_core_schema.py"
        ).read_text(encoding="utf-8")
        m = re.search(
            r'def upgrade\(\) -> None:.*?op\.execute\(\s*"""(.*?)"""\s*\)',
            migration_sql,
            re.DOTALL,
        )
        assert m is not None
        ddl = m.group(1)

        async with admin_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {_TEMP_SCHEMA} CASCADE"))
            await conn.execute(text(f"CREATE SCHEMA {_TEMP_SCHEMA}"))
            await conn.execute(text(f"SET LOCAL search_path TO {_TEMP_SCHEMA}, public, extensions"))
            raw_conn = await conn.get_raw_connection()
            await raw_conn.driver_connection.execute(ddl)  # type: ignore[union-attr]
        await admin_engine.dispose()

        test_engine = create_async_engine(url, connect_args={"prepare_threshold": None})

        @event.listens_for(test_engine.sync_engine, "connect")
        def _set_search_path(dbapi_conn: object, _rec: object) -> None:
            cur = dbapi_conn.cursor()  # type: ignore[attr-defined]
            cur.execute(f"SET search_path TO {_TEMP_SCHEMA}, public, extensions")
            cur.close()
            dbapi_conn.commit()  # type: ignore[attr-defined]
    else:
        test_engine = create_async_engine(url, connect_args={"prepare_threshold": None})
        async with test_engine.begin() as conn:
            await conn.execute(
                text("TRUNCATE TABLE hw_messages, hw_sessions RESTART IDENTITY CASCADE")
            )

    factory = async_sessionmaker(bind=test_engine, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield factory
    finally:
        app.dependency_overrides.pop(get_db, None)
        await test_engine.dispose()
        if use_temp_schema:
            cleanup = create_async_engine(url, connect_args={"prepare_threshold": None})
            async with cleanup.begin() as conn:
                await conn.execute(text(f"DROP SCHEMA IF EXISTS {_TEMP_SCHEMA} CASCADE"))
            await cleanup.dispose()


@pytest_asyncio.fixture
async def client(
    m4_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    """HTTPX AsyncClient wired to isolated M4 test schema."""
    _ = m4_session_factory
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as ac:
        yield ac


@pytest.mark.asyncio
async def test_hardware_api_full_session_lifecycle_and_rate_limit(client: AsyncClient) -> None:
    """AC-M4-03, AC-M4-07, AC-M4-08: Capabilities, tools, session chat, follow-up, delete, 429."""
    reset_rate_limiter()

    caps = await client.get("/api/v1/hardware/capabilities?profile=thinkpad-nvme")
    assert caps.status_code == 200
    c_json = caps.json()
    assert c_json["simulated"] is True
    assert "memory_slots" in c_json["tools_available"]
    assert "gpu_nvidia" in c_json["tools_missing"]

    bad_prof = await client.get("/api/v1/hardware/capabilities?profile=nonexistent-hw")
    assert bad_prof.status_code == 404

    tools = await client.get("/api/v1/hardware/tools?profile=gaming-nvidia")
    assert tools.status_code == 200
    assert len(tools.json()) >= 10
    assert any(t["name"] == "gpu_nvidia" and t["available"] for t in tools.json())

    # Create session -> ask RAM -> ask GPU follow-up -> read transcript -> delete
    sess = await client.post(
        "/api/v1/hardware/sessions",
        json={"mode": "fixture", "profile": "thinkpad-nvme"},
    )
    assert sess.status_code == 201
    sid = sess.json()["id"]
    assert sess.json()["simulated"] is True

    m1 = await client.post(
        f"/api/v1/hardware/sessions/{sid}/messages",
        json={"message": "Can I add more RAM, and how much?"},
    )
    assert m1.status_code == 200
    assert m1.json()["grounded"] is True
    assert m1.json()["simulated"] is True
    assert "64 GB" in m1.json()["answer"]

    m2 = await client.post(
        f"/api/v1/hardware/sessions/{sid}/messages",
        json={"message": "and what about the GPU?"},
    )
    assert m2.status_code == 200
    assert any(t["tool"] == "gpu_devices" for t in m2.json()["tool_trace"])

    hist = await client.get(f"/api/v1/hardware/sessions/{sid}")
    assert hist.status_code == 200
    assert len(hist.json()["messages"]) == 4

    deleted = await client.delete(f"/api/v1/hardware/sessions/{sid}")
    assert deleted.status_code == 204
    missing = await client.get(f"/api/v1/hardware/sessions/{sid}")
    assert missing.status_code == 404

    # 429 burst enforcement on hw session create/messages (12/min/IP)
    statuses: list[int] = []
    for _ in range(14):
        burst = await client.post(
            "/api/v1/hardware/sessions",
            json={"mode": "fixture", "profile": "minimal-vm"},
        )
        statuses.append(burst.status_code)
    assert 429 in statuses


def test_hwq_cli_one_shot_fixture_execution() -> None:
    """AC-M4-08 / §13.8: CLI shares engine cleanly with --mode fixture."""
    api_dir = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.hw.cli",
            "--mode",
            "fixture",
            "--profile",
            "thinkpad-nvme",
            "--provider",
            "fake",
            "--question",
            "Can I add more RAM, and how much?",
        ],
        cwd=str(api_dir),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "16 GB" in proc.stdout and "64 GB" in proc.stdout
    assert "grounded=True" in proc.stdout
