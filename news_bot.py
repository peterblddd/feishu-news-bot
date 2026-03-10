#!/usr/bin/env python3
"""
Feishu Hourly News Bot
Fetches top crypto news from 6551.io and posts a summary to a Feishu webhook every hour.

Usage:
    python3 news_bot.py                      # run once
    python3 news_bot.py --loop               # run every hour (blocking)

Environment variables (or edit the constants below):
    OPENNEWS_TOKEN          - 6551.io JWT token
    FEISHU_WEBHOOK_URL      - Feishu group bot webhook URL
"""

import asyncio
import argparse
import os
import json
import re
import httpx
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher

CST = timezone(timedelta(hours=8))  # UTC+8

# ─── Config ───────────────────────────────────────────────────────────────────
OPENNEWS_TOKEN = os.environ.get(
    "OPENNEWS_TOKEN",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ1c2VyIjoiM2RldnZwV3plS3Y4RzFOZWNXNE1tVHhTNFV1dVdDWTM0bVRRS0RKWDJQSnoiLCJub25jZSI6ImJlOGVjM2RkLTY5Y2QtNGY4My05NjllLTYzZGE1MzJiOWY4MCIsImlhdCI6MTc3MzAzMDUxNSwianRpIjoiNzY2MzA5MWUtNWM2My00YzY2LTk4OTQtNjQwOTBmNDBhZTg2In0.8SH23xCQqlPSuwhqXlg4IHS3QulEjP1qzLubVeMcRw8",
)
API_BASE = "https://ai.6551.io"

# Feishu custom bot webhook — set this to your group bot URL!
# Get it from: Feishu group → Settings → Bots → Add custom bot → copy webhook URL
FEISHU_WEBHOOK_URL = os.environ.get("FEISHU_WEBHOOK_URL", "")

# How many top articles to include per digest
TOP_N = 8
MIN_SCORE = 80          # AI score threshold
INTERVAL_SECONDS = 3600  # 1 hour
SIMILARITY_THRESHOLD = 0.45  # 45% similarity = same story


# ─── News fetching ─────────────────────────────────────────────────────────────

def _get_fingerprint(art: dict) -> str:
    """Build a combined text fingerprint from zh summary + en summary + raw text headline."""
    ai = art.get("aiRating") or {}
    zh = ai.get("summary") or ""
    en = ai.get("enSummary") or ""
    raw_headline = (art.get("text") or "").split("\n")[0][:100]
    # Combine all, lowercase, strip punctuation/whitespace for better matching
    combined = f"{zh} {en} {raw_headline}".lower()
    combined = re.sub(r'[^\w\s]', '', combined)  # strip punctuation
    return " ".join(combined.split())  # normalize whitespace


def _is_similar(fp1: str, fp2: str) -> bool:
    """Check if two fingerprints are similar enough to be the same story."""
    return SequenceMatcher(None, fp1, fp2).ratio() >= SIMILARITY_THRESHOLD


def deduplicate_news(articles: list[dict]) -> list[dict]:
    """
    Deduplicate articles using:
    1. Exact link match.
    2. Fuzzy similarity on combined zh+en summaries (SequenceMatcher ≥ 45%).
    Keeps the version with the longest raw text in each duplicate group.
    """
    groups: list[dict] = []          # each entry: {"fp": str, "art": dict, "links": set}

    for art in articles:
        fp = _get_fingerprint(art)
        link = art.get("link") or ""
        text_len = len(art.get("text") or "")

        matched_idx = None

        # 1) Check exact link match
        for i, g in enumerate(groups):
            if link and link in g["links"]:
                matched_idx = i
                break

        # 2) If no link match, check fuzzy similarity
        if matched_idx is None:
            for i, g in enumerate(groups):
                if _is_similar(fp, g["fp"]):
                    matched_idx = i
                    break

        if matched_idx is not None:
            # Duplicate found — keep the longer/more detailed version
            g = groups[matched_idx]
            if link:
                g["links"].add(link)
            if text_len > len(g["art"].get("text") or ""):
                g["art"] = art
                g["fp"] = fp  # update fingerprint to the better one
        else:
            # New unique story
            groups.append({"fp": fp, "art": art, "links": {link} if link else set()})

    return [g["art"] for g in groups]


async def fetch_top_news(limit: int = 150, min_score: int = MIN_SCORE) -> list[dict]:
    """Fetch news with retry (up to 3 attempts, exponential backoff) and deduplication."""
    data = []
    # Fetch more than we need to have room for deduplication
    fetch_limit = limit if limit > 50 else 50
    for attempt in range(1, 4):
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    f"{API_BASE}/open/news_search",
                    headers={"Authorization": f"Bearer {OPENNEWS_TOKEN}", "Content-Type": "application/json"},
                    json={"limit": fetch_limit, "page": 1},
                )
            if resp.status_code >= 500:
                raise httpx.HTTPStatusError(f"{resp.status_code}", request=resp.request, response=resp)
            resp.raise_for_status()
            data = resp.json().get("data", [])
            break
        except (httpx.HTTPStatusError, httpx.TransportError) as e:
            wait = 2 ** attempt
            print(f"[{datetime.now(CST).isoformat()}] Attempt {attempt} failed: {e}. Retrying in {wait}s…")
            if attempt == 3:
                print(f"[{datetime.now(CST).isoformat()}] All retries exhausted, skipping this run.")
                return []
            await asyncio.sleep(wait)

    # Filter by score
    scored = [
        item for item in data
        if (item.get("aiRating") or {}).get("score", 0) >= min_score
        and (item.get("aiRating") or {}).get("status") == "done"
        and item.get("text")
    ]

    # Deduplicate
    deduped = deduplicate_news(scored)

    # Sort by score and take TOP_N
    deduped.sort(key=lambda x: (x.get("aiRating") or {}).get("score", 0), reverse=True)
    return deduped[:TOP_N]


# ─── Feishu message builder ────────────────────────────────────────────────────

def get_raw_excerpt(text: str, max_chars: int = 200) -> str:
    """直接截取原文前 N 字符作为数据行，保证每条都有内容。"""
    t = " ".join(text.split())  # collapse whitespace/newlines
    return t[:max_chars] + ("…" if len(t) > max_chars else "")


def build_feishu_message(articles: list[dict]) -> dict:
    """Build a Feishu rich-text card message."""
    now = datetime.now(CST).strftime("%Y-%m-%d %H:%M CST")

    if not articles:
        return {
            "msg_type": "text",
            "content": {"text": f"📰 每小时重要新闻 ({now})\n\n暂无高评分新闻，稍后再试。"},
        }

    elements = []

    for i, art in enumerate(articles, 1):
        ai         = art.get("aiRating") or {}
        zh_summary = ai.get("summary") or ""
        en_summary = ai.get("enSummary") or ""
        headline   = zh_summary or en_summary or (art.get("text") or "").split("\n")[0][:120]
        link       = art.get("link") or ""
        signal     = ai.get("signal", "neutral")
        source     = art.get("source") or art.get("newsType") or ""
        raw_text   = art.get("text") or ""
        data_line  = get_raw_excerpt(raw_text)

        signal_emoji = {"long": "🟢", "short": "🔴", "neutral": "⚪"}.get(signal, "⚪")

        # Line 1: signal + headline (linked)
        title_md = f"{signal_emoji} **[{headline}]({link})**" if link else f"{signal_emoji} **{headline}**"

        # Line 2: data detail + source (small, at end)
        data_md = f"📊 {data_line}　_— {source}_" if data_line else f"_— {source}_"

        content = f"{title_md}\n{data_md}"

        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": content}})
        elements.append({"tag": "hr"})

    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": "📰 每小时重要新闻摘要"},
            "subtitle": {"tag": "plain_text", "content": now},
            "template": "blue",
        },
        "elements": elements,
    }

    return {"msg_type": "interactive", "card": card}


# ─── Send to Feishu ────────────────────────────────────────────────────────────

async def send_to_feishu(articles: list[dict]) -> bool:
    if not FEISHU_WEBHOOK_URL:
        # Fallback: print to stdout if no webhook configured
        print(f"\n=== NEWS DIGEST {datetime.now().isoformat()} ===")
        for i, art in enumerate(articles, 1):
            ai = art.get("aiRating") or {}
            title = ai.get("summary") or ai.get("enSummary") or (art.get("text") or "").split("\n")[0][:100]
            score = ai.get("score", 0)
            link  = art.get("link") or ""
            print(f"{i}. [{score}] {title[:100]}")
            if link:
                print(f"   {link}")
        return True

    payload = build_feishu_message(articles)
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(FEISHU_WEBHOOK_URL, json=payload)
        data = resp.json()
        if data.get("code") == 0 or data.get("StatusCode") == 0:
            print(f"[{datetime.now(CST).isoformat()}] ✅ Feishu message sent, {len(articles)} articles")
            return True
        else:
            print(f"[{datetime.now(CST).isoformat()}] ❌ Feishu error: {data}")
            return False


# ─── Main loop ────────────────────────────────────────────────────────────────

async def run_once():
    print(f"[{datetime.now(CST).isoformat()}] Fetching news…")
    articles = await fetch_top_news()
    print(f"[{datetime.now(CST).isoformat()}] Got {len(articles)} top articles")
    await send_to_feishu(articles)


async def main():
    parser = argparse.ArgumentParser(description="Feishu hourly news bot")
    parser.add_argument("--loop", action="store_true", help="Run every hour (blocking)")
    args = parser.parse_args()

    if args.loop:
        print(f"Starting hourly news bot (interval={INTERVAL_SECONDS}s)…")
        while True:
            try:
                await run_once()
            except Exception as e:
                print(f"[{datetime.now(CST).isoformat()}] ERROR: {e}")
            print(f"Sleeping {INTERVAL_SECONDS}s…")
            await asyncio.sleep(INTERVAL_SECONDS)
    else:
        await run_once()


if __name__ == "__main__":
    asyncio.run(main())
