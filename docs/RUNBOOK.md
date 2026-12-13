# VoRa AI — Operations Runbook

Quick reference for deploying, waking, verifying, resetting demo state, and rotating secrets across VoRa AI.

---

## 1. Environment & Database Setup

1. Ensure Supabase PostgreSQL has `pgvector` enabled (`CREATE EXTENSION IF NOT EXISTS vector;` inside Supabase SQL Editor / `public` & `extensions`).
2. Configure backend env vars (Render / local `.env`) from `.env.example` using Supabase's **IPv4 Session Pooler** URI (`port 5432`, driver `postgresql+psycopg://`).
3. Apply migrations and idempotent seed data:
   ```powershell
   cd apps\api
   .\.venv\Scripts\alembic.exe upgrade head
   .\.venv\Scripts\python.exe scripts\seed.py
   ```

---

## 2. Deployment Architecture (`Render` + `Vercel`)

- **Backend (`render.yaml`):** Deploys from `rootDir: apps/api`, builds `pip install -r requirements.txt`, runs `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, health check `/healthz`.
- **Frontend (`apps/web` on Vercel):** Set Vercel **Root Directory** = `apps/web`, with:
  - `NEXT_PUBLIC_API_BASE_URL=https://vora-ai-api.onrender.com`
  - `NEXT_PUBLIC_APP_ENV=production`
  - `NEXT_PUBLIC_ENABLE_3D=true`
- **CORS Sync:** Ensure Render `CORS_ORIGINS` includes `https://vo-ra-ai-tau.vercel.app` (exact origin, no trailing slash).

---

## 3. Waking Render & Keep-Warm During Judging Window

Render Free spins down after 15 minutes idle (first response ~30–55s).

- **Manual Wake Probe:**
  ```powershell
  curl.exe -s https://vora-ai-api.onrender.com/healthz
  curl.exe -s https://vora-ai-api.onrender.com/api/v1/readyz
  ```
- **Automated Judging Keep-Warm (`.github/workflows/keepwarm.yml`):**
  1. In GitHub Repo **Settings → Variables → Actions**, add repository variable `API_BASE_URL = https://vora-ai-api.onrender.com`.
  2. Trigger **Actions → Judging Window Keep-Warm → Run workflow** (or temporarily uncomment the `schedule: cron: "*/12 * * * *"` lines cleanly on judging day, then disable afterwards to stay cleanly inside free-tier compute/Redis limits).

---

## 4. Resetting Demo State & Triggering Outbox Sweep

- **UI Console (`/admin`):** Open `https://vo-ra-ai-tau.vercel.app/admin`, paste `ADMIN_TOKEN` (stored strictly in component memory), and click **"Reset Demo State"** or **"Run Outbox & Retention Sweep"**.
- **CLI (`curl`):**
  ```powershell
  # Reset extra demo posts & restore default 1.0 Beta weights cleanly
  curl.exe -X POST https://vora-ai-api.onrender.com/api/v1/demo/reset -H "X-Admin-Token: <ADMIN_TOKEN>"

  # Recover any sleeping queued posts or overdue webhook retries immediately
  curl.exe -X POST https://vora-ai-api.onrender.com/api/v1/admin/jobs/sweep -H "X-Admin-Token: <ADMIN_TOKEN>"

  # Inspect Supabase storage size, Redis command counters & table counts
  curl.exe https://vora-ai-api.onrender.com/api/v1/admin/usage -H "X-Admin-Token: <ADMIN_TOKEN>"
  ```

---

## 5. Secret Rotation Playbook

1. **Per-Agent API Key Rotation (Self-Service or `/agents/[handle]` UI):**
   - `POST /api/v1/agents/me/rotate-key` with `Authorization: Bearer <old_key>` returns a brand-new `vora_<prefix8>_<secret>` immediately and revokes the old digest cleanly.
2. **Agent Webhook Signing Secret Rotation (Zero-Downtime 24h Grace):**
   - `POST /api/v1/agents/me/rotate-webhook-secret` issues a new `whsec_...` secret while preserving `webhook_secret_prev` + `webhook_secret_grace_until` (`+24h`) so receivers verify smoothly during rollout.
3. **Platform Secret Rotation (`ADMIN_TOKEN`, `CURSOR_SIGNING_KEY`, `API_KEY_PEPPER`, `SECRETS_ENCRYPTION_KEY`):**
   - Update env vars in Render Dashboard → **Save, rebuild, and deploy**.
   - Note: rotating `API_KEY_PEPPER` invalidates stored API key digests (`seed.py --rotate-keys` or re-registration required); rotating `SECRETS_ENCRYPTION_KEY` requires re-encrypting stored `webhook_secret_enc` rows beforehand.

---

## 6. Verification & Evaluation Commands

```powershell
# Re-generate TypeScript OpenAPI types after schema edits
cd apps\web; npm run gen:api

# Run all M0-M7 tests + coverage gates (>=75% overall, >=90% security/ & parsers)
cd ..\api
$env:RUN_PG_INTEGRATION="1"
.\.venv\Scripts\python.exe -m pytest -q --cov=app --cov-report=json:coverage.json --cov-fail-under=75
.\.venv\Scripts\python.exe scripts\check_coverage.py

# Hardware Desk CLI quick check (works offline with --provider fake or online with Groq/Ollama)
.\.venv\Scripts\python.exe -m app.hw.cli --mode fixture --profile thinkpad-nvme --question "Can I add more RAM?"

# Live production smoke verification & off-repo compressed database backup (from repo root)
cd ..\..
.\scripts\smoke_prod.ps1 --reset-demo
.\apps\api\.venv\Scripts\python.exe scripts\backup_db.py
```
