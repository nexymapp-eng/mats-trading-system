"""Declared entry policies for the repair-cycle experiments (P1-5-R4).

The H1 experiment replaces the legacy composed score with a DECLARED
policy: buy the first fresh "dip" onset of the session (all three
indicators bearish: RSI(14) < 45, MACD histogram < 0, EMA9 < EMA21) on
the primary execution timeframe, inside a declared intraday window, hold
to the mandated EOD flatten, stop at the declared floor. The policy emits
scores only — every gate, fill and exit still runs through the live
pipeline modules (the engine's golden rule).

The H2 experiment (the branch-A redesign after H1 died at the IS gate)
replaces the trend-confirm-and-dip condition with a WASHOUT condition:
buy the first bar of the ET session whose RSI(14) < 40 AND whose volume
exceeds 1.5x its time-of-day expectation (the mean volume of the same ET
clock slot over the prior up-to-20 sessions — strictly prior, no
look-ahead). Same score semantics, same declared 09:45-14:30 ET window
family, same hold-to-EOD exit stack. H2 is NOT H1 plus a filter: no
trend-confirmation machinery participates (no MACD histogram sign, no
EMA9/EMA21 ordering, no fresh-onset requirement) — the two rules select
a DIFFERENT ENTRY EVENT (حدث دخول مختلف — a session's first oversold
volume climax vs a first trend-confirmed dip onset), not an independent
action and not a filter over H1's condition.

Score semantics (structural, not numeric tuning):

- trigger bars carry :data:`DIP_SCORE_TRIGGER` (100.0) — far above
  ``min_score + strong_score_margin`` (65 + 10), so the live
  ``needs_confirmation`` chain returns an IMMEDIATE entry with no pattern
  wait (the strip replays with ``mtf_aligned`` False).
- every other bar carries :data:`DIP_NON_TRIGGER_SCORE` (0.01) — a
  positive floor, because both the engine's ``BarData`` invariant and the
  pipeline input validation reject scores <= 0. It sits far below the
  score gate, so the pipeline itself rejects those bars (no entry, no
  pending rows).

Window: the signal bar's ET open time must lie in
[``DIP_WINDOW_START_MINUTES``, ``DIP_WINDOW_END_MINUTES``) — 09:45 up to
(not including) 14:30 ET, so the entry can still fill and the mandated
EOD flatten at 15:45 is never raced. The window bound is declared BEFORE
any run (charter §8) and never re-tuned after seeing results.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from core.strategy.indicators import ema, macd, rsi

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

__all__ = [
    "DIP_EMA_FAST",
    "DIP_EMA_SLOW",
    "DIP_MACD_FAST",
    "DIP_MACD_SIGNAL",
    "DIP_MACD_SLOW",
    "DIP_NON_TRIGGER_SCORE",
    "DIP_RSI_MAX",
    "DIP_RSI_PERIOD",
    "DIP_SCORE_TRIGGER",
    "DIP_WINDOW_END_MINUTES",
    "DIP_WINDOW_START_MINUTES",
    "WASHOUT_NON_TRIGGER_SCORE",
    "WASHOUT_RSI_MAX",
    "WASHOUT_RSI_PERIOD",
    "WASHOUT_SCORE_TRIGGER",
    "WASHOUT_VOLUME_RATIO",
    "WASHOUT_VOLUME_SESSIONS",
    "WASHOUT_WINDOW_END_MINUTES",
    "WASHOUT_WINDOW_START_MINUTES",
    "WashoutSignals",
    "dip_first_of_day_scores",
    "washout_first_of_day_scores",
    "washout_signals",
]

# Indicator parameters mirror ``backtester.data.score_strip`` constants —
# the same readable indicators the live score composition uses.
DIP_RSI_PERIOD = 14
DIP_RSI_MAX = 45.0
DIP_MACD_FAST = 12
DIP_MACD_SLOW = 26
DIP_MACD_SIGNAL = 9
DIP_EMA_FAST = 9
DIP_EMA_SLOW = 21

# Declared intraday window on the signal bar's ET open stamp.
DIP_WINDOW_START_MINUTES = 9 * 60 + 45  # 09:45 ET (inclusive)
DIP_WINDOW_END_MINUTES = 14 * 60 + 30  # 14:30 ET (exclusive)

DIP_SCORE_TRIGGER = 100.0
DIP_NON_TRIGGER_SCORE = 0.01

_NY = ZoneInfo("America/New_York")


def dip_first_of_day_scores(
    timestamps: Sequence[datetime],
    closes: Sequence[float],
) -> tuple[float, ...]:
    """Score tuple for the declared first-dip-of-day policy (H1).

    A bar triggers iff it is a FRESH dip onset (previous bar not a dip)
    and the FIRST such onset of its ET session whose open stamp falls in
    the declared window. Overnight dip continuation does not re-trigger:
    a fresh onset is required on this tape.

    Args:
        timestamps: bar OPEN stamps, timezone-aware (the engine's
            ``close_ts`` convention — fail-closed on naive input).
        closes: the primary-timeframe close series.

    Returns:
        One score per bar: 100.0 on trigger bars, 0.01 elsewhere.

    Raises:
        ValueError: on non-parallel/empty input or naive timestamps.
    """
    if len(timestamps) != len(closes):
        raise ValueError("timestamps and closes must be parallel sequences")
    if not closes:
        raise ValueError("dip policy needs at least one bar")

    for ts in timestamps:
        if ts.tzinfo is None or ts.utcoffset() is None:
            raise ValueError(
                "dip policy timestamps must be timezone-aware — fail-closed"
            )

    close_series = pd.Series(np.asarray(closes, dtype="float64"))
    rsi_values = np.asarray(rsi(close_series, DIP_RSI_PERIOD), dtype="float64")
    _, _, macd_hist = macd(close_series, DIP_MACD_FAST, DIP_MACD_SLOW, DIP_MACD_SIGNAL)
    hist_values = np.asarray(macd_hist, dtype="float64")
    fast_values = np.asarray(ema(close_series, DIP_EMA_FAST), dtype="float64")
    slow_values = np.asarray(ema(close_series, DIP_EMA_SLOW), dtype="float64")

    valid = (
        np.isfinite(rsi_values)
        & np.isfinite(hist_values)
        & np.isfinite(fast_values)
        & np.isfinite(slow_values)
    )
    dip = (
        valid
        & (rsi_values < DIP_RSI_MAX)
        & (hist_values < 0.0)
        & (fast_values < slow_values)
    )
    previous = np.concatenate(([False], dip[:-1]))
    onsets = dip & ~previous

    et_stamps = [ts.astimezone(_NY) for ts in timestamps]
    minutes = np.array([ts.hour * 60 + ts.minute for ts in et_stamps], dtype="int64")
    in_window = (minutes >= DIP_WINDOW_START_MINUTES) & (
        minutes < DIP_WINDOW_END_MINUTES
    )

    selected = np.zeros(len(closes), dtype=bool)
    seen_sessions = set()
    for position in np.flatnonzero(onsets & in_window):
        session = et_stamps[int(position)].date()
        if session in seen_sessions:
            continue
        seen_sessions.add(session)
        selected[position] = True

    scores = np.where(selected, DIP_SCORE_TRIGGER, DIP_NON_TRIGGER_SCORE)
    return tuple(float(value) for value in scores)


# ---------------------------------------------------------------------------
# H2 — the declared washout-first-of-day policy (EXP-005, day-2 branch A).
# ---------------------------------------------------------------------------

# Washout policy constants (H2, declared 2026-10-18 before any run —
# charter §8). Digit provenance (durable repo sources, charter §12.3):
# - 14, 1.5 and 20 mirror the legacy rule constants in
#   ``backtester.data.score_strip`` (RSI_PERIOD, VOLUME_STRONG_RATIO,
#   VOLUME_AVG_WINDOW — the agency debt class documented there: legacy
#   indicators.py:467, shared/risk_constants.py:210, legacy
#   technical_analysis/main.py:374). The 20-session mean is applied per
#   ET clock slot instead of pooled, so the U-shaped intraday volume
#   profile can never bias the comparison.
# - 40.0 is the declared conservative cut INSIDE the legacy bearish RSI
#   band (RSI < 45): a deeper oversold = a true washout. Fixed a priori
#   and never re-tuned after seeing results (deflation covers it via N).
WASHOUT_RSI_PERIOD = 14
WASHOUT_RSI_MAX = 40.0
WASHOUT_VOLUME_RATIO = 1.5
WASHOUT_VOLUME_SESSIONS = 20

# Declared intraday window on the signal bar's ET open stamp (each policy
# carries its own declaration; the same structural bound family as H1's).
WASHOUT_WINDOW_START_MINUTES = 9 * 60 + 45  # 09:45 ET (inclusive)
WASHOUT_WINDOW_END_MINUTES = 14 * 60 + 30  # 14:30 ET (exclusive)

WASHOUT_SCORE_TRIGGER = 100.0
WASHOUT_NON_TRIGGER_SCORE = 0.01


@dataclass(frozen=True)
class WashoutSignals:
    """Per-bar outcome of the declared washout rule (H2 diagnostics).

    ``rule_hits`` is the raw condition on any bar; ``in_window`` narrows
    it to the declared session window; ``selected`` keeps the FIRST
    in-window hit of each ET session — the bars that carry the entry
    score.
    """

    rule_hits: tuple[bool, ...]
    in_window: tuple[bool, ...]
    selected: tuple[bool, ...]


def washout_signals(
    timestamps: Sequence[datetime],
    closes: Sequence[float],
    volumes: Sequence[float],
) -> WashoutSignals:
    """Diagnose the declared washout rule bar-by-bar (H2, EXP-005).

    A bar triggers iff its volume exceeds ``WASHOUT_VOLUME_RATIO`` (1.5x)
    its TIME-OF-DAY expectation and RSI(``WASHOUT_RSI_PERIOD``) is below
    ``WASHOUT_RSI_MAX`` (40). The expectation is causal: the mean volume
    of the SAME ET clock slot (hour * 60 + minute) over the prior up-to-
    ``WASHOUT_VOLUME_SESSIONS`` (20) observations of that slot — strictly
    before the bar, so the tape is never read into the future. The first
    observation of a slot has no expectation and can never signal; a
    non-positive expectation is treated the same way (fail-closed). A
    session with fewer than ``WASHOUT_VOLUME_SESSIONS`` prior same-slot
    observations is still evaluated — against the mean of the
    observations that exist (walk-forward "prior up-to-20"); the early
    sessions of a window are warm-ups, never skipped and never read
    forward.

    Args:
        timestamps: bar OPEN stamps, timezone-aware (the engine's
            ``close_ts`` convention — fail-closed on naive input).
        closes: the primary-timeframe close series.
        volumes: the primary-timeframe share-volume series.

    Returns:
        :class:`WashoutSignals` — the raw rule hits, the in-window
        subset, and the first-in-window selection per ET session.

    Raises:
        ValueError: on non-parallel/empty input, naive timestamps, or
            non-finite volumes.
    """
    if len(timestamps) != len(closes) or len(timestamps) != len(volumes):
        raise ValueError("timestamps, closes and volumes must be parallel")
    if not closes:
        raise ValueError("washout policy needs at least one bar")

    for ts in timestamps:
        if ts.tzinfo is None or ts.utcoffset() is None:
            raise ValueError(
                "washout policy timestamps must be timezone-aware — fail-closed"
            )

    volume_values = np.asarray(volumes, dtype="float64")
    if not np.isfinite(volume_values).all():
        raise ValueError("washout policy volumes must be finite — fail-closed")

    close_series = pd.Series(np.asarray(closes, dtype="float64"))
    rsi_values = np.asarray(rsi(close_series, WASHOUT_RSI_PERIOD), dtype="float64")

    et_stamps = [ts.astimezone(_NY) for ts in timestamps]
    minutes = [ts.hour * 60 + ts.minute for ts in et_stamps]

    expected = np.full(len(closes), np.nan, dtype="float64")
    history: dict[int, list[float]] = {}
    for position, slot in enumerate(minutes):
        slot_history = history.setdefault(slot, [])
        if slot_history:
            expected[position] = float(np.mean(slot_history[-WASHOUT_VOLUME_SESSIONS:]))
        slot_history.append(float(volume_values[position]))

    with np.errstate(invalid="ignore"):
        rule_hits = (
            np.isfinite(rsi_values)
            & np.isfinite(expected)
            & (expected > 0.0)
            & (rsi_values < WASHOUT_RSI_MAX)
            & (volume_values > WASHOUT_VOLUME_RATIO * expected)
        )
    in_window_mask = np.array(
        [
            WASHOUT_WINDOW_START_MINUTES <= minute < WASHOUT_WINDOW_END_MINUTES
            for minute in minutes
        ],
        dtype=bool,
    )
    hits_in_window = rule_hits & in_window_mask

    selected = np.zeros(len(closes), dtype=bool)
    seen_sessions = set()
    for position in np.flatnonzero(hits_in_window):
        session = et_stamps[int(position)].date()
        if session in seen_sessions:
            continue
        seen_sessions.add(session)
        selected[position] = True

    return WashoutSignals(
        rule_hits=tuple(bool(value) for value in rule_hits),
        in_window=tuple(bool(value) for value in hits_in_window),
        selected=tuple(bool(value) for value in selected),
    )


def washout_first_of_day_scores(
    timestamps: Sequence[datetime],
    closes: Sequence[float],
    volumes: Sequence[float],
) -> tuple[float, ...]:
    """Score tuple for the declared washout-first-of-day policy (H2).

    Same score semantics as H1: 100.0 on the selected bars (the first
    in-window washout hit of each ET session), 0.01 elsewhere.

    Args:
        timestamps: bar OPEN stamps, timezone-aware (fail-closed).
        closes: the primary-timeframe close series.
        volumes: the primary-timeframe share-volume series.

    Returns:
        One score per bar: 100.0 on selected bars, 0.01 elsewhere.

    Raises:
        ValueError: identical fail-closed checks as
            :func:`washout_signals`.
    """
    signals = washout_signals(timestamps, closes, volumes)
    selected = np.asarray(signals.selected, dtype=bool)
    return tuple(
        float(value)
        for value in np.where(
            selected, WASHOUT_SCORE_TRIGGER, WASHOUT_NON_TRIGGER_SCORE
        )
    )
