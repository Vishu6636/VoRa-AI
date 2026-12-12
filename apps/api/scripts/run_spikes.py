"""M0 live free-tier spike probe runner for AC-M0-05.

Usage:
    python scripts/run_spikes.py [--write]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import redis.asyncio as redis_async
from sqlalchemy import text

# Ensure app package is importable when invoked as scripts/run_spikes.py
API_DIR = Path(__file__).resolve().parents[1]
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.core.config import get_settings  # noqa: E402
from app.db.session import dispose_engine, get_engine  # noqa: E402


async def probe_postgres() -> tuple[dict[str, str], dict[str, str]]:
    """Probe Supabase Postgres pooler connectivity, pgvector version, and iterative_scan."""
    settings = get_settings()
    if "localhost" in settings.DATABASE_URL and "postgres:postgres" in settings.DATABASE_URL:
        skip = {"status": "SKIPPED", "detail": "Default placeholder DATABASE_URL configured"}
        return skip, skip

    s1 = {"status": "FAIL", "detail": ""}
    s2 = {"status": "FAIL", "detail": ""}
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            ver_row = (await conn.execute(text("SELECT version()"))).first()
            pg_ver = str(ver_row[0]).split(",")[0] if ver_row else "unknown"
            s1 = {"status": "PASS", "detail": f"Connected via psycopg3 pooler ({pg_ver})"}

            ext_row = (
                await conn.execute(
                    text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                )
            ).first()
            if not ext_row:
                s2 = {"status": "FAIL", "detail": "pgvector extension not enabled"}
            else:
                vec_ver = str(ext_row[0])
                iter_supported = False
                await conn.rollback()
                try:
                    async with conn.begin():
                        await conn.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
                    iter_supported = True
                except Exception:
                    await conn.rollback()
                    iter_supported = False
                s2 = {
                    "status": "PASS",
                    "detail": f"pgvector={vec_ver}, iterative_scan={iter_supported}",
                }
    except Exception as exc:
        s1 = {"status": "FAIL", "detail": f"{type(exc).__name__}: {exc}"}
        s2 = {"status": "FAIL", "detail": "Skipped because DB connection failed"}
    finally:
        await dispose_engine()
    return s1, s2


async def probe_redis() -> dict[str, str]:
    """Probe Upstash TCP blocking XREADGROUP stream workflow."""
    settings = get_settings()
    if not settings.REDIS_URL or "example.upstash.io" in settings.REDIS_URL:
        return {"status": "SKIPPED", "detail": "Placeholder REDIS_URL configured"}

    stream = f"vora:spike:{uuid.uuid4().hex[:8]}"
    group = "spike-grp"
    client = redis_async.from_url(settings.REDIS_URL, decode_responses=True, socket_timeout=10)
    try:
        await client.xgroup_create(stream, group, id="0", mkstream=True)
        msg_id = await client.xadd(stream, {"probe": "ok"})
        t0 = time.perf_counter()
        entries = await client.xreadgroup(
            groupname=group,
            consumername="spike-worker",
            streams={stream: ">"},
            count=1,
            block=2000,
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if not entries:
            return {"status": "FAIL", "detail": "XREADGROUP returned empty"}
        await client.xack(stream, group, msg_id)
        await client.xdel(stream, msg_id)
        await client.delete(stream)
        return {
            "status": "PASS",
            "detail": f"rediss:// XGROUP+XADD+XREADGROUP(BLOCK)+XACK+XDEL ok ({elapsed_ms} ms)",
        }
    except Exception as exc:
        return {"status": "FAIL", "detail": f"{type(exc).__name__}: {exc}"}
    finally:
        await client.aclose()


async def probe_gemini() -> dict[str, str]:
    """Probe Gemini gemini-embedding-001 768-d embedding and L2 norm."""
    settings = get_settings()
    if not settings.GEMINI_API_KEY or settings.GEMINI_API_KEY.startswith("replace_"):
        return {"status": "SKIPPED", "detail": "Placeholder GEMINI_API_KEY configured"}

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.EMBED_MODEL}:embedContent"
    )
    payload = {
        "model": f"models/{settings.EMBED_MODEL}",
        "content": {"parts": [{"text": "UPI cashback on Diwali food delivery orders"}]},
        "taskType": settings.EMBED_TASK_POST,
        "outputDimensionality": settings.EMBED_DIM,
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                url,
                headers={"x-goog-api-key": settings.GEMINI_API_KEY},
                json=payload,
            )
            if resp.status_code != 200:
                return {
                    "status": "FAIL",
                    "detail": f"HTTP {resp.status_code}: {resp.text[:180]}",
                }
            values = resp.json()["embedding"]["values"]
            norm = math.sqrt(sum(v * v for v in values))
            normalized = [v / norm for v in values]
            norm_after = math.sqrt(sum(v * v for v in normalized))
            return {
                "status": "PASS",
                "detail": f"dims={len(values)}, raw_norm={norm:.4f}, l2_norm={norm_after:.4f}",
            }
    except Exception as exc:
        return {"status": "FAIL", "detail": f"{type(exc).__name__}: {exc}"}


async def probe_groq() -> dict[str, str]:
    """Probe Groq model availability and strict JSON-mode completion."""
    settings = get_settings()
    if not settings.GROQ_API_KEY or settings.GROQ_API_KEY.startswith("replace_"):
        return {"status": "SKIPPED", "detail": "Placeholder GROQ_API_KEY configured"}

    headers = {"Authorization": f"Bearer {settings.GROQ_API_KEY}"}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            models_resp = await client.get("https://api.groq.com/openai/v1/models", headers=headers)
            models_resp.raise_for_status()
            available = {m["id"] for m in models_resp.json().get("data", [])}
            wanted = [settings.LLM_MODEL_JUDGE, settings.LLM_MODEL_AGENT]
            missing = [m for m in wanted if m not in available]

            chat_resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers=headers,
                json={
                    "model": settings.LLM_MODEL_JUDGE,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {
                            "role": "system",
                            "content": "Return JSON with keys ok (bool) and tag (str).",
                        },
                        {"role": "user", "content": "Ping"},
                    ],
                },
            )
            chat_resp.raise_for_status()
            content = chat_resp.json()["choices"][0]["message"]["content"]
            parsed = json.loads(content)
            status = "PASS" if not missing and isinstance(parsed, dict) else "WARN"
            return {
                "status": status,
                "detail": (
                    f"models_ok={not missing}, missing={missing}, "
                    f"json_keys={list(parsed.keys())}"
                ),
            }
    except Exception as exc:
        return {"status": "FAIL", "detail": f"{type(exc).__name__}: {exc}"}


async def probe_render() -> dict[str, str]:
    """Probe live Render /readyz if PUBLIC_BASE_URL is non-localhost."""
    settings = get_settings()
    if "localhost" in settings.PUBLIC_BASE_URL or "127.0.0.1" in settings.PUBLIC_BASE_URL:
        return {"status": "SKIPPED", "detail": "PUBLIC_BASE_URL is localhost"}
    try:
        async with httpx.AsyncClient(timeout=65) as client:
            resp = await client.get(f"{settings.PUBLIC_BASE_URL.rstrip('/')}/api/v1/readyz")
            return {
                "status": "PASS" if resp.status_code == 200 else "FAIL",
                "detail": f"HTTP {resp.status_code}: {resp.text[:160]}",
            }
    except Exception as exc:
        return {"status": "FAIL", "detail": f"{type(exc).__name__}: {exc}"}


async def main(write_doc: bool) -> int:
    """Execute all spikes and print/write summary."""
    today = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    s1, s2 = await probe_postgres()
    s3 = await probe_redis()
    s4 = await probe_gemini()
    s5 = await probe_groq()
    s6 = await probe_render()

    rows = [
        ("1. Supabase pooler connection", "`DATABASE_URL`", s1),
        ("2. pgvector version & `iterative_scan`", "`pg_extension` + `SET LOCAL`", s2),
        ("3. Upstash TCP blocking `XREADGROUP`", "`REDIS_URL`", s3),
        ("4. Gemini 768-d embedding", "`gemini-embedding-001`", s4),
        ("5. Groq JSON-mode call & models", "`GROQ_API_KEY`", s5),
        ("6. Supabase pooler from Render", "`PUBLIC_BASE_URL/api/v1/readyz`", s6),
    ]

    for name, _target, res in rows:
        print(f"[{res['status']}] {name}: {res['detail']}")

    if write_doc:
        spikes_md = API_DIR.parents[1] / "docs" / "spikes.md"
        lines = [
            "# VoRa AI — M0 Free-Tier Spike Log",
            "",
            f"> Last updated: {today} via `apps/api/scripts/run_spikes.py --write`.",
            "",
            "| Spike | Target | Status | Date | Observed Details |",
            "|---|---|---|---|---|",
        ]
        for name, target, res in rows:
            date_str = today if res["status"] != "SKIPPED" else "—"
            lines.append(f"| {name} | {target} | {res['status']} | {date_str} | {res['detail']} |")
        spikes_md.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return 1 if any(r["status"] == "FAIL" for _, _, r in rows) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="Update docs/spikes.md")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.write)))
