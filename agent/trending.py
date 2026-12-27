"""
agent/trending.py
100% config-driven trend & news researcher for Meta Threads.
Zero hardcoded niches, websites, or topics — everything comes from config.json:
- news_feeds: list of { "type": "wp_rest" | "rss", "name": "...", "url": "...", "params": {...} }
- image_search_feeds: list of WordPress REST base URLs for topic image search
- trending_keywords, update_keywords, spam_terms, google_trends_geos
"""
from __future__ import annotations

import html
import json
import logging
import random
import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

import requests

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}


def _clean_html(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _is_valid_public_image(image_url: str) -> bool:
    if not image_url or not image_url.startswith("https://"):
        return False
    try:
        res = requests.head(image_url, headers=HEADERS, timeout=8, allow_redirects=True)
        if res.status_code == 405:
            res = requests.get(image_url, headers=HEADERS, timeout=8, stream=True)
        if res.status_code != 200:
            return False
        content_type = res.headers.get("Content-Type", "").lower()
        return content_type.startswith("image/")
    except requests.RequestException:
        return False


def _score_relevance(title: str, summary: str, keywords: list[str]) -> int:
    haystack = f"{title} {summary}".lower()
    score = 0
    for kw in keywords:
        k = kw.lower().strip()
        if not k:
            continue
        if k in haystack:
            score += 3 if k in title.lower() else 1
    return score


def _fetch_wp_rest_posts(url: str, name: str = "Feed", params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        res = requests.get(url, params=params or {"per_page": 10}, headers=HEADERS, timeout=12)
        res.raise_for_status()
        for post in res.json():
            if not isinstance(post, dict):
                continue
            title = _clean_html((post.get("title") or {}).get("rendered", ""))
            summary = _clean_html((post.get("excerpt") or {}).get("rendered", ""))
            link = (post.get("link") or "").strip()
            img_url = (post.get("jetpack_featured_media_url") or "").strip()
            if not img_url:
                media = (post.get("_embedded") or {}).get("wp:featuredmedia") or []
                if media and isinstance(media, list) and isinstance(media[0], dict):
                    img_url = (media[0].get("source_url") or "").strip()
            if img_url and "?" in img_url:
                img_url = img_url.split("?")[0]
            if title and link:
                items.append({
                    "title": title,
                    "summary": summary[:320],
                    "url": link,
                    "image_url": img_url,
                    "published_at": post.get("date", ""),
                    "source": name,
                })
    except Exception as exc:
        logger.warning("Failed to fetch WP REST feed '%s': %s", name, exc)
    return items


def _fetch_rss_posts(url: str, name: str = "RSS", max_items: int = 12) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    media_ns = "{http://search.yahoo.com/mrss/}"
    try:
        res = requests.get(url, headers=HEADERS, timeout=12)
        res.raise_for_status()
        root = ET.fromstring(res.text)
        for item in root.findall("./channel/item")[:max_items]:
            title = _clean_html(item.findtext("title") or "")
            summary = _clean_html(item.findtext("description") or "")
            link = (item.findtext("link") or "").strip()
            img_url = ""
            enclosure = item.find("enclosure")
            if enclosure is not None and (enclosure.attrib.get("type", "").startswith("image/")):
                img_url = (enclosure.attrib.get("url") or "").strip()
            if not img_url:
                media_content = item.find(f"{media_ns}content")
                if media_content is not None:
                    img_url = (media_content.attrib.get("url") or "").strip()
            if not img_url:
                media_thumb = item.find(f"{media_ns}thumbnail")
                if media_thumb is not None:
                    img_url = (media_thumb.attrib.get("url") or "").strip()
            if title and link:
                items.append({
                    "title": title,
                    "summary": summary[:320],
                    "url": link,
                    "image_url": img_url,
                    "published_at": (item.findtext("pubDate") or "").strip(),
                    "source": name,
                })
    except Exception as exc:
        logger.warning("Failed to fetch RSS feed '%s': %s", name, exc)
    return items


def fetch_news_updates(
    config: dict[str, Any],
    seen_urls: set[str] | None = None,
    require_image: bool = True,
) -> list[dict[str, Any]]:
    """Fetches unseen news items strictly from feeds declared in config['news_feeds']."""
    feeds = config.get("news_feeds") or []
    if not feeds:
        return []

    seen = seen_urls or set()
    keywords = config.get("update_keywords") or config.get("trending_keywords") or []
    spam_terms = [t.lower() for t in (config.get("spam_terms") or []) if t]

    candidates: list[dict[str, Any]] = []
    for feed in feeds:
        if not isinstance(feed, dict) or not feed.get("url"):
            continue
        ftype = str(feed.get("type") or "rss").lower()
        name = str(feed.get("name") or "News")
        url = str(feed["url"])
        if ftype == "wp_rest":
            candidates.extend(_fetch_wp_rest_posts(url, name=name, params=feed.get("params")))
            for sq in (feed.get("search_queries") or []):
                q_params = {
                    "search": sq,
                    "orderby": "date",
                    "order": "desc",
                    "per_page": 3,
                    "_fields": "id,date,title,link,jetpack_featured_media_url,excerpt",
                }
                candidates.extend(_fetch_wp_rest_posts(url, name=name, params=q_params))
        else:
            candidates.extend(_fetch_rss_posts(url, name=name))

    unique: list[dict[str, Any]] = []
    seen_batch: set[str] = set()
    for item in candidates:
        url = item.get("url")
        if not url or url in seen or url in seen_batch:
            continue
        title_low = (item.get("title") or "").lower()
        if spam_terms and any(term in title_low for term in spam_terms):
            continue
        if require_image and not item.get("image_url"):
            continue
        seen_batch.add(url)
        item["relevance_score"] = _score_relevance(item["title"], item["summary"], keywords)
        unique.append(item)

    unique.sort(key=lambda x: x["relevance_score"], reverse=True)

    verified: list[dict[str, Any]] = []
    for item in unique:
        if require_image and not _is_valid_public_image(item["image_url"]):
            continue
        verified.append(item)
        if len(verified) >= 5:
            break

    logger.info("Fetched %d verified unseen news updates.", len(verified))
    return verified


def fetch_search_trends(queries: list[str]) -> list[str]:
    if not queries:
        return []
    trends: list[str] = []
    selected = random.sample(queries, min(3, len(queries)))
    for q in selected:
        try:
            url = f"https://suggestqueries.google.com/complete/search?client=chrome&q={urllib.parse.quote(q)}"
            res = requests.get(url, headers=HEADERS, timeout=5)
            data = json.loads(res.text)
            if len(data) > 1 and isinstance(data[1], list):
                trends.extend(
                    item for item in data[1]
                    if isinstance(item, str) and not item.startswith("http") and len(item) > 3
                )
        except Exception as exc:
            logger.warning("Autocomplete trend lookup failed for '%s': %s", q, exc)
    return list(dict.fromkeys(trends))[:12]


def fetch_google_trends(geos: list[str] | tuple[str, ...] = ("US",)) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    ht_ns = "{https://trends.google.com/trending/rss}"
    for geo in geos:
        try:
            url = f"https://trends.google.com/trending/rss?geo={geo}"
            res = requests.get(url, headers=HEADERS, timeout=10)
            if not res.ok:
                continue
            root = ET.fromstring(res.text)
            for item in root.findall("./channel/item")[:10]:
                title = (item.findtext("title") or "").strip()
                pic = (item.findtext(f"{ht_ns}picture") or "").strip()
                if title:
                    items.append({"title": title, "image_url": pic, "geo": geo})
        except Exception as exc:
            logger.warning("Google Trends RSS failed (%s): %s", geo, exc)
    return items


def find_topic_image(
    query: str,
    config: dict[str, Any] | None = None,
    seen_images: set[str] | None = None,
) -> str | None:
    """Finds a fresh public HTTPS image using configured WP search feeds + Wikipedia fallback."""
    if not query:
        return None
    seen = seen_images or set()
    candidates: list[str] = []

    for feed_url in ((config or {}).get("image_search_feeds") or []):
        posts = _fetch_wp_rest_posts(
            feed_url,
            name="ImageSearch",
            params={
                "search": query,
                "orderby": "date",
                "order": "desc",
                "per_page": 10,
                "_fields": "id,date,title,link,jetpack_featured_media_url,excerpt",
            },
        )
        for post in posts:
            img = post.get("image_url")
            if img and img not in seen:
                candidates.append(img)

    try:
        res = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": query,
                "gsrlimit": 6,
                "prop": "pageimages",
                "piprop": "thumbnail",
                "pithumbsize": 1000,
                "format": "json",
            },
            headers=HEADERS,
            timeout=10,
        )
        if res.ok:
            pages = (res.json().get("query") or {}).get("pages") or {}
            for page in pages.values():
                src = (page.get("thumbnail") or {}).get("source", "")
                if src and src not in seen:
                    candidates.append(src)
    except Exception as exc:
        logger.warning("Wikipedia image lookup failed for '%s': %s", query, exc)

    random.shuffle(candidates)
    for img in candidates:
        if _is_valid_public_image(img):
            return img
    return None


def get_trending_research(config: dict[str, Any]) -> dict[str, Any]:
    """Combines configured keyword autocomplete, Google Trends RSS, and feed headlines."""
    keywords = config.get("trending_keywords") or []
    search_trends = fetch_search_trends(keywords) if keywords else []

    gtrends: list[dict[str, str]] = []
    if config.get("use_google_trends", True):
        geos = config.get("google_trends_geos") or ["US"]
        gtrends = fetch_google_trends(geos)

    lines: list[str] = []
    if gtrends:
        lines.append("Google Trends today: " + ", ".join(g["title"] for g in gtrends[:6]))
    if search_trends:
        lines.append("Trending searches in niche: " + ", ".join(search_trends[:6]))

    return {
        "google_trends": gtrends,
        "search_trends": search_trends,
        "prompt_summary": "\n".join(lines),
    }
