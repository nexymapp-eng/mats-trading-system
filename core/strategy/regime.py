"""Market-regime classification — zero I/O (P0-3, architecture rule C1).

Pure port of ``agents/technical_analysis/indicators.py::detect_market_regime``
(:91-159) for the new strategy core, consumed identically by trading-core and
the backtester (golden rule C2). The classification order and every details
string are verbatim:

1. ``atr_ratio >= thresholds.atr_spike`` → ``HIGH_VOLATILITY``
2. ``adx >= adx_trending and bw > bw_avg`` → ``TRENDING``
3. ``weak_low <= adx < weak_high`` → ``WEAK_TREND``
4. ``adx < ranging_max`` → ``RANGING``
5. otherwise → ``TRENDING`` (moderate trend)

Documented deviations from the legacy function (SESSION-P0-3 §2):
1. Thresholds are a mandatory ``RegimeThresholds`` argument read from
   ``params.yaml`` (``strategy.regime``: adx_trending 25, adx_weak [20, 25],
   adx_ranging_max 20, atr_spike 1.5) instead of the legacy
   ``shared/risk_constants`` imports (R5).
2. The legacy ``regime_score_adjustment`` multipliers (+5/-20/-4/-5,
   risk_constants.py:157-168) are NOT ported — they belong to the workflow's
   combined-score computation, which this session deliberately does not
   transfer; the new rules engine receives an already-adjusted score.
   Ownership is documented in SESSION-P0-3 §6.
3. ``shared.logger`` calls are dropped (C1); missing Bollinger columns
   fall back to zero width exactly like the legacy warning branch.
4. Returned numbers are floats (legacy returned ``Decimal(str(round(x,8)))``
   with the same rounding applied here).

Contract (C1/C6): inputs are DataFrames/floats, outputs are dataclasses;
no DB/HTTP/file/time access; identical inputs always yield identical
outputs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

import pandas as pd

__all__ = [
    "RegimeClassification",
    "RegimeThresholds",
    "atr_average_from_df",
    "bollinger_widths_from_df",
    "classify_regime",
]


@dataclass(frozen=True)
class RegimeThresholds:
    """ADX/ATR regime thresholds (boundaries shared with the weak band).

    Mirrors the validation of ``core/config/params.py::strategy.regime`` so
    a directly constructed instance is fail-closed too:

    - every value must be > 0;
    - ``ranging_max <= weak_low < weak_high`` (shared boundary with the
      weak band, params loader rule).

    Raises:
        ValueError: on any violated invariant.
    """

    adx_trending: float
    weak_low: float
    weak_high: float
    ranging_max: float
    atr_spike: float

    def __post_init__(self) -> None:
        for field_name in (
            "adx_trending",
            "weak_low",
            "weak_high",
            "ranging_max",
            "atr_spike",
        ):
            if getattr(self, field_name) <= 0:
                raise ValueError(
                    f"strategy.regime.{field_name} must be > 0, "
                    f"got {getattr(self, field_name)}"
                )
        if not self.ranging_max <= self.weak_low < self.weak_high:
            raise ValueError(
                "strategy.regime boundaries must satisfy "
                f"ranging_max ({self.ranging_max}) <= weak_low "
                f"({self.weak_low}) < weak_high ({self.weak_high})"
            )


@dataclass(frozen=True)
class RegimeClassification:
    """Result of the regime classifier (legacy return dict, :156-164)."""

    market_regime: str  # TRENDING / RANGING / WEAK_TREND / HIGH_VOLATILITY
    bollinger_width: float
    bollinger_width_avg: float
    atr_avg: float  # mean ATRr over the reference window (legacy atr_avg_14)
    atr_ratio: float  # current ATR / atr_avg
    details: str


def classify_regime(
    atr: float,
    atr_avg: float,
    adx: float,
    bollinger_width: float,
    bollinger_width_avg: float,
    thresholds: RegimeThresholds,
) -> RegimeClassification:
    """Classify the market regime (legacy order and strings verbatim).

    ``atr``/``atr_avg``/``adx`` come from the indicator pipeline (the caller
    computes ``atr_avg`` with :func:`atr_average_from_df` and the widths with
    :func:`bollinger_widths_from_df`).

    Args:
        atr: Current ATR value.
        atr_avg: Mean ATR over the reference window.
        adx: Current ADX value.
        bollinger_width: Latest (BB upper - BB lower) / BB middle.
        bollinger_width_avg: Mean width over the reference window.
        thresholds: Thresholds from ``params.yaml`` (mandatory).

    Returns:
        ``RegimeClassification`` with the regime label and the diagnostics
        the legacy function returned.

    Raises:
        ValueError: if ``atr <= 0`` or ``adx < 0`` (fail-closed inputs).
    """
    if atr <= 0:
        raise ValueError(f"atr must be > 0, got {atr}")
    if adx < 0:
        raise ValueError(f"adx must be >= 0, got {adx}")

    # Legacy ratio guard (indicators.py:132-133): atr / atr_avg if > 0 else 1.
    atr_ratio = atr / atr_avg if atr_avg > 0 else 1.0

    # Legacy branch order (indicators.py:133-153) — verbatim.
    if atr_ratio >= thresholds.atr_spike:
        regime = "HIGH_VOLATILITY"
        details = f"ATR ratio {atr_ratio:.2f}x above average — high volatility"
    elif adx >= thresholds.adx_trending and bollinger_width > bollinger_width_avg:
        regime = "TRENDING"
        details = f"ADX={adx:.1f}, BB width expanding — strong trend"
    elif thresholds.weak_low <= adx < thresholds.weak_high:
        regime = "WEAK_TREND"
        details = f"ADX={adx:.1f} — weak trend, use smaller size and tighter SL"
    elif adx < thresholds.ranging_max:
        regime = "RANGING"
        details = f"ADX={adx:.1f} — ranging/sideways market"
    else:
        regime = "TRENDING"
        details = f"ADX={adx:.1f} — moderate trend"

    return RegimeClassification(
        market_regime=regime,
        bollinger_width=round(bollinger_width, 8),
        bollinger_width_avg=round(bollinger_width_avg, 8),
        atr_avg=round(atr_avg, 8),
        atr_ratio=round(atr_ratio, 4),
        details=details,
    )


def bollinger_widths_from_df(df: pd.DataFrame, avg_window: int) -> tuple[float, float]:
    """Latest Bollinger width and its window mean from a BB-columned frame.

    Verbatim port of the legacy flexible column detection
    (indicators.py:100-112): any column starting with ``BB`` is sniffed for
    the upper/lower/middle band; the width is the last
    ``(upper - lower) / middle`` and the mean is taken over the last
    ``avg_window`` rows (legacy window 20). When the columns cannot be
    identified (or the middle is zero) the legacy fallback ``(0.0, 0.0)``
    is returned.

    Args:
        df: DataFrame containing BB band columns.
        avg_window: Rows averaged for the width mean (legacy 20).

    Raises:
        ValueError: if ``avg_window < 1``.
    """
    if avg_window < 1:
        raise ValueError(f"avg_window must be >= 1, got {avg_window}")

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
        if not bw.empty and not pd.isna(bw.iloc[-1]):
            bollinger_width = float(bw.iloc[-1])
        else:
            bollinger_width = 0.0
        bollinger_width_avg = (
            float(bw.tail(avg_window).mean())
            if len(bw) >= avg_window
            else bollinger_width
        )
    else:
        bollinger_width = 0.0
        bollinger_width_avg = 0.0

    return bollinger_width, bollinger_width_avg


def atr_average_from_df(
    df: pd.DataFrame, atr: float, avg_window: int
) -> tuple[float, float]:
    """Mean ATR over the reference window and the ATR/mean ratio.

    Verbatim port of the legacy ATR ratio block (indicators.py:119-132):
    relative ``ATRr_`` columns are preferred over generic ``ATR_`` columns
    (blindly taking the first match silently picked the wrong series —
    CODE_REVIEW_FINDINGS 7.6). With no ATR column the legacy fallback
    applies: the mean equals ``atr`` when positive, else 1.0 (keeping the
    ratio denominator non-zero).

    Args:
        df: DataFrame containing an ATR column (or not).
        atr: Current ATR value.
        avg_window: Rows averaged (legacy 14).

    Returns:
        ``(atr_avg, atr_ratio)`` where ``atr_ratio = atr / atr_avg if
        atr_avg > 0 else 1.0`` (legacy :132-133).

    Raises:
        ValueError: if ``avg_window < 1``.
    """
    if avg_window < 1:
        raise ValueError(f"avg_window must be >= 1, got {avg_window}")

    atr_ratio_cols = [c for c in df.columns if c.startswith("ATRr_")]
    atr_fallback_cols = [c for c in df.columns if c.startswith("ATR_")]
    atr_col = atr_ratio_cols or atr_fallback_cols
    if atr_col:
        # pandas-stubs widen ``df[col]`` to Series | DataFrame (multi-index);
        # a named single column is always a Series.
        atr_series = cast("pd.Series", df[atr_col[0]]).dropna()
        atr_avg = (
            float(atr_series.tail(avg_window).mean())
            if len(atr_series) >= avg_window
            else atr
        )
    else:
        atr_avg = atr if atr > 0 else 1.0

    atr_ratio = atr / atr_avg if atr_avg > 0 else 1.0
    return atr_avg, atr_ratio
