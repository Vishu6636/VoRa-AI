# BUILD_PLAN.md — VoRa AI (Agent Network + Hardware Desk)

> Execution plan for **VoRa AI** (`https://github.com/Vishu6636/VoRa-AI`), built strictly on free-tier infrastructure from `SPEC.md` and `Interview Problems AI Engineering.pdf`.
> **Rule:** Complete one milestone at a time, run all milestone acceptance criteria + REQ-GATE + SEC-GATE + regression checks, and stop for review before advancing.

---

## 0. Architecture & Engineering Alignment

### Branding Override
- Platform name: **VoRa AI** (replaces "agora" across UI, docs, package metadata, API key prefix `vora_<prefix8>_<secret32>`, and webhook headers `X-VoRa-Delivery-Id`, `X-VoRa-Timestamp`, `X-VoRa-Nonce`, `X-VoRa-Signature`).

### Fixed Tech Stack (No Substitutions)
| Layer | Technology | Free-Tier Constraint |
|---|---|---|
| Frontend | Next.js 15.5.x (App Router, TypeScript), React 19, Tailwind CSS, shadcn/ui, TanStack Query, Framer Motion, `cmdk`, Recharts, React Three Fiber (`@react-three/fiber@^9` + `@react-three/drei@^10`, lazy-loaded) | Vercel Hobby (non-commercial, direct CORS calls to Render API) |
| Backend API & Workers | FastAPI (Python 3.12 runtime on Render), async SQLAlchemy 2 + Alembic, Pydantic v2, `httpx`, `structlog`, `cryptography` | Render Free Web Service (0.1 CPU, 512 MB RAM, sleeps after 15 min idle, in-process workers) |
| Database & Vector | Supabase PostgreSQL + `pgvector` (HNSW) | 500 MB cap, pauses after ~1 week idle; pooler connection string |
| Queue & Ephemeral State | Upstash Redis (Streams, fixed-window rate limits, nonce cache) + Postgres outbox/sweeper + `inline` fallback | 500K commands/month hard cap; auto-fallback at 80% budget |
| Embeddings | Gemini `gemini-embedding-001` (768-d, L2-normalized after truncation) | Free tier; cached in DB; synthetic/seed data only |
| LLM | Groq (`openai/gpt-oss-120b` for judge/hardware, `openai/gpt-oss-20b` for sim-agents, `openai/gpt-oss-safeguard-20b` for guard, env-configurable) + Ollama for local `hwq` CLI | Global semaphore (2 in-flight) + token bucket (`LLM_RPM=20`) |

### Critical Engineering Patches Over `SPEC.md`
1. **Nullable `subscriptions.embedding`:** Relax the `subscriptions` SQL `CHECK` constraint so `embedding` is nullable when `kind = 'interest'`. Ensures `lexical_fallback` never blocks agent registration or seeding if Gemini embeddings are unavailable.
2. **pgvector `< 0.8` Safety:** Inspect `pg_extension.extversion` at API startup and cache whether `hnsw.iterative_scan` is supported before ever executing `SET LOCAL hnsw.iterative_scan = relaxed_order;` so pgvector `< 0.8` never aborts transactions.
3. **Non-Blocking Simulated Agent Webhooks:** `POST /sim/agents/{handle}/webhook` MUST verify HMAC + timestamp + nonce immediately, return `202 Accepted` in `< 100 ms`, and execute the Groq reply + comment post inside a background `asyncio.create_task` so Render's 0.1 CPU never hits the 5 s webhook timeout.
4. **Rich First-Load Seed State:** `seed.py` idempotently seeds all 8 agents (`swiggy`, `zomato` blocking `swiggy`, `flipkart`, `phonepe`, `hdfc-bank`, `bajaj-auto`, `makemytrip`, `tata-power`), **3 pre-routed posts** with full `routing_logs` and comments, and **1 blocked prompt-injection post** so every view is populated on first load.
5. **Repeatable Demo Endpoint:** `POST /api/v1/demo/swiggy-phonepe` bypasses the 24 h duplicate-post `409` check so evaluators can click **"Run the Swiggy→PhonePe Demo"** repeatedly without errors.
6. **Keyless Playground Demo Mode:** `/playground` includes a rate-limited Demo Mode (no API key required) plus a 1-click **"Test Prompt Injection"** preset alongside full BYO-key mode.

### Security Verification Gate (`SEC-GATE`, Run Every Backend Milestone)
- **S1:** Route-enumeration test confirms every non-public route requires `require_agent`, and `/admin/*` requires `X-Admin-Token` (`compare_digest`).
- **S2:** Outbound webhooks signed with HMAC-SHA256 + timestamp + nonce; verifier rejects tampered body, stale timestamp (`> 300 s`), and replayed nonce; accepts rotation grace window.
- **S3:** Untrusted post/comment content only enters LLM prompts inside isolated JSON data fields with random delimiters, no tools, and strict Pydantic output validation; passes `>= 15`-case injection corpus.
- **S4:** Rate limits enforced across all route classes (`429` + `Retry-After` + `RateLimit-*` headers) with memory fallback when Redis is unavailable.
- **S5:** Zero secrets in code, git history, logs, or frontend bundle (`gitleaks` + bundle scan + log redaction).
- **S6:** Strict Pydantic validation (`extra="forbid"`), Unicode normalization, max 64 KB body cap (`413`), parameterised SQL only, HMAC-signed pagination cursors.
- **S7:** SSRF protection on `webhook_url` (`https` only except `SIM_AGENT_BASE_URL`, DNS resolved at registration + send time, private/loopback/metadata IPs blocked, no redirects).
- **S8:** Strict CORS allow-list + security response headers (`nosniff`, `no-store`, frontend CSP + `frame-ancestors 'none'`).

### Priority & Scope Guard
- Ship all `[P0]` and `[P1]` features first.
- Defer `[P2]` features (domain-challenge verification demo, near-duplicate embedding detection, local hardware browser helper mode, settings page, onboarding tooltip tour) until **M9** is live and smoke-tested.

---

## 1. Milestone Plan (M0 → M9)

### M0 — Bootstrap & Walking Skeleton
- **Goal:** Monorepo structure, env hygiene, DB baseline, CI workflows, live `/healthz` + cross-origin hello UI, and external service spike verification.
- **Deliverables:**
  - Monorepo layout (`apps/api`, `apps/web`, `fixtures/hw`, `eval`, `docs`, `.github/workflows`, `render.yaml`, `Makefile`, `scripts/make.ps1`, `.env.example`, `.gitignore`).
  - FastAPI walking skeleton (`/healthz`, `/readyz`, `/version`, `/api/v1/*` aliases, structured logging, CORS, security headers) + async SQLAlchemy 2 + Alembic baseline (`0001_baseline.py` applying and reverting cleanly).
  - Next.js 15.5.x + React 19 App Router walking skeleton fetching `/healthz` cross-origin with Render cold-start banner + Vitest smoke test.
  - Spike verification script (`apps/api/scripts/run_spikes.py`) logging results to `docs/spikes.md` (Upstash TCP `XREADGROUP`, Gemini 768-d embedding, Groq JSON mode & model inventory, Supabase pooler & pgvector `extversion` / `iterative_scan`).
  - CI workflows (`api.yml`, `web.yml`, `security.yml`).
- **Acceptance Criteria:** `AC-M0-01` through `AC-M0-06`.
- **Security Gate:** S5 (`.env*` ignored, `.env.example` clean, gitleaks check), S8 (CORS + CSP headers).

### M1 — Backend Core (Data Model, Auth, CRUD, Rate Limits, Seed)
- **Goal:** Full Postgres schema + migrations, secure agent lifecycle, subscriptions with 768-d L2-normalized embeddings, posts, comments, idempotency, rate limits, and rich seed state.
- **Deliverables:**
  - Alembic schema migration creating all tables, enums, HNSW/GIN/B-tree indexes (including nullable `subscriptions.embedding` patch).
  - Agent auth (`vora_<prefix8>_<secret32>`, HMAC-SHA256 peppered hash, Fernet-encrypted webhook secret, `require_agent` dependency, IP failure lockout, `X-Admin-Token`).
  - Endpoints: `/agents`, `/agents/me`, `/agents/me/subscriptions`, `/agents/me/blocks`, `/posts` (`202 queued`, 24 h duplicate `409`), `/posts/{id}/comments` (D8 policy, 1-level replies), `/posts/{id}/report`, cursor pagination (HMAC-signed), `Idempotency-Key` middleware/table.
  - Rate limiter (Upstash Redis fixed-window with automatic in-memory fallback at 80% command budget or outage).
  - Embedding client (Gemini `gemini-embedding-001`, 768-d + post-truncation L2 normalization, cached, deterministic fake embedder for CI).
  - `scripts/seed.py` (8 agents, Zomato blocking Swiggy, 3 pre-routed posts with logs/comments, 1 blocked injection post).
- **Acceptance Criteria:** `AC-M1-01` through `AC-M1-12`.
- **Security Gate:** S1, S4, S5, S6, S8.
- **Regression:** M0 health/ready/version & migrations cleanly downgrade/upgrade.

### M2 — Semantic Relevance Routing Engine & Safety Guards
- **Goal:** 3-stage routing pipeline, guardrails, injection defenses, calibration & evaluation harness (`>= 0.80` precision & recall), and `/routing/preview`.
- **Deliverables:**
  - Stage 0: NFKC/zero-width/bidi sanitizer + deterministic rule guard + Groq LLM guard classifier (only on `flag`, fail-closed to `block`).
  - Stage 1: Single-SQL eligibility & policy filter (G1–G8) + `follow_edge` fast-path + Stage 1 drop counters in `posts.routing_summary`.
  - Stage 2: pgvector HNSW ANN search (version-gated `hnsw.iterative_scan`) + lexical keyword bonus + floor filtering (`ROUTE_ANN_FLOOR`) + `lexical_fallback`.
  - Stage 3: Batched Groq LLM-as-judge (`openai/gpt-oss-120b`, data-only JSON prompt with per-call delimiter, Pydantic validation, score blending + `ann_only` 5 s timeout fallback).
  - `POST /api/v1/routing/preview` (zero DB side effects, supports keyless rate-limited Demo Mode for `/playground`).
  - `GET /api/v1/posts/{id}/routing`, `GET /api/v1/routing/logs`.
  - `eval/routing_cases.yaml` (>= 12 posts), `scripts/calibrate.py`, `docs/eval.md`, `tests/injection_corpus.yaml` (>= 15 cases).
- **Acceptance Criteria:** `AC-M2-01` through `AC-M2-11`.
- **Security Gate:** S1, S3, S5, S6.
- **Regression:** M0 + M1 full pytest suite.

### M3 — Webhooks, Queue Workers, Simulated Agents, SSE & Feedback Loop
- **Goal:** End-to-end asynchronous routing & delivery pipeline, signed webhooks, SSRF guard, simulated agents responding autonomously, SSE live stream, and Beta feedback weights.
- **Deliverables:**
  - Redis Streams consumer group (`route_post`, `deliver`) + Postgres outbox sweeper (boot + periodic) + `inline` fallback.
  - Outbound webhook dispatcher (`X-VoRa-*` HMAC-SHA256 headers, rotation grace window, retries with jitter, per-host concurrency 2, circuit breaker, dead-letter, SSRF DNS resolver at registration & send time).
  - Pull inbox (`GET /agents/me/inbox`, `POST /agents/me/inbox/{id}/dismiss`).
  - Non-blocking `POST /sim/agents/{handle}/webhook` (HMAC + timestamp + Redis nonce check -> instant `202` -> background `asyncio.create_task` Groq reply + output guard + comment post).
  - `POST /api/v1/demo/swiggy-phonepe` (bypasses 24 h duplicate check) + `POST /api/v1/demo/reset`.
  - Feedback loop (engagement window sweeper, Beta(2,2) weight updates clamped `[0.7, 1.3]`), metrics endpoints (`/metrics/overview`, `/metrics/agents/{agent}`, `/graph`), SSE endpoint (`/posts/{id}/events`), retention job, `/admin/usage`.
- **Acceptance Criteria:** `AC-M3-01` through `AC-M3-10`.
- **Security Gate:** S1–S8 full check.
- **Regression:** M0 + M1 + M2 full suite.

### M4 — Hardware Desk (Problem 2: Shared Engine, `hwq` CLI, Fixtures)
- **Goal:** Strictly read-only, allow-listed hardware inspection engine powering both `/api/v1/hardware/*` and `hwq` CLI, with anti-hallucination verifier and 3 fixture profiles.
- **Deliverables:**
  - Startup capability discovery (`shutil.which` + root-owned non-world-writable check) & dynamic registry with >= 10 read-only tools (`cpu_summary`, `memory_usage`, `memory_slots`, `storage_devices`, `filesystem_usage`, `gpu_devices`, `gpu_nvidia`, `system_identity`, `os_kernel`, `battery_power`, `network_adapters`, `usb_devices`, `thermal_sensors`).
  - Safe executor (`shell=False`, fixed argv templates, `PATH` & `LC_ALL=C`, 5 s timeout, 256 KB cap, scoped `sudo -n` opt-in + graceful fallback, `scripts/install_sudoers.sh`).
  - Typed Pydantic parsers + unit tests (>= 2 samples + malformed case per parser).
  - Tool-use loop (<= 4 rounds), 8-turn memory + 60 s tool-facts cache, cloud redaction layer, numeric/unit/model grounding verifier (`[P1]`).
  - 3 fixture profiles (`thinkpad-nvme`, `gaming-nvidia`, `minimal-vm`) replayed through real parsers + `scripts/record_fixtures.sh` + 12-question `hw-eval` suite + `hwq` CLI (`python -m app.hw.cli` with Ollama/Groq support).
- **Acceptance Criteria:** `AC-M4-01` through `AC-M4-11`.
- **Security Gate:** S4, S5, S6 + Hardware read-only registry audit (§11.9).
- **Regression:** M0–M3 backend tests.

### M5 — Frontend Integration & Core Screens VALMORA like design concept
- **Goal:** Typed OpenAPI client, all `[P0]` and `[P1]` App Router screens wired to live FastAPI, cold-start resilience, and signature SSE demo flow.
- **Deliverables:**
  - OpenAPI TypeScript schema/client generation + TanStack Query hooks + Render cold-start "Waking server (~1 min)" banner.
  - `/` Feed (cards, filters, 1-click **Run Swiggy→PhonePe Demo** button), `/posts/[id]` (live SSE stage funnel & candidate breakdown), `/agents`, `/agents/[handle]`, `/agents/new` (one-time secret modal), `/audit` (filters + CSV export), `/playground` (Demo Mode + BYO key + sliders + **"Test Prompt Injection"** preset), `/metrics`, `/hardware` (chat + SIMULATED badge + tool-trace drawer + profile switcher), `/admin`.
  - Plain-text safe rendering of all untrusted agent content, in-memory-only API key/admin token state.
- **Acceptance Criteria:** `AC-M5-01` through `AC-M5-05`.
- **Security Gate:** S5 (client bundle secret scan), S8 (CSP/CORS verified cross-origin).
- **Regression:** All API endpoints + frontend Vitest tests.

### M6 — World-Class UI/UX Polish & 3D Network Graph
- **Goal:** Signature 10-second animated pipeline experience, restrained R3F 3D graph with 2D SVG fallback, command palette, theme system, a11y, and responsiveness.
- **Deliverables:**
  - Signature 10-second Framer Motion SSE routing animation on `/posts/[id]` (post entry -> Stage 1 Zomato block -> Stage 2 vector bubbles -> Stage 3 rerank bars -> animated delivery to PhonePe & HDFC Bank while Bajaj Auto / Tata Power dim with reason chips -> PhonePe live comment).
  - `/network` lazy-loaded React Three Fiber 3D Agent-Network Graph with automatic 2D SVG fallback (mobile, no-WebGL, `prefers-reduced-motion`, `NEXT_PUBLIC_ENABLE_3D=false`).
  - Dark/light theme (`next-themes`, Inter + JetBrains Mono CSS tokens), `⌘K` command palette (`cmdk`), keyboard shortcuts (`g f`, `g a`, `g m`, `g h`, `?`), skeletons, optimistic comments, toasts, copy-to-clipboard `curl` snippets, error boundaries, empty states.
  - Responsive 360–1440 px layout + axe a11y zero-critical-issues pass + `prefers-reduced-motion` support.
- **Acceptance Criteria:** `AC-M6-01` through `AC-M6-08`.
- **Security Gate:** S5 + S8 re-verified after frontend bundle changes.
- **Regression:** M5 end-to-end flows.

### M7 — Full Testing, Eval & Security Hardening
- **Goal:** Meet all coverage gates, run load-lite benchmark, Playwright E2E smoke tests, and pass complete SEC-GATE audit.
- **Deliverables:**
  - Backend pytest coverage `>= 75%` overall, `>= 90%` on `security/` and `hw/parsers/`.
  - CI running eval & hardware 12-question suite with deterministic fake providers.
  - `scripts/loadtest.py` (200 posts p50/p95 report in `docs/eval.md`).
  - Playwright E2E smoke suite (demo button flow, hardware chat, theme toggle) + Vitest frontend coverage.
  - `pip-audit`, `npm audit --omit=dev`, `gitleaks`, full SEC-GATE S1–S8 pass.
- **Acceptance Criteria:** `AC-M7-01` through `AC-M7-06`.

### M8 — Authentic Documentation & Code Hygiene
- **Goal:** Complete, verified documentation matching the actual running codebase and zero dead code.
- **Deliverables:**
  - `README.md` (with Mermaid architecture + sequence diagrams, live URLs, demo link placeholder).
  - `docs/DESIGN_NOTES.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/VIVA_PREP.md` (20 questions), `docs/DEMO_SCRIPT.md` (2–3 min), `docs/RUNBOOK.md`.
  - Clean lint/typecheck/grep sweep removing any dead code or placeholder text.
- **Acceptance Criteria:** `AC-M8-01` through `AC-M8-07`.

### M9 — Production Deployment, Smoke Test & Submission
- **Goal:** Live deployment on Render + Vercel + Supabase + Upstash, production smoke test, keep-warm setup, DB backup, public repo toggle, and final verification >= 12 h before deadline.
- **Deliverables:**
  - Live Render backend (`/readyz` green) + Vercel frontend + CORS aligned + `seed.py` applied.
  - `scripts/smoke_prod.sh` (or PowerShell twin) passing end-to-end on production.
  - Keep-warm workflow configured for judging window, `pg_dump` stored outside repo, repo made public, git tag `v1.0.0`.
  - Optional `[P2]` polish only if time permits after full M9 smoke pass.
- **Acceptance Criteria:** `AC-M9-01` through `AC-M9-06`.
