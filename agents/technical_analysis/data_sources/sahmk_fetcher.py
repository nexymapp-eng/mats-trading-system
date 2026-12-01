"""SAHMK data fetcher — FALLBACK source for Gulf stocks.

Only called when marketaux_fetcher returns None.
Licensed by Saudi Exchange (Tadawul). Provides price data only.

Base URL: https://api.sahmk.sa/v1
Env var: SAHMK_API_KEY (optional — if not set, returns None silently)
Free tier: 100 requests/day, 15-min delayed prices.

Every function name ends with _fallback to make the role explicit.
Every log message includes the word "fallback" for log clarity.

Constitution Principle IV: 10s timeout, no retries.
All errors logged and returned as None — never raises.
"""

from __future__ import annotations

import json
import os
import urllib.error
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from shared.logger import log
from shared.supabase_client import get_supabase_client
from shared.url_guard import safe_urlopen, validate_market_symbol

AGENT_NAME = "technical_analysis"
CACHE_TABLE = "ai_response_cache"
BASE_URL = "https://api.sahmk.sa/v1"
REQUEST_TIMEOUT = 10  # seconds
ALLOWED_HOSTS = frozenset({"api.sahmk.sa"})

# Gulf market hours: Sunday-Thursday 10:00-15:00 AST (UTC+3)
GULF_MARKET_TZ = timezone(timedelta(hours=3))
GULF_MARKET_OPEN_HOUR = 10
GULF_MARKET_CLOSE_HOUR = 15
GULF_MARKET_DAYS = {6, 0, 1, 2, 3}  # Sunday=6, Mon=0, Tue=1, Wed=2, Thu=3


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_api_key() -> str | None:
    """Read SAHMK_API_KEY from environment. Returns None if not set or empty."""
    key = os.environ.get("SAHMK_API_KEY", "")
    return key if key.strip() else None


def _is_gulf_market_open() -> bool:
    """Check if Gulf market (Tadawul) is currently open.

    Market hours: Sunday-Thursday 10:00-15:00 AST (UTC+3).
    """
    now_ast = datetime.now(tz=GULF_MARKET_TZ)
    if now_ast.weekday() not in GULF_MARKET_DAYS:
        return False
    return GULF_MARKET_OPEN_HOUR <= now_ast.hour < GULF_MARKET_CLOSE_HOUR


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
                log("WARNING", AGENT_NAME, "SAHMK fallback quota exhausted (HTTP 429)")
                return None
            raw = resp.read().decode()
            return json.loads(raw)  # type: ignore[return-value]
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            log("WARNING", AGENT_NAME, "SAHMK fallback quota exhausted (HTTP 429)")
        else:
            log(
                "WARNING", AGENT_NAME, "SAHMK fallback HTTP error", status_code=exc.code
            )
        return None
    except Exception as exc:
        log("WARNING", AGENT_NAME, "SAHMK fallback request failed", error=str(exc))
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
        pass


# ---------------------------------------------------------------------------
# Public API (all functions end with _fallback)
# ---------------------------------------------------------------------------


async def get_quote_fallback(symbol: str) -> dict[str, Any] | None:
    """FALLBACK ONLY. Called when Marketaux returns None.

    Args:
        symbol: Stock symbol in SAHMK format (e.g. '2222' — no .SR suffix).

    Returns:
        dict with: symbol, price, change_pct, volume, timestamp.
        Returns None if SAHMK_API_KEY is not configured or on any error.
    """
    api_key = _get_api_key()
    if api_key is None:
        log("INFO", AGENT_NAME, "SAHMK fallback skipped — SAHMK_API_KEY not configured")
        return None

    if not _is_gulf_market_open():
        log(
            "INFO",
            AGENT_NAME,
            "SAHMK fallback — Gulf market closed, returning cached price",
        )
        cache_key = f"sahmk_quote:{symbol}"
        cached = _get_cached(cache_key)
        if cached is not None and isinstance(cached, dict):
            return cached
        return None

    cache_key = f"sahmk_quote:{symbol}"
    cached = _get_cached(cache_key)
    if cached is not None and isinstance(cached, dict):
        return cached

    log("INFO", AGENT_NAME, "Using SAHMK fallback for quote", symbol=symbol)
    url = f"{BASE_URL}/quote/{validate_market_symbol(symbol)}?api_token={api_key}"
    data = _http_get(url)

    if data is None:
        return None

    result: dict[str, Any] = {
        "symbol": symbol,
        "price": data.get("price") or data.get("last_price"),
        "change_pct": data.get("change_pct") or data.get("changePercent"),
        "volume": data.get("volume"),
        "timestamp": datetime.now(tz=UTC).isoformat(),
    }

    if result["price"] is not None:
        _set_cached(cache_key, result, ttl_hours=1)

    return result


async def get_historical_ohlcv_fallback(
    symbol: str,
    interval: str,
    limit: int = 200,
) -> list[dict[str, Any]] | None:
    """FALLBACK ONLY. Called when marketaux_fetcher.get_gulf_ohlcv returns None.

    Args:
        symbol: Stock symbol in SAHMK format (e.g. '2222' — no .SR suffix).
        interval: Candle interval ('1d', '1w').
        limit: Number of candles.

    Returns:
        List of OHLCV dicts, or None if SAHMK_API_KEY is not configured or on error.
    """
    api_key = _get_api_key()
    if api_key is None:
        log("INFO", AGENT_NAME, "SAHMK fallback skipped — SAHMK_API_KEY not configured")
        return None

    cache_key = f"sahmk_ohlcv:{symbol}:{interval}"
    cached = _get_cached(cache_key)
    if cached is not None and isinstance(cached, list):
        return cached

    log(
        "INFO",
        AGENT_NAME,
        "Using SAHMK fallback for OHLCV",
        symbol=symbol,
        interval=interval,
    )
    url = (
        f"{BASE_URL}/history/{validate_market_symbol(symbol)}"
        f"?api_token={api_key}&interval={interval}&limit={limit}"
    )
    data = _http_get(url)

    if data is None:
        return None

    raw_candles: list[dict[str, Any]] = []
    if isinstance(data, list):
        raw_candles = data
    elif isinstance(data, dict):
        raw_candles = data.get("data", data.get("candles", []))
        if not isinstance(raw_candles, list):
            raw_candles = []

    normalized: list[dict[str, Any]] = []
    for c in raw_candles:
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
