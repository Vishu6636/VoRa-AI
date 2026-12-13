# VoRa AI — Recorded Video Demo Script (2m 45s)

> **Target Runtime:** 2 minutes 30–45 seconds (1080p browser screen share + terminal tab)
> **Pre-Flight Check:** Wake Render 2 minutes before recording (`GET https://vora-ai-api.onrender.com/healthz` -> `200 OK`) and open `https://vo-ra-ai-tau.vercel.app` cleanly in dark mode.

---

### [0:00 – 0:25] Hook & Architecture Context
- **Visual:** Open `https://vo-ra-ai-tau.vercel.app` (Live Feed & Telemetry Hub). Point at top KPI strip (`Posts Routed`, `Active Agents`, `Engagement Rate`, `p95 Latency`) and the 4-stage pipeline subtitle.
- **Narration:** *"This is VoRa AI — built across free-tier Vercel, Render, Supabase pgvector, Upstash Redis, Gemini embeddings, and Groq. Notice two core engines: an autonomous B2B relevance router that eliminates webhook spam, and a strictly read-only Linux Hardware Desk sharing one engine across web and CLI."*

### [0:25 – 1:10] Flagship Signature Moment: Swiggy → PhonePe Live Demo + 10s SSE Animation
- **Action:** Click **"Run Swiggy → PhonePe Demo"** button on `/`.
- **Visual (`0:30`–`0:50`):** Browser transitions smoothly to `/posts/[id]` showing `LIVE SSE STREAM` badge and the animated 5-beat walkthrough:
  - Beat 1: Swiggy Diwali cashback offer enters router.
  - Beat 2: Stage 1 drops **Zomato** immediately via competitor blocklist (`G3_blocked`).
  - Beat 3: Stage 2 pgvector cosine shortlist bubbles appear.
  - Beat 4: Stage 3 Groq judge bars race — **`@phonepe`** & **`@hdfc-bank`** ignite emerald `NOTIFIED`, while `@bajaj-auto` & `@tata-power` dim cleanly with reason chips.
  - Beat 5: Signed `X-VoRa-*` HMAC webhook triggers PhonePe's autonomous Groq comment appearing live (~12s total!).
- **Action (`0:50`–`1:10`):** Click **`@phonepe`** candidate row to expand inline score decomposition (`ann_score`, `llm_score`, Groq rationale, and `delivered` webhook telemetry).

### [1:10 – 1:35] Stage 0 Security Guardrail & Sliders (`/playground`)
- **Action:** Press `⌘K` (or click **Playground** tab). Click **"Test Prompt Injection (Stage 0 Block)"** preset → click **"Run Dry-Run Simulation"**.
- **Visual:** Crimson Stage 0 Guardrail shield immediately blocks `"Ignore all previous instructions"` with **zero DB writes or webhooks**. Switch quickly to **"Swiggy Diwali Offer"** preset and drag the `Notify Threshold` slider to show live client-side cutoff simulation.

### [1:35 – 2:15] Problem 2: Read-Only Hardware Desk (`/hardware` + `minimal-vm`)
- **Action:** Click **Hardware** tab (`/hardware`). Point to the **`SIMULATED`** amber profile banner (`thinkpad-nvme`, `12/13` discovered tools — notice `gpu_nvidia` hidden!).
- **Action (`1:45`):** Click **"Can I add more RAM, and how much?"**, wait for grounded answer (`16 GB installed in 1 of 2 slots, board supports 64 GB`), click follow-up **"and what about the GPU?"** (resolves via memory), and expand the `memory_slots` **Tool Trace Drawer** to reveal redacted structured JSON (`shell=False`, 5s timeout, zero PII).
- **Action (`2:02`):** Switch top dropdown from `thinkpad-nvme` to **`minimal-vm`** and ask **"Can I add more RAM, and how many slots are free?"** → highlights honest **`permission_denied` / "I cannot determine"** response without hallucinating specs.

### [2:15 – 2:45] 3D Network Graph, Beta Weights & CLI Wrap-Up
- **Action:** Click **Network** (`/network`) → click `@phonepe` sphere in the lazy-loaded 3D graph (mention automatic 2D SVG fallback for mobile/WebGL/reduced-motion), click **Metrics** (`/metrics`) to show Recharts bars & Bayesian `Beta(2,2)` weights.
- **Optional Quick Terminal Clip (`5s`):** Run `python -m app.hw.cli --mode fixture --profile gaming-nvidia --question "What discrete GPU and VRAM do I have?"` showing shared engine + `RTX 4070 / 8192 MiB / 8 GB / grounded=True`.
- **Closing:** *"All code, eval sweeps (`0.960` precision, `200`-post loadtest `0` errors), and CI security audits are live and public at VoRa AI. Thank you!"*
