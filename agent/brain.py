"""
agent/brain.py
AI reasoning engine powered by the official google-genai SDK.
Generates authentic, short, punchy, high-engagement Threads posts incorporating
live search trends & gaming headlines, gaming update reactions, and smart peer replies.
"""
import logging
import os
import random
import re
from google import genai
from google.genai import types

from agent.trending import get_trending_research

logger = logging.getLogger(__name__)

STYLE_DESCRIPTIONS = {
    "VIRAL_QUESTION": (
        "Ask a super short, fun, interactive question that invites fans to share their pick or story "
        "(e.g. 'drop your rank and main agent...', 'which MCU villain actually had a point?')."
    ),
    "HOT_TAKE": (
        "Share a witty, playful, relatable 1-line take about gaming, anime, or movies that sparks friendly debate without sounding toxic or like rage-bait."
    ),
    "RELATABLE_MOMENT": (
        "A hilarious, painful, or relatable 1-2 line observation about competitive gaming, anime, or movie hype that everyone relates to."
    ),
    "UNPOPULAR_OPINION": (
        "A fun, lighthearted 'unpopular opinion:' take on a game, character, or movie that sparks friendly discussion without insulting fans."
    ),
}

INCOMPLETE_TRAILERS = {
    "and", "or", "but", "with", "the", "a", "an", "zero", "my", "to", "in", "of", "for", "on", "at", "if", "then"
}


def _clean_generated_text(text: str) -> str:
    """Strips surrounding quotes, AI preambles, and unwanted whitespace from generated text."""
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
    """Validates that a post is complete, punchy (not an essay), and doesn't trail off."""
    if len(text) < 30 or len(text) > max_len:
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
    """Builds GenerateContentConfig, omitting thinking_budget for models that reject it."""
    kwargs = {"temperature": temperature, "max_output_tokens": max_output_tokens}
    if "3.5" not in model_name:
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
    return types.GenerateContentConfig(**kwargs)


def _run_post_generation(prompt: str, config: dict, label: str, max_len: int = 220) -> str:
    """Shared Gemini generation + validation loop for Threads posts."""
    client = _get_genai_client()
    primary_model = config.get("gemini_model", "gemini-3.1-flash-lite")

    models_to_try = [primary_model]
    for fallback in ["gemini-3.1-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash-lite"]:
        if fallback not in models_to_try:
            models_to_try.append(fallback)

    last_text = ""
    for model_name in models_to_try:
        for attempt in range(2):
            try:
                logger.info("Generating %s with model %s (attempt %d)...", label, model_name, attempt + 1)
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=_build_gen_config(model_name, temperature=0.9, max_output_tokens=160),
                )

                raw_text = response.text or ""
                cleaned = _clean_generated_text(raw_text)

                if _is_valid_complete_post(cleaned, max_len=max_len):
                    logger.info("Generated high-quality %s (%d chars): %s", label, len(cleaned), cleaned)
                    return cleaned

                last_text = cleaned
                logger.warning("Post candidate did not meet length/completeness checks (%d chars): '%s'.", len(cleaned), cleaned)
            except Exception as e:
                logger.warning("Model %s attempt %d encountered error: %s", model_name, attempt + 1, e)

    if last_text and 30 <= len(last_text) <= max_len + 40:
        logger.info("Fallback: using last generated candidate.")
        return last_text

    raise RuntimeError(f"Failed to generate valid {label} across all available Gemini models.")


def generate_post(config: dict, insights_context: str = "", forced_topic: str = "") -> str:
    """
    Generates a genuine, short, punchy Threads post (1-2 lines) informed by live
    gaming/anime trend research.
    """
    niche = config.get("niche", "Competitive Gaming, Valorant, and Dark Psychological Anime")
    persona = config.get("persona", "A witty 20-something competitive gamer and anime enthusiast.")
    custom_instructions = config.get("custom_instructions", "Keep it short (1-2 lines), witty, and highly engaging with 1-2 emojis.")
    post_styles = config.get("post_styles", ["VIRAL_QUESTION", "HOT_TAKE", "RELATABLE_MOMENT", "UNPOPULAR_OPINION"])

    selected_style = random.choice(post_styles) if post_styles else "HOT_TAKE"
    style_desc = STYLE_DESCRIPTIONS.get(
        selected_style,
        "Share a short, punchy thought that sparks instant engagement."
    )

    research_data = get_trending_research(config)
    trending_context = ""
    if forced_topic:
        trending_context += f"\nMANDATORY HOT TOPIC FOR THIS POST: {forced_topic}\n"
    if research_data.get("prompt_summary"):
        trending_context += f"""
LIVE RESEARCH & CURRENT TRENDING TOPICS TODAY:
{research_data['prompt_summary']}
* Tip: Riff on the hot topic above for maximum reach and replies.
"""

    prompt = f"""You are posting a quick, authentic thought on Meta Threads from your phone.

Account Persona:
{persona}

Niche:
{niche}
{trending_context}
{f"PERFORMANCE INSIGHTS:{chr(10)}{insights_context}{chr(10)}" if insights_context else ""}
Post Style:
[{selected_style}] {style_desc}

User Guidelines:
{custom_instructions}

Style Reference Examples (Match this brevity, completeness, and vibe):
- "drop your rank and your main agent. i'll tell you your biggest red flag 💀"
- "the urge to queue one more ranked game after losing 3 in a row is an actual mental illness 😭"
- "unpopular opinion: phantom spray feels 10x more satisfying than a vandal one-tap 🔥"
- "tell me your favorite anime villain without saying their name, let's see if anyone guesses 🖤"
- "nothing humbles you faster than getting one-tapped by a player named 'i miss her' 💀"
- "name one anime death that permanently altered your brain chemistry 😭"
- "playing competitive games until 3am just to end up on the exact same RR as yesterday 💀"
- "Thorfinn realizing he has no enemies is still peak fiction 🖤"

Strict Generation Rules:
1. STRICT LENGTH: 1 to 2 lines maximum (between 40 and 150 characters total).
2. NO LONG PARAGRAPHS OR ESSAYS. Keep it punchy, conversational, and direct.
3. Include 1 or 2 natural, expressive emojis (e.g. 💀, 😭, 🖤, 🔥).
4. NO hashtag stuffing. Max 1 subtle hashtag at the end or none at all.
5. MUST BE A 100% COMPLETE, FINISHED THOUGHT. Never cut off or trail off mid-sentence.
6. Output ONLY the raw post text. No preamble, no quotes around the text.
"""
    return _run_post_generation(prompt, config, f"post ({selected_style})", max_len=170)


def generate_gaming_update_post(config: dict, update_item: dict, insights_context: str = "") -> str:
    """
    Generates a sharp, punchy Threads caption reacting to a live gaming update
    to pair with its attached image.
    """
    persona = config.get("persona", "A witty 20-something competitive gamer and anime enthusiast.")
    custom_instructions = config.get("custom_instructions", "Keep it short, witty, and engaging with 1-2 emojis.")
    title = update_item.get("title", "")
    summary = update_item.get("summary", "")
    source = update_item.get("source", "Gaming News")

    prompt = f"""You are posting a real-time gaming update with an attached image on Meta Threads.

Account Persona:
{persona}

User Guidelines:
{custom_instructions}
{f"{chr(10)}PERFORMANCE INSIGHTS:{chr(10)}{insights_context}{chr(10)}" if insights_context else ""}
Gaming Update ({source}):
- Headline: {title}
- Summary: {summary}

Task:
Write a punchy 1-2 sentence casual Threads caption reacting to this news (an image is attached automatically).
Rules:
1. Summarize the core update cleanly in a real gamer's voice + end with a sharp question or debate hook that makes people reply.
2. Under 220 characters total. Keep it punchy, natural, lowercase-friendly, and non-robotic.
3. Do NOT include any URLs, "link in bio", or "read more".
4. Do NOT start with "Breaking:" or "News alert:".
5. Include 1 or 2 natural emojis (e.g. 💀, 😭, 🔥, 👀). Max 1 hashtag or none.
6. MUST BE A 100% COMPLETE, FINISHED THOUGHT. Output ONLY the raw caption text.
"""
    return _run_post_generation(prompt, config, "gaming update post", max_len=260)


def generate_reply(post_text: str, author: str, comment_text: str, config: dict) -> str | None:
    """
    Evaluates incoming comments using persona and custom_instructions.
    Returns None if the comment is spam/crypto/self-promo (SKIP),
    otherwise drafts a casual 1-sentence peer-to-peer reply with emojis.
    """
    client = _get_genai_client()
    primary_model = config.get("gemini_model", "gemini-3.5-flash-lite")
    persona = config.get("persona", "A witty 20-something competitive gamer and anime enthusiast.")
    custom_instructions = config.get("custom_instructions", "Keep it short, witty, and engaging with 1-2 emojis.")

    prompt = f"""You are managing replies on your Meta Threads account.

Persona:
{persona}

Custom Instructions:
{custom_instructions}

Context:
- Your Post: "{post_text}"
- User @{author} commented: "{comment_text}"

Decision Task:
1. SPAM / HATE / TROLL / SELF-PROMO FILTER:
   If the comment is spam, crypto/trading solicitation, bot follow-bait, adult promo,
   hateful/toxic, insulting, mocking, or baiting an argument, output ONLY: SKIP

2. CASUAL PEER REPLY:
   If it is a genuine, friendly, or funny human comment:
   - Draft a natural, chill, friendly 1-sentence peer-to-peer reply with 1 tasteful emoji (e.g. 💀, 🖤, 😭, 🔥).
   - STRICT CONSTRAINT: Maximum 15 words total.
   - Do NOT include @mentions or greetings like "Hey @{author}".
   - Do NOT wrap in quotes.
   - Output ONLY the reply sentence.
"""

    models_to_try = [primary_model]
    for fallback in ["gemini-3.1-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash-lite"]:
        if fallback not in models_to_try:
            models_to_try.append(fallback)

    for model_name in models_to_try:
        for attempt in range(2):
            try:
                logger.info("Evaluating comment by @%s (model: %s, attempt %d)...", author, model_name, attempt + 1)
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=_build_gen_config(model_name, temperature=0.8, max_output_tokens=60),
                )

                raw_text = (response.text or "").strip()
                cleaned = _clean_generated_text(raw_text)

                if cleaned.upper() == "SKIP" or cleaned.upper().startswith("SKIP"):
                    logger.info("Comment by @%s flagged as SKIP (spam/irrelevant/promo).", author)
                    return ""

                words = cleaned.split()
                if len(words) > 15:
                    cleaned = " ".join(words[:15])

                logger.info("Generated reply to @%s: %s", author, cleaned)
                return cleaned

            except Exception as e:
                logger.warning("Error evaluating reply with model %s (attempt %d): %s", model_name, attempt + 1, e)

    logger.error("Failed to evaluate reply after retries; leaving comment unprocessed for next scan.")
    return None
