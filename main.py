"""
main.py
Main entrypoint for the Meta Threads AI Agent.
Orchestrates configuration, token refresh, live trend & gaming-news research,
post generation/publishing (text + image), smart reply engagement, and persistent state.
"""
import logging
import os
import sys
from datetime import datetime, timezone

# Attempt to load local .env if available
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from agent.brain import generate_gaming_update_post, generate_post, generate_reply
from agent.storage import load_config, load_state, save_state
from agent.threads_api import (
    auto_refresh_token,
    get_recent_threads,
    get_replies,
    get_top_performing_summary,
    publish_post,
    publish_reply,
)
from agent.trending import fetch_gaming_updates, fetch_google_trends, find_topic_image

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("threads-agent")


def validate_environment(state: dict) -> bool:
    """Validates that necessary credentials exist in environment or state."""
    missing = []
    if not os.environ.get("GEMINI_API_KEY"):
        missing.append("GEMINI_API_KEY")
    if not os.environ.get("THREADS_USER_ID"):
        missing.append("THREADS_USER_ID")

    has_token = bool(state.get("active_threads_token") or os.environ.get("THREADS_ACCESS_TOKEN"))
    if not has_token:
        missing.append("THREADS_ACCESS_TOKEN (or active_threads_token in state.json)")

    if missing:
        logger.error("Missing required credentials: %s", ", ".join(missing))
        return False
    return True


def _is_post_due(state: dict, config: dict) -> bool:
    """Returns True if manual dispatch (without respect_cooldown) or >= post_interval_hours elapsed."""
    respect_cooldown = os.environ.get("RESPECT_COOLDOWN", "false").lower() == "true"
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch" and not respect_cooldown:
        return True
    last_raw = state.get("last_post_at")
    if not last_raw:
        return True
    try:
        last_dt = datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
        elapsed_hours = (datetime.now(timezone.utc) - last_dt).total_seconds() / 3600.0
        interval_hours = float(config.get("post_interval_hours", 3.75))
        if elapsed_hours < interval_hours:
            logger.info(
                "Cooldown active: %.2fh elapsed since last post (interval %.2fh). Skipping new post.",
                elapsed_hours,
                interval_hours,
            )
            return False
    except Exception as e:
        logger.warning("Could not parse last_post_at '%s': %s. Proceeding to post.", last_raw, e)
    return True


def main():
    logger.info("=== Starting Meta Threads AI Agent ===")

    # 1. Load config and state
    config = load_config()
    state = load_state()

    # 2. Check credentials
    if not validate_environment(state):
        logger.error("Environment verification failed. Please configure repository secrets or .env.")
        sys.exit(1)

    # 3. Token Auto-Refresh
    logger.info("--- Step 1: Checking and Auto-Refreshing Access Token ---")
    try:
        refreshed = auto_refresh_token(state)
        if refreshed:
            logger.info("Threads access token renewed.")
    except Exception as e:
        logger.error("Token refresh check failed: %s", e)

    # 4. Generate and Publish Post (live gaming news w/ image, or live-researched text thought)
    logger.info("--- Step 2: Content Creation & Publishing ---")
    post_failed = False
    if _is_post_due(state, config):
        try:
            posted_urls = state.get("posted_news_urls", [])
            posted_images = state.get("posted_image_urls", [])
            seen_images_set = set(posted_images)
            selected_update = None
            used_image_url = None

            # Threads-Bot v3.1:
            # 1. Guarantee 1 dedicated Avengers: Doomsday / Marvel post per UTC day with a FRESH unseen image
            # 2. Mix hot topics (GTA VI, Dune Part 3, Christmas, New Year, Google Trends) + gaming news
            # 3. Track posted_image_urls so the same picture is never reused
            import random
            today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            doomsday_due = state.get("last_doomsday_date") != today_utc
            spam_terms = ("codes", "tier list", "walkthrough", "how to get", "roblox", "tycoon")

            insights_context = ""
            try:
                insights_context = get_top_performing_summary(state, limit=12)
            except Exception as e:
                logger.warning("Could not build insights summary: %s", e)

            if doomsday_due:
                spotlight = config.get("daily_spotlight_topic", "Avengers: Doomsday & Marvel")
                logger.info("Daily spotlight due (%s): %s", today_utc, spotlight)
                post_text = generate_post(config, insights_context=insights_context, forced_topic=spotlight)
                marvel_queries = [
                    "Avengers Doomsday",
                    "Doctor Doom Marvel",
                    "Robert Downey Jr Marvel",
                    "Marvel Cinematic Universe",
                    "Marvel Rivals",
                ]
                random.shuffle(marvel_queries)
                for mq in marvel_queries:
                    used_image_url = find_topic_image(mq, seen_images=seen_images_set)
                    if used_image_url:
                        break
                logger.info("Generated daily spotlight draft (image=%s):\n%s", bool(used_image_url), post_text)
                result = publish_post(post_text, state, image_url=used_image_url)
                if result.get("id"):
                    state["last_doomsday_date"] = today_utc
            else:
                use_news_this_run = config.get("prefer_gaming_updates", True) and (random.random() < 0.45)
                if use_news_this_run:
                    updates = fetch_gaming_updates(
                        seen_urls=set(posted_urls),
                        preferred_keywords=config.get("gaming_update_keywords"),
                        require_image=True,
                    )
                    filtered = [
                        u for u in (updates or [])
                        if not any(term in (u.get("title") or "").lower() for term in spam_terms)
                        and u.get("image_url") not in seen_images_set
                    ]
                    if filtered:
                        selected_update = filtered[0]

                if selected_update:
                    logger.info(
                        "Selected update [%s]: %s",
                        selected_update.get("source"),
                        selected_update.get("title"),
                    )
                    post_text = generate_gaming_update_post(config, selected_update, insights_context=insights_context)
                    used_image_url = selected_update.get("image_url")
                    logger.info("Generated update draft:\n%s", post_text)
                    result = publish_post(
                        post_text,
                        state,
                        image_url=used_image_url,
                    )
                    posted_urls.append(selected_update["url"])
                    state["posted_news_urls"] = posted_urls[-50:]
                else:
                    hot_pool = list(config.get("hot_topics", ["GTA VI", "Dune Part 3", "Christmas", "New Year", "Valorant"]))
                    try:
                        gtrends = fetch_google_trends(("US", "IN"))
                        for gt in gtrends[:4]:
                            if gt.get("title"):
                                hot_pool.append(gt["title"])
                    except Exception:
                        pass
                    chosen_topic = random.choice(hot_pool)
                    post_text = generate_post(config, insights_context=insights_context, forced_topic=chosen_topic)
                    used_image_url = find_topic_image(chosen_topic, seen_images=seen_images_set)
                    logger.info("Generated hot-topic draft [%s] (image=%s):\n%s", chosen_topic, bool(used_image_url), post_text)
                    result = publish_post(post_text, state, image_url=used_image_url)

            if used_image_url and result.get("id"):
                posted_images.append(used_image_url)
                state["posted_image_urls"] = posted_images[-60:]

            post_id = result.get("id")
            if post_id:
                state["last_post_id"] = post_id
                state["last_post_at"] = datetime.now(timezone.utc).isoformat()
                logger.info("Successfully published post to Threads! ID: %s", post_id)
            else:
                post_failed = True
                logger.error("Publish endpoint succeeded without returning a post ID: %s", result)
        except Exception as e:
            post_failed = True
            logger.error("Post generation/publishing failed: %s", e)

    # 5. Audience Engagement / Auto-Reply
    logger.info("--- Step 3: Audience Engagement & Auto-Reply ---")
    processed_count = 0
    if config.get("auto_reply_enabled", True):
        try:
            max_threads = config.get("max_threads_to_scan", 3)
            recent_threads = get_recent_threads(state, limit=max_threads)
            replied_ids = set(state.get("replied_comment_ids", []))

            for thread in recent_threads:
                thread_id = thread.get("id")
                thread_text = thread.get("text", "")
                if not thread_id:
                    continue

                replies = get_replies(thread_id, state)
                for reply in replies:
                    comment_id = reply.get("id")
                    author = reply.get("username", "user")
                    comment_text = reply.get("text", "")

                    if not comment_id or comment_id in replied_ids:
                        continue

                    logger.info("Evaluating reply from @%s on thread %s...", author, thread_id)
                    try:
                        reply_draft = generate_reply(
                            post_text=thread_text,
                            author=author,
                            comment_text=comment_text,
                            config=config,
                        )

                        if reply_draft == "":
                            logger.info("Skipped spam/irrelevant comment %s from @%s.", comment_id, author)
                            state.setdefault("replied_comment_ids", []).append(comment_id)
                            replied_ids.add(comment_id)
                            processed_count += 1
                        elif reply_draft:
                            logger.info("Posting reply to @%s: '%s'", author, reply_draft)
                            publish_reply(reply_to_id=comment_id, text=reply_draft, state=state)
                            state.setdefault("replied_comment_ids", []).append(comment_id)
                            replied_ids.add(comment_id)
                            processed_count += 1
                        else:
                            logger.warning("Leaving comment %s from @%s unrecorded due to AI evaluation failure.", comment_id, author)

                    except Exception as reply_err:
                        logger.error("Failed to handle reply for comment %s: %s", comment_id, reply_err)

            logger.info("Engagement step complete. Processed %d new comments.", processed_count)
        except Exception as e:
            logger.error("Engagement pipeline encountered an error: %s", e)
    else:
        logger.info("Auto-reply is disabled in config.json.")

    # 6. Save State
    logger.info("--- Step 4: Persisting Agent State ---")
    try:
        save_state(state)
        logger.info("State successfully updated and saved to state.json.")
    except Exception as e:
        logger.error("Failed to save state.json: %s", e)

    if post_failed:
        logger.error("=== Meta Threads AI Agent Run Failed (post could not be published) ===")
        sys.exit(1)

    logger.info("=== Meta Threads AI Agent Run Completed ===")


if __name__ == "__main__":
    main()
