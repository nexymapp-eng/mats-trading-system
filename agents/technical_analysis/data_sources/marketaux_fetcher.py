"""Marketaux data fetcher — PRIMARY source for Gulf stocks.

Provides news with NLP sentiment scoring and OHLCV price data
for Saudi/Gulf equities via the Marketaux API.

Base URL: https://api.marketaux.com/v1
Env var: MARKETAUX_API_KEY
Free tier: 100 requests/day.

Constitution Principle IV: 10s timeout, no retries.
All errors logged and returned as None — never raises.
"""

from __future__ import annotations

import json
import os
import urllib.error
from datetime import UTC, datetime, timedelta
from typing import Any

from shared.logger import log
from shared.supabase_client import get_supabase_client
from shared.url_guard import hosts_of, safe_urlopen, validate_market_symbol

AGENT_NAME = "technical_analysis"
CACHE_TABLE = "ai_response_cache"
BASE_URL = "https://api.marketaux.com/v1"
REQUEST_TIMEOUT = 10  # seconds
ALLOWED_HOSTS = hosts_of(BASE_URL)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_api_key() -> str | None:
    """Read MARKETAUX_API_KEY from environment. Returns None if not set."""
    key = os.environ.get("MARKETAUX_API_KEY", "")
    return key if key.strip() else None


def _http_get(url: str) -> dict[str, Any] | list[Any] | None:
    """Perform an SSRF-guarded HTTP GET with 10s timeout. Returns parsed JSON or None."""
    try:
        with safe_urlopen(
            url,
            ALLOWED_HOSTS,
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": "MATS/1.0"},
        ) as resp:
            if resp.status == 429:
                log("ERROR", AGENT_NAME, "Marketaux quota exhausted (HTTP 429)")
                return None
            raw = resp.read().decode()
            return json.loads(raw)  # type: ignore[return-value]
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            log("ERROR", AGENT_NAME, "Marketaux quota exhausted (HTTP 429)")
        else:
            log("ERROR", AGENT_NAME, "Marketaux HTTP error", status_code=exc.code)
        return None
    except Exception as exc:
        log("WARNING", AGENT_NAME, "Marketaux request failed", error=str(exc))
        return None


def _get_cached(cache_key: str) -> dict[str, Any] | list[Any] | None:
    """Look up cached response. Returns None on miss."""
    try:
        client = get_supabase_client()
        result = (
            client.table(CACHE_TABLE)
            .select("response_json")
            .eq("cache_key", cache_key)
            .gt("expires_at", datetime.now(tz=UTC).isoformat())
            .execute()
        )
        if result.data and len(result.data) > 0:
            cached = result.data[0]["response_json"]
            if isinstance(cached, str):
                return json.loads(cached)  # type: ignore[return-value]
            return cached  # type: ignore[return-value]
    except Exception:
        pass
    return None


def _set_cached(cache_key: str, data: Any, ttl_hours: int = 1) -> None:
    """Cache a response with the given TTL."""
    try:
        client = get_supabase_client()
        expires_at = datetime.now(tz=UTC) + timedelta(hours=ttl_hours)
        row = {
            "cache_key": cache_key,
            "response_json": json.dumps(data) if not isinstance(data, str) else data,
            "expires_at": expires_at.isoformat(),
        }
        client.table(CACHE_TABLE).upsert(row, on_conflict="cache_key").execute()
    except Exception:
        log("WARNING", AGENT_NAME, "Cache write failed", cache_key=cache_key)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def get_gulf_quote(symbol: str) -> dict[str, Any] | None:
    """Fetch latest price snapshot for a Gulf stock (e.g. '2222.SR').

    Uses Marketaux entity stats endpoint.

    Args:
        symbol: Stock symbol in Marketaux format (e.g. '2222.SR').

    Returns:
        dict with: symbol, price, change_pct, volume, timestamp.
        Returns None if unavailable.
    """
    api_key = _get_api_key()
    if api_key is None:
        log(
            "WARNING",
            AGENT_NAME,
            "MARKETAUX_API_KEY not configured, skipping quote fetch",
        )
        return None

    cache_key = f"gulf_quote_mx:{symbol}"
    cached = _get_cached(cache_key)
    if cached is not None and isinstance(cached, dict):
        return cached

    url = f"{BASE_URL}/entity/{validate_market_symbol(symbol)}?api_token={api_key}"
    data = _http_get(url)

    if data is None:
        return None

    # Parse Marketaux entity response
    entity: dict[str, Any] = {}
    if isinstance(data, dict):
        entity = data.get("data", data)
        if isinstance(entity, list) and len(entity) > 0:
            entity = entity[0]  # type: ignore[assignment]

    if not entity:
        return None

    result: dict[str, Any] = {
        "symbol": symbol,
        "price": entity.get("price") or entity.get("close"),
        "change_pct": entity.get("change_pct") or entity.get("changePercent"),
        "volume": entity.get("volume"),
        "timestamp": datetime.now(tz=UTC).isoformat(),
    }

    if result["price"] is not None:
        _set_cached(cache_key, result, ttl_hours=1)

    return result


async def get_gulf_ohlcv(
    symbol: str,
    interval: str,
    limit: int = 200,
) -> list[dict[str, Any]] | None:
    """Fetch historical OHLCV from Marketaux.

    Returns None if endpoint unavailable — caller must then use SAHMK.

    Args:
        symbol: Stock symbol (e.g. '2222.SR').
        interval: Candle interval ('1d', '1w').
        limit: Number of candles to fetch.

    Returns:
        List of OHLCV dicts, or None if unavailable.
    """
    api_key = _get_api_key()
    if api_key is None:
        log(
            "WARNING",
            AGENT_NAME,
            "MARKETAUX_API_KEY not configured, skipping OHLCV fetch",
        )
        return None

    cache_key = f"gulf_ohlcv_mx:{symbol}:{interval}"
    cached = _get_cached(cache_key)
    if cached is not None and isinstance(cached, list):
        return cached

    # Marketaux OHLCV endpoint (if available)
    url = (
        f"{BASE_URL}/stock/{validate_market_symbol(symbol)}"
        f"?api_token={api_key}&interval={interval}&limit={limit}"
    )
    data = _http_get(url)

    if data is None:
        return None

    # Parse response — structure depends on Marketaux plan
    candles: list[dict[str, Any]] = []
    if isinstance(data, dict):
        raw_candles = data.get("data", data.get("candles", []))
        if isinstance(raw_candles, list):
            candles = raw_candles  # type: ignore[assignment]

    if not candles:
        return None

    # Normalize to standard OHLCV format
    normalized: list[dict[str, Any]] = []
    for c in candles:
        if isinstance(c, dict):
            normalized.append(
                {
                    "open_time": c.get("date")
                    or c.get("timestamp")
                    or c.get("open_time"),
                    "open": float(c.get("open", 0)),
                    "high": float(c.get("high", 0)),
                    "low": float(c.get("low", 0)),
                    "close": float(c.get("close", 0)),
                    "volume": float(c.get("volume", 0)),
                }
            )

    if normalized:
        _set_cached(cache_key, normalized, ttl_hours=1)

    return normalized


async def get_gulf_news_with_sentiment(
    symbol: str,
    company_name: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Fetch news for Gulf stock with pre-scored sentiment.

    Args:
        symbol: Stock symbol (e.g. '2222.SR').
        company_name: Company name for filtering (e.g. 'Saudi Aramco').
        limit: Max articles to return.

    Returns:
        List of dicts with title, url, published_at, source, language,
        sentiment_score (-1.0 to 1.0). Empty list on failure.
    """
    api_key = _get_api_key()
    if api_key is None:
        log(
            "WARNING",
            AGENT_NAME,
            "MARKETAUX_API_KEY not configured, returning empty news list",
        )
        return []

    cache_key = f"gulf_news_mx:{symbol}"
    cached = _get_cached(cache_key)
    if cached is not None and isinstance(cached, list):
        return cached[:limit]

    url = (
        f"{BASE_URL}/news/all"
        f"?api_token={api_key}"
        f"&symbols={validate_market_symbol(symbol)}"
        f"&limit={limit}"
        f"&sentiment=true"
    )
    data = _http_get(url)

    if data is None:
        return []

    articles: list[dict[str, Any]] = []
    raw_data = data.get("data", []) if isinstance(data, dict) else []
    if not isinstance(raw_data, list):
        raw_data = []

    for item in raw_data:
        if not isinstance(item, dict):
            continue
        sentiment_scores = item.get("sentiment_scores", {})
        score = 0.0
        if isinstance(sentiment_scores, dict):
            score = float(sentiment_scores.get("overall", 0.0))

        articles.append(
            {
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "published_at": item.get("published_at", ""),
                "source": item.get("source", "Marketaux"),
                "language": item.get("language", "en"),
                "sentiment_score": round(score, 4),
            }
        )

    if articles:
        _set_cached(cache_key, articles, ttl_hours=1)

    return articles
