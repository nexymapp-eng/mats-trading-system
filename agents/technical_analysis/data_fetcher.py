"""Data fetcher -- Binance and yfinance OHLCV with Supabase cache.

Fetches candlestick data from Binance (crypto) and yfinance (stocks),
with TTL-based caching in the ohlcv_cache Supabase table.

Architecture:
- fetch_ohlcv(): Main entry point, routes to Binance or yfinance
- _fetch_binance_ohlcv(): Binance REST API via shared.url_guard.safe_urlopen
- _fetch_yfinance_ohlcv(): yfinance via thread pool
- _check_cache() / _write_cache(): Supabase ohlcv_cache read/write

Constitution Principle IV: 30s timeout, no retries.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
from datetime import UTC, datetime, timedelta

import pandas as pd

from shared.config import DATA_TIMEOUT_SECONDS
from shared.logger import log
from shared.supabase_client import get_supabase_client
from shared.url_guard import safe_urlopen, validate_market_symbol

AGENT_NAME = "technical_analysis"

_BINANCE_API_HOSTS = frozenset({"api.binance.com"})

# Binance interval mapping
BINANCE_INTERVALS: dict[str, str] = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "1h": "1h",
    "4h": "4h",
    "1d": "1d",
}

# yfinance interval mapping
YFINANCE_INTERVALS: dict[str, str] = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "1h": "1h",
    "4h": "1h",  # yfinance doesn't have 4h, use 1h
    "1d": "1d",
}

# Cache TTL
CACHE_TTL_SHORT_MINUTES = 5  # For timeframes < 1h
CACHE_TTL_LONG_HOURS = 1  # For timeframes >= 1h


def _get_cache_ttl_minutes(timeframe: str) -> int:
    """Get cache TTL in minutes based on timeframe."""
    if timeframe in ("1m", "5m", "15m"):
        return CACHE_TTL_SHORT_MINUTES
    return CACHE_TTL_LONG_HOURS * 60


def _check_cache(symbol: str, timeframe: str) -> pd.DataFrame | None:
    """Check Supabase ohlcv_cache for fresh data.

    Returns DataFrame if cache hit, None if cache miss.
    """
    try:
        client = get_supabase_client()
        ttl_minutes = _get_cache_ttl_minutes(timeframe)
        cutoff = (datetime.now(tz=UTC) - timedelta(minutes=ttl_minutes)).isoformat()

        result = (
            client.table("ohlcv_cache")
            .select("*")
            .eq("symbol", symbol)
            .eq("timeframe", timeframe)
            .gte("open_time", cutoff)
            .order("open_time", desc=False)
            .execute()
        )

        if not result.data or len(result.data) < 10:
            return None

        # Convert to DataFrame
        df = pd.DataFrame(result.data)
        df["open_time"] = pd.to_datetime(df["open_time"])
        df = df.set_index("open_time")
        for col in ("open", "high", "low", "close", "volume"):
            df[col] = pd.to_numeric(df[col], errors="coerce")

        log(
            "INFO",
            AGENT_NAME,
            "Cache hit",
            symbol=symbol,
            timeframe=timeframe,
            candles=len(df),
        )
        return df

    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Cache read failed -- fetching from API",
            symbol=symbol,
            timeframe=timeframe,
            error=str(exc),
        )
        return None


def _write_cache(symbol: str, timeframe: str, df: pd.DataFrame) -> None:
    """Write OHLCV data to Supabase ohlcv_cache."""
    try:
        client = get_supabase_client()
        rows = []
        for idx, row in df.iterrows():
            open_time = idx.isoformat() if isinstance(idx, pd.Timestamp) else str(idx)
            rows.append(
                {
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "open_time": open_time,
                    "open": float(row["open"]),
                    "high": float(row["high"]),
                    "low": float(row["low"]),
                    "close": float(row["close"]),
                    "volume": float(row["volume"]),
                }
            )

        if rows:
            client.table("ohlcv_cache").upsert(
                rows,
                on_conflict="symbol,timeframe,open_time",
            ).execute()

        log(
            "INFO",
            AGENT_NAME,
            "Cache written",
            symbol=symbol,
            timeframe=timeframe,
            candles=len(rows),
        )

    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Cache write failed -- data still available in memory",
            symbol=symbol,
            timeframe=timeframe,
            error=str(exc),
        )


def _fetch_binance_ohlcv(symbol: str, timeframe: str, limit: int = 500) -> pd.DataFrame:
    """Fetch OHLCV data from Binance REST API.

    Uses shared.url_guard.safe_urlopen (SSRF guard, redirects disabled).
    Binance returns arrays: [open_time, open, high, low, close, volume, ...]

    Args:
        symbol: Trading pair (e.g., "BTCUSDT").
        timeframe: Candle interval.
        limit: Number of candles (max 1000 per request).

    Returns:
        DataFrame with OHLCV columns and datetime index.

    Raises:
        RuntimeError: On HTTP 429 (rate limit) or connection failure.
        TimeoutError: If request exceeds DATA_TIMEOUT_SECONDS.
    """
    interval = BINANCE_INTERVALS.get(timeframe, timeframe)
    url = (
        f"https://api.binance.com/api/v3/klines"
        f"?symbol={symbol}&interval={interval}&limit={limit}"
    )

    try:
        validate_market_symbol(symbol)
        with safe_urlopen(
            url, timeout=DATA_TIMEOUT_SECONDS, allowed_hosts=_BINANCE_API_HOSTS
        ) as resp:
            if resp.status == 429:
                msg = "Binance rate limit (HTTP 429)"
                raise RuntimeError(msg)
            data = json.loads(resp.read().decode())

    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            msg = "Binance rate limit (HTTP 429) -- no retry per Principle IV"
            raise RuntimeError(msg) from exc
        msg = f"Binance HTTP error {exc.code}"
        raise RuntimeError(msg) from exc

    except TimeoutError as exc:
        msg = f"Binance request timed out after {DATA_TIMEOUT_SECONDS}s"
        raise TimeoutError(msg) from exc

    if not data:
        msg = f"Binance returned empty data for {symbol}/{timeframe}"
        raise RuntimeError(msg)

    # Parse into DataFrame
    df = pd.DataFrame(
        data,
        columns=[
            "open_time",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "close_time",
            "quote_volume",
            "trades",
            "taker_buy_base",
            "taker_buy_quote",
            "ignore",
        ],
    )

    df["open_time"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    df = df.set_index("open_time")

    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df[["open", "high", "low", "close", "volume"]]
    return df


def _fetch_yfinance_ohlcv(
    symbol: str, timeframe: str, period: str = "1y"
) -> pd.DataFrame:
    """Fetch OHLCV data from yfinance for stocks.

    Args:
        symbol: Stock ticker (e.g., "AAPL").
        timeframe: Candle interval.
        period: Lookback period (e.g., "1y", "6mo").

    Returns:
        DataFrame with OHLCV columns and datetime index.

    Raises:
        RuntimeError: If yfinance returns empty data.
    """
    import yfinance as yf

    interval = YFINANCE_INTERVALS.get(timeframe, "1d")

    # For intraday data, yfinance limits period to 60d
    yf_period = period
    if timeframe in ("1m", "5m", "15m", "1h", "4h"):
        yf_period = "60d"

    ticker = yf.Ticker(symbol)
    hist = ticker.history(period=yf_period, interval=interval)

    if hist.empty:
        msg = f"yfinance returned empty data for {symbol}/{timeframe}"
        raise RuntimeError(msg)

    # Standardize column names
    hist = hist.rename(
        columns={
            "Open": "open",
            "High": "high",
            "Low": "low",
            "Close": "close",
            "Volume": "volume",
        }
    )

    # Keep only OHLCV columns
    available_cols = [
        c for c in ["open", "high", "low", "close", "volume"] if c in hist.columns
    ]
    hist = hist[available_cols]

    for col in available_cols:
        hist[col] = pd.to_numeric(hist[col], errors="coerce")

    # Ensure UTC timezone on index
    if hist.index.tz is None:
        hist.index = hist.index.tz_localize("UTC")

    # yfinance has no native 4h interval (mapped to 1h) — resample the 1h
    # bars into genuine 4h candles so "4h" indicators are not computed from
    # 1h data stored under the "4h" cache key.
    if timeframe == "4h" and interval == "1h":
        agg_map = {
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
        }
        if "volume" in hist.columns:
            agg_map["volume"] = "sum"
        hist = (
            hist.resample("4h")
            .agg(agg_map)
            .dropna(subset=["open", "high", "low", "close"])
        )

    return hist


async def fetch_ohlcv(
    symbol: str,
    asset_type: str,
    timeframe: str,
    min_candles: int = 200,
) -> pd.DataFrame:
    """Fetch OHLCV data with Supabase cache layer.

    1. Check cache for fresh data
    2. On cache miss: fetch from API (Binance for crypto, yfinance for stock)
    3. Write fetched data to cache
    4. Validate minimum candle count

    Args:
        symbol: Trading symbol (e.g., "BTCUSDT", "AAPL").
        asset_type: "crypto" or "stock".
        timeframe: Candle interval (e.g., "4h", "1d").
        min_candles: Minimum required candles (default 200).

    Returns:
        DataFrame with OHLCV columns and datetime index.

    Raises:
        ValueError: For unknown asset_type.
        RuntimeError: On API errors.
        TimeoutError: On timeout.
    """
    # Step 1: Check cache
    cached = _check_cache(symbol, timeframe)
    if cached is not None and len(cached) >= min_candles:
        log(
            "INFO",
            AGENT_NAME,
            "Using cached OHLCV data",
            symbol=symbol,
            timeframe=timeframe,
            candles=len(cached),
        )
        return cached

    # Step 2: Fetch from API
    log(
        "INFO",
        AGENT_NAME,
        "Cache miss -- fetching from API",
        symbol=symbol,
        timeframe=timeframe,
        asset_type=asset_type,
    )

    if asset_type == "crypto":
        loop = asyncio.get_running_loop()
        df = await loop.run_in_executor(
            None,
            _fetch_binance_ohlcv,
            symbol,
            timeframe,
            500,
        )
    elif asset_type == "us_stock":
        loop = asyncio.get_running_loop()
        df = await loop.run_in_executor(
            None,
            _fetch_yfinance_ohlcv,
            symbol,
            timeframe,
            "1y",
        )
    elif asset_type == "gulf_stock":
        # Gulf stocks: PRIMARY (Marketaux) → FALLBACK (SAHMK)
        from agents.technical_analysis.data_sources.marketaux_fetcher import (
            get_gulf_ohlcv as _mx_ohlcv,
        )
        from agents.technical_analysis.data_sources.sahmk_fetcher import (
            get_historical_ohlcv_fallback as _sahmk_ohlcv,
        )

        # Step 1: Try PRIMARY source (Marketaux)
        data = await _mx_ohlcv(symbol, timeframe, limit=500)

        # Step 2: If PRIMARY fails, try FALLBACK (SAHMK)
        if data is None:
            log(
                "INFO",
                AGENT_NAME,
                "marketaux_unavailable_switching_to_sahmk",
                symbol=symbol,
            )
            # Strip .SR suffix for SAHMK (e.g. '2222.SR' → '2222')
            sahmk_symbol = symbol.replace(".SR", "")
            data = await _sahmk_ohlcv(sahmk_symbol, timeframe, limit=500)

        # Step 3: If both fail, log and raise
        if data is None:
            log(
                "ERROR",
                AGENT_NAME,
                "all_gulf_data_sources_failed",
                symbol=symbol,
                primary="marketaux",
                fallback="sahmk",
            )
            msg = f"All Gulf data sources failed for {symbol}"
            raise RuntimeError(msg)

        df = pd.DataFrame(data)
        if "open_time" in df.columns:
            df["open_time"] = pd.to_datetime(df["open_time"], utc=True)
            df = df.set_index("open_time")
        for col in ("open", "high", "low", "close", "volume"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
    elif asset_type == "stock":
        # Legacy "stock" type — treat as US stock
        loop = asyncio.get_running_loop()
        df = await loop.run_in_executor(
            None,
            _fetch_yfinance_ohlcv,
            symbol,
            timeframe,
            "1y",
        )
    else:
        msg = f"Unknown asset_type: {asset_type}"
        raise ValueError(msg)

    # Step 3: Write to cache
    _write_cache(symbol, timeframe, df)

    # Step 4: Validate minimum candles
    if len(df) < min_candles:
        log(
            "WARNING",
            AGENT_NAME,
            "Insufficient candles fetched",
            symbol=symbol,
            timeframe=timeframe,
            fetched=len(df),
            required=min_candles,
        )

    return df


async def fetch_single_tf(
    symbol: str, asset_type: str, timeframe: str
) -> tuple[str, pd.DataFrame]:
    """Helper to fetch data and return the timeframe along with the dataframe."""
    df = await fetch_ohlcv(symbol, asset_type, timeframe)
    return timeframe, df
