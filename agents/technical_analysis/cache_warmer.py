"""Cache warmer -- pre-fetch OHLCV data for watchlist assets.

Called via POST /cache/warm to populate the cache before analysis requests.
For each timeframe: check if fresh cache exists, skip if valid.
For cache misses: call data_fetcher.fetch_ohlcv() for 200 candles.
"""

from __future__ import annotations

import time
from typing import Any

from shared.logger import log

AGENT_NAME = "technical_analysis"


async def warm_cache(
    symbol: str,
    asset_type: str,
    timeframes: list[str],
) -> dict[str, Any]:
    """Pre-fetch OHLCV data for a symbol across multiple timeframes.

    For each timeframe:
    1. Check if fresh cache already exists (skip if valid)
    2. On cache miss: fetch 200+ candles from API
    3. Track candles fetched per timeframe

    Args:
        symbol: Trading symbol (e.g., "BTCUSDT", "AAPL").
        asset_type: "crypto" or "stock".
        timeframes: List of timeframe strings to warm.

    Returns:
        Dict with: symbol, timeframes_warmed, candles_fetched, duration_seconds.
    """
    from agents.technical_analysis.data_fetcher import fetch_ohlcv

    start = time.time()
    timeframes_warmed: list[str] = []
    candles_fetched: dict[str, int] = {}

    for tf in timeframes:
        try:
            df = await fetch_ohlcv(
                symbol=symbol,
                asset_type=asset_type,
                timeframe=tf,
                min_candles=200,
            )
            timeframes_warmed.append(tf)
            candles_fetched[tf] = len(df)

            log(
                "INFO",
                AGENT_NAME,
                "Cache warmed",
                symbol=symbol,
                timeframe=tf,
                candles=len(df),
            )

        except Exception as exc:
            log(
                "WARNING",
                AGENT_NAME,
                "Cache warm failed for timeframe",
                symbol=symbol,
                timeframe=tf,
                error=str(exc),
            )
            candles_fetched[tf] = 0

    duration = time.time() - start

    result = {
        "symbol": symbol,
        "timeframes_warmed": timeframes_warmed,
        "candles_fetched": candles_fetched,
        "duration_seconds": round(duration, 2),
    }

    log(
        "INFO",
        AGENT_NAME,
        "Cache warm complete",
        symbol=symbol,
        timeframes_warmed=len(timeframes_warmed),
        total_timeframes=len(timeframes),
        duration_seconds=duration,
    )

    return result
