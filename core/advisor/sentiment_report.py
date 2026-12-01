"""Pure sentiment-analysis helpers ported to the reporting layer (P0-13, FIX-A9).

Ported from the legacy news agent with semantic identity preserved:

* ``sanitize_json_response`` / ``parse_ai_result`` / ``neutral_result``
  <- ``agents/news_sentiment/analyzer.py:181-198 / 249-299 / 302-310``;
* ``build_news_fingerprint`` <- ``analyzer.py:313-329`` (the local hashlib
  import became module-level — pure helpers, no behavior change);
* ``calculate_credibility_score`` <-
  ``agents/news_sentiment/credibility.py:43-87`` with ONE deliberate
  deviation: the clock is injected (constitution C6 — no hidden clock
  reads in the core stack); the legacy function read ``datetime.now()``
  internally.

Deliberately NOT ported (documented in the session report): the legacy
``ai_cache`` reads/writes (the "don't cache when confidence <= 50"
selective-caching bias is the defect FIX-A9 removes) and the Gemma call
itself — the advisor layer records what the AI said, it does not produce
signals (R7). The collectors (network I/O) stay with the legacy teardown.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

# Credibility scoring constants — ported verbatim from the legacy
# credibility.py (reporting-layer heuristics, not decision-path constants:
# no code outside the advisor layer reads them).
TIER_BASE_SCORES: dict[int, tuple[Decimal, Decimal]] = {
    1: (Decimal("90"), Decimal("100")),  # Reuters, FT
    2: (Decimal("70"), Decimal("85")),  # CoinDesk, CoinTelegraph, Binance
    3: (Decimal("50"), Decimal("65")),  # Yahoo Finance, etc.
}

RECENCY_BONUS_1H = Decimal("10")  # Within 1 hour
RECENCY_BONUS_6H = Decimal("5")  # Within 6 hours
RECENCY_BONUS_24H = Decimal("2")  # Within 24 hours

SYMBOL_IN_TITLE_BONUS = Decimal("5")

MAX_CREDIBILITY = Decimal("100")
MIN_CREDIBILITY = Decimal("0")


def sanitize_json_response(text: str) -> str:
    """Extract the JSON block from an AI response (legacy :181-198)."""
    code_block = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    if code_block:
        return code_block.group(1).strip()
    bare = re.search(r"\{[\s\S]*\}", text)
    if bare:
        return bare.group(0).strip()
    return text.strip()


def parse_ai_result(ai_text: str) -> dict[str, Any]:
    """Parse the AI JSON response into a validated dict (legacy :249-299).

    Missing/invalid pieces fall back to conservative defaults — the same
    defaults the legacy parser applied. Never raises on malformed input.
    """
    json_str = sanitize_json_response(ai_text)
    if not json_str:
        return {}

    try:
        result = json.loads(json_str)
    except json.JSONDecodeError:
        return {}

    valid_sentiments = {"very_bullish", "bullish", "neutral", "bearish", "very_bearish"}
    sentiment = result.get("sentiment", "neutral")
    if sentiment not in valid_sentiments:
        sentiment = "neutral"

    sentiment_score = result.get("sentiment_score", 0)
    try:
        sentiment_score = max(-100, min(100, float(sentiment_score)))
    except (TypeError, ValueError):
        sentiment_score = 0.0

    confidence = result.get("confidence", 0)
    try:
        confidence = max(0, min(100, float(confidence)))
    except (TypeError, ValueError):
        confidence = 0.0

    key_events = result.get("key_events", [])
    if not isinstance(key_events, list):
        key_events = []

    summary = result.get("summary", "")
    if not isinstance(summary, str):
        summary = ""

    return {
        "sentiment": sentiment,
        "sentiment_score": sentiment_score,
        "confidence": confidence,
        "key_events": key_events,
        "summary": summary,
    }


def neutral_result(summary: str) -> dict[str, Any]:
    """Conservative neutral fallback payload (legacy :302-310)."""
    return {
        "sentiment": "neutral",
        "sentiment_score": 0.0,
        "confidence": 0.0,
        "key_events": [],
        "summary": summary,
    }


def build_news_fingerprint(news_items: list[Any]) -> str:
    """Stable fingerprint of a headline set (legacy :313-329).

    Derived from each item's url/title/publish time, order-insensitive
    (parts are sorted before hashing), so callers can detect when the
    headline set changed between runs.
    """
    parts: list[str] = []
    for item in news_items:
        url = getattr(item, "url", "") or ""
        title = getattr(item, "title", "") or ""
        published = str(getattr(item, "published_at", "") or "")
        parts.append(f"{url}|{title}|{published}")
    parts.sort()
    raw = "\n".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def calculate_credibility_score(
    news_item: Any, primary_symbol: str = "", *, now: datetime
) -> Decimal:
    """Composite credibility score 0-100 (legacy :43-87, clock injected).

    ``now`` must be timezone-aware (the legacy subtracted
    ``datetime.now(tz=UTC)`` from the item's aware ``published_at``);
    passing a naive ``now`` raises naturally on the subtraction.
    """
    tier = news_item.source_tier
    base_min, base_max = TIER_BASE_SCORES.get(tier, (Decimal("50"), Decimal("65")))

    # Base score: deterministic hash-like value from title length + source tier
    # to spread scores within the tier range deterministically
    title_hash = sum(ord(c) for c in (news_item.title or "")) % 100
    spread = base_max - base_min
    base_score = base_min + (spread * Decimal(title_hash) / Decimal("100"))

    recency_bonus = Decimal("0")
    published_at = news_item.published_at
    if published_at:
        age = now - published_at
        if age <= timedelta(hours=1):
            recency_bonus = RECENCY_BONUS_1H
        elif age <= timedelta(hours=6):
            recency_bonus = RECENCY_BONUS_6H
        elif age <= timedelta(hours=24):
            recency_bonus = RECENCY_BONUS_24H

    symbol_bonus = Decimal("0")
    if primary_symbol and news_item.title:
        search_term = primary_symbol.upper().replace("USDT", "")
        if search_term and search_term in news_item.title.upper():
            symbol_bonus = SYMBOL_IN_TITLE_BONUS

    composite = base_score + recency_bonus + symbol_bonus
    composite = max(MIN_CREDIBILITY, min(MAX_CREDIBILITY, composite))

    return composite.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


__all__ = [
    "MAX_CREDIBILITY",
    "MIN_CREDIBILITY",
    "RECENCY_BONUS_1H",
    "RECENCY_BONUS_6H",
    "RECENCY_BONUS_24H",
    "SYMBOL_IN_TITLE_BONUS",
    "TIER_BASE_SCORES",
    "UTC",
    "build_news_fingerprint",
    "calculate_credibility_score",
    "neutral_result",
    "parse_ai_result",
    "sanitize_json_response",
]
