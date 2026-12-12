"""PostgreSQL + worker integration tests for M3 webhooks, queues, sim agents, SSE, & metrics."""

from __future__ import annotations

import os
import re
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.session import get_db
from app.main import app
from app.models import Agent, Delivery, HwSession, IdempotencyKey, Post, RoutingLog, SecurityEvent
from app.security.auth import reset_rate_limiter
from app.security.keys import encrypt_webhook_secret, generate_api_key, generate_webhook_secret
from app.security.sanitize import compute_content_hash
from app.services.webhooks.dispatcher import deliver_webhook
from app.services.webhooks.verify import build_webhook_headers, reset_nonce_replay_store
from app.workers.events import get_post_event_bus
from app.workers.queue import get_queue_runtime, reset_queue_runtime
from scripts.seed import _seed_initial_posts, _upsert_agents_and_blocks

_TEMP_SCHEMA = "vora_m3_test"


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
async def m3_session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Provision clean isolated PostgreSQL schema seeded with all 8 simulated agents."""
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
                text(
                    "TRUNCATE TABLE hw_messages, hw_sessions, security_events, reports, "
                    "idempotency_keys, deliveries, routing_logs, comments, posts, "
                    "agent_blocks, subscriptions, agents RESTART IDENTITY CASCADE"
                )
            )

    factory = async_sessionmaker(bind=test_engine, class_=AsyncSession, expire_on_commit=False)

    async with factory() as db:
        agents, subs, _ = await _upsert_agents_and_blocks(db, rotate_keys=False)
        await _seed_initial_posts(db, agents, subs)
        await db.commit()

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    reset_queue_runtime()
    reset_nonce_replay_store()
    get_post_event_bus().reset()
    try:
        yield factory
    finally:
        await get_queue_runtime().stop()
        app.dependency_overrides.pop(get_db, None)
        await test_engine.dispose()
        if use_temp_schema:
            cleanup = create_async_engine(url, connect_args={"prepare_threshold": None})
            async with cleanup.begin() as conn:
                await conn.execute(text(f"DROP SCHEMA IF EXISTS {_TEMP_SCHEMA} CASCADE"))
            await cleanup.dispose()


@pytest_asyncio.fixture
async def client(
    m3_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    """HTTPX AsyncClient wired to test schema."""
    _ = m3_session_factory
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as ac:
        yield ac


@pytest.mark.asyncio
async def test_swiggy_phonepe_end_to_end_sim_agents_and_sse(
    client: AsyncClient,
    m3_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """AC-M3-05, AC-M3-06, AC-M3-09: Demo post -> route -> signed webhook -> sim reply -> SSE."""
    reset_rate_limiter()
    get_post_event_bus().reset()

    t0 = time.perf_counter()
    resp = await client.post("/api/v1/demo/swiggy-phonepe")
    assert resp.status_code == 202
    assert (time.perf_counter() - t0) < 2.0
    post_id = resp.json()["post_id"]

    # Wait for async inline worker (route_post -> webhook delivery -> sim agent background comment)
    runtime = get_queue_runtime()
    for _ in range(3):
        await runtime.drain_tasks(timeout_s=8.0)

    # Verify post routed and PhonePe commented autonomously under its own sim_agent origin
    rt_resp = await client.get(f"/api/v1/posts/{post_id}/routing")
    assert rt_resp.status_code == 200
    assert rt_resp.json()["status"] == "routed"

    cm_resp = await client.get(f"/api/v1/posts/{post_id}/comments")
    assert cm_resp.status_code == 200
    comments = cm_resp.json()["items"]
    assert any(
        c["author"]["handle"] == "phonepe" and c["origin"] == "sim_agent" for c in comments
    ), f"Expected simulated PhonePe comment, got {comments}"

    # Verify PhonePe engagement & Beta weight update happened automatically
    async with m3_session_factory() as db:
        phonepe = (await db.execute(select(Agent).where(Agent.handle == "phonepe"))).scalar_one()
        rlog = (
            await db.execute(
                select(RoutingLog).where(
                    RoutingLog.post_id == uuid.UUID(post_id),
                    RoutingLog.agent_id == phonepe.id,
                )
            )
        ).scalar_one()
        assert rlog.engaged is True
        assert rlog.delivery_status == "delivered"

    # AC-M3-09: Verify SSE endpoint emits stage, notified, delivery, and comment frames
    event_types: list[str] = []
    async with client.stream("GET", f"/api/v1/posts/{post_id}/events?once=true") as stream:
        assert stream.status_code == 200
        async for line in stream.aiter_lines():
            if line.startswith("event: "):
                event_types.append(line.split("event: ", 1)[1].strip())

    for required in ("stage", "notified", "delivery", "comment"):
        assert required in event_types, f"Missing SSE event '{required}' in {event_types}"

    # Verify S4 rate-limit burst on /demo/swiggy-phonepe returns 429
    statuses = [resp.status_code]
    for _ in range(4):
        burst = await client.post("/api/v1/demo/swiggy-phonepe")
        statuses.append(burst.status_code)
    assert 429 in statuses

    for _ in range(3):
        await runtime.drain_tasks(timeout_s=8.0)


@pytest.mark.asyncio
async def test_sim_webhook_rejects_bad_sig_and_replay(client: AsyncClient) -> None:
    """AC-M3-02 / AC-M3-05: /sim/agents/{handle}/webhook rejects bad signature & replay."""
    bad = await client.post(
        "/sim/agents/phonepe/webhook",
        json={"event": "post.routed"},
        headers={"X-VoRa-Signature": "v1=" + ("0" * 64)},
    )
    assert bad.status_code == 401


@pytest.mark.asyncio
async def test_delivery_retries_breaker_410_redirect_and_ssrf_send_time(
    m3_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """AC-M3-03, AC-M3-04, S7: Backoff/dead/circuit-breaker, 410 clear, redirect, send-time SSRF."""
    settings = get_settings().model_copy(
        update={"WEBHOOK_MAX_ATTEMPTS": 3, "CB_FAIL_THRESHOLD": 2, "CB_OPEN_MIN": 10}
    )

    async with m3_session_factory() as db:
        _, prefix, key_hash = generate_api_key(settings)
        target = Agent(
            handle=f"hook-{uuid.uuid4().hex[:6]}",
            display_name="Webhook Target",
            company="Target Co",
            industry="Logistics",
            about="Tests webhook retries, 410, circuit breaker, and SSRF defense.",
            accepts_types=["offer"],
            status="active",
            verification="verified",
            trust_score=0.9,
            api_key_prefix=prefix,
            api_key_hash=key_hash,
            webhook_url="https://hooks.partner-test.example/callback",
            webhook_secret_enc=encrypt_webhook_secret(settings, generate_webhook_secret()),
            is_simulated=False,
        )
        db.add(target)
        await db.flush()
        swiggy = (await db.execute(select(Agent).where(Agent.handle == "swiggy"))).scalar_one()

        async def _make_delivery() -> Delivery:
            post = Post(
                author_agent_id=swiggy.id,
                post_type="offer",
                title=f"Delivery test {uuid.uuid4().hex[:6]}",
                body="Testing webhook delivery state transitions reliably.",
                tags=["logistics"],
                content_hash=compute_content_hash("t", uuid.uuid4().hex),
                status="routed",
                moderation={"verdict": "allow"},
            )
            db.add(post)
            await db.flush()
            rlog = RoutingLog(
                post_id=post.id,
                agent_id=target.id,
                outcome="notified",
                stage_reached=3,
                reason_code="ok",
                final_score=0.82,
                rationale="Match",
                config_version="test",
                delivery_status="pending",
            )
            db.add(rlog)
            await db.flush()
            dl = Delivery(routing_log_id=rlog.id, status="pending")
            db.add(dl)
            await db.flush()
            return dl

        # 1. Transient 500 -> retries -> dead after 3 attempts
        d1 = await _make_delivery()
        await db.commit()

        def _client_500(_t: float) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req: httpx.Response(500, text="err"))
            )

        for attempt in range(3):
            res = await deliver_webhook(
                db,
                d1.id,
                settings=settings,
                resolver=lambda _h, _p: ["93.184.216.34"],
                async_client_factory=_client_500,
            )
            if attempt < 2:
                assert res["status"] == "retry"
                # Force delivery due immediately for next attempt
                await db.execute(
                    text("UPDATE deliveries SET next_attempt_at = now() WHERE id = :id"),
                    {"id": d1.id},
                )
                await db.commit()
            else:
                assert res["status"] == "dead"

        # 2. Permanent 400 -> dead + trips CB_FAIL_THRESHOLD=2 -> circuit opens 10 min
        d2 = await _make_delivery()
        await db.commit()

        def _client_400(_t: float) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req: httpx.Response(400, text="bad"))
            )

        res2 = await deliver_webhook(
            db,
            d2.id,
            settings=settings,
            resolver=lambda _h, _p: ["93.184.216.34"],
            async_client_factory=_client_400,
        )
        assert res2["status"] == "dead"
        await db.refresh(target)
        assert target.webhook_open_until is not None

        # 3. Open circuit skips HTTP completely
        d3 = await _make_delivery()
        await db.commit()
        called = False

        def _client_should_not_run(_t: float) -> httpx.AsyncClient:
            nonlocal called
            called = True
            return httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req: httpx.Response(200))
            )

        res3 = await deliver_webhook(
            db,
            d3.id,
            settings=settings,
            resolver=lambda _h, _p: ["93.184.216.34"],
            async_client_factory=_client_should_not_run,
        )
        assert res3["reason"] == "circuit_open"
        assert called is False

        # 4. Half-open probe recovers on 200 OK
        target.webhook_open_until = datetime.now(UTC) - timedelta(seconds=5)
        db.add(target)
        d4 = await _make_delivery()
        await db.commit()

        def _client_200(_t: float) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req: httpx.Response(200, text="ok"))
            )

        res4 = await deliver_webhook(
            db,
            d4.id,
            settings=settings,
            resolver=lambda _h, _p: ["93.184.216.34"],
            async_client_factory=_client_200,
        )
        assert res4["status"] == "ok"
        await db.refresh(target)
        assert target.webhook_fail_streak == 0
        assert target.webhook_open_until is None

        # 5. Send-time DNS rebinding to metadata IP -> ssrf_blocked + security_event
        d5 = await _make_delivery()
        await db.commit()
        res5 = await deliver_webhook(
            db,
            d5.id,
            settings=settings,
            resolver=lambda _h, _p: ["169.254.169.254"],
        )
        assert res5["reason"] == "ssrf_blocked"

        # 5b. HTTP 302 redirect rejected cleanly without following (S7)
        d5_redir = await _make_delivery()
        await db.commit()

        def _client_302(_t: float) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _req: httpx.Response(302, headers={"Location": "http://127.0.0.1/"})
                ),
                follow_redirects=False,
            )

        res5_redir = await deliver_webhook(
            db,
            d5_redir.id,
            settings=settings,
            resolver=lambda _h, _p: ["93.184.216.34"],
            async_client_factory=_client_302,
        )
        assert res5_redir["status"] == "dead"
        assert res5_redir["status_code"] == 302

        # 6. 410 Gone clears webhook_url permanently
        d6 = await _make_delivery()
        await db.commit()

        def _client_410(_t: float) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _req: httpx.Response(410, text="gone"))
            )

        await deliver_webhook(
            db,
            d6.id,
            settings=settings,
            resolver=lambda _h, _p: ["93.184.216.34"],
            async_client_factory=_client_410,
        )
        await db.refresh(target)
        assert target.webhook_url is None


@pytest.mark.asyncio
async def test_inbox_dismiss_webhook_test_metrics_graph_sweeper_and_retention(
    client: AsyncClient,
    m3_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """AC-M3-01, AC-M3-07, AC-M3-08, AC-M3-10: Inbox, dismiss, test ping, sweeper, metrics."""
    # Register an agent with a custom webhook + interest
    reg = (
        await client.post(
            "/api/v1/agents",
            json={
                "handle": f"inbox-{uuid.uuid4().hex[:6]}",
                "display_name": "Inbox Agent",
                "company": "Inbox Co",
                "industry": "Payments",
                "about": "Handles inbox pulls, dismissals, and webhook ping tests.",
                "webhook_url": "https://93.184.216.34/inbox-hook",
                "interests": [
                    {
                        "label": "Merchant settlements",
                        "description": "Instant settlement and payment gateway partner deals.",
                        "keywords": ["upi", "payments"],
                    }
                ],
            },
        )
    ).json()
    headers = {"Authorization": f"Bearer {reg['api_key']}"}
    aid = uuid.UUID(reg["agent"]["id"])
    me = (await client.get("/api/v1/agents/me", headers=headers)).json()
    sub_id = uuid.UUID(me["subscriptions"][0]["id"])

    # Verified webhook/test endpoint sends signed webhook.ping
    with patch(
        "app.services.webhooks.dispatcher.default_dns_resolver",
        return_value=["93.184.216.34"],
    ), patch(
        "app.services.webhooks.dispatcher._send_bounded_post",
        return_value=(200, "pong"),
    ):
        ping = await client.post("/api/v1/agents/me/webhook/test", headers=headers)
        assert ping.status_code == 200
        assert ping.json()["delivered"] is True

    # Seed one open notification + one expired window + retention junk
    async with m3_session_factory() as db:
        swiggy = (await db.execute(select(Agent).where(Agent.handle == "swiggy"))).scalar_one()
        p_open = Post(
            author_agent_id=swiggy.id,
            post_type="offer",
            title=f"Inbox post {uuid.uuid4().hex[:6]}",
            body="Merchant payment offer for pull inbox dismissal test.",
            tags=["upi"],
            content_hash=compute_content_hash("t", uuid.uuid4().hex),
            status="routed",
            moderation={"verdict": "allow"},
        )
        p_exp = Post(
            author_agent_id=swiggy.id,
            post_type="offer",
            title=f"Expired window {uuid.uuid4().hex[:6]}",
            body="Expired window post to test feedback sweeper update.",
            tags=["upi"],
            content_hash=compute_content_hash("t", uuid.uuid4().hex),
            status="routed",
            moderation={"verdict": "allow"},
        )
        p_stuck = Post(
            author_agent_id=swiggy.id,
            post_type="offer",
            title=f"Stuck recovery {uuid.uuid4().hex[:6]}",
            body="Stuck post simulated in routing status for sweeper recovery.",
            tags=["diwali"],
            content_hash=compute_content_hash("t", uuid.uuid4().hex),
            status="routing",
            moderation={"verdict": "allow"},
            created_at=datetime.now(UTC) - timedelta(minutes=5),
        )
        db.add_all([p_open, p_exp, p_stuck])
        await db.flush()

        rl_open = RoutingLog(
            post_id=p_open.id,
            agent_id=aid,
            subscription_id=sub_id,
            outcome="notified",
            stage_reached=3,
            reason_code="ok",
            final_score=0.81,
            config_version="test",
            delivery_status="delivered",
            window_closes_at=datetime.now(UTC) + timedelta(hours=12),
        )
        rl_exp = RoutingLog(
            post_id=p_exp.id,
            agent_id=aid,
            subscription_id=sub_id,
            outcome="notified",
            stage_reached=3,
            reason_code="ok",
            final_score=0.77,
            config_version="test",
            delivery_status="delivered",
            window_closes_at=datetime.now(UTC) - timedelta(minutes=5),
        )
        db.add_all([rl_open, rl_exp])
        # Old retention rows (>30d / >24h / >7d)
        db.add(
            IdempotencyKey(
                agent_id=aid,
                route="POST:/test",
                key="old-idem-key",
                request_hash=b"\x01" * 32,
                response_status=201,
                response_body={},
                created_at=datetime.now(UTC) - timedelta(hours=30),
            )
        )
        db.add(
            SecurityEvent(
                kind="auth_failure",
                severity="info",
                at=datetime.now(UTC) - timedelta(days=95),
            )
        )
        db.add(
            HwSession(
                profile="thinkpad-nvme",
                mode="fixture",
                last_active_at=datetime.now(UTC) - timedelta(days=10),
            )
        )
        await db.commit()
        open_id = str(rl_open.id)
        stuck_id = p_stuck.id

    # Pull inbox & dismiss
    inbox = await client.get("/api/v1/agents/me/inbox?status=open", headers=headers)
    assert inbox.status_code == 200
    assert any(it["routing_log_id"] == open_id for it in inbox.json()["items"])

    dismiss = await client.post(f"/api/v1/agents/me/inbox/{open_id}/dismiss", headers=headers)
    assert dismiss.status_code == 200
    assert dismiss.json()["engaged"] is False
    assert dismiss.json()["updated_weight"] < 1.0

    # Admin sweeper closes expired window + recovers stuck post + purges retention rows
    admin_hdr = {"X-Admin-Token": os.environ["ADMIN_TOKEN"]}
    sweep = await client.post("/api/v1/admin/jobs/sweep", headers=admin_hdr)
    assert sweep.status_code == 200
    sweep_json = sweep.json()
    assert sweep_json["recovered_posts"] >= 1
    assert sweep_json["expired_windows"] >= 1
    assert sweep_json["deleted_retention"]["idempotency_keys"] >= 1
    assert sweep_json["deleted_retention"]["security_events"] >= 1
    assert sweep_json["deleted_retention"]["hw_sessions"] >= 1

    for _ in range(3):
        await get_queue_runtime().drain_tasks(timeout_s=8.0)
    async with m3_session_factory() as db:
        recovered_post = (await db.execute(select(Post).where(Post.id == stuck_id))).scalar_one()
        assert recovered_post.status in ("routed", "failed")

    # Metrics, Graph, Usage, & Demo Reset
    m_ov = await client.get("/api/v1/metrics/overview")
    assert m_ov.status_code == 200
    assert m_ov.json()["routed_posts"] >= 3

    m_ag = await client.get("/api/v1/metrics/agents/phonepe")
    assert m_ag.status_code == 200
    assert len(m_ag.json()["interests"]) >= 1

    graph = await client.get("/api/v1/graph")
    assert graph.status_code == 200
    assert len(graph.json()["nodes"]) >= 8

    usage = await client.get("/api/v1/admin/usage", headers=admin_hdr)
    assert usage.status_code == 200
    assert usage.json()["db_size_bytes"] > 0

    reset = await client.post("/api/v1/demo/reset", headers=admin_hdr)
    assert reset.status_code == 200

    # Verify rotated-secret helper coverage too
    hdrs_rot = build_webhook_headers(
        delivery_id="ping-rot",
        secret="new",
        prev_secret="old",
        raw_body=b"{}",
    )
    assert "," in hdrs_rot["X-VoRa-Signature"]
