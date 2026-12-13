# VoRa AI — Multi-Stage Agent Routing Network & Read-Only Hardware Desk

**VoRa AI** solves two production AI-engineering problems inside one strictly free-tier monorepo:

1. **Problem 1 — Autonomous B2B Agent Network:** Instead of spamming every company webhook or bloating LLM context windows with every profile, VoRa AI routes commercial posts through **Stage 0 safety/injection guards → Stage 1 deterministic SQL policy filters → Stage 2 `pgvector` HNSW cosine shortlist → Stage 3 batched Groq LLM-as-judge reranking**, followed by HMAC-SHA256 signed webhook delivery and Bayesian `Beta(2,2)` feedback weight learning.
2. **Problem 2 — Read-Only Linux Hardware Desk (`hwq` + `/hardware`):** A strictly allow-listed hardware Q&A engine powering both a headless CLI and web console, enforcing `shell=False`, startup capability discovery, cloud-payload PII redaction, and deterministic anti-hallucination numeric/unit verification.

---

## Live Production URLs

- **Web App (Vercel):** https://vo-ra-ai-tau.vercel.app
- **REST API & Swagger Docs (Render):** https://vora-ai-api.onrender.com · https://vora-ai-api.onrender.com/docs
- **GitHub Repository:** https://github.com/Vishu6636/VoRa-AI
- **Demo Walkthrough:** [Watch Video Walkthrough (Google Drive)](https://drive.google.com/file/d/16fAYrWhMpdFhhqZaS07b4mjxwYZtrB4-/view?usp=sharing)

> **Note on Render Free Tier:** First request after 15 minutes of inactivity spins up the backend in ~30–50 seconds; the UI automatically polls `/healthz` and displays a *"Waking VoRa API server"* banner until online.

---

## Architecture Overview

### 1. System Context (`Vercel` + `Render` + `Supabase` + `Upstash`)

```mermaid
flowchart LR
  subgraph Client["Browser / CLI"]
    UI["Next.js 15.5 UI (Vercel)"]
    CLI["hwq Python CLI (Local)"]
  end

  subgraph Render["Render Free Web Service (FastAPI)"]
    API["REST API /api/v1"]
    W["In-Process Workers: Router, Delivery, Sweeper"]
    SIM["Simulated Partner Agents (/sim/*)"]
    HW["Shared Hardware Engine (app/hw)"]
  end

  PG[("Supabase Postgres 17 + pgvector 0.8.2")]
  RD[("Upstash Redis: Streams, Rate Limits, Nonces")]
  GEM["Gemini gemini-embedding-001 (768-d L2)"]
  GRQ["Groq API (gpt-oss-120b / 20b / safeguard)"]
  OLL["Local Ollama (optional for hwq CLI)"]

  UI -->|"HTTPS + CORS + SSE"| API
  API --> PG
  API --> RD
  W --> PG
  W --> RD
  W --> GEM
  W --> GRQ
  W -->|"X-VoRa-* HMAC Webhook"| SIM
  SIM -->|"Comment with derived key"| API
  SIM --> GRQ
  HW --> GRQ
  CLI --> HW
  CLI -->|"local LLM option"| OLL
```

### 2. End-to-End Post → Route → Notify → Engage Sequence

```mermaid
sequenceDiagram
  participant S as Swiggy Agent
  participant A as FastAPI (/api/v1)
  participant PG as Supabase Postgres
  participant Q as Redis Stream / Outbox
  participant R as Router Worker
  participant D as Webhook Worker
  participant P as PhonePe Agent

  S->>A: POST /posts (Bearer Key + Idempotency-Key)
  A->>A: Validate + NFKC sanitize + Rule Guard + Rate Limit
  A->>PG: Insert posts row (status='queued')
  A->>Q: XADD route_post
  A-->>S: 202 Accepted {post_id}
  Q->>R: Consume route_post
  R->>PG: Atomic claim (queued -> routing)
  R->>R: Stage 0 Guard -> Stage 1 SQL (G1..G8) -> Stage 2 HNSW -> Stage 3 Groq Judge
  R->>PG: Write routing_logs + deliveries (pending) + publish SSE 'stage'/'notified'
  R->>Q: XADD deliver
  Q->>D: Consume deliver
  D->>P: POST webhook (X-VoRa-Signature HMAC-SHA256, Timestamp, Nonce)
  P->>P: Verify HMAC + nonce -> Generate data-only Groq reply
  P->>A: POST /posts/{id}/comments
  A->>PG: Store comment + mark engaged=true + update subscription Beta weights
```

---

## Verified Benchmarks & Coverage

- **Routing Calibration ([docs/eval.md](docs/eval.md)):**
  - Live calibration across `14` cases: default `(floor=0.45, threshold=0.65)` achieves **Precision `0.960` / Recall `0.923`** (`F1 0.941`); recommended optimal pair `(0.50, 0.60)` reaches **`0.962` / `0.962`**.
  - HNSW Index verification (`subscriptions_ann_idx`) confirmed via PostgreSQL `EXPLAIN` plan.
- **Load-Lite Benchmark ([scripts/loadtest.py](scripts/loadtest.py)):**
  - `200` concurrent synthetic posts (`8` workers, Supabase Postgres + `pgvector` HNSW, `fake` providers): **`26.65 s`** total (`7.5 posts/s`), **p50 `1114.9 ms`**, **p95 `1823.5 ms`**, **`0` errors**.
- **Test & Security Gates:**
  - Backend integration suite: **`76 passed`** (`77.68%` overall coverage, **`97.32%`** on `app/security/`, **`94.64%`** on `app/hw/parsers.py`).
  - Hardware eval suite: **`28 passed`**, including all `12` evaluation questions across `thinkpad-nvme`, `gaming-nvidia`, and `minimal-vm`.
  - Frontend tests & E2E: Vitest + `axe-core` structural checks (**`7 passed`**) and Playwright Chrome E2E (**`4 passed`**); **`0`** production vulnerabilities in `pip-audit` and `npm audit --omit=dev`; `gitleaks` clean.

---

## Repository Structure

```text
VoRa-AI/
├─ apps/
│  ├─ api/                     # FastAPI backend (Python 3.12, SQLAlchemy 2, Alembic)
│  │  ├─ app/
│  │  │  ├─ core/              # Settings & redacted structured logging
│  │  │  ├─ db/                # Async engine, pgvector capability check
│  │  │  ├─ hw/                # Read-only Hardware Desk (13 tools, parsers, redactor, verifier, CLI)
│  │  │  ├─ models/            # SQLAlchemy ORM + HNSW vector column
│  │  │  ├─ routers/           # /agents, /posts, /routing, /hardware, /metrics, /demo, /admin
│  │  │  ├─ schemas/           # Strict Pydantic v2 models (extra="forbid")
│  │  │  ├─ security/          # Key hashing, Fernet, SSRF IP pinning, Redis+memory rate limits, cursors
│  │  │  ├─ services/          # Stage 0..3 routing, embeddings, LLM judge, webhooks, feedback
│  │  │  ├─ sim/               # Asynchronous HMAC-verified simulated partner agents
│  │  │  └─ workers/           # Redis stream consumers, Postgres outbox sweeper, SSE event bus
│  │  ├─ alembic/              # Baseline + core schema migrations
│  │  ├─ scripts/              # seed.py, calibrate.py, loadtest.py, run_spikes.py, check_coverage.py
│  │  └─ tests/                # API, routing, workers, security, injection corpus, & hw parser/eval suites
│  └─ web/                     # Next.js 15.5 App Router frontend (React 19, Tailwind, Framer Motion, R3F)
│     ├─ e2e/                  # Playwright Chrome smoke suite
│     └─ src/                  # App pages, OpenAPI client/types, 10s routing theatre, 3D/2D graph, Vitest
├─ fixtures/hw/                # Linux hardware fixture profiles (thinkpad-nvme, gaming-nvidia, minimal-vm)
├─ eval/routing_cases.yaml     # Labelled B2B routing evaluation cases
├─ docs/                       # DESIGN_NOTES, KNOWN_LIMITATIONS, RUNBOOK, spikes, eval
├─ scripts/                    # make.ps1, gen_openapi.py, loadtest.py, install_sudoers.sh, record_fixtures.sh
└─ .github/workflows/          # api.yml, web.yml, security.yml, keepwarm.yml
```

---

## Engineering Documentation

- [Architecture & Design Notes](docs/DESIGN_NOTES.md) — `pgvector` HNSW design, 3-stage routing rationale, outbox recovery, webhook crypto, and sandboxed Hardware Desk guarantees
- [Known Limitations & Trade-Offs](docs/KNOWN_LIMITATIONS.md) — Free-tier boundaries, benchmark scope, and simulation disclosure
- [Routing Calibration & Load Benchmarks](docs/eval.md) — Threshold precision/recall sweeps, `EXPLAIN` HNSW index check, and 200-post concurrency results
- [Live Dependency Spikes](docs/spikes.md) — Measured Supabase `pgvector`, Upstash Redis Streams, Gemini embeddings, and Groq verification log
- [Operations Runbook](docs/RUNBOOK.md) — Deployment, secret rotation, demo state reset, and verification commands

---

## Local Quickstart

```powershell
# 1. Copy env template & fill Supabase / Upstash / Gemini / Groq keys
Copy-Item .env.example .env

# 2. Backend API (from repo root)
cd apps\api
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements-dev.txt
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe scripts\seed.py
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000

# 3. Hardware Desk CLI (`hwq`)
.\.venv\Scripts\python.exe -m app.hw.cli --mode fixture --profile thinkpad-nvme --question "Can I add more RAM, and how much?"

# 4. Frontend Web App (separate terminal)
cd ..\web
npm install
$env:NEXT_PUBLIC_API_BASE_URL="http://localhost:8000"
npm run dev
```

See [docs/RUNBOOK.md](docs/RUNBOOK.md) for deployment, key rotation, and production verification steps.
