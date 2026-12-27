# Threads-Bot (Vercel Edition)

A **100% generic, code-only** serverless AI agent for **Meta Threads**, powered by **Google Gemini** (`google-genai`), **Vercel Schedules**, and **Vercel Blob**.

> **Why code-only on GitHub?**  
> Zero personal niche prompts, zero news sites, zero tokens, and zero `state.json` ever live in Git. Fork or deploy this repo to **as many Vercel projects as you want** — every account gets its own private `config.json`, `state.json`, refreshed token, and env vars inside Vercel.

---

## Quickstart (3 Steps)

### 1. Deploy to Vercel
1. Import this repo into **Vercel**.
2. Create & attach a **Vercel Blob** store (`BLOB_READ_WRITE_TOKEN`) — zero credit card required.
3. Add Environment Variables:
   - `GEMINI_API_KEY` — from [Google AI Studio](https://aistudio.google.com/)
   - `THREADS_ACCESS_TOKEN` — 60-day long-lived token (auto-refreshed & persisted privately in Blob)
   - `THREADS_USER_ID` — your numeric Threads user ID
   - `CRON_SECRET` — random secret protecting `/api/run`, `/api/config`, and `/api/state`

`vercel.json` automatically configures a **Vercel Schedule** hitting `/api/run` every hour (respecting your configured `post_interval_hours`).

### 2. Push Your Account Config (No Git Commits!)
Copy [`config.example.json`](config.example.json), customize your niche/persona/feeds, and `POST` it straight to your Vercel instance:

```bash
curl -X POST "https://<your-app>.vercel.app/api/config" \
  -H "Authorization: Bearer <CRON_SECRET>" \
  -H "Content-Type: application/json" \
  -d @my-config.json
```

### 3. Verify & Run
```bash
# Health check
curl "https://<your-app>.vercel.app/api/health"

# Dry run (generates draft without posting)
curl -H "Authorization: Bearer <CRON_SECRET>" \
  "https://<your-app>.vercel.app/api/run?force=true&dry_run=true"
```

---

## API Endpoints
| Endpoint | Auth | Purpose |
| :--- | :--- | :--- |
| `GET /api/health` | Public | Status, storage backend, model, last post timestamp |
| `GET/POST /api/run` | `Bearer <CRON_SECRET>` | Runs token refresh, post creation, replies & saves state (`?force=true`, `?dry_run=true`) |
| `GET/POST /api/config` | `Bearer <CRON_SECRET>` | Read/update account niche, persona, feeds, interval & spotlight in Blob |
| `GET/POST /api/state` | `Bearer <CRON_SECRET>` | Inspect or seed initial sanitized state (never exposes raw tokens) |

---

## Local Testing
```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
python main.py --dry-run --force
```

## License
MIT
