"""
BTC Market Proxy — Task C

يقرأ من ohlcv_cache الموجود — لا API calls جديدة.
يستخدم EMA9/EMA21/ADX على إطار 4h لتحديد اتجاه BTC الكلي.

Fail-safe: إذا لا توجد بيانات → available=False ولا تأثير على الصفقة.
"""

from __future__ import annotations

import logging
from typing import Any

from shared.logger import log
from shared.risk_constants import (
    BTC_CACHE_LOOKBACK_CANDLES,
    BTC_PROXY_MIN_ADX,
    BTC_PROXY_TIMEFRAME,
)
from shared.supabase_client import get_supabase_client

logger = logging.getLogger(__name__)


def _ema(prices: list[float], period: int) -> list[float]:
    """Calculate EMA for a list of closing prices."""
    if not prices or len(prices) < period:
        return []
    k = 2.0 / (period + 1)
    result = [sum(prices[:period]) / period]
    for price in prices[period:]:
        result.append(price * k + result[-1] * (1 - k))
    return result


def _adx(
    highs: list[float], lows: list[float], closes: list[float], period: int = 14
) -> float:
    """ADX calculation using Wilder's smoothing (True ADX, not instantaneous DX).

    The previous implementation returned the raw DX value which is much noisier
    than the smoothed ADX.  ADX is the rolling average of DX, so thresholds
    calibrated to ADX (e.g. BTC_PROXY_MIN_ADX=20) were applied to the wrong
    statistic.
    """
    if len(highs) < 2 * period:
        return 0.0
    try:
        plus_dm_list: list[float] = []
        minus_dm_list: list[float] = []
        tr_list: list[float] = []
        for i in range(1, len(highs)):
            h_diff = highs[i] - highs[i - 1]
            l_diff = lows[i - 1] - lows[i]
            plus_dm_list.append(h_diff if h_diff > l_diff and h_diff > 0 else 0.0)
            minus_dm_list.append(l_diff if l_diff > h_diff and l_diff > 0 else 0.0)
            tr = max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
            tr_list.append(tr)

        # Wilder's smoothing (same as EMA with alpha = 1/period)
        def wilder_smooth(data: list[float], p: int) -> list[float]:
            if len(data) < p:
                return data
            result = [sum(data[:p])]
            for v in data[p:]:
                result.append(result[-1] - result[-1] / p + v)
            return result

        tr_smooth = wilder_smooth(tr_list, period)
        plus_smooth = wilder_smooth(plus_dm_list, period)
        minus_smooth = wilder_smooth(minus_dm_list, period)

        if not tr_smooth or tr_smooth[-1] == 0:
            return 0.0

        # Compute DX series from DI values
        dx_list: list[float] = []
        for i in range(len(tr_smooth)):
            if tr_smooth[i] == 0:
                continue
            plus_di = 100 * plus_smooth[i] / tr_smooth[i]
            minus_di = 100 * minus_smooth[i] / tr_smooth[i]
            di_sum = plus_di + minus_di
            if di_sum == 0:
                dx_list.append(0.0)
            else:
                dx_list.append(100 * abs(plus_di - minus_di) / di_sum)

        if len(dx_list) < period:
            return dx_list[-1] if dx_list else 0.0

        # ADX = Wilder's smoothed DX (the true ADX)
        adx_values = wilder_smooth(dx_list, period)
        return adx_values[-1] if adx_values else 0.0
    except Exception:
        return 0.0


async def get_btc_market_bias() -> dict[str, Any]:
    """
    يحلل اتجاه BTC على إطار 4h من ohlcv_cache.

    Returns:
        {
            "bias": "bullish" | "bearish" | "neutral",
            "btc_ema9": float,
            "btc_ema21": float,
            "btc_adx": float,
            "btc_close": float,
            "confidence": float,
            "reason": str,
            "available": bool,
        }

    منطق الإشارة:
      bullish: EMA9 > EMA21 AND close > EMA21 AND ADX ≥ BTC_PROXY_MIN_ADX
      bearish: EMA9 < EMA21 AND close < EMA21
      neutral: كل الحالات الأخرى

    Fail-safe: أي خطأ أو غياب بيانات → available=False → لا تأثير على الصفقة.
    """
    try:
        client = get_supabase_client()
        result = (
            client.table("ohlcv_cache")
            .select("open_time, open, high, low, close, volume")
            .eq("symbol", "BTCUSDT")
            .eq("timeframe", BTC_PROXY_TIMEFRAME)
            .order("open_time", desc=True)
            .limit(BTC_CACHE_LOOKBACK_CANDLES)
            .execute()
        )

        if not result.data or len(result.data) < 25:
            log(
                "warning",
                "btc_proxy",
                f"BTC proxy: insufficient data ({len(result.data) if result.data else 0} candles)",
            )
            return {
                "bias": "neutral",
                "available": False,
                "reason": "Insufficient BTC cache data",
                "btc_ema9": 0.0,
                "btc_ema21": 0.0,
                "btc_adx": 0.0,
                "btc_close": 0.0,
                "confidence": 0.0,
            }

        # Sort ascending (oldest first). supabase-py types `result.data` as a
        # generic JSON union; narrow each row to a dict so the sort key is
        # type-safe (rows from a `.select()` are always JSON objects).
        rows: list[dict[str, Any]] = [
            dict(r) for r in result.data if isinstance(r, dict)
        ]
        candles = sorted(rows, key=lambda x: str(x["open_time"]))

        closes = [float(c["close"]) for c in candles]
        highs = [float(c["high"]) for c in candles]
        lows = [float(c["low"]) for c in candles]

        ema9_series = _ema(closes, 9)
        ema21_series = _ema(closes, 21)

        if not ema9_series or not ema21_series:
            return {
                "bias": "neutral",
                "available": False,
                "reason": "Could not calculate EMAs",
                "btc_ema9": 0.0,
                "btc_ema21": 0.0,
                "btc_adx": 0.0,
                "btc_close": 0.0,
                "confidence": 0.0,
            }

        ema9 = ema9_series[-1]
        ema21 = ema21_series[-1]
        close = closes[-1]
        adx = _adx(highs, lows, closes)

        # Determine bias
        # N18 (verified): the gate is fully symmetric — BOTH directions
        # require ADX >= BTC_PROXY_MIN_ADX. The old asymmetric behaviour
        # (bearish without an ADX floor) is documented in
        # discovery-report.md and must not be reintroduced.
        if ema9 > ema21 and close > ema21 and adx >= BTC_PROXY_MIN_ADX:
            bias = "bullish"
            confidence = min(60 + adx, 90.0)
            reason = (
                f"BTC 4h bullish: EMA9({ema9:.0f}) > EMA21({ema21:.0f}), ADX={adx:.1f}"
            )
        elif ema9 < ema21 and close < ema21 and adx >= BTC_PROXY_MIN_ADX:
            bias = "bearish"
            confidence = min(50 + adx, 85.0)
            reason = f"BTC 4h bearish: EMA9({ema9:.0f}) < EMA21({ema21:.0f}), close below EMA21, ADX={adx:.1f}"
        else:
            bias = "neutral"
            confidence = 40.0
            reason = (
                f"BTC 4h neutral: EMA9={ema9:.0f}, EMA21={ema21:.0f}, ADX={adx:.1f}"
            )

        log(
            "info",
            "btc_proxy",
            f"BTC proxy result: {bias} (conf={confidence:.0f}%) — {reason}",
        )

        return {
            "bias": bias,
            "btc_ema9": ema9,
            "btc_ema21": ema21,
            "btc_adx": adx,
            "btc_close": close,
            "confidence": confidence,
            "reason": reason,
            "available": True,
        }

    except Exception as exc:
        log("error", "btc_proxy", f"BTC proxy failed: {exc}")
        return {
            "bias": "neutral",
            "available": False,
            "reason": f"BTC proxy error: {exc}",
            "btc_ema9": 0.0,
            "btc_ema21": 0.0,
            "btc_adx": 0.0,
            "btc_close": 0.0,
            "confidence": 0.0,
        }
