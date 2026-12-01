"""Community sentiment collector — free, no-API-key data sources.

Replaces Reddit (PRAW) with two free alternatives:
1. cryptocurrency.cv — crypto sentiment + Fear & Greed index
2. senticrypt.com — BTC daily sentiment (-1.0 to +1.0)

Both sources require NO API key and NO registration.

Constitution Principle IV: All errors are caught and logged.
Returns None on failure — never raises exceptions.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from shared.ai_cache import cache_response, get_cached_response
from shared.logger import log

AGENT_NAME = "news_sentiment"

# ---------------------------------------------------------------------------
# Cache helpers — thin wrappers around shared/ai_cache.py
# ---------------------------------------------------------------------------


def _get_cached(cache_key: str) -> dict[str, Any] | None:
    """Look up a cached response by key. Returns None on miss or error."""
    raw = get_cached_response(cache_key)
    if raw is not None and isinstance(raw, str):
        return json.loads(raw)  # type: ignore[no-any-return]
    return raw


def _set_cached(cache_key: str, data: dict[str, Any], ttl_hours: int = 1) -> None:
    """Store a response in the cache with the given TTL."""
    cache_response(cache_key, data, ttl_hours=ttl_hours)


def _http_get(url: str, timeout: float = 10.0) -> dict[str, Any] | list[Any] | None:
    """Perform an HTTP GET and parse JSON response.

    Returns None on any error — never raises.
    """
    try:
        response = httpx.get(
            url,
            headers={"User-Agent": "MATS/1.0"},
            timeout=timeout,
        )
        response.raise_for_status()
        return response.json()
    except Exception as exc:
        log("WARNING", AGENT_NAME, "HTTP GET failed", url=url, error=str(exc))
        return None


# ---------------------------------------------------------------------------
# Source 1: cryptocurrency.cv
# ---------------------------------------------------------------------------

CRYPTO_CV_BASE = "https://cryptocurrency.cv"


def _fetch_crypto_cv_sentiment(symbol: str) -> dict[str, Any] | None:
    """Fetch pre-scored sentiment from cryptocurrency.cv.

    Returns dict with label + score, or None on failure.
    """
    cache_key = f"community_cv_sentiment:{symbol}"
    cached = _get_cached(cache_key)
    if cached is not None:
        return cached  # type: ignore[return-value]

    base_symbol = symbol.replace("USDT", "").upper()
    url = f"{CRYPTO_CV_BASE}/api/ai/sentiment?asset={base_symbol}"
    data = _http_get(url)

    if data is None:
        return None

    _set_cached(cache_key, data, ttl_hours=1)
    return data  # type: ignore[return-value]


def _fetch_fear_greed() -> dict[str, Any] | None:
    """Fetch Crypto Fear & Greed index from cryptocurrency.cv.

    Returns dict with value (0-100) and classification, or None on failure.
    """
    cache_key = "community_fear_greed"
    cached = _get_cached(cache_key)
    if cached is not None:
        return cached  # type: ignore[return-value]

    url = f"{CRYPTO_CV_BASE}/api/market/fear-greed"
    data = _http_get(url)

    if data is None:
        return None

    _set_cached(cache_key, data, ttl_hours=1)
    return data  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Source 2: senticrypt.com (BTC only)
# ---------------------------------------------------------------------------

SENTICRYPT_URL = "https://api.senticrypt.com/v2/all.json"


def _fetch_senticrypt_btc() -> dict[str, Any] | None:
    """Fetch BTC daily sentiment from senticrypt.com.

    Returns most recent entry with date, mean (-1.0 to 1.0), count.
    Returns None on failure.
    """
    cache_key = "senticrypt:BTC"
    cached = _get_cached(cache_key)
    if cached is not None:
        return cached  # type: ignore[return-value]

    data = _http_get(SENTICRYPT_URL)

    if data is None or not isinstance(data, list) or len(data) == 0:
        return None

    # Take the most recent entry (last item in array)
    latest = data[-1]
    result: dict[str, Any] = {
        "date": latest.get("date", ""),
        "mean": float(latest.get("mean", 0.0)),
        "count": int(latest.get("count", 0)),
    }

    # Cache with 6-hour TTL as specified
    _set_cached(cache_key, result, ttl_hours=6)
    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def get_community_sentiment(
    symbol: str,
    asset_type: str,
) -> dict[str, Any] | None:
    """Fetch community sentiment from free, no-key data sources.

    Sources:
      - cryptocurrency.cv: crypto news, sentiment, Fear & Greed (crypto only)
      - senticrypt.com: BTC daily sentiment (BTC/BTCUSDT only)

    Args:
        symbol: Trading symbol (e.g., "BTCUSDT", "BTC").
        asset_type: "crypto" or other. Only "crypto" triggers data fetches.

    Returns:
        dict with keys:
          - sentiment_label: "bullish" | "bearish" | "neutral"
          - sentiment_score: float (-1.0 to 1.0)
          - fear_greed_value: int | None (crypto only)
          - fear_greed_label: str | None
          - source: str
          - cached: bool
        Returns None if all sources fail.
    """
    if asset_type != "crypto":
        return None

    sentiment_label: str = "neutral"
    sentiment_score: float = 0.0
    fear_greed_value: int | None = None
    fear_greed_label: str | None = None
    source_parts: list[str] = []
    any_cached = False

    # --- cryptocurrency.cv sentiment ---
    # Probe cache first to detect cache hit and avoid redundant fetches
    cv_cache_key = f"community_cv_sentiment:{symbol}"
    cv_cached = _get_cached(cv_cache_key)
    if cv_cached is not None:
        any_cached = True
        label_raw = str(cv_cached.get("label", "neutral")).lower()
        if label_raw in ("bullish", "bearish", "neutral"):
            sentiment_label = label_raw
        score_raw = cv_cached.get("score", 0.5)
        sentiment_score = (float(score_raw) - 0.5) * 2.0
        source_parts.append("cryptocurrency.cv")
    else:
        # Cache miss — fetch live and let _fetch_* handle caching
        cv_sentiment = _fetch_crypto_cv_sentiment(symbol)
        if cv_sentiment is not None:
            label_raw = str(cv_sentiment.get("label", "neutral")).lower()
            if label_raw in ("bullish", "bearish", "neutral"):
                sentiment_label = label_raw
            score_raw = cv_sentiment.get("score", 0.5)
            # cryptocurrency.cv returns 0.0-1.0; normalize to -1.0..1.0
            sentiment_score = (float(score_raw) - 0.5) * 2.0
            source_parts.append("cryptocurrency.cv")
        else:
            log(
                "WARNING",
                AGENT_NAME,
                "cryptocurrency.cv sentiment unavailable",
                symbol=symbol,
            )

    # --- Fear & Greed index (crypto only) ---
    fg_cache_key = "community_fear_greed"
    fg_cached = _get_cached(fg_cache_key)
    if fg_cached is not None:
        any_cached = True
        fear_greed_value = int(fg_cached.get("value", 50))
        fear_greed_label = str(fg_cached.get("classification", "Neutral"))
        if "cryptocurrency.cv" not in source_parts:
            source_parts.append("cryptocurrency.cv:fear_greed")
    else:
        fg = _fetch_fear_greed()
        if fg is not None:
            fear_greed_value = int(fg.get("value", 50))
            fear_greed_label = str(fg.get("classification", "Neutral"))
            if "cryptocurrency.cv" not in source_parts:
                source_parts.append("cryptocurrency.cv:fear_greed")

    # --- senticrypt.com (BTC only) ---
    base_symbol = symbol.replace("USDT", "").upper()
    if base_symbol == "BTC":
        sc_cache_key = "senticrypt:BTC"
        sc_cached = _get_cached(sc_cache_key)
        if sc_cached is not None:
            any_cached = True
            mean = float(sc_cached.get("mean", 0.0))
            if abs(mean) > abs(sentiment_score) or sentiment_label == "neutral":
                sentiment_score = mean
                if mean > 0.1:
                    sentiment_label = "bullish"
                elif mean < -0.1:
                    sentiment_label = "bearish"
                else:
                    sentiment_label = "neutral"
            source_parts.append("senticrypt.com")
        else:
            senticrypt_data = _fetch_senticrypt_btc()
            if senticrypt_data is not None:
                mean = float(senticrypt_data.get("mean", 0.0))
                # senticrypt mean is already -1.0 to 1.0
                if abs(mean) > abs(sentiment_score) or sentiment_label == "neutral":
                    sentiment_score = mean
                    if mean > 0.1:
                        sentiment_label = "bullish"
                    elif mean < -0.1:
                        sentiment_label = "bearish"
                    else:
                        sentiment_label = "neutral"
                source_parts.append("senticrypt.com")
            else:
                log(
                    "WARNING",
                    AGENT_NAME,
                    "senticrypt.com data unavailable",
                    symbol=symbol,
                )

    # If no source returned data, return None
    if not source_parts:
        log(
            "WARNING",
            AGENT_NAME,
            "All community sentiment sources failed",
            symbol=symbol,
        )
        return None

    return {
        "sentiment_label": sentiment_label,
        "sentiment_score": round(sentiment_score, 4),
        "fear_greed_value": fear_greed_value,
        "fear_greed_label": fear_greed_label,
        "source": " + ".join(source_parts),
        "cached": any_cached,
    }
