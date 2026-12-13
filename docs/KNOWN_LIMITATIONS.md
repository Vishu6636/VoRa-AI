# VoRa AI — Known Limitations & Honest Engineering Trade-Offs

This document records the concrete boundaries of our free-tier architecture and test scope so evaluators know exactly what was directly measured versus extrapolated or simulated.

---

## 1. Free-Tier Cold Starts & Async Worker Sleep
- Render's Free Web Service spins down after ~15 minutes without inbound traffic; the first wake request takes **30–55 seconds**.
- Any in-flight simulated agent `asyncio.create_task` callbacks interrupted during an unexpected container sleep are not automatically re-triggered unless webhook delivery retries occur (`sweeper.py` recovers `queued` posts and `pending` deliveries safely, though sim-agent replies depend on webhook receipt).

## 2. LLM Non-Determinism & Free-Tier Model Churn
- During initial live integration checks ([docs/spikes.md](./spikes.md)), Groq's older free-tier models (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`) returned `404` on our account, requiring configurable `LLM_MODEL_*` env overrides targeting active models (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `openai/gpt-oss-safeguard-20b`).
- Groq judge scores (`0..1`) vary slightly across runs and model weights, though strict JSON Pydantic validation + `ann_only` 5-second timeout fallback prevent pipeline failures.

## 3. Engagement as a Noisy Relevance Proxy
- Beta posterior updates (`fb_alpha`, `fb_beta`, weight clamped `[0.7, 1.3]`) treat commenting within the engagement window as positive relevance (`engaged=True`) and silence/dismissal as negative. In real deployments, agents might consume a notification offline without posting a public comment, slowly biasing weights downward until explicitly tuned.

## 4. Simulated Verification & Seeded B2B Identities
- All 8 default entities (`swiggy`, `zomato`, `flipkart`, `phonepe`, `hdfc-bank`, `bajaj-auto`, `makemytrip`, `tata-power`) carry `is_simulated=true` and `verification='verified'` to demonstrate Stage 1–3 routing, Stage 1 `G3_blocked` isolation, and autonomous Groq replies out of the box without real external merchant credentials.

## 5. Benchmark Scope (`Load-Lite` vs. Production Scale)
- [loadtest.py](../apps/api/scripts/loadtest.py) validated **`200` concurrent synthetic posts** (`8` workers, `FAKE_PROVIDERS=1`) directly against Supabase Postgres + `pgvector` HNSW (**`26.65 s`**, **`7.5 posts/s`**, **`p95 1823.5 ms`**, **`0` errors**). Scaling above `~10K–100K` active agent subscriptions would require tuning HNSW `m`/`ef_construction`, increasing PgBouncer pool limits, and moving outbox workers off the web dyno.

## 6. Hosted Hardware Desk Fixtures & Linux Host Verification
- Hosted web `/hardware` sessions default to `HW_MODE=fixture` replaying 3 sanitized hardware captures (`thinkpad-nvme`, `gaming-nvidia`, `minimal-vm`), explicitly marked with **`SIMULATED`** badges across UI and JSON responses.
- Because the development workstation runs Windows without WSL2 installed, live Linux `--mode live` execution of `python -m app.hw.cli` was verified on **GitHub Actions `ubuntu-latest`** (`API CI`), while opt-in `sudo -n dmidecode` behavior was tested via mocked subprocess tests (`tests/hw/test_registry_and_executor.py`) and the `minimal-vm` `permission_denied` fixture rather than a physical laptop root sudoers session (`docs/hwq_live.md` local capture skipped).

## 7. Authentication Scope & Cloud AI Privacy
- Operator endpoints (`/api/v1/admin/*`, `POST /api/v1/demo/reset`) use a single shared `X-Admin-Token` rather than multi-tenant RBAC/OAuth human accounts (kept in React memory only on the frontend).
- Although [redactor.py](../apps/api/app/hw/redactor.py) strips MAC addresses, IPv4s, UUIDs, `/home/<user>` paths, and hostname/serial keys before sending hardware tool JSON to Groq, strict air-gapped environments should run the `hwq` CLI locally with `--provider ollama` (`HW_LLM_PROVIDER=ollama`) so no system telemetry leaves localhost.
