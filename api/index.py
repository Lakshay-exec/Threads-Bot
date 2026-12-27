"""FastAPI serverless entrypoint for Vercel (Threads-Bot)."""
from __future__ import annotations

import hmac
import logging
import os
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from agent.runner import run_agent  # noqa: E402
from agent.storage import load_config, load_state, save_config, save_state, using_blob  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

app = FastAPI(
    title="threads-bot-vercel",
    version="1.0.0",
    description="100% generic, code-only Meta Threads AI Agent for Vercel.",
)


def _authorize(authorization: str | None, allow_missing_on_dry: bool = False) -> None:
    secret = os.environ.get("CRON_SECRET", "").strip()
    if not secret:
        if allow_missing_on_dry:
            return
        raise HTTPException(status_code=500, detail="CRON_SECRET is not configured.")
    expected = f"Bearer {secret}"
    if not authorization or not hmac.compare_digest(authorization.strip(), expected):
        raise HTTPException(status_code=401, detail="Unauthorized request.")


@app.get("/api/health")
def health() -> dict[str, Any]:
    cfg = load_config()
    state = load_state()
    return {
        "status": "ok",
        "storage": "vercel_blob" if using_blob() else "local_file",
        "paused": os.environ.get("AUTOPOST_PAUSED", "false").lower() in {"1", "true", "yes", "on"},
        "configured": bool(
            os.environ.get("GEMINI_API_KEY")
            and (state.get("active_threads_token") or os.environ.get("THREADS_ACCESS_TOKEN"))
        ),
        "threads_user_id": os.environ.get("THREADS_USER_ID") or state.get("threads_user_id") or None,
        "threads_username": state.get("threads_username") or None,
        "niche": cfg.get("niche"),
        "gemini_model": cfg.get("gemini_model"),
        "post_interval_hours": cfg.get("post_interval_hours"),
        "last_post_at": state.get("last_post_at"),
        "last_post_id": state.get("last_post_id"),
    }


@app.get("/api/run")
@app.post("/api/run")
def trigger_run(
    authorization: str | None = Header(default=None),
    force: bool = Query(default=False),
    dry_run: bool = Query(default=False),
) -> dict[str, Any]:
    _authorize(authorization, allow_missing_on_dry=dry_run)
    try:
        return run_agent(force=force, dry_run=dry_run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/config")
def get_config(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _authorize(authorization)
    return load_config()


@app.post("/api/config")
def update_config(
    payload: dict[str, Any],
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize(authorization)
    if not isinstance(payload, dict) or not payload:
        raise HTTPException(status_code=400, detail="JSON object config payload required.")
    try:
        save_config(payload)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"status": "saved", "storage": "vercel_blob" if using_blob() else "local_file", "config": load_config()}


@app.get("/api/state")
def get_state(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _authorize(authorization)
    state = dict(load_state())
    # Never expose raw active token in API response
    has_token = bool(state.pop("active_threads_token", None))
    state["has_active_token"] = has_token
    return state


@app.post("/api/state")
def seed_state(
    payload: dict[str, Any],
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Seeds initial sanitized state (e.g. when migrating from GitHub Actions to Vercel Blob)."""
    _authorize(authorization)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="JSON object state payload required.")
    current = load_state()
    if current.get("active_threads_token") and not payload.get("active_threads_token"):
        payload["active_threads_token"] = current["active_threads_token"]
    try:
        save_state(payload)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"status": "saved", "storage": "vercel_blob" if using_blob() else "local_file"}
