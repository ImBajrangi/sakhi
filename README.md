# sakhi

**Sakhi (Aether Sandbox)** — Autonomous Personal Agent with **published Cloudflare UI**, **strictly jailed workspace Body**, **Self-Trigger Engine**, **Bearer-token Auth**, and **Zero Local Mac Storage** architecture.

- **Published Live UI:** https://aether-sandbox-ui.mdark4025.workers.dev *(Cloudflare Workers Static Assets, `$0` free tier, zero secrets baked in)*
- **Cloud Brain (Gemma 3 4B / 12B on Colab — 0 MB on Mac):** [notebooks/Sakhi_Gemma3_Cloud_Brain.ipynb](notebooks/Sakhi_Gemma3_Cloud_Brain.ipynb)
- **Lightweight 24/7 Backend (runs in ~55 MiB RAM on Oracle Always-Free `E2.1.Micro` alongside live streams):** `app/` (`FastAPI` + `SQLite WAL` + `asyncio` Trigger Engine + SSE)
- **Docker / Larger VPS Option:** `Dockerfile` + `docker-compose.yml` (`1.0 OCPU`, `1.5 GB RAM`, `read_only`, `cap_drop: [ALL]`)

## Features
- **Brain:** Multi-provider tool-calling loop — **Gemma 3 (`4B`/`12B`)** via JSON structured tool protocol, **Gemini Free Tier**, **Groq Free Tier**, or instant **Offline Sandbox Mode**.
- **Jailed Body:** `resolve_safe_path()` jail (blocks `../` traversal with `HTTP 400`), secret-scrubbed `shell_exec` with timeout, SSRF-blocked `http_fetch`, persistent SQLite memory vault.
- **Self-Trigger Engine:** `daily HH:MM`, `interval` (`≥300s`), `file_watch` (`inbox/*`), and `webhook` (`POST /api/hooks/{slug}`) — the Brain creates, lists, enables, disables, and fires its own triggers with loop-recursion blocking & immutable audit log.
- **Security:** Every `/api/*` endpoint (except `/api/health`) requires constant-time **Bearer Token Auth** (`AGENT_ACCESS_TOKEN`). Strict CORS restricted to the published UI origin. Secrets live strictly in `.gitignore`-d `.env` (`chmod 600`).

## Local / Cloud Quickstart
```bash
cp .env.example .env && chmod 600 .env
# Add AGENT_ACCESS_TOKEN (and optionally GEMINI_API_KEY / GROQ_API_KEY / Ollama URL)
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.server:app --host 127.0.0.1 --port 8787
```

## Deploy UI to Cloudflare
```bash
mkdir -p dist/static && cp app/static/index.html dist/ && cp app/static/styles.css app/static/app.js dist/static/
npx wrangler deploy
```
