"""Candlestick pattern detection, scoring, and support/resistance — zero I/O.

Pure port of ``agents/technical_analysis/patterns.py`` for the new strategy
core (P0-3, architecture rule C1), consumed identically by trading-core and
the backtester (golden rule C2).

Ported verbatim (source line references kept):
- Classification dictionaries ``BULLISH_REVERSAL_PATTERNS`` /
  ``BEARISH_REVERSAL_PATTERNS`` / ``NEUTRAL_PATTERNS`` (legacy :31-78).
- ``PatternResult`` / ``PatternScoreResult`` dataclasses (legacy :85-106).
- ``_normalise_pattern_name`` (legacy :180-191; the legacy
  ``replace("CDL_", "CDL_")`` no-op is dropped — pure identity).
- ``score_patterns`` including the ±5 default weight for unclassified
  patterns (legacy :194-285) and the recency ``location`` span (legacy
  :144, ``recent`` when the row sits within the last two of the lookback).
- ``_deduplicate_levels`` (legacy :376-400) and the
  ``find_support_resistance`` extrema/dedup flow (legacy :306-373),
  including the short-frame guard returning empty levels (:326-332).

Documented deviations from the legacy module (SESSION-P0-3 §2/§6):
1. ``df.ta.cdl_pattern(name="all")`` → direct ``pandas_ta.cdl_pattern``
   call — the ``.ta`` accessor is broken with pandas 3 (AGENT-MEMORY
   MEM-018); the accessor delegated to this exact function, so detection
   semantics are unchanged.
2. ``shared.logger`` calls are dropped — logging is I/O and rule C1
   forbids it inside ``core/strategy``.
3. Tunable thresholds are mandatory arguments, never defaults carrying
   values (R5): S/R ``min_data_points`` / extrema-order bounds / dedup
   percentage, and the detection lookback ``recent_bars`` (legacy
   constants SR_MIN_DATA_POINTS=20, SR_EXTREMA_ORDER_MIN/MAX=3/5,
   SR_LEVEL_DEDUP_PCT=0.5%, lookback=5 are reproduced by callers/tests).

Contract (C1/C6): inputs are DataFrames/Series/values, outputs are
dataclasses/lists; no DB/HTTP/file/time access; identical inputs always
yield identical outputs.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
import pandas as pd

__all__ = [
    "BEARISH_REVERSAL_PATTERNS",
    "BULLISH_REVERSAL_PATTERNS",
    "NEUTRAL_PATTERNS",
    "PatternResult",
    "PatternScoreResult",
    "detect_patterns",
    "detect_patterns_batch",
    "find_support_resistance",
    "normalise_pattern_name",
    "score_patterns",
]

# ───────────────────────────────────────────────────────────────────────────
# Pattern classification dictionaries (Strategy-2) — verbatim legacy data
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

# Default weight for patterns outside the classification tables (legacy
# patterns.py:244,252) — a verbatim data constant, not a threshold.
UNCLASSIFIED_PATTERN_POINTS = 5

# ``location`` is "recent" when the hit sits within the last two rows of
# the lookback window (legacy patterns.py:144).
_RECENT_LOCATION_SPAN = 2

# ───────────────────────────────────────────────────────────────────────────
# Data structures
# ───────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class PatternResult:
    """Internal structure produced by ``detect_patterns()``.

    Matches the legacy ``PatternResult`` entity (patterns.py:85-96).
    """

    name: str  # e.g., "CDLHAMMER", "CDLENGULFING"
    timeframe: str
    confidence: int  # +100 bullish, -100 bearish, 0 none
    location: str  # Where in the data the pattern was detected


@dataclass(frozen=True)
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
    recent_bars: int,
) -> list[PatternResult]:
    """Detect candlestick patterns using TA-Lib via pandas-ta (direct call).

    Uses ``pandas_ta.cdl_pattern`` with all 61 TA-Lib patterns and keeps
    only non-zero hits (+100 or -100). The legacy module called the same
    function through the ``df.ta`` accessor, which is broken under pandas 3
    (MEM-018); the direct call is the identical underlying entry point.

    Args:
        df: DataFrame with OHLC columns ``open``/``high``/``low``/``close``.
        timeframe: Timeframe string (e.g., "15m").
        recent_bars: Lookback window of rows scanned for hits (legacy
            behavior: ``min(5, len(df))`` — pass 5 to reproduce).

    Returns:
        List of ``PatternResult`` for detected patterns, deduplicated so
        only the most recent occurrence of each pattern survives.

    Raises:
        ValueError: if ``recent_bars < 1``.
    """
    import pandas_ta

    if recent_bars < 1:
        raise ValueError(f"recent_bars must be >= 1, got {recent_bars}")

    # pandas-stubs widen ``df[col]`` to Series | DataFrame (multi-index);
    # a single-level OHLC frame always yields Series.
    open_ = cast("pd.Series", df["open"])
    high = cast("pd.Series", df["high"])
    low = cast("pd.Series", df["low"])
    close = cast("pd.Series", df["close"])

    patterns_df = pandas_ta.cdl_pattern(open_, high, low, close, name="all")

    results: list[PatternResult] = []

    # Check the last few rows for recent patterns
    lookback = min(recent_bars, len(patterns_df))
    recent = patterns_df.iloc[-lookback:]

    for col in patterns_df.columns:
        for i, (_idx, row) in enumerate(recent.iterrows()):
            value = row[col]
            if value != 0 and not pd.isna(value):
                confidence = int(value)
                # Determine location in data
                position = (
                    "recent" if i >= lookback - _RECENT_LOCATION_SPAN else "earlier"
                )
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
    for result in reversed(results):
        if result.name not in seen:
            seen.add(result.name)
            unique_results.append(result)

    unique_results.reverse()

    return unique_results


def detect_patterns_batch(
    df: pd.DataFrame,
    timeframe: str,
    recent_bars: int,
) -> list[list[PatternResult]]:
    """Per-bar batch detection — one pass over the whole frame.

    For every bar ``b`` this yields the same hits as calling
    :func:`detect_patterns` on the trailing ``min(recent_bars, b + 1)``
    rows ending at ``b``: the non-zero cells of the last ``lookback``
    rows, ``location`` computed from the surviving hit's position, and —
    the dedup rule — only the MOST RECENT in-window occurrence of each
    pattern name survives. The tape builder (P1-5) consumes this instead
    of 70k per-bar ``pandas_ta`` calls; the consumed outputs (the score
    sum via :func:`score_patterns` and the detected-name set) are
    order-insensitive, and the batch emits survivors deterministically
    ordered by name. The equivalence to the per-bar call is pinned by
    test (``backtester/tests/test_score_strip.py``).

    Raises:
        ValueError: if ``recent_bars < 1``.
    """
    import pandas_ta

    if recent_bars < 1:
        raise ValueError(f"recent_bars must be >= 1, got {recent_bars}")

    open_ = cast("pd.Series", df["open"])
    high = cast("pd.Series", df["high"])
    low = cast("pd.Series", df["low"])
    close = cast("pd.Series", df["close"])

    patterns_df = pandas_ta.cdl_pattern(open_, high, low, close, name="all")
    values = patterns_df.to_numpy()
    columns = [str(col) for col in patterns_df.columns]
    total_rows = len(patterns_df)

    # Sparse event list: every non-zero, non-NaN cell (row, column, value)
    # — NaN cells are excluded exactly like the per-bar call's guard.
    events: list[tuple[int, int, int]] = []
    for col_idx in range(values.shape[1]):
        column = values[:, col_idx]
        valid = ~np.isnan(column)
        for row in np.flatnonzero(valid & (column != 0)):
            events.append((int(row), col_idx, int(column[row])))
    events.sort()

    # Sliding lookback window over the events; per RAW column name (the
    # per-bar dedup keys on the upper-cased column, normalisation happens
    # later inside score_patterns) the most recent in-window hit survives.
    per_name: dict[str, deque[tuple[int, int, int]]] = {}
    results: list[list[PatternResult]] = []
    event_pos = 0
    for bar in range(total_rows):
        lookback = min(recent_bars, bar + 1)
        window_start = bar - lookback + 1
        while event_pos < len(events) and events[event_pos][0] <= bar:
            row, col_idx, value = events[event_pos]
            per_name.setdefault(columns[col_idx].upper(), deque()).append(
                (row, col_idx, value)
            )
            event_pos += 1
        for items in per_name.values():
            while items and items[0][0] < window_start:
                items.popleft()
        batch: list[PatternResult] = []
        for name, items in per_name.items():
            if not items:
                continue
            row, col_idx, value = items[-1]
            position = row - window_start
            batch.append(
                PatternResult(
                    name=name,
                    timeframe=timeframe,
                    confidence=value,
                    location=(
                        "recent"
                        if position >= lookback - _RECENT_LOCATION_SPAN
                        else "earlier"
                    ),
                )
            )
        batch.sort(key=lambda result: result.name)
        results.append(batch)
    return results


# ───────────────────────────────────────────────────────────────────────────
# Pattern scoring (Strategy-2 logic) — verbatim port
# ───────────────────────────────────────────────────────────────────────────


def normalise_pattern_name(raw_name: str) -> str:
    """Normalise TA-Lib column names to the dictionary keys.

    pandas-ta columns look like ``CDL_HAMMER`` or ``CDL_DOJI_100``.
    Trailing ``_100`` / ``_-100`` suffixes are stripped and the name is
    upper-cased. (Legacy ``_normalise_pattern_name``, :180-191, exported
    under a public name; the legacy ``replace("CDL_", "CDL_")`` no-op is
    intentionally not reproduced.)
    """
    name = raw_name.upper()
    # Strip trailing _100 or _-100 suffixes added by pandas-ta
    for suffix in ("_100", "_-100"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return name


def score_patterns(patterns: list[PatternResult]) -> PatternScoreResult:
    """Score detected patterns using the classification dictionaries.

    Returns a normalised ``pattern_score`` in [-1, +1]:
      positive → net bullish signal
      negative → net bearish signal
      0        → balanced or no significant patterns

    Patterns outside the classification tables get the legacy default
    weight (±5) classified by the sign of their TA-Lib confidence.

    Args:
        patterns: Output of ``detect_patterns()``.

    Returns:
        ``PatternScoreResult`` with score, point breakdown, and summary.
    """
    bullish_points = 0
    bearish_points = 0
    summary: list[dict[str, str]] = []

    for pattern in patterns:
        norm_name = normalise_pattern_name(pattern.name)

        if norm_name in BULLISH_REVERSAL_PATTERNS:
            meta = BULLISH_REVERSAL_PATTERNS[norm_name]
            bullish_points += int(meta["points"])
            summary.append(
                {
                    "name": norm_name,
                    "signal": str(meta["signal"]),
                    "strength": str(meta["strength"]),
                    "desc": str(meta["desc"]),
                }
            )
        elif norm_name in BEARISH_REVERSAL_PATTERNS:
            meta = BEARISH_REVERSAL_PATTERNS[norm_name]
            bearish_points += int(meta["points"])
            summary.append(
                {
                    "name": norm_name,
                    "signal": str(meta["signal"]),
                    "strength": str(meta["strength"]),
                    "desc": str(meta["desc"]),
                }
            )
        elif norm_name in NEUTRAL_PATTERNS:
            meta = NEUTRAL_PATTERNS[norm_name]
            summary.append(
                {
                    "name": norm_name,
                    "signal": str(meta["signal"]),
                    "strength": str(meta["strength"]),
                    "desc": str(meta["desc"]),
                }
            )
        else:
            # Unknown pattern — classify by TA-Lib confidence sign
            if pattern.confidence > 0:
                bullish_points += UNCLASSIFIED_PATTERN_POINTS
                summary.append(
                    {
                        "name": norm_name,
                        "signal": "bullish",
                        "strength": "unknown",
                        "desc": f"{norm_name} (unclassified, bullish signal)",
                    }
                )
            elif pattern.confidence < 0:
                bearish_points += UNCLASSIFIED_PATTERN_POINTS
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

# Extremum detection quality guards (legacy P3-6): on very short frames the
# old `order = min(5, len(df) // 4)` formula shrank toward 0, which made
# argrelextrema flag near-every bar as an extremum and produced noisy,
# unreliable levels. Below the minimum data floor we return no levels at all
# rather than weak ones; above it, `order` keeps a lower bound so detection
# always requires at least ``extrema_order_min`` points on each side.
# (Legacy comments patterns.py:292-303; values are mandatory arguments per
# R5 — legacy values: 20 / 3 / 5 / 0.005.)


def find_support_resistance(
    df: pd.DataFrame,
    n_levels: int,
    min_data_points: int,
    extrema_order_min: int,
    extrema_order_max: int,
    dedup_pct: float,
) -> tuple[list[float], list[float]]:
    """Identify support and resistance levels using scipy.signal.

    Uses ``argrelextrema`` for local minima (support) and maxima
    (resistance), deduplicates nearby levels, and returns the top
    ``n_levels`` of each.

    Args:
        df: DataFrame with ``high`` and ``low`` columns.
        n_levels: Number of levels to return per side (legacy default 3).
        min_data_points: Frame floor below which detection is skipped and
            empty lists are returned (legacy 20).
        extrema_order_min: Lower bound for the comparison order (legacy 3).
        extrema_order_max: Upper bound for the comparison order (legacy 5).
        dedup_pct: Minimum relative gap between kept levels (legacy 0.005).

    Returns:
        Tuple of (support_levels, resistance_levels). Support is sorted
        descending, resistance ascending — the legacy output conventions
        (:362-363). Returns two empty lists when the frame is too short
        for reliable detection.

    Raises:
        ValueError: if any argument violates its domain.
    """
    from scipy.signal import argrelextrema

    if n_levels < 1:
        raise ValueError(f"n_levels must be >= 1, got {n_levels}")
    if min_data_points < 1:
        raise ValueError(f"min_data_points must be >= 1, got {min_data_points}")
    if extrema_order_min < 1:
        raise ValueError(f"extrema_order_min must be >= 1, got {extrema_order_min}")
    if extrema_order_max < extrema_order_min:
        raise ValueError(
            f"extrema_order_max ({extrema_order_max}) must be >= "
            f"extrema_order_min ({extrema_order_min})"
        )
    if dedup_pct < 0:
        raise ValueError(f"dedup_pct must be >= 0, got {dedup_pct}")

    if len(df) < min_data_points:
        return [], []

    # Find local maxima (resistance) and minima (support).
    # order = points compared on each side: capped at extrema_order_max,
    # scaled with frame length, with a lower bound so short-but-valid frames
    # cannot degenerate into noise (legacy P3-6).
    order = max(
        extrema_order_min,
        min(extrema_order_max, len(df) // 4),
    )

    high_values = df["high"].to_numpy()
    low_values = df["low"].to_numpy()

    resistance_indices = argrelextrema(high_values, np.greater, order=order)[0]
    support_indices = argrelextrema(low_values, np.less, order=order)[0]

    # Extract price levels
    resistance_levels = sorted(
        [float(high_values[i]) for i in resistance_indices], reverse=True
    )
    support_levels = sorted(
        [float(low_values[i]) for i in support_indices], reverse=True
    )

    # Deduplicate nearby levels (within dedup_pct of each other)
    resistance_levels = _deduplicate_levels(resistance_levels, dedup_pct)
    support_levels = _deduplicate_levels(support_levels, dedup_pct)

    # Return top N levels
    support = sorted(support_levels[:n_levels], reverse=True)
    resistance = sorted(resistance_levels[:n_levels])

    return support, resistance


def _deduplicate_levels(
    levels: list[float],
    threshold_pct: float,
) -> list[float]:
    """Remove levels that are too close together.

    A level is kept only when its relative distance to the last kept level
    is strictly greater than ``threshold_pct`` (legacy :376-400).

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
