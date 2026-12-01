"""Technical indicator calculations using pandas-ta.

Computes RSI, MACD, Bollinger Bands, EMA, ATR, ADX, Stochastic RSI,
and volume analysis (OBV + volume MA + trend classification).

All indicator results are returned as IndicatorResult dataclass
matching the TechnicalReport fields in data-model.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import cast

import pandas as pd

from shared.logger import log
from shared.risk_constants import (
    ADX_RANGING_MAX,
    ADX_TRENDING_MIN,
    ADX_WEAK_TREND_MAX,
    ADX_WEAK_TREND_MIN,
    MTF_ALL_ALIGNED_BONUS,
    MTF_NONE_ALIGNED_PENALTY,
    MTF_ONE_ALIGNED_PENALTY,
    MTF_TIMEFRAMES,
    MTF_TWO_ALIGNED_BONUS,
    REGIME_HIGH_VOLATILITY_PENALTY,
    REGIME_RANGING_SCORE_PENALTY,
    REGIME_TRENDING_SCORE_BONUS,
    VWAP_ABOVE_BONUS,
    VWAP_BELOW_PENALTY,
    VWAP_FAR_ABOVE_PENALTY,
    VWAP_FAR_THRESHOLD_PCT,
    WEAK_TREND_SCORE_PENALTY,
)

AGENT_NAME = "technical_analysis"
MIN_CANDLES = 200


@dataclass
class IndicatorResult:
    """Internal structure produced by calculate_indicators().

    All fields match TechnicalReport entity in data-model.md.
    """

    rsi: Decimal
    macd_value: Decimal
    macd_signal: Decimal
    macd_histogram: Decimal
    bollinger_upper: Decimal
    bollinger_middle: Decimal
    bollinger_lower: Decimal
    ema_9: Decimal
    ema_21: Decimal
    ema_50: Decimal
    ema_200: Decimal
    atr: Decimal
    adx: Decimal
    stochastic_rsi: Decimal
    volume_trend: str  # "increasing", "decreasing", or "flat"
    obv: Decimal
    volume_ma: Decimal

    # Task 1: Market Regime
    market_regime: str = "TRENDING"
    bollinger_width: Decimal = Decimal("0")
    bollinger_width_avg: Decimal = Decimal("0")
    atr_avg_14: Decimal = Decimal("0")
    atr_ratio: Decimal = Decimal("1")
    regime_score_adjustment: Decimal = Decimal("0")
    regime_details: str = ""

    # Task 2: VWAP
    vwap: Decimal | None = None
    vwap_distance_pct: Decimal = Decimal("0")
    vwap_score_adjustment: Decimal = Decimal("0")
    vwap_signal: str = "unavailable"

    # Task 3: MTF
    mtf_alignment: dict = field(default_factory=dict)
    mtf_score: Decimal = Decimal("0")
    mtf_score_adjustment: Decimal = Decimal("0")
    mtf_consensus: str = "unavailable"
    bullish_tf_count: int = 0
    bearish_tf_count: int = 0


def detect_market_regime(df: pd.DataFrame, atr: float, adx: float) -> dict:
    """كاشف نظام السوق: TRENDING / RANGING / HIGH_VOLATILITY"""
    try:
        # 1. Bollinger Width — flexible column detection for any pandas-ta naming
        bb_cols = [c for c in df.columns if c.upper().startswith("BB")]
        bbu_col = next(
            (c for c in bb_cols if "U" in c.upper() and "M" not in c.upper()), None
        )
        bbl_col = next(
            (c for c in bb_cols if c.upper().endswith("L") or "L_" in c.upper()), None
        )
        bbm_col = next(
            (
                c
                for c in bb_cols
                if "M" in c.upper() and "U" not in c.upper() and "L" not in c.upper()
            ),
            None,
        )

        if bbu_col and bbl_col and bbm_col:
            bw = (df[bbu_col] - df[bbl_col]) / df[bbm_col].replace(0, float("nan"))
            bollinger_width = (
                float(bw.iloc[-1]) if not bw.empty and not pd.isna(bw.iloc[-1]) else 0.0
            )
            bollinger_width_avg = (
                float(bw.tail(BOLLINGER_WIDTH_AVG_WINDOW).mean())
                if len(bw) >= BOLLINGER_WIDTH_AVG_WINDOW
                else bollinger_width
            )
        else:
            log(
                "WARNING",
                AGENT_NAME,
                f"[REGIME] Bollinger columns not found. Available BB cols: {bb_cols}",
            )
            bollinger_width = 0.0
            bollinger_width_avg = 0.0

        # 2. ATR Ratio — prefer the ATRr_ (relative) column over a generic
        # ATR_* prefix; pandas-ta can emit ATRr_ and ATRp_ side by side and
        # blindly taking the first match silently picked the wrong series
        # (CODE_REVIEW_FINDINGS 7.6).
        atr_ratio_cols = [c for c in df.columns if c.startswith("ATRr_")]
        atr_fallback_cols = [c for c in df.columns if c.startswith("ATR_")]
        atr_col = atr_ratio_cols or atr_fallback_cols
        if atr_col:
            atr_series = df[atr_col[0]].dropna()
            # إصلاح بوابة فقط — الملف مُهجَر بقرار §3.3
            atr_avg_14 = (
                float(cast("float", atr_series.tail(14).mean()))
                if len(atr_series) >= 14
                else atr
            )
        else:
            atr_avg_14 = atr if atr > 0 else 1.0

        atr_ratio = atr / atr_avg_14 if atr_avg_14 > 0 else 1.0

        # 3. تصنيف النظام (بالترتيب)
        if atr_ratio >= 1.5:
            regime = "HIGH_VOLATILITY"
            adjustment = REGIME_HIGH_VOLATILITY_PENALTY
            details = f"ATR ratio {atr_ratio:.2f}x above average — high volatility"
        elif adx >= ADX_TRENDING_MIN and bollinger_width > bollinger_width_avg:
            regime = "TRENDING"
            adjustment = REGIME_TRENDING_SCORE_BONUS
            details = f"ADX={adx:.1f}, BB width expanding — strong trend"
        elif ADX_WEAK_TREND_MIN <= adx < ADX_WEAK_TREND_MAX:
            regime = "WEAK_TREND"
            adjustment = WEAK_TREND_SCORE_PENALTY
            details = f"ADX={adx:.1f} — weak trend, use smaller size and tighter SL"
        elif adx < ADX_RANGING_MAX:
            regime = "RANGING"
            adjustment = REGIME_RANGING_SCORE_PENALTY
            details = f"ADX={adx:.1f} — ranging/sideways market"
        else:
            regime = "TRENDING"
            adjustment = REGIME_TRENDING_SCORE_BONUS
            details = f"ADX={adx:.1f} — moderate trend"

        return {
            "market_regime": regime,
            "bollinger_width": Decimal(str(round(bollinger_width, 8))),
            "bollinger_width_avg": Decimal(str(round(bollinger_width_avg, 8))),
            "atr_avg_14": Decimal(str(round(atr_avg_14, 8))),
            "atr_ratio": Decimal(str(round(atr_ratio, 4))),
            "regime_score_adjustment": Decimal(str(adjustment)),
            "regime_details": details,
        }

    except Exception as e:
        log("WARNING", AGENT_NAME, f"[REGIME] Detection failed: {e}")
        return {
            "market_regime": "TRENDING",
            "bollinger_width": Decimal("0"),
            "bollinger_width_avg": Decimal("0"),
            "atr_avg_14": Decimal(str(atr)),
            "atr_ratio": Decimal("1"),
            "regime_score_adjustment": Decimal("0"),
            "regime_details": "detection_failed_defaulting_to_trending",
        }


def _as_series(frame: pd.DataFrame, column: str) -> pd.Series:
    """Return a single DataFrame column as a Series.

    ``frame[column]`` returns a DataFrame when the label matches duplicate
    columns; guard against that so every downstream consumer receives a real
    ``pd.Series`` (raises → outer try/except → fail-safe default).
    """
    col = frame[column]
    if not isinstance(col, pd.Series):
        raise ValueError(
            f"Expected a single column '{column}', got duplicate/ambiguous columns"
        )
    return col


def calculate_vwap(df: pd.DataFrame) -> dict:
    """حساب VWAP اليومي وتقييم موقع السعر منه"""
    try:
        required = ["high", "low", "close", "volume"]
        df_cols_lower = {c.lower(): c for c in df.columns}
        missing = [c for c in required if c not in df_cols_lower]
        if missing:
            return {
                "vwap": None,
                "vwap_distance_pct": Decimal("0"),
                "vwap_score_adjustment": Decimal("0"),
                "vwap_signal": "unavailable",
            }

        high = _as_series(df, df_cols_lower["high"])
        low = _as_series(df, df_cols_lower["low"])
        close = _as_series(df, df_cols_lower["close"])
        volume = _as_series(df, df_cols_lower["volume"])

        if volume.sum() == 0:
            return {
                "vwap": None,
                "vwap_distance_pct": Decimal("0"),
                "vwap_score_adjustment": Decimal("0"),
                "vwap_signal": "no_volume",
            }

        def _session_vwap(
            high_s: pd.Series, low_s: pd.Series, close_s: pd.Series, volume_s: pd.Series
        ) -> float:
            typical_price = (high_s + low_s + close_s) / 3
            return float(
                (typical_price * volume_s).cumsum().iloc[-1]
                / volume_s.cumsum().iloc[-1]
            )

        # Daily VWAP: the signal thresholds (VWAP_FAR_THRESHOLD_PCT) were
        # calibrated for a daily VWAP, but computing over the whole frame
        # (~500 4h candles ≈ 83 days) measures a different statistic. Use the
        # most recent calendar day's session VWAP when it has enough bars;
        # fall back to the whole series otherwise (CODE_REVIEW_FINDINGS 7.6).
        vwap: float | None = None
        if isinstance(df.index, pd.DatetimeIndex):
            dates = [ts.date() for ts in df.index]
            last_date = dates[-1]
            # Positional iloc indexing is unambiguous for both typing and
            # alignment (a positional bool mask against a DatetimeIndex frame
            # raises IndexingError, and stubs type __getitem__ as a union).
            day_positions = [i for i, d in enumerate(dates) if d == last_date]
            day_high, day_low, day_close, day_vol = (
                high.iloc[day_positions],
                low.iloc[day_positions],
                close.iloc[day_positions],
                volume.iloc[day_positions],
            )
            if len(day_high) >= 2 and day_vol.sum() > 0:
                vwap = _session_vwap(day_high, day_low, day_close, day_vol)
        if vwap is None:
            vwap = _session_vwap(high, low, close, volume)

        current_price = float(close.iloc[-1])
        vwap_distance_pct = ((current_price - vwap) / vwap) * 100

        if vwap_distance_pct > VWAP_FAR_THRESHOLD_PCT:
            adjustment = VWAP_FAR_ABOVE_PENALTY
            signal = "above_extended"
        elif 0 <= vwap_distance_pct <= VWAP_FAR_THRESHOLD_PCT:
            adjustment = VWAP_ABOVE_BONUS
            signal = "above"
        else:
            adjustment = VWAP_BELOW_PENALTY
            signal = "below"

        return {
            "vwap": Decimal(str(round(vwap, 8))),
            "vwap_distance_pct": Decimal(str(round(vwap_distance_pct, 4))),
            "vwap_score_adjustment": Decimal(str(adjustment)),
            "vwap_signal": signal,
        }

    except Exception as e:
        log("WARNING", AGENT_NAME, f"[VWAP] Calculation failed: {e}")
        return {
            "vwap": None,
            "vwap_distance_pct": Decimal("0"),
            "vwap_score_adjustment": Decimal("0"),
            "vwap_signal": "error",
        }


def calculate_mtf_alignment(tf_data: dict) -> dict:
    try:
        timeframes = MTF_TIMEFRAMES
        alignment = {}
        bullish_count = 0
        bearish_count = 0

        for tf in timeframes:
            tf_info = tf_data.get(tf)
            if tf_info is None:
                alignment[tf] = "unavailable"
                continue

            close = tf_info.get("close", 0)
            ema21 = tf_info.get("ema21", 0)
            macd_hist = tf_info.get("macd_histogram", 0)

            if close > ema21 and macd_hist > 0:
                alignment[tf] = "bullish"
                bullish_count += 1
            elif close < ema21 and macd_hist < 0:
                alignment[tf] = "bearish"
                bearish_count += 1
            else:
                alignment[tf] = "neutral"

        available = sum(1 for v in alignment.values() if v != "unavailable")

        if available == 0:
            adjustment = 0.0
            consensus = "unavailable"
        elif bullish_count == available:
            adjustment = MTF_ALL_ALIGNED_BONUS
            consensus = "strong_bullish"
        elif bullish_count >= 2 and bullish_count > bearish_count:
            adjustment = MTF_TWO_ALIGNED_BONUS
            consensus = "bullish"
        elif bearish_count == available:
            adjustment = MTF_NONE_ALIGNED_PENALTY
            consensus = "bearish"
        elif bearish_count >= 2 and bearish_count > bullish_count:
            adjustment = -abs(MTF_TWO_ALIGNED_BONUS)
            consensus = "bearish"
        elif bullish_count > 0 or bearish_count > 0:
            adjustment = MTF_ONE_ALIGNED_PENALTY
            consensus = "mixed"
        else:
            adjustment = 0.0
            consensus = "neutral"

        return {
            "mtf_alignment": alignment,
            "mtf_score": Decimal(str(float(bullish_count))),
            "mtf_score_adjustment": Decimal(str(adjustment)),
            "mtf_consensus": consensus,
            "bullish_tf_count": bullish_count,
            "bearish_tf_count": bearish_count,
        }

    except Exception as e:
        log("WARNING", AGENT_NAME, f"[MTF] Alignment calculation failed: {e}")
        return {
            "mtf_alignment": {},
            "mtf_score": Decimal("0"),
            "mtf_score_adjustment": Decimal("0"),
            "mtf_consensus": "unavailable",
            "bullish_tf_count": 0,
            "bearish_tf_count": 0,
        }


def _to_decimal(value: float | int | None) -> Decimal:
    """Convert a numeric value to Decimal, handling NaN/None.

    ``pd.Timestamp`` is intentionally NOT supported: it has no ``__float__``
    (``float(ts)`` raises ``TypeError``), so declaring it here would be a lie.
    """
    if value is None or pd.isna(value):
        return Decimal("0")
    return Decimal(str(round(float(value), 6)))


def _classify_volume_trend(obv_current: float, obv_ma: float) -> str:
    """Classify volume trend based on OBV vs its moving average."""
    if obv_ma == 0:
        return "flat"
    pct_diff = (obv_current - obv_ma) / abs(obv_ma) * 100
    if pct_diff > 5:
        return "increasing"
    if pct_diff < -5:
        return "decreasing"
    return "flat"


# Minimum number of Bollinger width samples used for the regime average.
BOLLINGER_WIDTH_AVG_WINDOW = 20

# Column-resolution tolerances (P3-5): pandas-ta column naming has changed
# across releases (e.g. ATRr_ vs ATR_, BBU_20_2.0_2.0 vs BBU_20_2.0), so every
# indicator column is resolved by canonical name first, then by prefix
# fallback — instead of hardcoding one literal name per indicator.
_INDICATOR_COLUMN_PREFIXES: dict[str, tuple[str, ...]] = {
    "rsi": ("RSI_14", "RSI_"),
    "macd": ("MACD_12_26_9", "MACD_"),
    "macd_signal": ("MACDs_12_26_9", "MACDs_"),
    "macd_histogram": ("MACDh_12_26_9", "MACDh_"),
    "atr": ("ATRr_14", "ATRr_", "ATR_"),
    "adx": ("ADX_14", "ADX_"),
    "stoch_rsi": ("STOCHRSIk_14_14_3_3", "STOCHRSIk_"),
    "obv": ("OBV",),
    "volume_ma": ("VOL_SMA_20", "VOL_SMA_"),
}


def _find_column(columns: pd.Index | list[str], *candidates: str) -> str | None:
    """Resolve a pandas-ta output column across naming variants (P3-5).

    Tries each candidate as an exact name first, then as a prefix, in the
    given order of preference. Returns None when nothing matches.
    """
    for candidate in candidates:
        if candidate in columns:
            return candidate
    for candidate in candidates:
        for col in columns:
            if str(col).startswith(candidate):
                return str(col)
    return None


def _get_bollinger_value(last: pd.Series, band: str) -> Decimal:
    """Read Bollinger columns across pandas-ta naming variants."""
    candidates = (f"{band}_20_2.0_2.0", f"{band}_20_2.0", f"{band}_")
    resolved = _find_column(last.index, *candidates)
    if resolved is not None:
        value = last.get(resolved)
        if value is not None and not pd.isna(value):
            return _to_decimal(value)
    return Decimal("0")


def calculate_indicators(df: pd.DataFrame) -> IndicatorResult:
    """Calculate all 8+ technical indicators from OHLCV DataFrame.

    Uses pandas-ta .ta accessor for indicator computation.
    NaN values from warmup periods are handled by using the last valid value.

    Args:
        df: DataFrame with columns: open, high, low, close, volume.
            Must have at least 200 rows for reliable results.

    Returns:
        IndicatorResult with all indicator values.

    Raises:
        ValueError: If DataFrame has fewer than MIN_CANDLES rows.
    """
    if len(df) < MIN_CANDLES:
        msg = f"Insufficient data: {len(df)} rows, need at least {MIN_CANDLES}"
        raise ValueError(msg)

    # Lazy import pandas-ta to register .ta accessor
    # (numba/llvmlite may not be available in all environments)
    import pandas_ta  # noqa: F401 — registers .ta accessor on DataFrame

    # Add all pandas-ta indicators
    # RSI(14)
    df.ta.rsi(length=14, append=True)

    # MACD(12, 26, 9)
    df.ta.macd(fast=12, slow=26, signal=9, append=True)

    # Bollinger Bands(20, 2)
    df.ta.bbands(length=20, std=2, append=True)

    # EMAs
    df.ta.ema(length=9, append=True)
    df.ta.ema(length=21, append=True)
    df.ta.ema(length=50, append=True)
    df.ta.ema(length=200, append=True)

    # ATR(14)
    df.ta.atr(length=14, append=True)

    # ADX(14)
    df.ta.adx(length=14, append=True)

    # Stochastic RSI
    df.ta.stochrsi(length=14, append=True)

    # OBV (On Balance Volume)
    df.ta.obv(append=True)

    # Volume MA(20)
    df.ta.sma(length=20, close="volume", append=True, prefix="VOL")

    # Get last row values (using ffill to handle NaN from warmup)
    last = df.ffill().iloc[-1]

    # Extract indicator values — resolve columns across pandas-ta naming
    # variants (P3-5) and warn loudly when an expected column is missing
    # instead of silently returning Decimal("0").
    def _resolved_decimal(key: str) -> Decimal:
        candidates = _INDICATOR_COLUMN_PREFIXES[key]
        col = _find_column(df.columns, *candidates)
        if col is None:
            log(
                "WARNING",
                AGENT_NAME,
                f"Indicator column not found for '{key}' — tried {candidates}; pandas-ta naming may have changed",
                available_columns=[
                    str(c)
                    for c in df.columns
                    if c not in ("open", "high", "low", "close", "volume")
                ],
            )
            return Decimal("0")
        return _to_decimal(last.get(col))

    rsi = _resolved_decimal("rsi")

    macd_value = _resolved_decimal("macd")
    macd_signal = _resolved_decimal("macd_signal")
    macd_histogram = _resolved_decimal("macd_histogram")

    bb_upper = _get_bollinger_value(last, "BBU")
    bb_middle = _get_bollinger_value(last, "BBM")
    bb_lower = _get_bollinger_value(last, "BBL")
    ema_9 = _to_decimal(last.get("EMA_9"))
    ema_21 = _to_decimal(last.get("EMA_21"))
    ema_50 = _to_decimal(last.get("EMA_50"))
    ema_200 = _to_decimal(last.get("EMA_200"))

    atr = _resolved_decimal("atr")
    adx = _resolved_decimal("adx")

    stoch_rsi = _resolved_decimal("stoch_rsi")

    obv = _resolved_decimal("obv")
    volume_ma = _resolved_decimal("volume_ma")

    # Classify volume trend
    obv_float = float(obv)
    vol_ma_float = float(volume_ma)
    volume_trend = _classify_volume_trend(obv_float, vol_ma_float)

    result = IndicatorResult(
        rsi=rsi,
        macd_value=macd_value,
        macd_signal=macd_signal,
        macd_histogram=macd_histogram,
        bollinger_upper=bb_upper,
        bollinger_middle=bb_middle,
        bollinger_lower=bb_lower,
        ema_9=ema_9,
        ema_21=ema_21,
        ema_50=ema_50,
        ema_200=ema_200,
        atr=atr,
        adx=adx,
        stochastic_rsi=stoch_rsi,
        volume_trend=volume_trend,
        obv=obv,
        volume_ma=volume_ma,
    )

    regime_data = detect_market_regime(df, float(atr), float(adx))
    for k, v in regime_data.items():
        setattr(result, k, v)

    vwap_data = calculate_vwap(df)
    for k, v in vwap_data.items():
        setattr(result, k, v)

    log(
        "INFO",
        AGENT_NAME,
        "Indicators calculated",
        rsi=str(rsi),
        macd=str(macd_value),
        adx=str(adx),
        volume_trend=volume_trend,
    )

    return result
