"""Historical score-strip builder — the replay tape (session P1-5 step 3).

Turns the cached parquet bars into the engine's replay inputs: one
:class:`BarData` per symbol whose ``scores[i]`` is the combined strategy
score the live scanner would have published at bar ``i``'s close.
Golden rule C2 is structural: every decision input flows through the
LIVE modules — consensus features from ``core.strategy.indicators``
(ema/rsi/macd, causal series), pattern scores from
``core.strategy.patterns`` (detect_patterns + score_patterns), the MTF
consensus from ``core.strategy.mtf`` (the P1-5 verbatim port), and the
composition from ``core.strategy.score`` (compose_score, config from
params). This module owns ONLY the tape mechanics: window loading, the
as-of join that keeps higher timeframes look-ahead-safe, and warmup
mapping.

Declared replay policy (P1-5 report §8, owner-approved E-B-1 scope):

- sentiment is absent from history → the TAPE substitutes the layer's
  NEUTRAL state (confidence = ``params...score.consensus
  .neutral_confidence``, sentiment ``"neutral"``) — the declared
  substitution applied by the tape builder, never by the composer;
- ``adx=None`` and ``resistance_levels=()`` → their composer branches
  never fire (the declared replay-neutral rules; the ADX hard-rejection
  is still reported inside compose_score, but the engine's score-only
  contract cannot consume it — recorded limitation);
- ``regime_adjustment=0.0`` (the composer default — the legacy regime
  multipliers are not in params v0.9.0; recorded R5 debt/later-list);
- the produced :class:`BarData` carries ``mtf_aligned=False`` — the
  conservative constant: every entry passes the §17 confirmation gate
  (per-bar alignment is an engine-evolution later-list item, P1-7+).

No-look-ahead (§6.3, pinned by test): a decision at bar ``i`` uses only
information known at bar ``i``'s CLOSE instant (``close_ts[i] + primary
duration``). The 5m series contributes bars ``<= i`` (all indicator
series are causal); each higher timeframe contributes its last bar FULLY
CLOSED at the decision instant — ``open_stamp + tf_duration <= instant``,
INCLUSIVE: a bar completing exactly at the decision moment is known (its
close price is the trade at that instant; the live scanner fetching at
the decision moment received it as closed). Higher-TF indicator values
are read at that as-of bar only.

R5 provenance: every threshold travels in params or is a documented
legacy spec constant below (the same class as engine.py's ATR14_PERIOD).
C6: no wall-clock reads — the strip is a pure function of the cached
bars and params; identical inputs rebuild a bit-identical tape.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

import numpy as np
import pandas as pd
from core.strategy.indicators import ema, macd, rsi
from core.strategy.mtf import TfAlignmentInput, mtf_consensus
from core.strategy.patterns import detect_patterns_batch, score_patterns
from core.strategy.score import ScoreConfig, ScoreInputs, compose_score

from backtester.data.cache import BAR_COLUMNS, BarsCache
from backtester.engine import BarData

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.config.params import Params

__all__ = [
    "PATTERN_LOOKBACK",
    "StripResult",
    "build_score_strip",
]

# ─────────────────────────────────────────────────────────────────────────
# Legacy spec constants (R5 debt recorded exactly like engine.py's ATR14 —
# quoted from the legacy sources, never tuned here).
# ─────────────────────────────────────────────────────────────────────────

RSI_PERIOD = 14  # legacy agents/technical_analysis/indicators.py:467
MACD_FAST = 12  # legacy indicators.py:470-471 (df.ta.macd(12, 26, 9))
MACD_SLOW = 26
MACD_SIGNAL = 9
VOLUME_AVG_WINDOW = 20  # legacy technical_analysis/main.py:374 (tail(20).mean())
VOLUME_STRONG_RATIO = 1.5  # shared/risk_constants.py:210
VOLUME_WEAK_RATIO = 0.8  # shared/risk_constants.py:211
PATTERN_LOOKBACK = 5  # legacy detect default: min(5, len(df)) (patterns.py:303)


@dataclass(frozen=True)
class StripResult:
    """The replay tape for one symbol plus its calibration facts."""

    bars: BarData
    adv_shares: float
    diagnostics: dict[str, object]


def _tf_duration(timeframe: str) -> pd.Timedelta:
    """Bar span of one ``Xm``/``Xh`` timeframe (fail-closed otherwise)."""
    if timeframe.endswith("m"):
        minutes = int(timeframe[:-1])
        if minutes < 1:
            raise ValueError(f"timeframe must be >= 1 minute, got {timeframe!r}")
        return cast("pd.Timedelta", pd.Timedelta(minutes=minutes))
    if timeframe.endswith("h"):
        hours = int(timeframe[:-1])
        if hours < 1:
            raise ValueError(f"timeframe must be >= 1 hour, got {timeframe!r}")
        return cast("pd.Timedelta", pd.Timedelta(hours=hours))
    raise ValueError(f"unsupported timeframe {timeframe!r} — fail-closed")


def _load_tf_frame(
    cache: BarsCache,
    timeframe: str,
    symbol: str,
    window_start: pd.Timestamp,
    window_end: pd.Timestamp,
) -> pd.DataFrame:
    """Concatenate the window's year partitions into one clean frame.

    Deduplicated on the timestamp (open stamp), ascending, clipped to
    ``[window_start, window_end)``. Raises when the store has no bars at
    all for the symbol/timeframe — a silent empty tape must never replay
    (R2).
    """
    years: range = range(window_start.year, window_end.year + 1)
    parts = [
        frame
        for year in years
        if (frame := cache.read_year(timeframe, symbol, int(year))) is not None
    ]
    if not parts:
        raise ValueError(
            f"no cached {timeframe} bars for {symbol} in the store — fail-closed"
        )
    combined = pd.concat(parts, ignore_index=True)
    combined = (
        combined.drop_duplicates(subset="timestamp", keep="last")
        .sort_values("timestamp", kind="mergesort")
        .reset_index(drop=True)
    )
    mask = (combined["timestamp"] >= window_start) & (
        combined["timestamp"] < window_end
    )
    clipped = combined.loc[mask, list(BAR_COLUMNS)].reset_index(drop=True)
    if clipped.empty:
        raise ValueError(
            f"no {timeframe} bars for {symbol} inside the window — fail-closed"
        )
    return clipped


def _asof_indices(
    higher_open_stamps: pd.Series,
    higher_duration: pd.Timedelta,
    decision_instants: pd.Series,
) -> np.ndarray:
    """Index of the last higher-TF bar fully closed at each decision instant.

    A higher-TF bar stamped ``t`` closes at ``t + duration`` and is KNOWN
    at decision instant ``T`` iff ``t + duration <= T`` (inclusive — see
    module docstring). Returns ``-1`` where no bar qualifies (window
    start). Both series must be tz-aware UTC ascending; the comparison
    runs on numpy datetime64 values, vectorised (C6 — no per-bar clock).
    """
    bar_end = (higher_open_stamps + higher_duration).to_numpy()
    instants = decision_instants.to_numpy()
    position = np.searchsorted(bar_end, instants, side="right") - 1
    return position.astype(np.int64)


def _volume_signals(volume: pd.Series) -> np.ndarray:
    """Legacy volume_analysis.signal per bar (main.py:371-397).

    ``ratio = current / tail(20).mean()`` — the mean INCLUDES the current
    bar (the decision bar's own volume is known at its close). Warmup rows
    and a zero mean fall to the no-branch treatment: the legacy
    ``"unknown"``/1.0 defaults are consumed by the workflow exactly like
    ``"normal"`` (workflow.py:303 + 362-365), so the tape emits
    ``"normal"`` for them.
    """
    values = volume.astype(float)
    avg = cast(
        "pd.Series",
        values.rolling(VOLUME_AVG_WINDOW, min_periods=VOLUME_AVG_WINDOW).mean(),
    )
    ratio = np.where(
        avg.to_numpy() > 0,
        values.to_numpy() / np.where(avg.to_numpy() > 0, avg.to_numpy(), 1.0),
        1.0,
    )
    with np.errstate(invalid="ignore"):
        high = ratio > VOLUME_STRONG_RATIO
        low = ratio < VOLUME_WEAK_RATIO
    return np.where(high, "high", np.where(low, "low", "normal"))


def _score_config(params: Params) -> ScoreConfig:
    """The composition root — every threshold from params (R5)."""
    score = params.strategy.score
    return ScoreConfig(
        technical_weight=score.weights.technical,
        sentiment_weight=score.weights.sentiment,
        pattern_weight=score.weights.pattern,
        bullish_ratio=score.consensus.bullish_ratio,
        base_confidence=score.consensus.base_confidence,
        confidence_span=score.consensus.confidence_span,
        neutral_confidence=score.consensus.neutral_confidence,
        min_technical_confidence=score.minimums.technical_confidence,
        min_ai_confidence=score.minimums.ai_confidence,
        min_adx=score.minimums.adx,
        min_sentiment_confidence=score.minimums.sentiment_confidence,
        primary_tf_bearish=score.penalties.primary_tf_bearish,
        low_sent_conf=score.penalties.low_sent_conf,
        downtrend_mtf_bullish=score.penalties.downtrend_mtf_bullish,
        downtrend_mtf_bearish=score.penalties.downtrend_mtf_bearish,
        price_below_ema21=score.penalties.price_below_ema21,
        ema9_below_ema21=score.penalties.ema9_below_ema21,
        low_volume=score.penalties.low_volume,
        high_volume_bonus=score.penalties.high_volume_bonus,
        sr_proximity=score.penalties.sr_proximity,
        sentiment_confirms_bonus=score.penalties.sentiment_confirms_bonus,
        sentiment_contradicts=score.penalties.sentiment_contradicts,
        max_penalty=score.penalties.max_penalty,
    )


def _finite_or_none(value: object) -> float | None:
    """NaN/None → None (the composer's no-vote), finite floats pass."""
    if value is None:
        return None
    number = float(value)  # type: ignore[arg-type]
    return number if np.isfinite(number) else None


def build_score_strip(
    symbol: str,
    params: Params,
    *,
    window_start: pd.Timestamp,
    window_end: pd.Timestamp,
    cache: BarsCache | None = None,
) -> StripResult:
    """Build one symbol's replay tape inside the given window.

    Args:
        symbol: The ticker (its parquet partitions must exist).
        params: The validated params tree (every threshold's source).
        window_start: Inclusive UTC window start.
        window_end: EXCLUSIVE UTC window end (the OOS boundary is
            enforced here — the tape physically cannot contain OOS bars).
        cache: The bars store (defaults to the repo-local store).

    Returns:
        :class:`StripResult` — the validated :class:`BarData` (the engine
        re-validates independently), the symbol's average daily volume in
        shares over the window (the fills layer's calibration input), and
        diagnostics for the run report.
    """
    if window_start.tzinfo is None or window_end.tzinfo is None:
        raise ValueError("window bounds must be timezone-aware — fail-closed")
    if not (window_start < window_end):
        raise ValueError("window_start must precede window_end — fail-closed")
    store = cache if cache is not None else BarsCache()

    execution_tfs: Sequence[str] = params.strategy.execution_timeframes
    if not execution_tfs:
        raise ValueError("params.strategy.execution_timeframes is empty — fail-closed")
    primary = execution_tfs[0]
    primary_duration = _tf_duration(primary)
    higher_tfs = [tf for tf in execution_tfs if tf != primary]

    frame = _load_tf_frame(store, primary, symbol, window_start, window_end)
    opens = cast("pd.Series", frame["open"]).astype(float)
    highs = cast("pd.Series", frame["high"]).astype(float)
    lows = cast("pd.Series", frame["low"]).astype(float)
    closes = cast("pd.Series", frame["close"]).astype(float)
    open_stamps = cast("pd.Series", frame["timestamp"])
    n_bars = len(frame)

    # Causal indicator series on the primary tape (values at i depend on
    # bars <= i only — the §6.3 rule, structurally).
    ema_fast = int(params.strategy.trend_filter.ema_fast)
    ema_slow = int(params.strategy.trend_filter.ema_slow)
    ema9_series = ema(closes, ema_fast)
    ema21_series = ema(closes, ema_slow)
    rsi_series = rsi(closes, RSI_PERIOD)
    _, _, macd_hist_series = macd(closes, MACD_FAST, MACD_SLOW, MACD_SIGNAL)

    # Decision instant of bar i = its close moment (open stamp + duration).
    decision_instants = open_stamps + primary_duration
    volume_signals = _volume_signals(cast("pd.Series", frame["volume"]))

    # Higher-timeframe as-of state (the no-look-ahead join).
    higher_state: dict[str, tuple[np.ndarray, pd.Series, pd.Series, pd.Series]] = {}
    for tf in higher_tfs:
        hframe = _load_tf_frame(store, tf, symbol, window_start, window_end)
        duration = _tf_duration(tf)
        indices = _asof_indices(
            cast("pd.Series", hframe["timestamp"]), duration, decision_instants
        )
        hclose = cast("pd.Series", hframe["close"]).astype(float)
        hema21 = ema(hclose, ema_slow)
        _, _, hhist = macd(hclose, MACD_FAST, MACD_SLOW, MACD_SIGNAL)
        higher_state[tf] = (indices, hclose, hema21, hhist)

    cfg = _score_config(params)
    scores: list[float] = []
    patterns_at: list[tuple[str, ...]] = []
    # One batched detection pass through the live module (PATTERN_LOOKBACK
    # semantics per bar — see detect_patterns_batch).
    batch_patterns = detect_patterns_batch(
        cast(
            "pd.DataFrame",
            frame[["open", "high", "low", "close"]],
        ),
        primary,
        PATTERN_LOOKBACK,
    )

    for i in range(n_bars):
        tf_inputs: dict[str, TfAlignmentInput] = {}
        primary_close = float(closes.iloc[i])
        primary_ema21 = _finite_or_none(ema21_series.iloc[i])
        primary_hist = _finite_or_none(macd_hist_series.iloc[i])
        if primary_ema21 is not None and primary_hist is not None:
            tf_inputs[primary] = TfAlignmentInput(
                close=primary_close, ema21=primary_ema21, macd_hist=primary_hist
            )
        for tf in higher_tfs:
            indices, hclose, hema21, hhist = higher_state[tf]
            j = int(indices[i])
            if j < 0:
                continue  # no fully-closed bar of this TF yet → unavailable
            tf_ema21 = _finite_or_none(hema21.iloc[j])
            tf_hist = _finite_or_none(hhist.iloc[j])
            if tf_ema21 is not None and tf_hist is not None:
                tf_inputs[tf] = TfAlignmentInput(
                    close=float(hclose.iloc[j]), ema21=tf_ema21, macd_hist=tf_hist
                )

        detected = batch_patterns[i]
        inputs = ScoreInputs(
            current_price=primary_close,
            rsi=_finite_or_none(rsi_series.iloc[i]),
            macd_hist=primary_hist,
            ema9=_finite_or_none(ema9_series.iloc[i]),
            ema21=primary_ema21,
            pattern_score=score_patterns(detected).pattern_score,
            mtf_consensus=mtf_consensus(tf_inputs, execution_tfs),
            adx=None,  # declared replay rule (module docstring, report §8)
            volume_signal=str(volume_signals[i]),
            regime_adjustment=0.0,  # composer default — declared policy
            # The declared tape substitution: absent sentiment == neutral.
            sentiment_confidence=cfg.neutral_confidence,
            sentiment="neutral",
            resistance_levels=(),  # declared replay rule (module docstring)
        )
        outcome = compose_score(inputs, cfg)
        scores.append(outcome.combined_score)
        patterns_at.append(tuple(result.name for result in detected))

    daily = _load_tf_frame(store, "1d", symbol, window_start, window_end)
    daily_volume = cast("pd.Series", daily["volume"]).astype(float)
    adv_shares = float(cast("float", daily_volume.mean()))
    if not np.isfinite(adv_shares) or adv_shares <= 0:
        raise ValueError(f"{symbol}: average daily volume must be > 0 — fail-closed")

    bars = BarData(
        symbol=symbol,
        close_ts=tuple(open_stamps),
        opens=tuple(float(v) for v in opens),
        highs=tuple(float(v) for v in highs),
        lows=tuple(float(v) for v in lows),
        closes=tuple(float(v) for v in closes),
        scores=tuple(scores),
        patterns_at=tuple(patterns_at),
        mtf_aligned=False,  # declared conservative policy (module docstring)
        volumes=tuple(float(v) for v in cast("pd.Series", frame["volume"])),
    )
    diagnostics: dict[str, object] = {
        "symbol": symbol,
        "bars": n_bars,
        "window_start": str(window_start),
        "window_end": str(window_end),
        "last_open_stamp": str(open_stamps.iloc[-1]),
        "adv_shares": adv_shares,
        "pattern_lookback": PATTERN_LOOKBACK,
        "execution_timeframes": list(execution_tfs),
    }
    return StripResult(bars=bars, adv_shares=adv_shares, diagnostics=diagnostics)
