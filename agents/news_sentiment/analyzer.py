"""Sentiment analysis orchestrator.

Main component that:
1. Calls all collectors (RSS, Binance, Yahoo Finance)
2. Scores each news item via credibility.py
3. Checks shared/ai_cache.py before calling Gemma
4. Builds a structured prompt for Gemma
5. Parses Gemma's response for sentiment, score, key_events
6. Caches result in ai_cache.py with key "sentiment:{symbol}"
7. Persists SentimentReport to Supabase
8. Returns a complete report with news_count > 0

Constraints:
- No Reddit / PRAW
- Uses shared/ai_client.py for Gemma
- Uses shared/ai_cache.py for caching
- Uses shared/supabase_client.py for persistence
- Uses shared/models.py for Pydantic models
"""

from __future__ import annotations

import asyncio
import json
import re
from contextlib import suppress
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from agents.news_sentiment.collectors.binance_news import collect_binance_news
from agents.news_sentiment.collectors.rss_feeds import collect_rss_news
from agents.news_sentiment.collectors.yahoo_finance import collect_yahoo_news
from agents.news_sentiment.credibility import calculate_credibility_score
from shared.ai_cache import cache_response, get_cached_response
from shared.ai_client import generate
from shared.logger import log
from shared.models import NewsItem, SentimentReport
from shared.supabase_client import get_supabase_client

AGENT_NAME = "news_sentiment"
CACHE_KEY_PREFIX = "sentiment"
DEFAULT_CACHE_TTL_HOURS = 1


def _persist_news_item(client: Any, item: NewsItem) -> UUID | None:
    """Persist a NewsItem into Supabase news_items table idempotently and return its UUID."""
    if item.id:
        return item.id if isinstance(item.id, UUID) else UUID(str(item.id))
    try:
        url = str(item.url or "").strip().lower()
        title = str(item.title or "").strip().lower()
        source = str(item.source or "").strip().lower()
        published_iso = item.published_at.isoformat() if item.published_at else ""
        dedupe_key = url if url else f"{source}:{title}:{published_iso}"

        row = {
            "source": item.source,
            "source_tier": item.source_tier,
            "title": item.title[:500] if item.title else "",
            "url": item.url,
            "content_summary": item.content_summary[:1000]
            if item.content_summary
            else None,
            "symbols_mentioned": item.symbols_mentioned,
            "published_at": published_iso if published_iso else None,
            "collected_at": item.collected_at.isoformat()
            if item.collected_at
            else datetime.now(tz=UTC).isoformat(),
            "relevance_score": float(item.relevance_score)
            if item.relevance_score
            else 70.0,
            "credibility_score": float(item.credibility_score)
            if item.credibility_score
            else 70.0,
            "dedupe_key": dedupe_key,
        }

        existing = (
            client.table("news_items")
            .select("id")
            .eq("dedupe_key", dedupe_key)
            .limit(1)
            .execute()
        )
        if existing.data and len(existing.data) > 0:
            uid_str = existing.data[0]["id"]
            uid = UUID(str(uid_str))
            item.id = uid
            return uid

        res = client.table("news_items").insert(row).execute()
        if res.data and len(res.data) > 0:
            uid_str = res.data[0]["id"]
            uid = UUID(str(uid_str))
            item.id = uid
            return uid
    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            f"Failed to persist NewsItem: {exc}",
            title=item.title[:80] if item.title else "",
        )
    return None


def build_enhanced_sentiment_response(
    news_items: list[Any], symbol: str
) -> dict[str, Any]:
    """Build enriched sentiment analysis response from collected news items.

    Computes source breakdown by tier, top news by credibility, and article
    count. Returns a dict that is merged into the API response only.
    """
    tier_names = {
        1: "Tier 1 (Reuters/FT)",
        2: "Tier 2 (CoinDesk)",
        3: "Tier 3 (Reddit)",
    }

    source_breakdown: dict[str, Any] = {}
    for item in news_items:
        tier = getattr(item, "source_tier", 3)
        source = getattr(item, "source", "Unknown")
        tier_label = tier_names.get(tier, "Unknown")

        if tier_label not in source_breakdown:
            source_breakdown[tier_label] = {
                "count": 0,
                "sources": set(),
                "avg_credibility": 0.0,
                "credibility_scores": [],
            }
        source_breakdown[tier_label]["count"] += 1
        source_breakdown[tier_label]["sources"].add(source)
        score = getattr(item, "credibility_score", None)
        if score is not None:
            with suppress(TypeError, ValueError):
                source_breakdown[tier_label]["credibility_scores"].append(float(score))

    for tier_data in source_breakdown.values():
        scores = tier_data.pop("credibility_scores", [])
        tier_data["avg_credibility"] = round(
            sum(scores) / len(scores) if scores else 0.0, 1
        )
        tier_data["sources"] = list(tier_data["sources"])

    # Top news by credibility (top 5)
    sorted_news = sorted(
        news_items,
        key=lambda x: float(getattr(x, "credibility_score", 0) or 0),
        reverse=True,
    )[:5]

    top_news_formatted: list[dict[str, Any]] = []
    for item in sorted_news:
        published = getattr(item, "published_at", None)
        top_news_formatted.append(
            {
                "title": getattr(item, "title", ""),
                "source": getattr(item, "source", ""),
                "source_tier": getattr(item, "source_tier", 3),
                "published_at": str(published) if published else "",
                "credibility_score": float(
                    getattr(item, "credibility_score", 50) or 50
                ),
                "relevance_score": float(getattr(item, "relevance_score", 50) or 50),
                "url": getattr(item, "url", "") or "",
            }
        )

    return {
        "source_breakdown": source_breakdown,
        "top_news": top_news_formatted,
        "total_articles_analyzed": len(news_items),
    }


def _sanitize_json_response(text: str) -> str:
    """Extract JSON block from AI response text.

    Args:
        text: Raw AI response.

    Returns:
        JSON string or empty string.
    """
    # Try to find JSON in markdown code block
    code_block = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    if code_block:
        return code_block.group(1).strip()
    # Try to find bare JSON object
    bare = re.search(r"\{[\s\S]*\}", text)
    if bare:
        return bare.group(0).strip()
    return text.strip()


def _build_sentiment_prompt(
    symbol: str,
    news_items: list[NewsItem],
    avg_credibility: Decimal,
) -> str:
    """Build a structured prompt for Gemma sentiment analysis.

    Args:
        symbol: Trading symbol.
        news_items: List of scored news items.
        avg_credibility: Average credibility score across items.

    Returns:
        Formatted prompt string.
    """
    lines: list[str] = []
    for i, item in enumerate(news_items[:15], 1):  # Top 15 most credible
        cred = float(item.credibility_score or 50)
        lines.append(f"{i}. [{item.source}] (credibility: {cred:.1f}) {item.title}")

    news_items_formatted = "\n".join(lines)

    prompt = f"""You are a conservative crypto news analyst.
Analyze news sentiment for {symbol}. Respond ONLY with valid JSON.

NEWS ITEMS (sorted by credibility, highest first):
{news_items_formatted}

RULES:
1. Weight Tier 1 sources (Reuters, FT) 3x more than Tier 3 (Reddit)
2. Be conservative — neutral unless news is clearly directional
3. Distinguish between: general market news vs {symbol}-specific news
4. Regulatory/legal news = bearish signal regardless of tone
5. Exchange listing/partnership = bullish signal

Respond ONLY with this JSON:
{{
  "sentiment": "very_bullish" | "bullish" | "neutral" | "bearish" | "very_bearish",
  "sentiment_score": <integer -100 to 100>,
  "confidence": <integer 40-80>,
  "key_events": ["<event1>", "<event2>", "<event3 max>"],
  "summary": "<3 sentences max: main news themes and their impact on {symbol}>",
  "asset_specific": <true if news directly about {symbol}, false if general market>
}}"""

    return prompt


def _parse_ai_result(ai_text: str) -> dict[str, Any]:
    """Parse Gemma's JSON response into a dict.

    Args:
        ai_text: Raw AI text.

    Returns:
        Parsed dict with defaults for missing keys.
    """
    json_str = _sanitize_json_response(ai_text)
    if not json_str:
        return {}

    try:
        result = json.loads(json_str)
    except json.JSONDecodeError:
        return {}

    # Validate sentiment enum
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


def _neutral_ai_result(summary: str) -> dict[str, Any]:
    """Return a conservative neutral fallback payload."""
    return {
        "sentiment": "neutral",
        "sentiment_score": 0.0,
        "confidence": 0.0,
        "key_events": [],
        "summary": summary,
    }


def _build_news_fingerprint(news_items: list[Any]) -> str:
    """Build a stable fingerprint of the current news headlines (P3.3).

    The fingerprint is derived from each item's URL, title, and publish time
    so that the cache is only reused when the headline set has not changed.
    """
    import hashlib

    parts: list[str] = []
    for item in news_items:
        url = getattr(item, "url", "") or ""
        title = getattr(item, "title", "") or ""
        published = str(getattr(item, "published_at", "") or "")
        parts.append(f"{url}|{title}|{published}")
    parts.sort()
    raw = "\n".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def analyze_symbol(
    symbol: str,
    asset_type: str = "crypto",
    force_refresh: bool = False,
) -> tuple[SentimentReport, dict[str, Any]]:
    """Run full sentiment analysis for a symbol.

    Steps:
        1. Collect news from all sources.
        2. Calculate credibility scores.
        3. Check AI cache.
        4. Call Gemma if cache miss or force_refresh.
        5. Persist report to Supabase.
        6. Return SentimentReport.

    Args:
        symbol: Trading symbol (e.g., "BTCUSDT").
        asset_type: "crypto" or "stock".
        force_refresh: Skip cache and force a fresh AI call.

    Returns:
        Tuple of (SentimentReport, enhanced_response_dict). The enhanced dict
        carries source breakdown / top news for the API envelope only.
    """
    cache_key = f"{CACHE_KEY_PREFIX}:{symbol.upper()}"
    now = datetime.now(tz=UTC)

    # --- Step 1: Collect news BEFORE cache check (P3.3) ---
    # The cache is fingerprinted against the current headlines so that a
    # one-hour-old sentiment cannot survive fresh market-moving news. The
    # cache is consulted after collection (below) and reused only when the
    # headline fingerprint is unchanged.

    # --- Step 2: Collect news ---
    all_news: list[NewsItem] = []

    # RSS feeds
    try:
        rss_news = await asyncio.to_thread(collect_rss_news, symbol)
        all_news.extend(rss_news)
        log("INFO", AGENT_NAME, "RSS collected", symbol=symbol, count=len(rss_news))
    except Exception as exc:
        log(
            "WARNING", AGENT_NAME, "RSS collection error", symbol=symbol, error=str(exc)
        )

    # Binance announcements
    try:
        binance_news = await collect_binance_news(symbol)
        all_news.extend(binance_news)
        log(
            "INFO",
            AGENT_NAME,
            "Binance collected",
            symbol=symbol,
            count=len(binance_news),
        )
    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Binance collection error",
            symbol=symbol,
            error=str(exc),
        )

    # Yahoo Finance
    try:
        yahoo_news = await asyncio.to_thread(collect_yahoo_news, symbol, asset_type)
        all_news.extend(yahoo_news)
        log(
            "INFO",
            AGENT_NAME,
            "Yahoo Finance collected",
            symbol=symbol,
            count=len(yahoo_news),
        )
    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Yahoo Finance collection error",
            symbol=symbol,
            error=str(exc),
        )

    # --- Step 2: Calculate credibility scores ---
    for item in all_news:
        item.credibility_score = calculate_credibility_score(
            item, primary_symbol=symbol
        )

    # Sort by credibility desc
    all_news.sort(key=lambda x: x.credibility_score or Decimal("0"), reverse=True)

    # Deduplicate by URL
    seen_urls: set[str] = set()
    deduped: list[NewsItem] = []
    for item in all_news:
        url = item.url or ""
        if url and url in seen_urls:
            continue
        if url:
            seen_urls.add(url)
        deduped.append(item)
    all_news = deduped

    news_count = len(all_news)

    # --- Step 2b: Fingerprint-based cache check (P3.3) ---
    # Reuse the cached sentiment ONLY when the headline fingerprint is
    # unchanged. This lets fresh market-moving news invalidate a stale cache
    # entry while still avoiding unnecessary Gemma calls when headlines are
    # identical to the previous cycle.
    if news_count > 0 and not force_refresh:
        try:
            cached = get_cached_response(cache_key)
        except Exception:
            cached = None

        if cached and isinstance(cached, dict):
            current_fingerprint = _build_news_fingerprint(all_news)
            if cached.get("news_fingerprint") == current_fingerprint:
                log(
                    "INFO",
                    AGENT_NAME,
                    "AI cache hit (fingerprint match)",
                    symbol=symbol,
                    cache_key=cache_key,
                )
                report = SentimentReport(
                    symbol=symbol.upper(),
                    news_count=int(cached.get("news_count") or 0),
                    news_item_ids=[],
                    avg_credibility=Decimal(str(cached.get("avg_credibility") or 0)),
                    sentiment=cached.get("sentiment", "neutral"),
                    sentiment_score=Decimal(str(cached.get("sentiment_score") or 0)),
                    key_events=cached.get("key_events", []),
                    ai_summary=cached.get("summary", ""),
                    confidence=Decimal(str(cached.get("confidence") or 0)),
                    created_at=now,
                )
                return report, {
                    "source_breakdown": {},
                    "top_news": [],
                    "total_articles_analyzed": int(cached.get("news_count") or 0),
                    "is_cached": True,
                }
            log(
                "INFO",
                AGENT_NAME,
                "Cache miss — headline fingerprint changed, refreshing AI",
                symbol=symbol,
            )

    # If no news, return empty report
    if news_count == 0:
        log("WARNING", AGENT_NAME, "No news found for symbol", symbol=symbol)
        report = SentimentReport(
            symbol=symbol.upper(),
            news_count=0,
            news_item_ids=[],
            avg_credibility=Decimal("0"),
            sentiment="neutral",
            sentiment_score=Decimal("0"),
            key_events=[],
            ai_summary="No recent news found for this symbol.",
            confidence=Decimal("0"),
            created_at=now,
        )
        return report, {
            "source_breakdown": {},
            "top_news": [],
            "total_articles_analyzed": 0,
        }

    avg_credibility = Decimal("0")
    if all_news:
        total = sum(item.credibility_score or Decimal("0") for item in all_news)
        avg_credibility = (total / len(all_news)).quantize(Decimal("0.1"))

    ai_result: dict[str, Any]
    # --- Step 3: Call Gemma ---
    prompt = _build_sentiment_prompt(symbol, all_news, avg_credibility)
    try:
        ai_text = await generate(prompt)
        ai_result = _parse_ai_result(ai_text)
        if not ai_result:
            log(
                "WARNING",
                AGENT_NAME,
                "AI returned invalid sentiment payload, using neutral fallback",
                symbol=symbol,
            )
            ai_result = _neutral_ai_result(
                "AI sentiment response was invalid; using neutral fallback."
            )
        log(
            "INFO",
            AGENT_NAME,
            "AI analysis complete",
            symbol=symbol,
            sentiment=ai_result.get("sentiment"),
        )
    except Exception as exc:
        log("ERROR", AGENT_NAME, "AI analysis failed", symbol=symbol, error=str(exc))
        ai_result = _neutral_ai_result(
            "AI sentiment analysis unavailable due to error."
        )

    # --- Step 4: Cache result (only when AI returned real data) ---
    # Never cache fallback responses (confidence==0) — they poison the cache
    # and make every subsequent call skip the real AI call entirely.
    if ai_result.get("confidence", 0) > 0:
        cache_payload = {
            "symbol": symbol.upper(),
            "sentiment": ai_result["sentiment"],
            "sentiment_score": ai_result["sentiment_score"],
            "confidence": ai_result["confidence"],
            "key_events": ai_result["key_events"],
            "summary": ai_result["summary"],
            "news_count": news_count,
            "avg_credibility": float(avg_credibility),
            "news_fingerprint": _build_news_fingerprint(all_news),
            "cached_at": datetime.now(tz=UTC).isoformat(),
        }
        try:
            cache_response(cache_key, cache_payload, ttl_hours=DEFAULT_CACHE_TTL_HOURS)
        except Exception as exc:
            log(
                "WARNING",
                AGENT_NAME,
                "Cache write failed",
                symbol=symbol,
                error=str(exc),
            )
    else:
        log(
            "WARNING",
            AGENT_NAME,
            "Skipping cache: zero-confidence fallback result will not be stored",
            symbol=symbol,
        )

    # Persist collected news items to database to obtain IDs
    news_item_ids: list[UUID] = []
    try:
        client = get_supabase_client()
        for item in all_news:
            uid = _persist_news_item(client, item)
            if uid:
                news_item_ids.append(uid)
    except Exception as persist_err:
        log(
            "WARNING",
            AGENT_NAME,
            f"Failed to persist news batch for {symbol}: {persist_err}",
        )

    report = SentimentReport(
        symbol=symbol.upper(),
        news_count=news_count,
        news_item_ids=news_item_ids if news_item_ids else None,
        avg_credibility=avg_credibility,
        sentiment=ai_result["sentiment"],
        sentiment_score=Decimal(str(ai_result["sentiment_score"])),
        key_events=ai_result["key_events"] if ai_result["key_events"] else None,
        ai_summary=ai_result["summary"] or None,
        confidence=Decimal(str(ai_result["confidence"])),
        created_at=now,
    )

    # --- Step 6: Persist to Supabase ---
    try:
        client = get_supabase_client()
        row = {
            "symbol": report.symbol,
            "news_count": report.news_count,
            "news_item_ids": [str(uid) for uid in report.news_item_ids]
            if report.news_item_ids
            else None,
            "avg_credibility": float(report.avg_credibility)
            if report.avg_credibility
            else None,
            "sentiment": report.sentiment,
            "sentiment_score": float(report.sentiment_score)
            if report.sentiment_score
            else None,
            "key_events": report.key_events,
            "ai_summary": report.ai_summary,
            "confidence": float(report.confidence) if report.confidence else None,
            "created_at": report.created_at.isoformat() if report.created_at else None,
        }
        insert_result = client.table("sentiment_reports").insert(row).execute()
        if insert_result.data:
            report.id = insert_result.data[0].get("id")
            log(
                "INFO",
                AGENT_NAME,
                "Sentiment report saved",
                symbol=symbol,
                report_id=str(report.id),
            )
    except Exception as exc:
        log(
            "ERROR",
            AGENT_NAME,
            "Failed to save sentiment report",
            symbol=symbol,
            error=str(exc),
        )

    enhanced = build_enhanced_sentiment_response(all_news, symbol)
    return report, enhanced
