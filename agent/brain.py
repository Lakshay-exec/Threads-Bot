"""
agent/brain.py
100% generic Gemini reasoning engine for Meta Threads.
All niche voice, examples, instructions, and styles are loaded dynamically from config.
"""
from __future__ import annotations

import logging
import os
import random
import re
from typing import Any

from google import genai
from google.genai import types

from agent.trending import get_trending_research

logger = logging.getLogger(__name__)

STYLE_DESCRIPTIONS = {
    "VIRAL_QUESTION": (
        "Ask a super short, fun, interactive question that invites followers to share their pick or story."
    ),
    "HOT_TAKE": (
        "Share a witty, sharp 1-line take relevant to the niche that sparks friendly debate without sounding toxic."
    ),
    "RELATABLE_MOMENT": (
        "Share a relatable 1-2 line observation that the target audience immediately nods along with."
    ),
    "UNPOPULAR_OPINION": (
        "Share a lighthearted 'unpopular opinion:' take that sparks friendly discussion."
    ),
}

INCOMPLETE_TRAILERS = {
    "and", "or", "but", "with", "the", "a", "an", "my", "to", "in", "of", "for", "on", "at", "if", "then",
}


def _clean_generated_text(text: str) -> str:
    text = text.strip()
    text = re.sub(
        r"^(?:(?:Draft|Post|Threads Post|Here is(?: a| the)? post|Status update)[\s:*_*-]*)+",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()
    if (text.startswith('"') and text.endswith('"')) or (text.startswith("'") and text.endswith("'")):
        text = text[1:-1].strip()
    if text.startswith("> "):
        text = text[2:].strip()
    return text.strip()


def _is_valid_complete_post(text: str, max_len: int = 220) -> bool:
    if len(text) < 25 or len(text) > max_len:
        return False
    words = text.split()
    if len(words) < 5:
        return False
    last_word = words[-1].lower().strip(".,!?:;\"'()#")
    if last_word in INCOMPLETE_TRAILERS:
        return False
    return True


def _get_genai_client() -> genai.Client:
    return genai.Client(
        api_key=os.environ["GEMINI_API_KEY"],
        http_options=types.HttpOptions(api_version="v1beta", timeout=25000),
    )


def _build_gen_config(model_name: str, temperature: float, max_output_tokens: int) -> types.GenerateContentConfig:
    kwargs: dict[str, Any] = {"temperature": temperature, "max_output_tokens": max_output_tokens}
    if "3.5" not in model_name:
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
    return types.GenerateContentConfig(**kwargs)


def _models_to_try(config: dict[str, Any]) -> list[str]:
    primary = config.get("gemini_model") or os.environ.get("GEMINI_MODEL") or "gemini-3.1-flash-lite"
    chain = [primary]
    for fb in ("gemini-3.1-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash-lite"):
        if fb not in chain:
            chain.append(fb)
    return chain


def _run_post_generation(prompt: str, config: dict[str, Any], label: str, max_len: int = 220) -> str:
    client = _get_genai_client()
    last_text = ""
    for model_name in _models_to_try(config):
        for attempt in range(2):
            try:
                logger.info("Generating %s with model %s (attempt %d)...", label, model_name, attempt + 1)
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=_build_gen_config(model_name, temperature=0.9, max_output_tokens=160),
                )
                cleaned = _clean_generated_text(response.text or "")
                if _is_valid_complete_post(cleaned, max_len=max_len):
                    return cleaned
                last_text = cleaned
            except Exception as exc:
                logger.warning("Model %s attempt %d error: %s", model_name, attempt + 1, exc)

    if last_text and 25 <= len(last_text) <= max_len + 40:
        return last_text
    raise RuntimeError(f"Failed to generate valid {label} across configured Gemini models.")


def generate_post(config: dict[str, Any], insights_context: str = "", forced_topic: str = "") -> str:
    niche = config.get("niche", "General Creator")
    persona = config.get("persona", "An authentic, concise creator.")
    custom_instructions = config.get("custom_instructions", "Keep posts short (1-2 lines), natural, and engaging.")
    post_styles = config.get("post_styles") or list(STYLE_DESCRIPTIONS.keys())
    examples = config.get("style_examples") or []

    selected_style = random.choice(post_styles)
    style_desc = STYLE_DESCRIPTIONS.get(
        selected_style,
        "Share a short, punchy thought that sparks instant engagement.",
    )

    research_data = get_trending_research(config)
    trending_context = ""
    if forced_topic:
        trending_context += f"\nMANDATORY TOPIC FOR THIS POST: {forced_topic}\n"
    if research_data.get("prompt_summary"):
        trending_context += f"\nLIVE TRENDS TODAY:\n{research_data['prompt_summary']}\n"

    examples_block = ""
    if examples:
        bullets = "\n".join(f'- "{ex}"' for ex in examples[:8])
        examples_block = f"\nStyle Reference Examples (match vibe and brevity, do NOT copy):\n{bullets}\n"

    insights_block = f"\nPERFORMANCE INSIGHTS:\n{insights_context}\n" if insights_context else ""

    prompt = f"""You are posting a quick, authentic thought on Meta Threads from your phone.

Account Persona:
{persona}

Niche:
{niche}
{trending_context}{insights_block}
Post Style:
[{selected_style}] {style_desc}

User Guidelines:
{custom_instructions}
{examples_block}
Strict Generation Rules:
1. STRICT LENGTH: 1 to 2 lines maximum (between 40 and 150 characters total).
2. No long paragraphs or corporate buzzwords.
3. No hashtag stuffing (max 1 subtle hashtag or none).
4. MUST BE A 100% COMPLETE, FINISHED THOUGHT.
5. Output ONLY the raw post text. No preamble, no quotes around the text.
"""
    return _run_post_generation(prompt, config, f"post ({selected_style})", max_len=170)


def generate_update_post(config: dict[str, Any], update_item: dict[str, Any], insights_context: str = "") -> str:
    niche = config.get("niche", "General Creator")
    persona = config.get("persona", "An authentic, concise creator.")
    custom_instructions = config.get("custom_instructions", "Keep it short, natural, and engaging.")
    title = update_item.get("title", "")
    summary = update_item.get("summary", "")
    source = update_item.get("source", "News")
    insights_block = f"\nPERFORMANCE INSIGHTS:\n{insights_context}\n" if insights_context else ""

    prompt = f"""You are posting a timely update with an attached image on Meta Threads.

Niche: {niche}
Account Persona: {persona}
User Guidelines: {custom_instructions}
{insights_block}
Update ({source}):
- Headline: {title}
- Summary: {summary}

Task:
Write a punchy 1-2 sentence casual Threads caption reacting to this update (an image is attached automatically).
Rules:
1. Summarize the core update in the account's natural voice + end with a question or debate hook.
2. Under 220 characters total.
3. No URLs, "link in bio", or "read more".
4. Do NOT start with "Breaking:" or "News alert:".
5. Max 1 hashtag or none.
6. Output ONLY the raw caption text.
"""
    return _run_post_generation(prompt, config, "news update post", max_len=260)


def generate_reply(post_text: str, author: str, comment_text: str, config: dict[str, Any]) -> str | None:
    client = _get_genai_client()
    persona = config.get("persona", "An authentic, concise creator.")
    custom_instructions = config.get("custom_instructions", "Keep it short and natural.")

    prompt = f"""You are managing replies on your Meta Threads account.

Persona:
{persona}

Custom Instructions:
{custom_instructions}

Context:
- Your Post: "{post_text}"
- User @{author} commented: "{comment_text}"

Decision Task:
1. If the comment is spam, crypto/trading promo, bot follow-bait, adult promo, hateful, or troll bait, output ONLY: SKIP
2. Otherwise, draft a natural 1-sentence peer-to-peer reply:
   - Maximum 15 words total.
   - No @mentions or robotic greetings like "Hey @{author}".
   - No quotes around the reply.
   - Output ONLY the reply text.
"""
    for model_name in _models_to_try(config):
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=_build_gen_config(model_name, temperature=0.8, max_output_tokens=60),
                )
                cleaned = _clean_generated_text(response.text or "")
                if cleaned.upper() == "SKIP" or cleaned.upper().startswith("SKIP"):
                    return ""
                words = cleaned.split()
                if len(words) > 15:
                    cleaned = " ".join(words[:15])
                return cleaned
            except Exception as exc:
                logger.warning("Reply model %s attempt %d error: %s", model_name, attempt + 1, exc)
    return None
