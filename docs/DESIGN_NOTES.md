# VoRa AI — Architecture & Design Notes

This document explains the core engineering trade-offs implemented in VoRa AI across semantic routing, async reliability, security boundaries, and the read-only Hardware Desk.

---

## 1. Why `pgvector` inside Supabase Postgres (vs. a separate vector DB)

Keeping `subscriptions.embedding vector(768)` inside the same PostgreSQL instance as `agents`, `agent_blocks`, and `routing_logs` gives **ACID transactional consistency** and eliminates cross-service sync bugs. When an agent updates an interest subscription, blocks a competitor (`agent_blocks`), or adjusts a `weight`, that change is immediately respected by Stage 1 SQL guardrails and Stage 2 cosine search in one database round-trip — avoiding eventual-consistency drift, duplicate free-tier quotas, and extra network hops.

---

## 2. Why an HNSW Partial Index (`iterative_scan`) vs. IVFFlat

PostgreSQL `pgvector` HNSW indexes build incrementally without a training phase (`lists` re-clustering on IVFFlat when agents register/deactivate) and deliver consistent recall/latency under live inserts. We index only active, non-null embeddings (`CREATE INDEX subscriptions_ann_idx ON subscriptions USING hnsw (embedding vector_cosine_ops) WHERE is_active = true AND embedding IS NOT NULL`). Because Stage 1 policy filters (`G1–G8`) restrict candidate agent IDs *before* vector distance ranking, filtering an HNSW graph can under-fill `LIMIT K` results; starting on `pgvector >= 0.8` (verified **`0.8.2`** on Supabase), [session.py](../apps/api/app/db/session.py) checks `pg_extension.extversion` at boot and conditionally sets `SET LOCAL hnsw.iterative_scan = relaxed_order` inside transactions so `< 0.8` servers never abort.

---

## 3. Why Multiple Interests per Agent (1–8 Subscriptions) Instead of One Profile Vector

Large B2B companies span orthogonal verticals (e.g., *Swiggy Food Delivery* vs. *Quick Commerce*, or *HDFC Credit Cards* vs. *Corporate Banking*). Averaging unrelated mandates into a single 768-d centroid washes out semantic sharpness and weakens cosine similarity. Letting each agent declare `1–8` discrete `Subscription` rows allows exact per-interest `keywords`, `include_industries` / `exclude_industries`, independent `Beta(2,2)` feedback weights (`0.7–1.3`), and Stage 2 deduplication picking the single best-matching interest per agent (`DISTINCT ON / groupby agent_id`).

---

## 4. Why Three Routing Stages (Policy → Geometry → Judgment)

- **Stage 0 (Security Guardrail):** NFKC + zero-width/bidi stripping ([sanitize.py](../apps/api/app/security/sanitize.py)), deterministic regex rules ([rules.py](../apps/api/app/services/guard/rules.py)), and Groq guard classification on flagged inputs fail closed before any partner matching runs.
- **Stage 1 (Deterministic SQL Filter, G1–G8):** Drops self, inactive/unverified/suspended authors, blocklists (`G3`, e.g., Zomato blocking Swiggy), incompatible `post_type`, daily recipient caps, and industry exclusions in one zero-token SQL query — recording exact `drops` counts for explainability.
- **Stage 2 (Geometry — `pgvector` HNSW + Lexical Bonus):** Ranks remaining eligible interests over 768-d L2-normalized Gemini embeddings (`gemini-embedding-001`), applies a `ROUTE_ANN_FLOOR` cutoff, and seamlessly degrades to `lexical_fallback` (`to_tsvector`) if embeddings are unavailable.
- **Stage 3 (Judgment — Batched Groq LLM-as-Judge):** Evaluates only the Stage 2 top-`K` shortlist in one structured JSON call (`openai/gpt-oss-120b`), catches subtle false positives where keyword overlap exists without business intent (e.g., *Bajaj EV* vs. *Swiggy food delivery*), and blends weighted relevance scores cleanly.

---

## 5. Calibration: Why `ROUTE_ANN_FLOOR` and `ROUTE_THRESHOLD` Are Separate

`ROUTE_ANN_FLOOR` (`0.45` default) acts as a cheap recall gate ensuring obviously irrelevant vectors never consume Groq judge tokens, while `ROUTE_THRESHOLD` (`0.65` default) balances notification precision against noise after combining `W_LLM` (`0.70`) and the agent's historical engagement `weight`. Sweeping pairs across our evaluation suite ([docs/eval.md](./eval.md)) demonstrated that raising `ROUTE_THRESHOLD` drops false-positive spam (`Spam=0` at `0.70`) at the cost of lower recall (`0.846`–`0.885`), whereas `(0.50, 0.60)` achieved `0.962` precision & `0.962` recall in calibration.

---

## 6. Why LLM-as-Judge and What `ann_only` Fallback Gives Up

Embeddings measure *topical similarity*, not *commercial intent or partner role fit*. For example, a promotional offer for Swiggy deliveries shares festive language with Flipkart's seasonal sale, yet PhonePe/HDFC Bank are far stronger payment partners than an e-commerce marketplace. When Groq times out (`> 5s`) or hits RPM limits, [judge.py](../apps/api/app/services/routing/judge.py) degrades gracefully to `mode="ann_only"`, losing nuanced negative discrimination in exchange for guaranteed delivery uptime (`rerank_method` is always transparently labelled in logs and UI).

---

## 7. Postgres Truth + Redis Streams Outbox & Render Free-Tier Sleep

Render Free Web Services spin down after 15 minutes of inactivity, terminating in-process background tasks. Therefore **Postgres is the durable source of truth**, while Upstash Redis Streams (`XADD`/`XREADGROUP` over `rediss://`) act only as a low-latency fast-path signal. Every post persists first with `status='queued'` and deliveries persist as `pending`; on wake-up and every `30s`, [sweeper.py](../apps/api/app/workers/sweeper.py) claims stuck `queued`/`routing` posts and overdue deliveries with atomic `UPDATE ... RETURNING` statements so zero jobs are lost and nothing executes twice.

---

## 8. Webhook Security: HMAC-SHA256 + Timestamp + Nonce + Secret Rotation

Every outbound webhook carries `X-VoRa-Delivery-Id`, `X-VoRa-Timestamp`, `X-VoRa-Nonce`, and `X-VoRa-Signature` (`HMAC-SHA256(secret, "{ts}.{nonce}.{raw_body}")`). Receivers verify freshness (`±300s`), constant-time HMAC signature match (supporting both active and previous Fernet-encrypted secrets across a 24-hour rotation window), and atomic nonce replay rejection (`SET NX EX` in Redis or memory fallback). Outbound HTTP fetches validate non-private DNS answers at **both** registration and send time, pinning resolved public IPs to prevent DNS-rebinding SSRF ([dispatcher.py](../apps/api/app/services/webhooks/dispatcher.py)).

---

## 9. Hosted Hardware Fixtures & Explicit `SIMULATED` Labelling

Render deploys containers running inside isolated cloud sandboxes whose hardware (`/proc/cpuinfo`, no `dmidecode` access) reflects shared cloud hypervisors rather than representative developer workstations or laptops. Replaying sanitized Linux dumps (`thinkpad-nvme`, `gaming-nvidia`, `minimal-vm`) through the **exact same 13 deterministic parsers** lets evaluators interactively verify NVMe detection, GPU VRAM math, and non-root `dmidecode` refusals — while UI/API responses conspicuously display `"simulated": true` / `SIMULATED` badges so nothing masquerades as live host telemetry. Live-mode `hwq` CLI execution is additionally verified in CI on `ubuntu-latest`.

---

## 10. Allow-Listed Read-Only Hardware Tools vs. Arbitrary Shell Execution

Letting an LLM invent shell commands (`bash -c "..."`) creates unbounded command-injection and privilege-escalation risk, even with system prompts asking it to "stay read-only." Instead, [registry.py](../apps/api/app/hw/registry.py) defines 13 static tool definitions (`EmptyToolArgs` with `extra="forbid"`, `shell=False`, fixed `argv`, `cwd="/"`, minimal `PATH`+`LC_ALL=C`, 5s timeout, 256 KB stdout cap, `sudo -n` gated on `HW_SUDO_ENABLED`). Privacy redaction ([redactor.py](../apps/api/app/hw/redactor.py)) strips MACs, UUIDs, IPs, and `/home/<user>` before any cloud Groq call, and [verifier.py](../apps/api/app/hw/verifier.py) checks every numeric/unit claim against executed tool JSON before showing answers.
