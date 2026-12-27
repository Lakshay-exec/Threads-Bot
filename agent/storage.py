"""
agent/storage.py
Generic persistent storage supporting Vercel Blob (serverless production)
and local JSON files (development).

Stores both runtime config and execution state privately in Vercel Blob when
BLOB_READ_WRITE_TOKEN is set — so GitHub stays 100% code-only with zero
personal niche data or tokens committed to Git.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

import requests

logger = logging.getLogger(__name__)

_BLOB_API_BASE = "https://blob.vercel-storage.com"
_BLOB_API_VERSION = "12"

DEFAULT_CONFIG: dict[str, Any] = {
    "niche": "General Creator",
    "persona": "An authentic, concise creator sharing genuine thoughts and questions on Threads.",
    "custom_instructions": (
        "Keep posts short (1-2 lines, 50-150 characters), natural, and conversational. "
        "Max 1 hashtag or none at all."
    ),
    "style_examples": [],
    "post_styles": [
        "VIRAL_QUESTION",
        "HOT_TAKE",
        "RELATABLE_MOMENT",
        "UNPOPULAR_OPINION",
    ],
    "daily_spotlight_topic": "",
    "daily_spotlight_queries": [],
    "hot_topics": [],
    "trending_keywords": [],
    "update_keywords": [],
    "spam_terms": [],
    "news_feeds": [],
    "image_search_feeds": [],
    "google_trends_geos": ["US"],
    "use_google_trends": True,
    "prefer_news_updates": False,
    "news_update_probability": 0.4,
    "use_topic_images": True,
    "post_interval_hours": 3.75,
    "auto_reply_enabled": True,
    "max_threads_to_scan": 3,
    "gemini_model": "gemini-3.1-flash-lite",
}

DEFAULT_STATE: dict[str, Any] = {
    "active_threads_token": "",
    "replied_comment_ids": [],
    "posted_news_urls": [],
    "posted_image_urls": [],
    "last_post_id": None,
    "last_post_at": None,
    "last_spotlight_date": None,
}


def _blob_token() -> str:
    return os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip()


def _blob_state_key() -> str:
    return (os.environ.get("BLOB_STATE_KEY") or "threads/state.json").strip().lstrip("/")


def _blob_config_key() -> str:
    return (os.environ.get("BLOB_CONFIG_KEY") or "threads/config.json").strip().lstrip("/")


def using_blob() -> bool:
    return bool(_blob_token())


def _blob_headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {_blob_token()}",
        "x-api-version": _BLOB_API_VERSION,
    }


def _blob_get_json(pathname: str) -> dict[str, Any] | None:
    try:
        list_res = requests.get(
            _BLOB_API_BASE,
            headers=_blob_headers(),
            params={"prefix": pathname, "limit": 5},
            timeout=15,
        )
        if not list_res.ok:
            logger.warning("Vercel Blob list failed for '%s': HTTP %s", pathname, list_res.status_code)
            return None
        blobs = list_res.json().get("blobs") or []
        exact = next((b for b in blobs if b.get("pathname") == pathname), None)
        if not exact or not exact.get("url"):
            return None
        dl = requests.get(exact["url"], headers=_blob_headers(), timeout=15)
        if not dl.ok:
            dl = requests.get(exact["url"], timeout=15)
        if not dl.ok:
            return None
        data = dl.json()
        return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.warning("Vercel Blob read failed for '%s': %s", pathname, exc)
        return None


def _blob_put_json(pathname: str, payload: dict[str, Any]) -> str:
    body = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    access = (os.environ.get("BLOB_ACCESS") or "private").strip().lower()
    if access not in {"private", "public"}:
        access = "private"
    res = requests.put(
        _BLOB_API_BASE,
        params={"pathname": pathname},
        headers={
            **_blob_headers(),
            "x-content-type": "application/json; charset=utf-8",
            "x-add-random-suffix": "0",
            "x-allow-overwrite": "1",
            "x-access": access,
            "x-vercel-blob-access": access,
        },
        data=body,
        timeout=20,
    )
    if not res.ok and "public store" in res.text.lower() and access == "private":
        res = requests.put(
            _BLOB_API_BASE,
            params={"pathname": pathname},
            headers={
                **_blob_headers(),
                "x-content-type": "application/json; charset=utf-8",
                "x-add-random-suffix": "0",
                "x-allow-overwrite": "1",
                "x-access": "public",
                "x-vercel-blob-access": "public",
            },
            data=body,
            timeout=20,
        )
    if not res.ok:
        raise RuntimeError(f"Vercel Blob put '{pathname}' failed (HTTP {res.status_code}): {res.text[:250]}")
    return str(res.json().get("url") or "")


def _merge_defaults(data: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    merged = defaults.copy()
    merged.update(data)
    return merged


def _sanitize_state(state: dict[str, Any], strip_tokens: bool) -> dict[str, Any]:
    clean = dict(state)
    if strip_tokens:
        clean.pop("active_threads_token", None)
        clean.pop("active_ig_token", None)
    if isinstance(clean.get("replied_comment_ids"), list):
        clean["replied_comment_ids"] = clean["replied_comment_ids"][-500:]
    if isinstance(clean.get("posted_news_urls"), list):
        clean["posted_news_urls"] = clean["posted_news_urls"][-150:]
    if isinstance(clean.get("posted_image_urls"), list):
        clean["posted_image_urls"] = clean["posted_image_urls"][-150:]
    return clean


def load_config(path: str = "config.json") -> dict[str, Any]:
    """Loads config from Vercel Blob first, then local file, then neutral defaults."""
    if using_blob():
        remote = _blob_get_json(_blob_config_key())
        if remote is not None:
            return _merge_defaults(remote, DEFAULT_CONFIG)
        logger.info("No remote config found in Blob at '%s'; checking local file.", _blob_config_key())

    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return _merge_defaults(data, DEFAULT_CONFIG)
        except Exception as exc:
            logger.error("Error reading %s: %s", path, exc)

    env_model = os.environ.get("GEMINI_MODEL", "").strip()
    cfg = DEFAULT_CONFIG.copy()
    if env_model:
        cfg["gemini_model"] = env_model
    return cfg


def save_config(config: dict[str, Any], path: str = "config.json") -> None:
    """Persists config to Vercel Blob (production) or local file (dev)."""
    merged = _merge_defaults(config, DEFAULT_CONFIG)
    if using_blob():
        _blob_put_json(_blob_config_key(), merged)
        logger.info("Saved config to Vercel Blob at '%s'.", _blob_config_key())
        return

    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)
    logger.info("Saved config to local file %s.", path)


def load_state(path: str = "state.json") -> dict[str, Any]:
    """Loads execution state from Vercel Blob (production) or local file (dev)."""
    if using_blob():
        remote = _blob_get_json(_blob_state_key())
        if remote is not None:
            return _merge_defaults(remote, DEFAULT_STATE)
        logger.info("No remote state found in Blob at '%s'; initializing empty state.", _blob_state_key())
        return DEFAULT_STATE.copy()

    if not os.path.exists(path):
        return DEFAULT_STATE.copy()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return _merge_defaults(data, DEFAULT_STATE)
    except Exception as exc:
        logger.error("Error reading %s: %s", path, exc)
    return DEFAULT_STATE.copy()


def save_state(state: dict[str, Any], path: str = "state.json") -> None:
    """
    Saves state atomically.
    - On Vercel Blob: keeps active_threads_token privately so 60-day token
      auto-refresh persists across serverless runs.
    - On local disk: strictly strips all private tokens so Git stays clean.
    """
    if using_blob():
        _blob_put_json(_blob_state_key(), _sanitize_state(state, strip_tokens=False))
        logger.info("Saved state to Vercel Blob at '%s'.", _blob_state_key())
        return

    sanitized = _sanitize_state(state, strip_tokens=True)
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(sanitized, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
        logger.info("Saved sanitized state to %s (tokens stripped).", path)
    except Exception as exc:
        logger.error("Failed to save state to %s: %s", path, exc)
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
