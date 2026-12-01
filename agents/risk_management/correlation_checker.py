"""
Correlation Checker — يتحقق من ارتباط الأصل بالمراكز المفتوحة الحالية.

Task B: نظام مدرَّج بدلاً من الرفض الصارم عند 0.70:
  - corr ≥ 0.85 → رفض صارم (hard reject)
  - 0.70 ≤ corr < 0.85 → سماح بـ 40% من الحجم (soft reduce)
  - corr < 0.70 → سماح كامل
"""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np

from shared.logger import log
from shared.risk_constants import (
    CORRELATION_LOOKBACK_DAYS,
    CORRELATION_SOFT_SIZE_MULTIPLIER,
    MAX_CORRELATION_HARD_REJECT,
    MAX_CORRELATION_SOFT_REDUCE,
    MIN_CORRELATION_DATA_POINTS,
)
from shared.supabase_client import get_supabase_client


def calculate_pearson_correlation(
    prices_a: list[float], prices_b: list[float]
) -> float:
    try:
        if not prices_a or not prices_b:
            return 0.0
        length = min(len(prices_a), len(prices_b))

        if length < MIN_CORRELATION_DATA_POINTS:
            log(
                "DEBUG",
                "risk_management",
                f"[CORRELATION] Insufficient data: {length} points (min: {MIN_CORRELATION_DATA_POINTS})",
            )
            return 0.0
        a = np.array(prices_a[-length:])
        b = np.array(prices_b[-length:])
        if np.std(a) == 0 or np.std(b) == 0:
            return float("nan")
        corr = np.corrcoef(a, b)[0, 1]
        if np.isnan(corr):
            return float("nan")
        return float(corr)
    except Exception:
        return float("nan")


def get_price_series(
    symbol: str, asset_type: str, days: int = CORRELATION_LOOKBACK_DAYS
) -> list[float]:
    try:
        client = get_supabase_client()
        result = (
            client.table("ohlcv_cache")
            .select("close, open_time")
            .eq("symbol", symbol)
            .eq("timeframe", "1d")
            .order("open_time", desc=True)
            .limit(days)
            .execute()
        )
        if not result.data:
            return []
        data = sorted(result.data, key=lambda x: x["open_time"])
        return [float(row["close"]) for row in data]
    except Exception as e:
        log(
            "WARNING",
            "risk_management",
            f"Failed to get price series for {symbol}: {e}",
        )
        return []


def get_price_series_batch(
    symbols: list[str], days: int = CORRELATION_LOOKBACK_DAYS
) -> dict[str, list[float]]:
    """Fetch daily close series for multiple symbols in a single query (avoids N+1)."""
    series: dict[str, list[float]] = {sym: [] for sym in symbols}
    if not symbols:
        return series
    try:
        client = get_supabase_client()
        result = (
            client.table("ohlcv_cache")
            .select("symbol, close, open_time")
            .in_("symbol", symbols)
            .eq("timeframe", "1d")
            .order("open_time", desc=True)
            .limit(days * len(symbols))
            .execute()
        )
        rows_by_symbol: dict[str, list[dict]] = {sym: [] for sym in symbols}
        for row in result.data or []:
            sym = row.get("symbol")
            if sym in rows_by_symbol:
                rows_by_symbol[sym].append(row)
        for sym, rows in rows_by_symbol.items():
            ordered = sorted(rows, key=lambda x: x["open_time"])[-days:]
            series[sym] = [float(r["close"]) for r in ordered]
        return series
    except Exception as e:
        log("WARNING", "risk_management", f"Failed to batch-get price series: {e}")
        return series


def check_correlation_with_open_positions(new_symbol: str, asset_type: str) -> dict:
    """
    Task B: نظام مدرَّج للارتباط.

    Returns:
        {
            "allowed": bool,
            "size_multiplier": float,   # 1.0 = كامل, 0.40 = مخفّض, 0.0 = رفض
            "reason": str,
            "max_correlation": float,
            "conflicting_symbol": str | None,
            "correlation": float | None,
        }
    """
    try:
        client = get_supabase_client()
        result = (
            client.table("trades")
            .select("symbol, asset_type")
            .eq("status", "open")
            .execute()
        )
        open_trades = result.data or []

        if not open_trades:
            return {
                "allowed": True,
                "size_multiplier": 1.0,
                "reason": "no_open_positions",
                "max_correlation": 0.0,
            }

        open_symbols = {t["symbol"]: t.get("asset_type", "crypto") for t in open_trades}

        if new_symbol in open_symbols:
            return {
                "allowed": False,
                "size_multiplier": 0.0,
                "reason": "already_have_position",
                "conflicting_symbol": new_symbol,
                "correlation": 1.0,
            }

        new_prices = get_price_series(new_symbol, asset_type)
        if len(new_prices) < MIN_CORRELATION_DATA_POINTS:
            return {
                "allowed": False,
                "size_multiplier": 0.0,
                "reason": "insufficient_new_symbol_price_data",
                "max_correlation": None,
                "error": True,
            }

        max_corr = 0.0
        max_corr_symbol: str | None = None
        correlated_pairs = []

        open_series = get_price_series_batch(list(open_symbols.keys()))

        for open_sym in open_symbols:
            open_prices = open_series.get(open_sym, [])
            if len(open_prices) < MIN_CORRELATION_DATA_POINTS:
                return {
                    "allowed": False,
                    "size_multiplier": 0.0,
                    "reason": f"insufficient_price_data:{open_sym}",
                    "conflicting_symbol": open_sym,
                    "max_correlation": None,
                    "error": True,
                }
            corr = calculate_pearson_correlation(new_prices, open_prices)
            if not np.isfinite(corr):
                return {
                    "allowed": False,
                    "size_multiplier": 0.0,
                    "reason": f"invalid_correlation:{open_sym}",
                    "conflicting_symbol": open_sym,
                    "max_correlation": None,
                    "error": True,
                }
            update_correlation_cache(new_symbol, open_sym, corr)

            correlated_pairs.append({"symbol": open_sym, "correlation": corr})
            if corr > max_corr:
                max_corr = corr
                max_corr_symbol = open_sym

            # Hard reject — ارتباط شديد جداً
            if corr >= MAX_CORRELATION_HARD_REJECT:
                log(
                    "WARNING",
                    "risk_management",
                    f"[CORRELATION] Hard reject {new_symbol}: corr={corr:.2f} ≥ {MAX_CORRELATION_HARD_REJECT} "
                    f"with {open_sym}",
                )
                return {
                    "allowed": False,
                    "size_multiplier": 0.0,
                    "reason": f"Correlation {corr:.2f} ≥ {MAX_CORRELATION_HARD_REJECT} — hard reject",
                    "conflicting_symbol": open_sym,
                    "correlation": corr,
                    "max_correlation": corr,
                }

        # Soft reduce — ارتباط متوسط: سماح بحجم مخفّض
        if max_corr >= MAX_CORRELATION_SOFT_REDUCE:
            log(
                "INFO",
                "risk_management",
                f"[CORRELATION] Soft reduce {new_symbol}: corr={max_corr:.2f} — size → {CORRELATION_SOFT_SIZE_MULTIPLIER:.0%}",
            )
            return {
                "allowed": True,
                "size_multiplier": CORRELATION_SOFT_SIZE_MULTIPLIER,
                "reason": f"Correlation {max_corr:.2f} — size reduced to {CORRELATION_SOFT_SIZE_MULTIPLIER:.0%}",
                "conflicting_symbol": max_corr_symbol,
                "correlation": max_corr,
                "max_correlation": max_corr,
            }

        # سماح كامل
        return {
            "allowed": True,
            "size_multiplier": 1.0,
            "reason": f"Correlation {max_corr:.2f} — no restriction",
            "max_correlation": max_corr,
            "correlated_pairs": correlated_pairs,
        }

    except Exception as e:
        log(
            "ERROR",
            "risk_management",
            f"[CORRELATION] Critical error in correlation check: {e}",
        )
        return {
            "allowed": False,
            "size_multiplier": 0.0,
            "reason": f"correlation_check_failed: {e}",
            "error": True,
        }


def update_correlation_cache(symbol_a: str, symbol_b: str, correlation: float) -> None:
    try:
        client = get_supabase_client()
        sym1, sym2 = sorted([symbol_a, symbol_b])
        client.table("asset_correlations").upsert(
            {
                "symbol_a": sym1,
                "symbol_b": sym2,
                "correlation_coefficient": correlation,
                "period_days": CORRELATION_LOOKBACK_DAYS,
                "calculated_at": datetime.now(UTC).isoformat(),
            },
            on_conflict="symbol_a,symbol_b",
        ).execute()
    except Exception as e:
        log(
            "WARNING",
            "risk_management",
            f"[CORRELATION] Failed to cache correlation {symbol_a}-{symbol_b}: {e}",
        )
