"""
agent/threads_api.py
Direct client for the official Meta Threads Graph API (v1.0).
Handles 60-day token refresh, 2-step container publishing, insights feedback, and replies.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any

import requests

logger = logging.getLogger(__name__)

BASE_URL = "https://graph.threads.net/v1.0"
REFRESH_URL = "https://graph.threads.net/refresh_access_token"


def get_token(state: dict[str, Any]) -> str:
    token = (state.get("active_threads_token") or os.environ.get("THREADS_ACCESS_TOKEN") or "").strip()
    if not token:
        raise ValueError("Missing THREADS_ACCESS_TOKEN (or active_threads_token in state).")
    return token


def resolve_user_id(state: dict[str, Any] | None = None) -> str:
    """Returns THREADS_USER_ID from env, cached state, or auto-resolves via GET /me."""
    user_id = os.environ.get("THREADS_USER_ID", "").strip()
    if user_id:
        return user_id
    if state and state.get("threads_user_id"):
        return str(state["threads_user_id"]).strip()
    token = get_token(state or {})
    res = requests.get(
        f"{BASE_URL}/me",
        params={"fields": "id,username", "access_token": token},
        timeout=20,
    )
    _raise_with_meta_error(res, "Threads /me user ID lookup")
    resolved = str(res.json().get("id") or "").strip()
    if not resolved:
        raise ValueError("Could not auto-resolve THREADS_USER_ID from /me.")
    if state is not None:
        state["threads_user_id"] = resolved
        if res.json().get("username"):
            state["threads_username"] = str(res.json()["username"])
    logger.info("Auto-resolved THREADS_USER_ID via /me.")
    return resolved


def get_user_id(state: dict[str, Any] | None = None) -> str:
    return resolve_user_id(state)


def auto_refresh_token(state: dict[str, Any]) -> bool:
    try:
        current_token = get_token(state)
    except ValueError:
        return False

    try:
        res = requests.get(
            REFRESH_URL,
            params={"grant_type": "th_refresh_token", "access_token": current_token},
            timeout=30,
        )
        data = res.json()
        if res.status_code == 200 and data.get("access_token"):
            state["active_threads_token"] = data["access_token"]
            logger.info("Threads access token refreshed.")
            return True
        return False
    except Exception as exc:
        logger.warning("Token refresh check error: %s", exc)
        return False


def _raise_with_meta_error(response: requests.Response, action: str) -> None:
    if response.ok:
        return
    try:
        msg = response.json().get("error", {}).get("message") or response.text
    except Exception:
        msg = response.text
    raise RuntimeError(f"{action} failed (HTTP {response.status_code}): {msg}")


def publish_post(text: str, state: dict[str, Any], image_url: str | None = None) -> dict[str, Any]:
    user_id = get_user_id(state)
    token = get_token(state)
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    create_url = f"{BASE_URL}/{user_id}/threads"
    creation_id = None

    if image_url:
        try:
            img_res = requests.post(
                create_url,
                headers=headers,
                json={"media_type": "IMAGE", "image_url": image_url, "text": text},
                timeout=30,
            )
            _raise_with_meta_error(img_res, "Threads IMAGE container creation")
            creation_id = img_res.json().get("id")
        except Exception as exc:
            logger.warning("%s. Falling back to TEXT post.", exc)

    if not creation_id:
        res = requests.post(
            create_url,
            headers=headers,
            json={"media_type": "TEXT", "text": text},
            timeout=30,
        )
        _raise_with_meta_error(res, "Threads TEXT container creation")
        creation_id = res.json().get("id")

    if not creation_id:
        raise RuntimeError("Threads API did not return a container ID.")

    time.sleep(30)

    pub_res = requests.post(
        f"{BASE_URL}/{user_id}/threads_publish",
        headers=headers,
        json={"creation_id": creation_id},
        timeout=30,
    )
    _raise_with_meta_error(pub_res, "Threads post publish")
    return pub_res.json()


def get_recent_threads(state: dict[str, Any], limit: int = 3) -> list[dict[str, Any]]:
    user_id = get_user_id(state)
    token = get_token(state)
    try:
        res = requests.get(
            f"{BASE_URL}/{user_id}/threads",
            params={"fields": "id,text,timestamp", "limit": limit, "access_token": token},
            timeout=30,
        )
        res.raise_for_status()
        return res.json().get("data", [])
    except Exception as exc:
        logger.error("Failed to fetch recent threads: %s", exc)
        return []


def get_replies(thread_id: str, state: dict[str, Any]) -> list[dict[str, Any]]:
    token = get_token(state)
    try:
        res = requests.get(
            f"{BASE_URL}/{thread_id}/replies",
            params={"fields": "id,text,username,timestamp", "access_token": token},
            timeout=30,
        )
        res.raise_for_status()
        return res.json().get("data", [])
    except Exception as exc:
        logger.warning("Could not fetch replies for thread %s: %s", thread_id, exc)
        return []


def get_post_insights(thread_id: str, state: dict[str, Any]) -> dict[str, int]:
    token = get_token(state)
    try:
        res = requests.get(
            f"{BASE_URL}/{thread_id}/insights",
            params={"metric": "views,likes,replies,reposts,quotes", "access_token": token},
            timeout=15,
        )
        if not res.ok:
            return {}
        metrics: dict[str, int] = {}
        for item in res.json().get("data", []):
            name = item.get("name")
            vals = item.get("values") or []
            if name and vals:
                metrics[name] = int(vals[0].get("value", 0) or 0)
        return metrics
    except Exception:
        return {}


def get_top_performing_summary(state: dict[str, Any], limit: int = 12) -> str:
    posts = get_recent_threads(state, limit=limit)
    if not posts:
        return ""
    scored = []
    recent_texts = []
    for post in posts:
        pid = post.get("id")
        text = (post.get("text") or "").strip().replace("\n", " ")
        if not pid or not text:
            continue
        if len(recent_texts) < 4:
            recent_texts.append(text[:130])
        m = get_post_insights(pid, state)
        views = m.get("views", 0)
        likes = m.get("likes", 0)
        replies = m.get("replies", 0)
        reposts = m.get("reposts", 0) + m.get("quotes", 0)
        score = views + likes * 15 + replies * 30 + reposts * 40
        if score > 0:
            scored.append((score, views, likes, replies, text[:130]))

    lines = []
    if scored:
        scored.sort(key=lambda x: x[0], reverse=True)
        lines.append("TOP PERFORMING RECENT POSTS (learn hook/tone, do NOT copy verbatim):")
        for _, views, likes, replies, snippet in scored[:3]:
            lines.append(f'- "{snippet}" ({views} views, {likes} likes, {replies} replies)')
    if recent_texts:
        lines.append("RECENTLY POSTED (do NOT repeat these exact topics/angles):")
        for snippet in recent_texts:
            lines.append(f'- "{snippet}"')
    return "\n".join(lines)


def publish_reply(reply_to_id: str, text: str, state: dict[str, Any]) -> dict[str, Any]:
    user_id = get_user_id(state)
    token = get_token(state)
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    create_res = requests.post(
        f"{BASE_URL}/{user_id}/threads",
        headers=headers,
        json={"media_type": "TEXT", "text": text, "reply_to_id": reply_to_id},
        timeout=30,
    )
    _raise_with_meta_error(create_res, "Threads reply container creation")
    creation_id = create_res.json().get("id")
    if not creation_id:
        raise RuntimeError("Threads API did not return reply container ID.")

    time.sleep(30)

    pub_res = requests.post(
        f"{BASE_URL}/{user_id}/threads_publish",
        headers=headers,
        json={"creation_id": creation_id},
        timeout=30,
    )
    _raise_with_meta_error(pub_res, "Threads reply publish")
    return pub_res.json()
