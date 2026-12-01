"""AI response cache backed by Supabase for MATS.

Caches AI responses with 1-hour TTL to reduce API calls.
Survives agent restarts since cache is stored in the database.
Cache key format: "{analysis_type}:{symbol}:{timeframe}"
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from shared.supabase_client import get_supabase_client

logger = logging.getLogger(__name__)

TABLE_NAME = "ai_response_cache"


def _should_skip_cache(cache_key: str, response: dict[str, Any]) -> bool:
    """Return True when a response should not be cached."""

    # --- Sentinel: never cache degraded (ai_available=False) responses ---
    if not response.get("ai_available", True):
        logger.info("Skipping cache for degraded response: %s", cache_key)
        return True

    confidence = response.get("confidence")

    # --- Sentiment payloads: key is "sentiment", not "direction" ---
    # A confidence of 0.0 means the AI returned an invalid/fallback response.
    # Never persist these so the next call retries the real AI.
    if cache_key.startswith("sentiment:") and confidence is not None:
        try:
            if float(confidence) == 0.0:
                logger.info(
                    "Skipping cache for zero-confidence sentiment fallback: %s",
                    cache_key,
                )
                return True
        except (TypeError, ValueError):
            pass

    # --- Technical payloads: skip pure neutral low-confidence responses ---
    if "direction" in response and confidence is not None:
        direction = response.get("direction", "neutral")
        try:
            if float(confidence) <= 50 and direction == "neutral":
                logger.info(
                    "Skipping cache for pure neutral response: %s (conf=%s%%)",
                    cache_key,
                    confidence,
                )
                return True
        except (TypeError, ValueError):
            pass

    return False


def _write_cache(cache_key: str, response: dict[str, Any], ttl_hours: int = 1) -> None:
    """Write cache row to Supabase."""
    expires_at = datetime.now(UTC) + timedelta(hours=ttl_hours)
    try:
        client = get_supabase_client()
        client.table(TABLE_NAME).upsert(
            {
                "cache_key": cache_key,
                "response_json": response,
                "created_at": datetime.now(UTC).isoformat(),
                "expires_at": expires_at.isoformat(),
            },
            on_conflict="cache_key",
        ).execute()
    except Exception as e:
        logger.warning("Cache write failed for %s: %s", cache_key, e)


def get_cached_response(cache_key: str) -> dict[str, Any] | None:
    """Look up a cached AI response by key.

    Args:
        cache_key: Format "{analysis_type}:{symbol}:{timeframe}"
                   e.g., "tech:BTCUSDT:4h", "sentiment:BTC", "shariah:AAPL"

    Returns:
        Cached response dict if found and not expired, None otherwise.
        Automatically filters expired entries (expires_at > now()).
    """
    try:
        client = get_supabase_client()
        result = (
            client.table(TABLE_NAME)
            .select("response_json")
            .eq("cache_key", cache_key)
            .gt("expires_at", datetime.now(tz=UTC).isoformat())
            .execute()
        )

        if (
            hasattr(result, "data")
            and isinstance(result.data, list)
            and len(result.data) > 0
        ):  # pyright: ignore[reportUnnecessaryIsInstance]
            payload = result.data[0]["response_json"]  # type: ignore[index]
            if isinstance(payload, str):
                try:
                    return json.loads(payload)
                except json.JSONDecodeError:
                    logger.warning(
                        "Cached payload for key %s is invalid JSON text", cache_key
                    )
                    return None
            if isinstance(payload, dict):
                return payload

    except Exception:
        # Graceful degradation: if Supabase is unreachable, return None
        # (cache miss — caller falls back to fresh API call)
        logger.warning(
            "Cache lookup failed for key %s — treating as cache miss", cache_key
        )

    return None


async def set_cached(cache_key: str, response: dict[str, Any]) -> None:
    """Persist an AI response to Supabase unless it should be skipped."""
    if _should_skip_cache(cache_key, response):
        return
    _write_cache(cache_key, response, ttl_hours=1)


def cache_response(
    cache_key: str,
    response_json: dict[str, Any],
    ttl_hours: int = 1,
    skip_if_degraded: bool = True,
) -> None:
    """Backward-compatible synchronous wrapper for cache writes."""
    if (
        skip_if_degraded
        and isinstance(response_json, dict)
        and not response_json.get("ai_available", True)
    ):
        logger.info("Skipping cache for degraded response: %s", cache_key)
        return
    if _should_skip_cache(cache_key, response_json):
        return
    _write_cache(cache_key, response_json, ttl_hours=ttl_hours)
