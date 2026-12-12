# VoRa AI — M0 Free-Tier Spike Log

> Last updated: 2026-12-12 08:48 UTC via `apps/api/scripts/run_spikes.py --write`.

| Spike | Target | Status | Date | Observed Details |
|---|---|---|---|---|
| 1. Supabase pooler connection | `DATABASE_URL` | PASS | 2026-12-12 08:48 UTC | Connected via psycopg3 pooler (PostgreSQL 17.12 on aarch64-unknown-linux-gnu) |
| 2. pgvector version & `iterative_scan` | `pg_extension` + `SET LOCAL` | PASS | 2026-12-12 08:48 UTC | pgvector=0.8.2, iterative_scan=True |
| 3. Upstash TCP blocking `XREADGROUP` | `REDIS_URL` | PASS | 2026-12-12 08:48 UTC | rediss:// XGROUP+XADD+XREADGROUP(BLOCK)+XACK+XDEL ok (44 ms) |
| 4. Gemini 768-d embedding | `gemini-embedding-001` | PASS | 2026-12-12 08:48 UTC | dims=768, raw_norm=0.5975, l2_norm=1.0000 |
| 5. Groq JSON-mode call & models | `GROQ_API_KEY` | PASS | 2026-12-12 08:48 UTC | models_ok=True, missing=[], json_keys=['ok', 'tag'] |
| 6. Supabase pooler from Render | `PUBLIC_BASE_URL/api/v1/readyz` | PASS | 2026-12-12 08:48 UTC | HTTP 200: {"status":"ready","db":{"ok":true,"pgvector":"0.8.2","iterative_scan_supported":true,"alembic_version":"0001_baseline"},"redis":{"ok":true,"configured":true,"mode":"redis"}} |

### M0 Spike Notes
- **pgvector:** Supabase runs `pgvector 0.8.2`, confirming `SET LOCAL hnsw.iterative_scan = relaxed_order` succeeds inside transactions; startup detection in `apps/api/app/db/session.py` still guards against `< 0.8`.
- **Gemini embeddings:** `gemini-embedding-001` at `outputDimensionality=768` returns raw norm `0.5975` (non-unit length), validating mandatory L2 normalization (`l2_norm=1.0000`) after truncation.
- **Groq model availability:** `llama-3.3-70b-versatile` and `llama-3.1-8b-instant` returned `404` on Dec 12, 2026. Active models verified with `response_format={"type":"json_object"}`: `openai/gpt-oss-120b` (`LLM_MODEL_JUDGE`, `LLM_MODEL_HW`), `openai/gpt-oss-20b` (`LLM_MODEL_AGENT`), `openai/gpt-oss-safeguard-20b` (`LLM_MODEL_GUARD`), and `qwen/qwen3.8-27b`.
- **Production deployment:** `https://vora-ai-api.onrender.com/api/v1/readyz` returns `200 ready` with Supabase IPv4 Session pooler and Upstash TLS Redis (`rediss://`) connected, and `https://vo-ra-ai-tau.vercel.app` fetches `/healthz` cross-origin cleanly.

