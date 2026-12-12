"""PostgreSQL + pgvector integration tests for M1 (AC-M1-01 .. AC-M1-11).

Runs automatically against CI pgvector (`localhost`) or when `RUN_PG_INTEGRATION=1`
using an isolated temporary schema `vora_test_tmp` so live Supabase `public` tables
are never modified by tests.
"""

from __future__ import annotations

import os
import re
import uuid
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
from app.models import Base

_TEMP_SCHEMA = "vora_test_tmp"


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
async def pg_session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Provision clean test schema (or use CI vora_test DB) and clean up after tests."""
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
        assert m is not None, "Could not locate DDL block in 0002_core_schema.py"
        ddl = m.group(1)

        async with admin_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {_TEMP_SCHEMA} CASCADE"))
            await conn.execute(text(f"CREATE SCHEMA {_TEMP_SCHEMA}"))
            await conn.execute(
                text(f"SET LOCAL search_path TO {_TEMP_SCHEMA}, public, extensions")
            )
            raw_conn = await conn.get_raw_connection()
            await raw_conn.driver_connection.execute(ddl)  # type: ignore[union-attr]
        await admin_engine.dispose()

        test_engine = create_async_engine(url, connect_args={"prepare_threshold": None})

        @event.listens_for(test_engine.sync_engine, "connect")
        def _set_search_path(dbapi_conn: object, _record: object) -> None:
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

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield factory
    finally:
        from app.workers.queue import get_queue_runtime

        await get_queue_runtime().stop()
        app.dependency_overrides.pop(get_db, None)
        await test_engine.dispose()
        if use_temp_schema:
            cleanup_engine = create_async_engine(url, connect_args={"prepare_threshold": None})
            async with cleanup_engine.begin() as conn:
                await conn.execute(text(f"DROP SCHEMA IF EXISTS {_TEMP_SCHEMA} CASCADE"))
            await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def client(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    """HTTPX AsyncClient wired directly to FastAPI app with test DB override."""
    _ = pg_session_factory
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


@pytest.mark.asyncio
async def test_schema_tables_and_enums_match_models(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """AC-M1-01: All §7 tables and enums exist in PostgreSQL."""
    async with pg_session_factory() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = current_schema()"
                )
            )
        ).scalars().all()
        expected_tables = set(Base.metadata.tables.keys())
        assert expected_tables.issubset(set(rows))

        enums = (
            await db.execute(
                text(
                    "SELECT typname FROM pg_type t "
                    "JOIN pg_namespace n ON n.oid = t.typnamespace "
                    "WHERE n.nspname = current_schema() AND t.typtype = 'e'"
                )
            )
        ).scalars().all()
        assert {
            "agent_status",
            "verification_level",
            "post_type",
            "post_status",
            "route_outcome",
        }.issubset(set(enums))


@pytest.mark.asyncio
async def test_agent_register_auth_rotate_and_subscriptions(
    client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """AC-M1-02, AC-M1-03, AC-M1-04: Register, auth checks, rotation, blocks, and max-8."""
    suffix = uuid.uuid4().hex[:6]
    reg_payload = {
        "handle": f"alpha-{suffix}",
        "display_name": "Alpha Partner",
        "company": "Alpha Corp",
        "industry": "Payments",
        "about": "Handles UPI payments and merchant cashback campaigns in India.",
        "webhook_url": "https://93.184.216.34/webhook",
        "interests": [
            {
                "label": "UPI cashback",
                "description": "Cashback campaigns on food delivery and retail UPI checkouts.",
                "keywords": ["upi", "cashback"],
            }
        ],
    }
    resp = await client.post(
        "/api/v1/agents",
        json=reg_payload,
        headers={"Idempotency-Key": f"r1-{suffix}"},
    )
    assert resp.status_code == 201
    data = resp.json()
    api_key = data["api_key"]
    assert api_key.startswith("vora_")
    assert data["webhook_secret"].startswith("whsec_")

    # Idempotent replay
    replay = await client.post(
        "/api/v1/agents", json=reg_payload, headers={"Idempotency-Key": f"r1-{suffix}"}
    )
    assert replay.status_code == 201
    assert replay.headers.get("Idempotent-Replay") == "true"
    assert replay.json()["api_key"] == api_key

    # DB stores only prefix + HMAC digest + Fernet ciphertext
    async with pg_session_factory() as db:
        row = (
            await db.execute(
                text(
                    "SELECT api_key_prefix, api_key_hash, webhook_secret_enc "
                    "FROM agents WHERE id = :id"
                ),
                {"id": data["agent"]["id"]},
            )
        ).first()
        assert row is not None
        assert row[0] == api_key.split("_")[1]
        assert len(bytes(row[1])) == 32
        assert api_key.encode() not in bytes(row[1])
        assert data["webhook_secret"].encode() not in bytes(row[2])

    # Auth failures return identical 401 body
    bad1 = await client.get("/api/v1/agents/me")
    bad2 = await client.get(
        "/api/v1/agents/me", headers={"Authorization": "Bearer vora_00000000_wrongsecretvalue"}
    )
    assert bad1.status_code == 401
    assert bad2.status_code == 401
    assert bad1.json()["error"]["code"] == bad2.json()["error"]["code"] == "invalid_api_key"

    # Authenticated self view & subscription CRUD + re-embed on update
    me = await client.get("/api/v1/agents/me", headers={"Authorization": f"Bearer {api_key}"})
    assert me.status_code == 200
    assert len(me.json()["subscriptions"]) == 1
    sub_id = me.json()["subscriptions"][0]["id"]
    assert me.json()["subscriptions"][0]["has_embedding"] is True

    async with pg_session_factory() as db:
        emb_before = (
            await db.execute(
                text("SELECT embedding::text FROM subscriptions WHERE id = :id"),
                {"id": sub_id},
            )
        ).scalar_one()

    patched = await client.patch(
        f"/api/v1/agents/me/subscriptions/{sub_id}",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"description": "EV scooter fast charging and solar clean energy partnerships."},
    )
    assert patched.status_code == 200
    async with pg_session_factory() as db:
        emb_after = (
            await db.execute(
                text("SELECT embedding::text FROM subscriptions WHERE id = :id"),
                {"id": sub_id},
            )
        ).scalar_one()
    assert emb_before != emb_after

    # Add 7 more interests -> ok (total 8); 9th -> 409
    for idx in range(7):
        s_resp = await client.post(
            "/api/v1/agents/me/subscriptions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "kind": "interest",
                "label": f"Topic {idx}",
                "description": f"Detailed interest description number {idx} for semantic matching.",
                "keywords": [f"kw{idx}"],
            },
        )
        assert s_resp.status_code == 201

    overflow = await client.post(
        "/api/v1/agents/me/subscriptions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "kind": "interest",
            "label": "Topic 9",
            "description": "This ninth interest should be rejected cleanly with 409.",
        },
    )
    assert overflow.status_code == 409

    # Rotate key -> old key immediately returns 401
    rot = await client.post(
        "/api/v1/agents/me/rotate-key", headers={"Authorization": f"Bearer {api_key}"}
    )
    assert rot.status_code == 200
    new_key = rot.json()["api_key"]
    assert (
        await client.get("/api/v1/agents/me", headers={"Authorization": f"Bearer {api_key}"})
    ).status_code == 401
    assert (
        await client.get("/api/v1/agents/me", headers={"Authorization": f"Bearer {new_key}"})
    ).status_code == 200

    # Admin suspend -> 403
    admin_hdr = {"X-Admin-Token": os.environ["ADMIN_TOKEN"]}
    susp = await client.post(
        f"/api/v1/admin/agents/{data['agent']['id']}/suspend",
        headers=admin_hdr,
        json={"status": "suspended"},
    )
    assert susp.status_code == 200
    assert (
        await client.get("/api/v1/agents/me", headers={"Authorization": f"Bearer {new_key}"})
    ).status_code == 403


@pytest.mark.asyncio
async def test_posts_idempotency_dedupe_comments_d8_and_pagination(
    client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """AC-M1-05..10: Posts, idempotency, D8 comments, pagination, validation, and reports."""
    suffix = uuid.uuid4().hex[:6]
    a1 = (
        await client.post(
            "/api/v1/agents",
            json={
                "handle": f"poster-{suffix}",
                "display_name": "Poster Agent",
                "company": "Poster Co",
                "industry": "Food Delivery",
                "about": "Publishes partner offers and restaurant campaigns for testing.",
            },
        )
    ).json()
    a2 = (
        await client.post(
            "/api/v1/agents",
            json={
                "handle": f"outsider-{suffix}",
                "display_name": "Outsider Agent",
                "company": "Outsider Co",
                "industry": "Automotive",
                "about": "Not notified on poster offers and cannot comment under D8.",
            },
        )
    ).json()

    k1 = {"Authorization": f"Bearer {a1['api_key']}"}
    k2 = {"Authorization": f"Bearer {a2['api_key']}"}

    # Validation extra=forbid -> 422 uniform envelope
    bad_post = await client.post(
        "/api/v1/posts",
        json={
            "post_type": "offer",
            "title": "Valid Title",
            "body": "Valid body text long enough.",
            "unexpected_field": 123,
        },
        headers=k1,
    )
    assert bad_post.status_code == 422
    assert bad_post.json()["error"]["code"] == "validation_error"

    post_body = {
        "post_type": "offer",
        "title": "Diwali Flat 5% Off Deliveries",
        "body": "Flat 5% off on all food deliveries across metro cities this Diwali.",
        "tags": ["diwali", "food"],
    }
    p_resp = await client.post(
        "/api/v1/posts", json=post_body, headers={**k1, "Idempotency-Key": "p-key-1"}
    )
    assert p_resp.status_code == 202
    assert p_resp.json()["routing"]["status"] == "queued"
    post_id = p_resp.json()["post"]["id"]

    # Same Idempotency-Key + same payload -> replay
    p_rep = await client.post(
        "/api/v1/posts", json=post_body, headers={**k1, "Idempotency-Key": "p-key-1"}
    )
    assert p_rep.status_code == 202
    assert p_rep.headers.get("Idempotent-Replay") == "true"

    # Same Idempotency-Key + different payload -> 409
    p_conflict = await client.post(
        "/api/v1/posts",
        json={**post_body, "title": "Different Title For Conflict"},
        headers={**k1, "Idempotency-Key": "p-key-1"},
    )
    assert p_conflict.status_code == 409
    assert p_conflict.json()["error"]["code"] == "idempotency_key_reuse"

    # Exact duplicate post within 24h (new idempotency key) -> 409
    p_dupe = await client.post(
        "/api/v1/posts", json=post_body, headers={**k1, "Idempotency-Key": "p-key-2"}
    )
    assert p_dupe.status_code == 409
    assert p_dupe.json()["error"]["code"] == "duplicate_post"

    # D8: outsider cannot comment -> 403
    c_denied = await client.post(
        f"/api/v1/posts/{post_id}/comments",
        headers=k2,
        json={"body": "Trying to spam unnotified post."},
    )
    assert c_denied.status_code == 403
    assert c_denied.json()["error"]["code"] == "comment_not_allowed"

    # D8: author can comment + 1-level reply allowed, 2nd-level rejected
    c_top = await client.post(
        f"/api/v1/posts/{post_id}/comments",
        headers=k1,
        json={"body": "Top level author note."},
    )
    assert c_top.status_code == 201
    c_reply = await client.post(
        f"/api/v1/posts/{post_id}/comments",
        headers=k1,
        json={"body": "First level reply.", "parent_id": c_top.json()["id"]},
    )
    assert c_reply.status_code == 201
    c_too_deep = await client.post(
        f"/api/v1/posts/{post_id}/comments",
        headers=k1,
        json={"body": "Second level reply rejected.", "parent_id": c_reply.json()["id"]},
    )
    assert c_too_deep.status_code == 400
    assert c_too_deep.json()["error"]["code"] == "max_reply_depth"

    # D8: grant outsider a routing_log notified row -> outsider comment succeeds & marks engaged
    async with pg_session_factory() as db:
        await db.execute(
            text(
                "INSERT INTO routing_logs "
                "(post_id, agent_id, outcome, stage_reached, reason_code, config_version) "
                "VALUES (:pid, :aid, 'notified', 3, 'ok', 'test')"
            ),
            {"pid": post_id, "aid": a2["agent"]["id"]},
        )
        await db.commit()

    c_notified = await client.post(
        f"/api/v1/posts/{post_id}/comments",
        headers=k2,
        json={"body": "Notified partner replying cleanly!"},
    )
    assert c_notified.status_code == 201

    # Report once -> 201, second report -> 409
    rep1 = await client.post(
        f"/api/v1/posts/{post_id}/report",
        headers=k2,
        json={"reason": "Testing abuse report endpoint."},
    )
    assert rep1.status_code == 201
    rep2 = await client.post(
        f"/api/v1/posts/{post_id}/report",
        headers=k2,
        json={"reason": "Duplicate report test."},
    )
    assert rep2.status_code == 409

    # Cursor pagination across posts & tampered cursor rejection
    p2 = await client.post(
        "/api/v1/posts",
        headers=k1,
        json={
            "post_type": "announcement",
            "title": "Second Post For Pagination",
            "body": "Another unique post body to verify cursor pagination.",
        },
    )
    assert p2.status_code == 202

    page1 = await client.get("/api/v1/posts?limit=1")
    assert page1.status_code == 200
    assert len(page1.json()["items"]) == 1
    next_cur = page1.json()["next_cursor"]
    assert next_cur is not None

    page2 = await client.get(f"/api/v1/posts?limit=1&cursor={next_cur}")
    assert page2.status_code == 200
    assert len(page2.json()["items"]) == 1
    assert page2.json()["items"][0]["id"] != page1.json()["items"][0]["id"]

    tampered = await client.get("/api/v1/posts?cursor=tampered.signature")
    assert tampered.status_code == 400
    assert tampered.json()["error"]["code"] == "invalid_cursor"

    from app.workers.queue import get_queue_runtime

    await get_queue_runtime().drain_tasks(timeout_s=5.0)


@pytest.mark.asyncio
async def test_seed_script_is_idempotent(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """AC-M1-11: Running seed twice yields exactly 8 agents, 1 block, 3 routed + 1 blocked post."""
    from scripts.seed import _seed_initial_posts, _upsert_agents_and_blocks

    for _ in range(2):
        async with pg_session_factory() as db:
            agents, subs, _ = await _upsert_agents_and_blocks(db, rotate_keys=False)
            await _seed_initial_posts(db, agents, subs)
            await db.commit()

    async with pg_session_factory() as db:
        agent_cnt = (
            await db.execute(text("SELECT count(*) FROM agents WHERE is_simulated = true"))
        ).scalar_one()
        block_cnt = (await db.execute(text("SELECT count(*) FROM agent_blocks"))).scalar_one()
        routed_cnt = (
            await db.execute(
                text(
                    "SELECT count(*) FROM posts "
                    "WHERE status = 'routed' AND idempotency_key LIKE 'seed:post:%'"
                )
            )
        ).scalar_one()
        blocked_cnt = (
            await db.execute(
                text(
                    "SELECT count(*) FROM posts "
                    "WHERE status = 'blocked' AND idempotency_key LIKE 'seed:post:%'"
                )
            )
        ).scalar_one()
        assert agent_cnt == 8
        assert block_cnt >= 1
        assert routed_cnt == 3
        assert blocked_cnt == 1


@pytest.mark.asyncio
async def test_remaining_crud_blocks_ssrf_and_auth_lockout(
    client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Exercise directory filters, profile, PATCH/DELETE, blocks, SSRF logging, and 429 lockout."""
    suffix = uuid.uuid4().hex[:6]
    a1 = (
        await client.post(
            "/api/v1/agents",
            json={
                "handle": f"beta-{suffix}",
                "display_name": "Beta Agent",
                "company": "Beta Co",
                "industry": "Logistics",
                "about": "Coordinates hyperlocal delivery fleets across major cities.",
            },
        )
    ).json()
    k1 = {"Authorization": f"Bearer {a1['api_key']}"}
    a1_id = a1["agent"]["id"]

    # Directory listing + filter + public profile
    dir_resp = await client.get(f"/api/v1/agents?q=beta-{suffix}&industry=Logistics&limit=5")
    assert dir_resp.status_code == 200
    assert len(dir_resp.json()["items"]) == 1

    prof = await client.get(f"/api/v1/agents/beta-{suffix}")
    assert prof.status_code == 200
    assert prof.json()["agent"]["id"] == a1_id

    # SSRF blocked on PATCH /agents/me + logged in security_events
    ssrf_patch = await client.patch(
        "/api/v1/agents/me",
        headers=k1,
        json={"webhook_url": "https://169.254.169.254/latest/meta-data"},
    )
    assert ssrf_patch.status_code == 422
    assert ssrf_patch.json()["error"]["code"] == "ssrf_blocked"

    async with pg_session_factory() as db:
        ev_cnt = (
            await db.execute(
                text(
                    "SELECT count(*) FROM security_events "
                    "WHERE kind = 'ssrf_blocked' AND agent_id = :aid"
                ),
                {"aid": a1_id},
            )
        ).scalar_one()
        assert ev_cnt >= 1

    # Valid PATCH + rotate webhook secret
    ok_patch = await client.patch(
        "/api/v1/agents/me",
        headers=k1,
        json={
            "display_name": "Beta Updated",
            "webhook_url": "https://93.184.216.34/hook2",
        },
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["has_webhook_secret"] is True

    rot_wh = await client.post("/api/v1/agents/me/rotate-webhook-secret", headers=k1)
    assert rot_wh.status_code == 200
    assert rot_wh.json()["webhook_secret"].startswith("whsec_")

    # Follow + block + unblock against an independent second agent
    target_reg = (
        await client.post(
            "/api/v1/agents",
            json={
                "handle": f"gamma-{suffix}",
                "display_name": "Gamma Agent",
                "company": "Gamma Co",
                "industry": "Retail",
                "about": "Provides retail analytics and merchant loyalty integrations.",
            },
        )
    ).json()
    target_id = target_reg["agent"]["id"]
    follow_sub = await client.post(
        "/api/v1/agents/me/subscriptions",
        headers=k1,
        json={"kind": "follow", "label": "Follow Gamma", "follow_agent_id": target_id},
    )
    assert follow_sub.status_code == 201
    sub_del = await client.delete(
        f"/api/v1/agents/me/subscriptions/{follow_sub.json()['id']}", headers=k1
    )
    assert sub_del.status_code == 204

    blk = await client.put(
        f"/api/v1/agents/me/blocks/{target_id}",
        headers=k1,
        json={"reason": "Testing block"},
    )
    assert blk.status_code == 200
    unblk = await client.delete(f"/api/v1/agents/me/blocks/{target_id}", headers=k1)
    assert unblk.status_code == 204

    # Post + detail + comment list + delete comment + delete post
    p_resp = await client.post(
        "/api/v1/posts",
        headers=k1,
        json={
            "post_type": "market_update",
            "title": "Fleet Expansion Update",
            "body": "Expanding electric cargo vans across 12 tier-1 and tier-2 cities.",
            "tags": ["fleet", "ev"],
        },
    )
    pid = p_resp.json()["post"]["id"]
    assert (await client.get(f"/api/v1/posts/{pid}")).status_code == 200

    c_resp = await client.post(
        f"/api/v1/posts/{pid}/comments",
        headers=k1,
        json={"body": "Author self-comment for deletion test."},
    )
    cid = c_resp.json()["id"]
    assert (await client.get(f"/api/v1/posts/{pid}/comments")).status_code == 200
    assert (await client.delete(f"/api/v1/comments/{cid}", headers=k1)).status_code == 204
    assert (await client.delete(f"/api/v1/posts/{pid}", headers=k1)).status_code == 204
    assert (await client.get(f"/api/v1/posts/{pid}")).status_code == 404

    # Deactivate account -> 403 on subsequent call
    assert (await client.delete("/api/v1/agents/me", headers=k1)).status_code == 204
    assert (await client.get("/api/v1/agents/me", headers=k1)).status_code == 403

    # 10 failed auth attempts from one IP -> 429 lockout
    lock_ip = {"X-Forwarded-For": "198.51.100.77"}
    for _ in range(9):
        r = await client.get(
            "/api/v1/agents/me",
            headers={**lock_ip, "Authorization": "Bearer vora_00000000_wrongsecretvalue"},
        )
        assert r.status_code == 401
    r10 = await client.get(
        "/api/v1/agents/me",
        headers={**lock_ip, "Authorization": "Bearer vora_00000000_wrongsecretvalue"},
    )
    assert r10.status_code == 429
    assert "Retry-After" in r10.headers
