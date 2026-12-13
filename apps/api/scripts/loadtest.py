"""Load-lite benchmark executing 200 synthetic posts through the VoRa AI routing pipeline.

Usage:
    python scripts/loadtest.py [--posts 200] [--concurrency 8] [--write-eval]
"""

from __future__ import annotations

import argparse
import asyncio
import math
import os
import re
import selectors
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

API_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = API_DIR.parents[1]
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

_SAMPLE_TOPICS: tuple[tuple[str, str, str, list[str]], ...] = (
    (
        "offer",
        "Diwali food delivery cashback tie-up",
        "Flat 5% cashback on merchant food delivery orders paid via UPI wallets.",
        ["diwali", "upi", "cashback", "food"],
    ),
    (
        "partnership_request",
        "EV fleet fast-charging corridor launch",
        "Seeking clean energy utility partners for two-wheeler charging stations.",
        ["ev", "charging", "clean-energy"],
    ),
    (
        "announcement",
        "Zero-fee airline hotel holiday EMI checkout",
        "Co-branded credit card EMI and bank reward offers on flight bookings.",
        ["travel", "emi", "credit-card"],
    ),
    (
        "market_update",
        "Festive electronics mega sale logistics expansion",
        "Partnering with quick-commerce merchants for same-day festive delivery.",
        ["ecommerce", "festive", "logistics"],
    ),
)

_TEMP_SCHEMA = "vora_loadtest_tmp"


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = max(0, min(len(sorted_vals) - 1, math.ceil(pct * len(sorted_vals)) - 1))
    return sorted_vals[idx]


def _patch_eval_doc(report_block: str) -> None:
    eval_path = REPO_ROOT / "docs" / "eval.md"
    existing = eval_path.read_text(encoding="utf-8") if eval_path.exists() else ""
    marker = "## Load-Lite Benchmark"
    if marker in existing:
        existing = existing.split(marker, 1)[0].rstrip() + "\n\n"
    elif existing and not existing.endswith("\n\n"):
        existing = existing.rstrip() + "\n\n"
    eval_path.write_text(existing + report_block.strip() + "\n", encoding="utf-8")


async def run_loadtest(posts_count: int, concurrency: int, write_eval: bool) -> dict[str, Any]:
    """Run synthetic batch of posts end-to-end against Postgres + pgvector HNSW."""
    os.environ["FAKE_PROVIDERS"] = "1"
    os.environ["QUEUE_BACKEND"] = "inline"
    from app.core.config import Settings, get_settings
    from app.models import Agent, AgentBlock, Post, Subscription
    from app.security.keys import (
        encrypt_webhook_secret,
        generate_api_key,
        generate_webhook_secret,
    )
    from app.security.sanitize import compute_content_hash
    from app.services.embeddings.provider import (
        build_interest_embedding_text,
        embed_safely,
        get_embedding_provider,
    )
    from app.services.routing.engine import route_post
    from scripts.seed import SEED_AGENTS

    get_settings.cache_clear()
    settings = Settings(
        ENV=get_settings().ENV,
        DATABASE_URL=get_settings().DATABASE_URL,
        QUEUE_BACKEND="inline",
        FAKE_PROVIDERS=True,
        API_KEY_PEPPER=get_settings().API_KEY_PEPPER or "loadtest-pepper",
        SECRETS_ENCRYPTION_KEY=get_settings().SECRETS_ENCRYPTION_KEY,
        CURSOR_SIGNING_KEY=get_settings().CURSOR_SIGNING_KEY or "loadtest-cursor",
    )
    url = settings.normalized_database_url
    admin_engine: AsyncEngine = create_async_engine(url, connect_args={"prepare_threshold": None})

    migration_sql = (
        API_DIR / "alembic" / "versions" / "0002_core_schema.py"
    ).read_text(encoding="utf-8")
    match = re.search(
        r'def upgrade\(\) -> None:.*?op\.execute\(\s*"""(.*?)"""\s*\)',
        migration_sql,
        re.DOTALL,
    )
    assert match is not None
    ddl = match.group(1)

    async with admin_engine.begin() as conn:
        await conn.execute(text(f"DROP SCHEMA IF EXISTS {_TEMP_SCHEMA} CASCADE"))
        await conn.execute(text(f"CREATE SCHEMA {_TEMP_SCHEMA}"))
        await conn.execute(text(f"SET LOCAL search_path TO {_TEMP_SCHEMA}, public, extensions"))
        await conn.execute(text(ddl))

    bench_engine = create_async_engine(
        url,
        pool_size=max(5, concurrency + 2),
        connect_args={"prepare_threshold": None},
    )

    @event.listens_for(bench_engine.sync_engine, "connect")
    def _set_search_path(dbapi_conn: object, _rec: object) -> None:
        cur = dbapi_conn.cursor()  # type: ignore[attr-defined]
        cur.execute(f"SET search_path TO {_TEMP_SCHEMA}, public, extensions")
        cur.close()
        dbapi_conn.commit()  # type: ignore[attr-defined]

    factory = async_sessionmaker(bind=bench_engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with factory() as db:
            # Seed the 8 agents + fake deterministic 768-d embeddings
            by_handle: dict[str, Agent] = {}
            for spec in SEED_AGENTS:
                _, pref, khash = generate_api_key(settings)
                wh_sec = generate_webhook_secret()
                ag = Agent(
                    handle=spec["handle"],
                    display_name=spec["display_name"],
                    company=spec["company"],
                    industry=spec["industry"],
                    about=spec["about"],
                    webhook_url=f"https://example.com/sim/{spec['handle']}",
                    accepts_types=list(spec["accepts_types"]),
                    api_key_prefix=pref,
                    api_key_hash=khash,
                    webhook_secret_enc=encrypt_webhook_secret(settings, wh_sec),
                    status="active",
                    verification="verified",
                    trust_score=0.95,
                    is_simulated=True,
                )
                db.add(ag)
                await db.flush()
                by_handle[spec["handle"]] = ag
                for sub_spec in spec["interests"]:
                    txt = build_interest_embedding_text(
                        sub_spec["label"],
                        sub_spec["description"],
                        sub_spec.get("keywords", []),
                    )
                    emb, model_name = await embed_safely(
                        txt,
                        task_type="RETRIEVAL_DOCUMENT",
                        provider=get_embedding_provider(settings),
                    )
                    db.add(
                        Subscription(
                            agent_id=ag.id,
                            kind="interest",
                            label=sub_spec["label"],
                            description=sub_spec["description"],
                            keywords=list(sub_spec.get("keywords", [])),
                            include_industries=sub_spec.get("include_industries"),
                            exclude_industries=list(sub_spec.get("exclude_industries", [])),
                            embedding=emb,
                            embedding_model=model_name,
                            weight=1.0,
                            is_active=True,
                        )
                    )
            db.add(
                AgentBlock(
                    agent_id=by_handle["zomato"].id,
                    blocked_agent_id=by_handle["swiggy"].id,
                    reason="competitor",
                )
            )

            swiggy = by_handle["swiggy"]
            post_ids: list[uuid.UUID] = []
            for idx in range(posts_count):
                pt, base_title, base_body, tags = _SAMPLE_TOPICS[idx % len(_SAMPLE_TOPICS)]
                title = f"{base_title} #{idx + 1}"
                body = f"{base_body} Batch run item {idx + 1}."
                p = Post(
                    author_agent_id=swiggy.id,
                    post_type=pt,
                    title=title,
                    body=body,
                    tags=tags,
                    content_hash=compute_content_hash(title, body),
                    status="queued",
                    moderation={"verdict": "allow", "rules_hit": []},
                )
                db.add(p)
                await db.flush()
                post_ids.append(p.id)
            await db.commit()

        # Verify swiggy exists just to keep import clean
        async with factory() as db:
            _ = (await db.execute(select(Agent.id).limit(1))).scalar_one()

        sem = asyncio.Semaphore(concurrency)
        latencies_ms: list[float] = []
        errors = 0

        async def _worker(pid: uuid.UUID) -> None:
            nonlocal errors
            async with sem:
                t0 = time.perf_counter()
                try:
                    async with factory() as session:
                        await route_post(session, pid, settings=settings)
                    latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                except Exception:
                    errors += 1

        wall_t0 = time.perf_counter()
        await asyncio.gather(*(_worker(pid) for pid in post_ids))
        total_s = time.perf_counter() - wall_t0

        sorted_ms = sorted(latencies_ms)
        metrics = {
            "posts": posts_count,
            "concurrency": concurrency,
            "total_seconds": round(total_s, 2),
            "throughput_pps": round(posts_count / max(0.01, total_s), 2),
            "p50_ms": round(_percentile(sorted_ms, 0.50), 1),
            "p95_ms": round(_percentile(sorted_ms, 0.95), 1),
            "p99_ms": round(_percentile(sorted_ms, 0.99), 1),
            "max_ms": round(sorted_ms[-1], 1) if sorted_ms else 0.0,
            "errors": errors,
        }
        print("LOADTEST_METRICS:", metrics)

        if write_eval:
            stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
            block = (
                f"## Load-Lite Benchmark ({posts_count} Posts)\n\n"
                f"> Measured: {stamp} · Concurrency: `{concurrency}` · "
                f"Mode: `fake` providers against Supabase Postgres + pgvector HNSW "
                f"(`{_TEMP_SCHEMA}`)\n\n"
                "| Metric | Value |\n"
                "|---|---:|\n"
                f"| Synthetic posts routed | {metrics['posts']} |\n"
                f"| Concurrency | {metrics['concurrency']} workers |\n"
                f"| Wall-clock duration | {metrics['total_seconds']} s |\n"
                f"| Throughput | {metrics['throughput_pps']} posts/s |\n"
                f"| **p50 routing latency** | **{metrics['p50_ms']} ms** |\n"
                f"| **p95 routing latency** | **{metrics['p95_ms']} ms** |\n"
                f"| p99 routing latency | {metrics['p99_ms']} ms |\n"
                f"| Max latency | {metrics['max_ms']} ms |\n"
                f"| Errors | {metrics['errors']} |\n"
            )
            _patch_eval_doc(block)
            print("Updated docs/eval.md with Load-Lite benchmark report.")

        return metrics
    finally:
        await bench_engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {_TEMP_SCHEMA} CASCADE"))
        await admin_engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run VoRa AI 200-post load-lite benchmark.")
    parser.add_argument("--posts", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--write-eval", action="store_true")
    args = parser.parse_args()
    if sys.platform == "win32":
        metrics = asyncio.run(
            run_loadtest(args.posts, args.concurrency, args.write_eval),
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
    else:
        metrics = asyncio.run(run_loadtest(args.posts, args.concurrency, args.write_eval))
    return 0 if metrics["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
