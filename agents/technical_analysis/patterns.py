"""Candlestick pattern detection, scoring, and support/resistance levels.

Uses TA-Lib via pandas-ta cdl_pattern for 61 candlestick patterns,
and scipy.signal for support/resistance level identification.

Pattern confidence values from TA-Lib:
  +100 = bullish pattern detected
  -100 = bearish pattern detected
   0   = no pattern detected

Pattern scoring assigns weighted points per pattern class, returning
a normalised pattern_score in [-1, +1] plus a human-readable summary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from shared.logger import log

AGENT_NAME = "technical_analysis"

# ───────────────────────────────────────────────────────────────────────────
# Pattern classification dictionaries (Strategy-2)
# ───────────────────────────────────────────────────────────────────────────

BULLISH_REVERSAL_PATTERNS: dict[str, dict[str, Any]] = {
    # Very strong reversal (+15 pts)
    "CDL_MORNINGSTAR": {
        "signal": "bullish",
        "strength": "very_strong",
        "points": 15,
        "desc": "Morning Star — strong bullish reversal",
    },
    "CDL_3WHITESOLDIERS": {
        "signal": "bullish",
        "strength": "very_strong",
        "points": 15,
        "desc": "Three White Soldiers — powerful bullish reversal",
    },
    "CDL_PIERCING": {
        "signal": "bullish",
        "strength": "strong",
        "points": 12,
        "desc": "Piercing Line — bullish reversal",
    },
    "CDL_BULLENGULFING": {
        "signal": "bullish",
        "strength": "strong",
        "points": 12,
        "desc": "Bullish Engulfing — strong bullish signal",
    },
    "CDL_MORNINGDOJISTAR": {
        "signal": "bullish",
        "strength": "strong",
        "points": 12,
        "desc": "Morning Doji Star — bullish reversal",
    },
    # Medium strength (+7-8 pts)
    "CDL_HAMMER": {
        "signal": "bullish",
        "strength": "medium",
        "points": 8,
        "desc": "Hammer — potential bottom reversal",
    },
    "CDL_INVERTEDHAMMER": {
        "signal": "bullish",
        "strength": "medium",
        "points": 7,
        "desc": "Inverted Hammer — possible reversal",
    },
    "CDL_DRAGONFLYDOJI": {
        "signal": "bullish",
        "strength": "medium",
        "points": 8,
        "desc": "Dragonfly Doji — bullish reversal signal",
    },
    "CDL_BULLISHHARAMI": {
        "signal": "bullish",
        "strength": "medium",
        "points": 7,
        "desc": "Bullish Harami — mild bullish reversal",
    },
    "CDL_TWEEZERSBOTTOM": {
        "signal": "bullish",
        "strength": "medium",
        "points": 8,
        "desc": "Tweezers Bottom — bullish reversal",
    },
    # Continuation (+6-10 pts)
    "CDL_RISINGTHREEMETHODS": {
        "signal": "bullish",
        "strength": "continuation",
        "points": 10,
        "desc": "Rising Three Methods — bullish continuation",
    },
    "CDL_TASUKIGAP": {
        "signal": "bullish",
        "strength": "continuation",
        "points": 6,
        "desc": "Tasuki Gap — bullish continuation",
    },
}

BEARISH_REVERSAL_PATTERNS: dict[str, dict[str, Any]] = {
    # Very strong reversal (+15 pts for bearish)
    "CDL_EVENINGSTAR": {
        "signal": "bearish",
        "strength": "very_strong",
        "points": 15,
        "desc": "Evening Star — strong bearish reversal",
    },
    "CDL_3BLACKCROWS": {
        "signal": "bearish",
        "strength": "very_strong",
        "points": 15,
        "desc": "Three Black Crows — powerful bearish reversal",
    },
    "CDL_DARKCLOUDCOVER": {
        "signal": "bearish",
        "strength": "strong",
        "points": 12,
        "desc": "Dark Cloud Cover — bearish reversal",
    },
    "CDL_BEARENGULFING": {
        "signal": "bearish",
        "strength": "strong",
        "points": 12,
        "desc": "Bearish Engulfing — strong bearish signal",
    },
    "CDL_EVENINGDOJISTAR": {
        "signal": "bearish",
        "strength": "strong",
        "points": 12,
        "desc": "Evening Doji Star — bearish reversal",
    },
    # Medium strength (+7-8 pts)
    "CDL_SHOOTINGSTAR": {
        "signal": "bearish",
        "strength": "medium",
        "points": 8,
        "desc": "Shooting Star — potential top reversal",
    },
    "CDL_HANGINGMAN": {
        "signal": "bearish",
        "strength": "medium",
        "points": 8,
        "desc": "Hanging Man — potential top reversal",
    },
    "CDL_GRAVESTONEDOJI": {
        "signal": "bearish",
        "strength": "medium",
        "points": 8,
        "desc": "Gravestone Doji — bearish reversal signal",
    },
    "CDL_BEARISHHARAMI": {
        "signal": "bearish",
        "strength": "medium",
        "points": 7,
        "desc": "Bearish Harami — mild bearish reversal",
    },
    "CDL_TWEEZERSTOP": {
        "signal": "bearish",
        "strength": "medium",
        "points": 8,
        "desc": "Tweezers Top — bearish reversal",
    },
    # Continuation
    "CDL_FALLINGTHREEMETHODS": {
        "signal": "bearish",
        "strength": "continuation",
        "points": 10,
        "desc": "Falling Three Methods — bearish continuation",
    },
}

NEUTRAL_PATTERNS: dict[str, dict[str, Any]] = {
    "CDL_DOJI": {
        "signal": "neutral",
        "strength": "indecision",
        "points": 0,
        "desc": "Doji — market indecision",
    },
    "CDL_LONGLEGGEDDDOJI": {
        "signal": "neutral",
        "strength": "indecision",
        "points": 0,
        "desc": "Long-Legged Doji — high indecision",
    },
    "CDL_4PRICE_DOJI": {
        "signal": "neutral",
        "strength": "indecision",
        "points": 0,
        "desc": "Four-Price Doji — extreme indecision",
    },
    "CDL_SPINNING_TOP": {
        "signal": "neutral",
        "strength": "indecision",
        "points": 0,
        "desc": "Spinning Top — market indecision",
    },
}

# Combined lookup — maps any known pattern name to its metadata
ALL_KNOWN_PATTERNS: dict[str, dict[str, Any]] = {
    **BULLISH_REVERSAL_PATTERNS,
    **BEARISH_REVERSAL_PATTERNS,
    **NEUTRAL_PATTERNS,
}


# ───────────────────────────────────────────────────────────────────────────
# Data structures
# ───────────────────────────────────────────────────────────────────────────


@dataclass
class PatternResult:
    """Internal structure produced by detect_patterns().

    Matches PatternResult entity in data-model.md.
    """

    name: str  # e.g., "CDLHAMMER", "CDLENGULFING"
    timeframe: str
    confidence: int  # +100 bullish, -100 bearish, 0 none
    location: str  # Where in the data the pattern was detected


@dataclass
class PatternScoreResult:
    """Result of pattern scoring across all detected patterns."""

    pattern_score: float  # normalised in [-1, +1] (positive=bullish)
    bullish_points: int
    bearish_points: int
    total_points: int
    pattern_summary: list[dict[str, str]]  # [{name, signal, strength, desc}, ...]


# ───────────────────────────────────────────────────────────────────────────
# Detection
# ───────────────────────────────────────────────────────────────────────────


def detect_patterns(
    df: pd.DataFrame,
    timeframe: str,
) -> list[PatternResult]:
    """Detect candlestick patterns using TA-Lib via pandas-ta.

    Uses pandas-ta cdl_pattern(name="all") which delegates to TA-Lib.
    Filters to only return non-zero patterns (+100 or -100).

    Args:
        df: DataFrame with OHLCV data.
        timeframe: Timeframe string (e.g., "4h").

    Returns:
        List of PatternResult for detected patterns.
    """
    # Run all candlestick patterns via pandas-ta
    patterns_df = df.ta.cdl_pattern(name="all")

    results: list[PatternResult] = []

    # Check the last few rows for recent patterns
    lookback = min(5, len(patterns_df))
    recent = patterns_df.iloc[-lookback:]

    for col in patterns_df.columns:
        for i, (_idx, row) in enumerate(recent.iterrows()):
            value = row[col]
            if value != 0 and not pd.isna(value):
                confidence = int(value)
                # Determine location in data
                position = "recent" if i >= lookback - 2 else "earlier"
                results.append(
                    PatternResult(
                        name=col.upper(),
                        timeframe=timeframe,
                        confidence=confidence,
                        location=position,
                    )
                )

    # Deduplicate: keep the most recent occurrence per pattern
    seen: set[str] = set()
    unique_results: list[PatternResult] = []
    for r in reversed(results):
        if r.name not in seen:
            seen.add(r.name)
            unique_results.append(r)

    unique_results.reverse()

    log(
        "INFO",
        AGENT_NAME,
        "Patterns detected",
        timeframe=timeframe,
        count=len(unique_results),
        patterns=[r.name for r in unique_results[:5]],
    )

    return unique_results


# ───────────────────────────────────────────────────────────────────────────
# Pattern scoring (Strategy-2 new logic)
# ───────────────────────────────────────────────────────────────────────────


def _normalise_pattern_name(raw_name: str) -> str:
    """Normalise TA-Lib column names to our dictionary keys.

    pandas-ta columns look like ``CDL_HAMMER`` or ``CDL_DOJI_100``.
    We strip trailing ``_100`` / ``_-100`` and upper-case.
    """
    name = raw_name.upper().replace("CDL_", "CDL_")  # ensure prefix
    # Strip trailing _100 or _-100 suffixes added by pandas-ta
    for suffix in ("_100", "_-100"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return name


def score_patterns(patterns: list[PatternResult]) -> PatternScoreResult:
    """Score a list of detected patterns using the classification dictionaries.

    Returns a normalised ``pattern_score`` in [-1, +1]:
      positive → net bullish signal
      negative → net bearish signal
      0        → balanced or no significant patterns

    Args:
        patterns: Output of ``detect_patterns()``.

    Returns:
        PatternScoreResult with score, point breakdown, and summary.
    """
    bullish_points = 0
    bearish_points = 0
    summary: list[dict[str, str]] = []

    for p in patterns:
        norm_name = _normalise_pattern_name(p.name)

        if norm_name in BULLISH_REVERSAL_PATTERNS:
            meta = BULLISH_REVERSAL_PATTERNS[norm_name]
            bullish_points += meta["points"]
            summary.append(
                {
                    "name": norm_name,
                    "signal": meta["signal"],
                    "strength": meta["strength"],
                    "desc": meta["desc"],
                }
            )
        elif norm_name in BEARISH_REVERSAL_PATTERNS:
            meta = BEARISH_REVERSAL_PATTERNS[norm_name]
            bearish_points += meta["points"]
            summary.append(
                {
                    "name": norm_name,
                    "signal": meta["signal"],
                    "strength": meta["strength"],
                    "desc": meta["desc"],
                }
            )
        elif norm_name in NEUTRAL_PATTERNS:
            meta = NEUTRAL_PATTERNS[norm_name]
            summary.append(
                {
                    "name": norm_name,
                    "signal": meta["signal"],
                    "strength": meta["strength"],
                    "desc": meta["desc"],
                }
            )
        else:
            # Unknown pattern — classify by TA-Lib confidence sign
            if p.confidence > 0:
                bullish_points += 5  # default weight for unclassified bullish
                summary.append(
                    {
                        "name": norm_name,
                        "signal": "bullish",
                        "strength": "unknown",
                        "desc": f"{norm_name} (unclassified, bullish signal)",
                    }
                )
            elif p.confidence < 0:
                bearish_points += 5
                summary.append(
                    {
                        "name": norm_name,
                        "signal": "bearish",
                        "strength": "unknown",
                        "desc": f"{norm_name} (unclassified, bearish signal)",
                    }
                )

    total_points = bullish_points + bearish_points
    if total_points == 0:
        pattern_score = 0.0
    else:
        pattern_score = (bullish_points - bearish_points) / total_points

    # Clamp to [-1, +1] for safety
    pattern_score = max(-1.0, min(1.0, round(pattern_score, 4)))

    log(
        "INFO",
        AGENT_NAME,
        "Pattern scoring complete",
        bullish_pts=bullish_points,
        bearish_pts=bearish_points,
        pattern_score=pattern_score,
        patterns_scored=len(summary),
    )

    return PatternScoreResult(
        pattern_score=pattern_score,
        bullish_points=bullish_points,
        bearish_points=bearish_points,
        total_points=total_points,
        pattern_summary=summary,
    )


# ───────────────────────────────────────────────────────────────────────────
# Support / Resistance
# ───────────────────────────────────────────────────────────────────────────

# Extremum detection quality guards (P3-6): on very short frames the old
# `order = min(5, len(df) // 4)` formula shrank toward 0, which made
# argrelextrema flag near-every bar as an extremum and produced noisy,
# unreliable levels. Below the minimum data floor we return no levels at all
# rather than weak ones; above it, `order` keeps a lower bound so detection
# always requires at least SR_EXTREMA_ORDER_MIN points on each side.
SR_MIN_DATA_POINTS = 20
SR_EXTREMA_ORDER_MAX = 5
SR_EXTREMA_ORDER_MIN = 3

# Deduplication threshold for nearby levels (0.5%).
SR_LEVEL_DEDUP_PCT = 0.005


def find_support_resistance(
    df: pd.DataFrame,
    n_levels: int = 3,
) -> tuple[list[float], list[float]]:
    """Identify support and resistance levels using scipy.signal.

    Uses argrelextrema for local minima (support) and maxima (resistance).
    Filters for significance to avoid noise.

    Args:
        df: DataFrame with OHLCV data (must have 'high' and 'low' columns).
        n_levels: Number of levels to return (default: 3).

    Returns:
        Tuple of (support_levels, resistance_levels) as sorted lists.
        Returns empty lists when the frame is too short for reliable
        detection (fewer than SR_MIN_DATA_POINTS rows).
    """
    from scipy.signal import argrelextrema

    if len(df) < SR_MIN_DATA_POINTS:
        log(
            "WARNING",
            AGENT_NAME,
            f"Support/resistance skipped: {len(df)} rows < {SR_MIN_DATA_POINTS} minimum — weak levels would be unreliable",
        )
        return [], []

    # Find local maxima (resistance) and minima (support).
    # order = points compared on each side: capped at SR_EXTREMA_ORDER_MAX,
    # scaled with frame length, with a lower bound so short-but-valid frames
    # cannot degenerate into noise (P3-6).
    order = max(
        SR_EXTREMA_ORDER_MIN,
        min(SR_EXTREMA_ORDER_MAX, len(df) // 4),
    )

    high_values = df["high"].values
    low_values = df["low"].values

    resistance_indices = argrelextrema(high_values, np.greater, order=order)[0]  # type: ignore[name-defined]
    support_indices = argrelextrema(low_values, np.less, order=order)[0]  # type: ignore[name-defined]

    # Extract price levels
    resistance_levels = sorted(
        [float(high_values[i]) for i in resistance_indices], reverse=True
    )
    support_levels = sorted(
        [float(low_values[i]) for i in support_indices], reverse=True
    )

    # Deduplicate nearby levels (within SR_LEVEL_DEDUP_PCT of each other)
    resistance_levels = _deduplicate_levels(
        resistance_levels, threshold_pct=SR_LEVEL_DEDUP_PCT
    )
    support_levels = _deduplicate_levels(
        support_levels, threshold_pct=SR_LEVEL_DEDUP_PCT
    )

    # Return top N levels
    support = sorted(support_levels[:n_levels], reverse=True)
    resistance = sorted(resistance_levels[:n_levels])

    log(
        "INFO",
        AGENT_NAME,
        "Support/resistance levels found",
        support_count=len(support),
        resistance_count=len(resistance),
    )

    return support, resistance


def _deduplicate_levels(
    levels: list[float],
    threshold_pct: float = 0.005,
) -> list[float]:
    """Remove levels that are too close together.

    Args:
        levels: Sorted list of price levels.
        threshold_pct: Minimum percentage difference to keep.

    Returns:
        Deduplicated list of levels.
    """
    if not levels:
        return []

    deduped = [levels[0]]
    for level in levels[1:]:
        if (
            deduped
            and abs(level - deduped[-1]) / max(abs(deduped[-1]), 1e-10) > threshold_pct
        ):
            deduped.append(level)

    return deduped
