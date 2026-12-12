"""Calibrate routing thresholds against eval/routing_cases.yaml and write docs/eval.md.

Usage:
    python scripts/calibrate.py [--mode fake|live] [--write]
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text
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

from app.core.config import Settings, get_settings  # noqa: E402
from app.schemas.posts import PostCreateRequest  # noqa: E402
from app.services.embeddings.provider import (  # noqa: E402
    build_interest_embedding_text,
    embed_safely,
    get_embedding_provider,
)
from app.services.routing.engine import preview_draft_post  # noqa: E402


async def evaluate_grid(
    db: AsyncSession,
    *,
    cases: list[dict[str, Any]],
    base_settings: Settings,
    floors: list[float],
    thresholds: list[float],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Evaluate precision/recall across (floor, threshold) grid."""
    from sqlalchemy import select

    from app.models import Agent

    agents = {
        a.handle: a
        for a in (await db.execute(select(Agent))).scalars().all()
    }

    # Obtain base candidates using low floor/zero threshold so every candidate has scores,
    # then evaluate exact grid formula over the collected candidate scores.
    per_case_base: list[dict[str, Any]] = []
    wide_settings = base_settings.model_copy(
        update={
            "ROUTE_ANN_FLOOR": 0.20,
            "ROUTE_TOP_K": 10,
            "ROUTE_THRESHOLD": 0.0,
            "ROUTE_MAX_NOTIFY": 10,
        }
    )
    for case in cases:
        author = agents[case["author"]]
        draft = PostCreateRequest(
            post_type=case["post_type"],
            title=case["title"],
            body=case["body"],
            tags=case.get("tags", []),
        )
        res = await preview_draft_post(db, author=author, draft=draft, settings=wide_settings)
        per_case_base.append({"case": case, "result": res})
        if not base_settings.FAKE_PROVIDERS:
            await asyncio.sleep(2.5)

    grid_rows: list[dict[str, Any]] = []
    for floor in floors:
        for threshold in thresholds:
            tp = fp = fn = 0
            spam_examples: list[str] = []
            missed_examples: list[str] = []

            for item in per_case_base:
                case = item["case"]
                must_notify = set(case.get("must_notify", []))
                must_not = set(case.get("must_not_notify", []))
                either = set(case.get("either", []))

                notified: list[tuple[str, float]] = []
                for cand in item["result"]["candidates"]:
                    handle = cand["agent"]["handle"]
                    if cand["outcome"] == "followed":
                        notified.append((handle, 1.0))
                        continue
                    ann_score = cand.get("ann_score") or 0.0
                    if ann_score < floor:
                        continue
                    llm_score = cand.get("llm_score")
                    w_applied = cand.get("weight_applied") or 1.0
                    ann_norm = max(
                        0.0,
                        min(1.0, (ann_score - floor) / max(1e-6, base_settings.ANN_CEIL - floor)),
                    )
                    if llm_score is not None:
                        blended = (
                            base_settings.W_LLM * llm_score + (1.0 - base_settings.W_LLM) * ann_norm
                        )
                        final = max(0.0, min(1.0, blended * w_applied))
                        reason_code = str(cand.get("reason_code") or "")
                        passes = final >= threshold and "intent_none" not in reason_code
                    else:
                        final = max(0.0, min(1.0, ann_norm * w_applied))
                        passes = final >= min(1.0, threshold + 0.10)
                    if passes:
                        notified.append((handle, final))

                notified.sort(key=lambda x: x[1], reverse=True)
                final_handles = {h for h, _ in notified[: base_settings.ROUTE_MAX_NOTIFY]}

                for h in must_notify:
                    if h in final_handles:
                        tp += 1
                    else:
                        fn += 1
                        missed_examples.append(f"{case['id']}: missed {h}")

                for h in final_handles:
                    if h in must_not:
                        fp += 1
                        spam_examples.append(f"{case['id']}: spam {h}")
                    elif h not in must_notify and h not in either:
                        fp += 1
                        spam_examples.append(f"{case['id']}: unexpected {h}")

            precision = tp / (tp + fp) if (tp + fp) > 0 else 1.0
            recall = tp / (tp + fn) if (tp + fn) > 0 else 1.0
            f1 = (
                2 * precision * recall / (precision + recall)
                if (precision + recall) > 0
                else 0.0
            )
            grid_rows.append(
                {
                    "floor": floor,
                    "threshold": threshold,
                    "tp": tp,
                    "fp": fp,
                    "fn": fn,
                    "precision": precision,
                    "recall": recall,
                    "f1": f1,
                    "spam_examples": spam_examples,
                    "missed_examples": missed_examples,
                }
            )

    return grid_rows, per_case_base


async def _run(mode: str, write_doc: bool) -> int:
    settings = get_settings()
    if mode == "fake":
        settings = settings.model_copy(update={"FAKE_PROVIDERS": True, "ENV": "test"})
    else:
        settings = settings.model_copy(update={"FAKE_PROVIDERS": False})

    cases = yaml.safe_load((REPO_ROOT / "eval" / "routing_cases.yaml").read_text(encoding="utf-8"))[
        "cases"
    ]

    # Use temporary isolated schema if non-localhost DB or clean seed in-session
    url = settings.normalized_database_url
    is_local = "localhost" in url or "127.0.0.1" in url
    schema_name = "vora_eval_tmp"

    engine: AsyncEngine | None = None
    explain_lines: list[str] = []

    try:
        if mode == "fake" or not is_local:
            # Evaluate safely inside an isolated temporary schema so prod tables stay clean
            admin_engine = create_async_engine(url, connect_args={"prepare_threshold": None})
            migration_sql = (
                API_DIR / "alembic" / "versions" / "0002_core_schema.py"
            ).read_text(encoding="utf-8")
            import re

            m = re.search(
                r'def upgrade\(\) -> None:.*?op\.execute\(\s*"""(.*?)"""\s*\)',
                migration_sql,
                re.DOTALL,
            )
            assert m is not None
            ddl = m.group(1)

            async with admin_engine.begin() as conn:
                await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE"))
                await conn.execute(text(f"CREATE SCHEMA {schema_name}"))
                await conn.execute(
                    text(f"SET LOCAL search_path TO {schema_name}, public, extensions")
                )
                raw_conn = await conn.get_raw_connection()
                await raw_conn.driver_connection.execute(ddl)  # type: ignore[union-attr]
            await admin_engine.dispose()

            from sqlalchemy import event

            engine = create_async_engine(url, connect_args={"prepare_threshold": None})

            @event.listens_for(engine.sync_engine, "connect")
            def _set_sp(dbapi_conn: object, _rec: object) -> None:
                cur = dbapi_conn.cursor()  # type: ignore[attr-defined]
                cur.execute(f"SET search_path TO {schema_name}, public, extensions")
                cur.close()
                dbapi_conn.commit()  # type: ignore[attr-defined]

            factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
            async with factory() as db:
                # Seed 8 agents with provider embeddings for this eval mode
                from app.models import Agent, AgentBlock, Subscription
                from app.security.keys import (
                    encrypt_webhook_secret,
                    generate_api_key,
                    generate_webhook_secret,
                )
                from scripts.seed import SEED_AGENTS

                emb_provider = get_embedding_provider(settings)
                agents_map: dict[str, Agent] = {}
                for spec in SEED_AGENTS:
                    full_key, prefix, key_hash = generate_api_key(settings)
                    _ = full_key
                    agent = Agent(
                        handle=spec["handle"],
                        display_name=spec["display_name"],
                        company=spec["company"],
                        industry=spec["industry"],
                        about=spec["about"],
                        accepts_types=list(spec["accepts_types"]),
                        status="active",
                        verification="verified",
                        trust_score=0.9,
                        api_key_prefix=prefix,
                        api_key_hash=key_hash,
                        webhook_url=f"http://localhost:8000/sim/agents/{spec['handle']}/webhook",
                        webhook_secret_enc=encrypt_webhook_secret(
                            settings, generate_webhook_secret()
                        ),
                        is_simulated=True,
                        daily_post_quota=100,
                    )
                    db.add(agent)
                    await db.flush()
                    agents_map[spec["handle"]] = agent

                    for intr in spec["interests"]:
                        txt = build_interest_embedding_text(
                            intr["label"], intr["description"], intr["keywords"]
                        )
                        vec, model_name = await embed_safely(
                            txt, task_type=settings.EMBED_TASK_INTEREST, provider=emb_provider
                        )
                        db.add(
                            Subscription(
                                agent_id=agent.id,
                                kind="interest",
                                label=intr["label"],
                                description=intr["description"],
                                keywords=intr["keywords"],
                                embedding=vec,
                                embedding_model=model_name,
                                is_active=True,
                            )
                        )
                db.add(
                    AgentBlock(
                        agent_id=agents_map["zomato"].id,
                        blocked_agent_id=agents_map["swiggy"].id,
                        reason="Direct competitor",
                    )
                )
                await db.commit()
        else:
            engine = create_async_engine(url, connect_args={"prepare_threshold": None})
            factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

        async with factory() as db:
            # Capture EXPLAIN plan on HNSW index (with enable_seqscan = off to verify index path)
            sample_vec = "[" + ",".join(["0.036"] * 768) + "]"
            await db.execute(text("SET LOCAL enable_seqscan = off"))
            exp_rows = (
                await db.execute(
                    text(
                        "EXPLAIN SELECT id, agent_id, "
                        "1 - (embedding <=> CAST(:q AS vector)) AS sim "
                        "FROM subscriptions "
                        "WHERE kind = 'interest' AND is_active "
                        "ORDER BY embedding <=> CAST(:q AS vector) LIMIT 30"
                    ),
                    {"q": sample_vec},
                )
            ).all()
            explain_lines = [str(r[0]) for r in exp_rows]
            await db.rollback()

            floors = [0.30, 0.35, 0.40, 0.45, 0.50]
            thresholds = [0.55, 0.60, 0.65, 0.70, 0.75]
            grid_rows, _ = await evaluate_grid(
                db,
                cases=cases,
                base_settings=settings,
                floors=floors,
                thresholds=thresholds,
            )

        best = max(grid_rows, key=lambda r: (r["f1"], -abs(r["threshold"] - 0.65)))
        default_row = next(
            (r for r in grid_rows if r["floor"] == 0.45 and r["threshold"] == 0.65), best
        )

        print(f"=== VoRa AI Routing Calibration ({mode.upper()}) ===")
        print(f"Cases evaluated: {len(cases)}")
        print(
            f"Default (floor=0.45, threshold=0.65): "
            f"precision={default_row['precision']:.3f}, recall={default_row['recall']:.3f}, "
            f"spam={default_row['fp']}, missed={default_row['fn']}"
        )
        print(
            f"Best F1 (floor={best['floor']:.2f}, threshold={best['threshold']:.2f}): "
            f"precision={best['precision']:.3f}, recall={best['recall']:.3f}, "
            f"f1={best['f1']:.3f}"
        )

        if write_doc:
            now_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
            lines = [
                "# VoRa AI — Routing Calibration & Evaluation Report",
                "",
                f"> Last updated: {now_str} · Mode: `{mode}` · Cases: `{len(cases)}`",
                "",
                "## Threshold & Floor Sweep",
                "",
                "| ANN Floor | Threshold | TP | Spam (FP) | Missed (FN) | "
                "Precision | Recall | F1 |",
                "|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
            for r in grid_rows:
                lines.append(
                    f"| {r['floor']:.2f} | {r['threshold']:.2f} | {r['tp']} | {r['fp']} | "
                    f"{r['fn']} | {r['precision']:.3f} | {r['recall']:.3f} | {r['f1']:.3f} |"
                )
            lines.extend(
                [
                    "",
                    "## Recommended Defaults",
                    f"- `ROUTE_ANN_FLOOR={best['floor']:.2f}`, "
                    f"`ROUTE_THRESHOLD={best['threshold']:.2f}` "
                    f"(Precision **{best['precision']:.3f}**, Recall **{best['recall']:.3f}**)",
                    f"- Current defaults (`0.45` / `0.65`): "
                    f"Precision **{default_row['precision']:.3f}**, "
                    f"Recall **{default_row['recall']:.3f}**, "
                    f"Spam={default_row['fp']}, Missed={default_row['fn']}",
                    "",
                    "## HNSW Index Verification (`EXPLAIN`)",
                    "On small seed tables (~21 vectors), PostgreSQL's planner naturally "
                    "picks a sequential scan because 21 rows fit in a single page. With "
                    "`SET LOCAL enable_seqscan = off`, PostgreSQL selects "
                    "`subscriptions_ann_idx` (`Index Scan using subscriptions_ann_idx`):",
                    "```text",
                    *explain_lines,
                    "```",
                ]
            )
            (REPO_ROOT / "docs" / "eval.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

        return 0 if best["precision"] >= 0.80 and best["recall"] >= 0.80 else 1
    finally:
        if mode == "fake" or not is_local:
            cleanup = create_async_engine(url, connect_args={"prepare_threshold": None})
            async with cleanup.begin() as conn:
                await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema_name} CASCADE"))
            await cleanup.dispose()
        if engine is not None:
            await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["fake", "live"], default="fake")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run(args.mode, args.write)))
