"""
agent/runner.py
Shared execution pipeline for Meta Threads AI Agent (Vercel & local CLI).
100% generic & config-driven — zero hardcoded niches, feeds, or accounts.
"""
from __future__ import annotations

import logging
import os
import random
from datetime import datetime, timezone
from typing import Any

from agent.brain import generate_post, generate_reply, generate_update_post
from agent.storage import load_config, load_state, save_state
from agent.threads_api import (
    auto_refresh_token,
    get_recent_threads,
    get_replies,
    get_top_performing_summary,
    publish_post,
    publish_reply,
)
from agent.trending import fetch_google_trends, fetch_news_updates, find_topic_image

logger = logging.getLogger("threads-agent")


def validate_environment(state: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    if not os.environ.get("GEMINI_API_KEY"):
        missing.append("GEMINI_API_KEY")
    if not (state.get("active_threads_token") or os.environ.get("THREADS_ACCESS_TOKEN")):
        missing.append("THREADS_ACCESS_TOKEN")
    return missing


def is_post_due(state: dict[str, Any], config: dict[str, Any], force: bool = False) -> bool:
    if force:
        return True
    last_raw = state.get("last_post_at")
    if not last_raw:
        return True
    try:
        last_dt = datetime.fromisoformat(str(last_raw).replace("Z", "+00:00"))
        elapsed_hours = (datetime.now(timezone.utc) - last_dt).total_seconds() / 3600.0
        interval_hours = float(config.get("post_interval_hours", 3.75))
        return elapsed_hours >= interval_hours
    except Exception as exc:
        logger.warning("Could not parse last_post_at '%s': %s", last_raw, exc)
        return True


def run_agent(force: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """Runs one full cycle: token refresh -> optional post -> reply engagement -> state save."""
    paused = os.environ.get("AUTOPOST_PAUSED", "false").strip().lower() in {"1", "true", "yes", "on"}
    if paused and not force:
        return {"status": "paused", "posted": False, "replies_processed": 0}

    config = load_config()
    state = load_state()

    missing = validate_environment(state)
    if missing and not dry_run:
        raise ValueError(f"Missing required environment variables: {', '.join(missing)}")

    summary: dict[str, Any] = {
        "status": "ok",
        "dry_run": dry_run,
        "token_refreshed": False,
        "posted": False,
        "post_id": None,
        "post_text": None,
        "image_url": None,
        "replies_processed": 0,
        "errors": [],
    }

    if not dry_run:
        try:
            summary["token_refreshed"] = auto_refresh_token(state)
        except Exception as exc:
            summary["errors"].append(f"token_refresh: {exc}")
        try:
            from agent.threads_api import resolve_user_id
            summary["threads_user_id_resolved"] = bool(resolve_user_id(state))
        except Exception as exc:
            summary["errors"].append(f"user_id_resolve: {exc}")

    # Step 1: Content creation & publishing
    if is_post_due(state, config, force=force):
        try:
            posted_urls = list(state.get("posted_news_urls") or [])
            posted_images = list(state.get("posted_image_urls") or [])
            seen_images = set(posted_images)
            use_images = bool(config.get("use_topic_images", True))

            insights_context = ""
            if not dry_run:
                try:
                    insights_context = get_top_performing_summary(state, limit=12)
                except Exception as exc:
                    logger.warning("Insights summary skipped: %s", exc)

            today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            spotlight_topic = str(config.get("daily_spotlight_topic") or "").strip()
            spotlight_due = bool(spotlight_topic) and state.get("last_spotlight_date") != today_utc

            post_text = ""
            used_image_url: str | None = None
            selected_update: dict[str, Any] | None = None

            if spotlight_due:
                post_text = generate_post(config, insights_context=insights_context, forced_topic=spotlight_topic)
                if use_images:
                    queries = list(config.get("daily_spotlight_queries") or [spotlight_topic])
                    random.shuffle(queries)
                    for q in queries:
                        used_image_url = find_topic_image(q, config=config, seen_images=seen_images)
                        if used_image_url:
                            break
            else:
                news_prob = float(config.get("news_update_probability", 0.4))
                if config.get("prefer_news_updates", False) and (random.random() < news_prob):
                    updates = fetch_news_updates(
                        config=config,
                        seen_urls=set(posted_urls),
                        require_image=use_images,
                    )
                    updates = [u for u in updates if not u.get("image_url") or u.get("image_url") not in seen_images]
                    if updates:
                        selected_update = updates[0]

                if selected_update:
                    post_text = generate_update_post(config, selected_update, insights_context=insights_context)
                    used_image_url = selected_update.get("image_url") or None
                else:
                    hot_pool = list(config.get("hot_topics") or [])
                    if config.get("use_google_trends", True):
                        try:
                            gtrends = fetch_google_trends(config.get("google_trends_geos") or ["US"])
                            for gt in gtrends[:4]:
                                if gt.get("title"):
                                    hot_pool.append(gt["title"])
                        except Exception:
                            pass
                    chosen_topic = random.choice(hot_pool) if hot_pool else ""
                    post_text = generate_post(config, insights_context=insights_context, forced_topic=chosen_topic)
                    if use_images and chosen_topic:
                        used_image_url = find_topic_image(chosen_topic, config=config, seen_images=seen_images)

            summary["post_text"] = post_text
            summary["image_url"] = used_image_url

            if dry_run:
                summary["status"] = "dry_run_ok"
                return summary

            result = publish_post(post_text, state, image_url=used_image_url)
            post_id = result.get("id")
            if not post_id:
                raise RuntimeError(f"Threads publish returned no post ID: {result}")

            state["last_post_id"] = post_id
            state["last_post_at"] = datetime.now(timezone.utc).isoformat()
            if spotlight_due:
                state["last_spotlight_date"] = today_utc
            if selected_update and selected_update.get("url"):
                posted_urls.append(selected_update["url"])
                state["posted_news_urls"] = posted_urls[-150:]
            if used_image_url:
                posted_images.append(used_image_url)
                state["posted_image_urls"] = posted_images[-150:]

            summary["posted"] = True
            summary["post_id"] = post_id
        except Exception as exc:
            logger.error("Post pipeline failed: %s", exc)
            summary["status"] = "error"
            summary["errors"].append(f"post: {exc}")
    else:
        summary["cooldown_active"] = True

    # Step 2: Engagement / Auto-reply
    if not dry_run and config.get("auto_reply_enabled", True):
        try:
            max_threads = int(config.get("max_threads_to_scan", 3))
            recent_threads = get_recent_threads(state, limit=max_threads)
            replied_ids = set(state.get("replied_comment_ids") or [])

            for thread in recent_threads:
                thread_id = thread.get("id")
                thread_text = thread.get("text", "")
                if not thread_id:
                    continue
                for reply in get_replies(thread_id, state):
                    comment_id = reply.get("id")
                    if not comment_id or comment_id in replied_ids:
                        continue
                    try:
                        draft = generate_reply(
                            post_text=thread_text,
                            author=reply.get("username", "user"),
                            comment_text=reply.get("text", ""),
                            config=config,
                        )
                        if draft == "":
                            state.setdefault("replied_comment_ids", []).append(comment_id)
                            replied_ids.add(comment_id)
                            summary["replies_processed"] += 1
                        elif draft:
                            publish_reply(reply_to_id=comment_id, text=draft, state=state)
                            state.setdefault("replied_comment_ids", []).append(comment_id)
                            replied_ids.add(comment_id)
                            summary["replies_processed"] += 1
                    except Exception as reply_exc:
                        summary["errors"].append(f"reply_{comment_id}: {reply_exc}")
        except Exception as exc:
            summary["errors"].append(f"engagement: {exc}")

    # Step 3: Persist state
    if not dry_run:
        save_state(state)

    return summary
