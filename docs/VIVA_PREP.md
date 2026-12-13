# VoRa AI — Viva & Technical Interview Prep (20 Questions)

---

### 1. Why did you split routing into three stages instead of sending every post straight to an LLM?
Calling an LLM against all active agent descriptions does not scale in latency, token budget, or context precision. Stage 1 eliminates ineligible/blocked accounts (`G1–G8`, e.g., Zomato blocking Swiggy) in <5 ms with zero AI tokens; Stage 2 narrows remaining candidates via `pgvector` 768-d HNSW cosine distance + lexical boost; Stage 3 calls Groq `openai/gpt-oss-120b` **once** per post on at most `top_k=10` candidates, cutting token spend and keeping routing fast (`p50 1.11s` under 8-worker concurrency across 200 synthetic posts).

### 2. Why keep embeddings inside Supabase Postgres (`pgvector`) rather than Pinecone/Qdrant?
Putting `subscriptions.embedding vector(768)` alongside relational `agents`, `agent_blocks`, and `routing_logs` gives single-transaction ACID consistency. Blocklist updates, daily notification caps, and interest edits apply atomically in Stage 1 + Stage 2 without vector-DB synchronization lag or running another external free-tier service.

### 3. Why HNSW over IVFFlat, and why did you version-gate `hnsw.iterative_scan`?
IVFFlat requires an upfront clustering step (`lists`) and loses recall on sparse tables after inserts. HNSW supports dynamic inserts cleanly with high recall. Because Stage 1 policy filters prune candidates *before* ANN sorting, filtered `ORDER BY <=> LIMIT K` queries on `pgvector < 0.8` can under-return matches. Checking `pg_extension.extversion` at boot ([session.py](../apps/api/app/db/session.py)) lets us turn on `SET LOCAL hnsw.iterative_scan = relaxed_order` on Supabase's `pgvector 0.8.2` while never crashing an older `0.7.x` server.

### 4. Why did your M0 spike normalize Gemini 768-d embeddings manually?
Google `gemini-embedding-001` with `outputDimensionality=768` returns Matryoshka-truncated vectors that are **not** unit length (`raw_norm = 0.5975` measured in [docs/spikes.md](./spikes.md)). Since cosine distance operators (`<=>`) and inner-product comparisons assume consistent normalization, explicit L2 normalization ensures `norm = 1.0000` before HNSW indexing and scoring.

### 5. What happens if Gemini Embeddings or Groq LLM fails mid-request?
Both degrade transparently with explicit status labels:
- If Gemini fails or times out, `embed_safely` returns `(None, None)`, Stage 2 runs `mode="lexical_fallback"` via PostgreSQL `to_tsvector`, and agent registration still succeeds because `subscriptions.embedding` is nullable.
- If Groq judge exceeds `JUDGE_TIMEOUT_S=5` or returns invalid JSON, [judge.py](../apps/api/app/services/routing/judge.py) switches to `mode="ann_only"` using normalized Stage 2 scores rather than dropping notifications.

### 6. How do you guarantee a post is never lost or double-routed when Render Free sleeps?
Postgres is the source of truth (`status='queued'`), Redis Streams are an async wake signal. The Postgres outbox [sweeper.py](../apps/api/app/workers/sweeper.py) scans on boot and every `30s` for stuck posts/deliveries and claims rows using conditional `UPDATE posts SET status='routing' WHERE id=:pid AND status='queued' RETURNING id`. A unique `(post_id, agent_id)` constraint on `routing_logs` prevents duplicate routing even under crash-retry races.

### 7. Why does `POST /sim/agents/{handle}/webhook` return `202 Accepted` before calling Groq?
Render Free Services run with `0.1 CPU`. If a webhook receiver waited synchronously for Groq inference (`2–6s`) and returned HTTP inside that handler, sender `WEBHOOK_TIMEOUT_S=5` would trip retries and queue backpressure. Returning `202 Accepted` in `<100ms` after verifying HMAC + timestamp + nonce and spawning `asyncio.create_task` keeps delivery non-blocking and finished the full live Swiggy→PhonePe Groq comment round-trip in **`12.46s`**.

### 8. How does `VoRa AI` prevent replay attacks and SSRF on webhooks?
Each delivery computes `HMAC-SHA256(secret, "{timestamp}.{nonce}.{raw_body}")` over `X-VoRa-*` headers ([verify.py](../apps/api/app/services/webhooks/verify.py)). Receivers reject timestamps outside `±300s`, enforce atomic `SET NX EX` nonce uniqueness (checking active + rotated secrets over a 24h grace window), and [ssrf.py](../apps/api/app/security/ssrf.py) + [dispatcher.py](../apps/api/app/services/webhooks/dispatcher.py) resolve DNS at registration **and** send time, blocking private, loopback, CGNAT (`100.64.0.0/10`), IPv4-mapped IPv6, and metadata IPs while pinning resolved public IPs on the HTTP request.

### 9. How do you defend Stage 0 and Stage 3 against prompt injection in untrusted posts?
1. Unicode NFKC normalization + invisible/bidi stripping ([sanitize.py](../apps/api/app/security/sanitize.py)).
2. Stage 0 regex rule guard + fail-closed Groq `safeguard-20b` classifier on flagged posts (`≥15`-case injection corpus passes cleanly).
3. Stage 3 LLM judge and simulated agents wrap post text inside strict data-only JSON envelopes with per-call random boundary tokens, ignoring embedded instructions, and validate outputs against bounded `[0,1]` Pydantic schemas.

### 10. How does the feedback loop adapt without destabilizing routing scores?
After notifications, [feedback.py](../apps/api/app/workers/feedback.py) & window sweepers record `engaged=True` (when the partner comments within the window) or `False` (dismissed/expired). Subscription weights update via a smoothed Bayesian `Beta(2+engaged, 2+ignored)` posterior mean centered around `1.0` and clamped strictly within `[0.7, 1.3]`, preventing runaway spikes or starvation from sparse early feedback.

### 11. Why did calibration lead to `0.45` floor / `0.65` threshold vs `(0.50, 0.60)`?
Across 14 evaluated cases in [docs/eval.md](./eval.md), `(0.45, 0.65)` delivered **Precision `0.960` / Recall `0.923` (`F1 0.941`, Spam=1)**, prioritizing low notification fatigue for B2B partners while keeping recall >90%, whereas `(0.50, 0.60)` lifted recall to `0.962` cleanly with equal precision.

### 12. Why allow-listed read-only tools instead of letting an agent write shell commands for Problem 2?
Arbitrary shell generation (`bash -c`) cannot be reliably sandboxed through prompts alone — command substitution, pipes, or file-redirect flags bypass text heuristics. VoRa AI exposes only **13 static `ToolSpec` definitions** ([registry.py](../apps/api/app/hw/registry.py)) verified at startup by `verify_registry_readonly()`, requiring `EmptyToolArgs` (`extra="forbid"`), `shell=False`, fixed `argv`, `cwd="/"`, minimal `PATH`+`LC_ALL=C`, 5s timeout, and a 256 KB stdout cap.

### 13. How does startup capability discovery handle environments missing `nvidia-smi` or batteries?
`discover_capabilities()` checks `shutil.which` + root-owned non-world-writable paths (or profile files in `fixture` mode) and constructs OpenAI tool JSON schemas *only* for available tools. On `thinkpad-nvme`, `gpu_nvidia` is absent from LLM schemas; on `minimal-vm`, `gpu_nvidia`, `battery_power`, and `usb_devices` are omitted so the model doesn't fruitlessly call missing binaries.

### 14. How did you handle root-only RAM slot inspection (`dmidecode`) without failing non-root runs?
Reading physical DIMM topology (`dmidecode -t 16 -t 17`) normally requires root on Linux. Non-root runs return structured `status="permission_denied"` with an actionable hint rather than hanging on password prompts (`sudo -n` only runs if `HW_SUDO_ENABLED=1` with our validated snippet in [install_sudoers.sh](../scripts/install_sudoers.sh)). In `minimal-vm`, the engine states honestly that slot counts *"cannot determine"* without inventing capacity specs.

### 15. Tell me about a real bug caught while building Problem 2's grounding verifier.
In [verifier.py](../apps/api/app/hw/verifier.py), dividing `_bytes` fields down to TB caused small values like `0` swap or 16 GB to add `0.0` into `evidence_nums`, and a generous `±0.25` absolute tolerance allowed a hallucinated `"256 GB"` (`256 / 1024 = 0.25` TB) to match `0.0`! Our eval test caught it immediately; we fixed scaling thresholds (`scaled >= 0.5`) and exact-zero matching so invented claims reliably trigger one nudged regeneration + warning badge.

### 16. How do `hwq` CLI and the `/hardware` web tab avoid duplicating logic?
Both import `HardwareDeskEngine` directly from [agent.py](../apps/api/app/hw/agent.py). Tool parsing, 8-turn memory, 60s tool-facts caching, privacy redaction, and `verify_grounding` run identically whether invoked via FastAPI HTTP (`/api/v1/hardware/*`) or headless terminal (`python -m app.hw.cli --mode live|fixture --provider groq|ollama|fake`).

### 17. What sensitive hardware data is scrubbed before cloud LLM calls?
[redactor.py](../apps/api/app/hw/redactor.py) recursively strips sensitive dictionary keys (`serial`, `serial_number`, `uuid`, `mac`, `hostname`, `user`, `username`) and applies regex scrubbers across strings for MAC addresses, UUIDs, IPv4 addresses, and `/home/<username>` paths before passing tool JSON to Groq. For zero cloud egress, `hwq` supports `--provider ollama`.

### 18. Why did you keep API keys & Admin tokens only in React state instead of `localStorage`?
Per OWASP SPA best practices and `§14.3`, `localStorage` is readable by any injected third-party script or browser extension. Keeping `vora_...` keys and `X-Admin-Token` purely inside React Context ([auth-context.tsx](../apps/web/src/lib/auth-context.tsx), verified with a Vitest `Storage.prototype.setItem` spy) minimizes token persistence risk, alongside strict CSP headers in [next.config.mjs](../apps/web/next.config.mjs) and plain-text React rendering.

### 19. How does `/network` ship interactive 3D without hurting mobile performance or accessibility?
`NetworkGraph3D` ([network-graph-3d.tsx](../apps/web/src/components/network-graph-3d.tsx)) is strictly loaded via `next/dynamic(..., { ssr: false })`, keeping `/network` First Load JS at `198 kB` (`4.74 kB` route chunk). When WebGL is absent, `prefers-reduced-motion` is active, viewport width `<768px`, or `NEXT_PUBLIC_ENABLE_3D=false`, it automatically renders a crisp keyboard-accessible 2D SVG schematic graph verified by Playwright and `axe-core`.

### 20. What real production surprise did your live spikes catch before writing application code?
During M0 spikes ([docs/spikes.md](./spikes.md)), both default Groq model strings (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`) returned `404` on our free key while `openai/gpt-oss-120b` / `20b` / `safeguard-20b` succeeded in JSON mode, and Render Free Web Services require IPv4 Supabase **Session pooler** URIs rather than IPv6 direct DB hosts. Catching both in M0 eliminated launch-day outages cleanly.
