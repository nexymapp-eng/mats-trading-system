"""Legacy smart-exit decision — verbatim port (session P1-5-R2, owner order).

The profit-taking exit the legacy applied to open positions, ported
verbatim from ``agents/risk_management/smart_exit.py`` (the scheduled
sweep) into the pure strategy core (C1) so the backtester and the live
kernel consume the SAME rules (C2):

- profit gate — ``evaluate_smart_exit``:273-275: below
  ``MIN_PROFIT_FOR_SMART_EXIT_PCT`` the position is held WITHOUT scoring;
- signal score — ``_score_smart_exit_signals``:103-178: bearish-pattern /
  RSI-overbought / EMA-crossover / negative-sentiment / volume-divergence
  / resistance-hit points, direction-aware (the replay is long-only; the
  sell branches are ported verbatim and never fire for BUY);
- recommendation — ``_recommendation_from_score``:181-188: ``exit_now``
  at the signal threshold, ``reduce`` at the warn threshold, else hold.
  The legacy's ``reduce`` dispatched NOTHING (grep: only ``exit_now``
  reaches ``_request_trade_close``) — advisory only, so the replay holds
  on it too.

Replay-neutral substitutions (the P1-5 §8 declared policy, applied by
the CALLER — this module stays verbatim): absent sentiment reads as
``"neutral"`` (its branch never fires) and S/R levels read as absent
(the SR branch never fires). ``volume_trend`` reproduces the legacy's
own input semantics — cumulative OBV compared against the 20-bar VOLUME
SMA (``VOL_SMA_20``, legacy indicators.py:493-494 feeding
``_classify_volume_trend``) — an incommensurable comparison that is a
documented legacy defect; it is preserved verbatim, not "fixed".

Threshold provenance (R5 debt, the engine's ATR14 class): every constant
below is a legacy spec literal from ``shared/risk_constants.py`` —
:114 (0.5), :124 (60), :125 (30), :309 (0.3), :315-322 (30/20/25/25/15/
20/75/25) — quoted, never tuned. Their migration into ``params.yaml`` is
the P1-9 consolidation's later-list item; keeping params at v0.9.0 here
is deliberate so EXP-003 isolates the exit restoration alone.

C1/C6: no I/O, no clock — identical inputs yield an identical
recommendation.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "LEGACY_SPEC",
    "SmartExitConfig",
    "SmartExitDecision",
    "SmartExitInputs",
    "SmartSignal",
    "evaluate_smart_exit_decision",
]


@dataclass(frozen=True)
class SmartExitConfig:
    """The legacy spec constants — quoted from shared/risk_constants.py."""

    min_profit_pct: float  # :114 MIN_PROFIT_FOR_SMART_EXIT_PCT (0.5)
    signal_threshold: int  # :124 exit_now
    warn_threshold: int  # :125 reduce (advisory only)
    pattern_confirm: float  # :309 PATTERN_CONFIRM_THRESHOLD
    pattern_points: int  # :315
    rsi_points: int  # :316
    ema_points: int  # :317
    sentiment_points: int  # :318
    volume_points: int  # :319
    sr_points: int  # :320
    rsi_overbought: float  # :321
    rsi_oversold: float  # :322


#: The verbatim legacy values — the one config every caller passes (R5).
LEGACY_SPEC = SmartExitConfig(
    min_profit_pct=0.5,
    signal_threshold=60,
    warn_threshold=30,
    pattern_confirm=0.3,
    pattern_points=30,
    rsi_points=20,
    ema_points=25,
    sentiment_points=25,
    volume_points=15,
    sr_points=20,
    rsi_overbought=75.0,
    rsi_oversold=25.0,
)


@dataclass(frozen=True)
class SmartExitInputs:
    """One open position's exit-evaluation inputs (None = absent layer)."""

    direction: str  # "buy" | "sell" — the replay is long-only ("buy")
    entry_price: float
    current_price: float
    pattern_score: float = 0.0  # -1..1 (score_patterns output)
    rsi: float | None = None
    ema9: float | None = None
    ema21: float | None = None
    # Replay-unavailable layers — the caller substitutes the declared
    # neutral/absent states (module docstring); the branches then never fire.
    sentiment: str = "neutral"
    volume_trend: str = "increasing"  # legacy OBV-vs-volume-SMA semantics
    resistance_levels: tuple[float, ...] = ()
    support_levels: tuple[float, ...] = ()


@dataclass(frozen=True)
class SmartSignal:
    """One fired exit signal (the legacy's {signal, points} row)."""

    signal: str
    points: int


@dataclass(frozen=True)
class SmartExitDecision:
    """The ported decision: recommendation, score, and fired signals."""

    recommendation: str  # "hold" | "reduce" | "exit_now"
    signal_score: int
    signals: tuple[SmartSignal, ...]
    pnl_pct: float  # the gated profit percentage (buy convention)


def _sentiment_is_negative(sentiment: str, direction: str) -> bool:
    # Verbatim (smart_exit.py:97-100).
    if direction == "buy":
        return sentiment in {"bearish", "very_bearish"}
    return sentiment in {"bullish", "very_bullish"}


def _score_smart_exit_signals(
    inputs: SmartExitInputs, cfg: SmartExitConfig
) -> tuple[int, tuple[SmartSignal, ...]]:
    """Verbatim scoring (smart_exit.py:103-178) — direction-aware."""
    direction = inputs.direction
    signals: list[SmartSignal] = []
    score = 0

    if direction == "buy" and inputs.pattern_score <= -cfg.pattern_confirm:
        score += cfg.pattern_points
        signals.append(SmartSignal("bearish_pattern", cfg.pattern_points))
    elif direction == "sell" and inputs.pattern_score >= cfg.pattern_confirm:
        score += cfg.pattern_points
        signals.append(SmartSignal("bullish_pattern", cfg.pattern_points))

    if inputs.rsi is not None:
        if direction == "buy" and inputs.rsi >= cfg.rsi_overbought:
            score += cfg.rsi_points
            signals.append(SmartSignal("rsi_overbought", cfg.rsi_points))
        elif direction == "sell" and inputs.rsi <= cfg.rsi_oversold:
            score += cfg.rsi_points
            signals.append(SmartSignal("rsi_oversold", cfg.rsi_points))

    crossed = (
        direction == "buy"
        and inputs.ema9 is not None
        and inputs.ema21 is not None
        and inputs.ema9 < inputs.ema21
    ) or (
        direction == "sell"
        and inputs.ema9 is not None
        and inputs.ema21 is not None
        and inputs.ema9 > inputs.ema21
    )
    if crossed:
        score += cfg.ema_points
        signals.append(SmartSignal("ema_crossover", cfg.ema_points))

    if _sentiment_is_negative(inputs.sentiment, direction):
        score += cfg.sentiment_points
        signals.append(SmartSignal("negative_sentiment", cfg.sentiment_points))

    if (
        direction == "buy"
        and inputs.current_price > inputs.entry_price
        and inputs.volume_trend == "decreasing"
    ):
        score += cfg.volume_points
        signals.append(SmartSignal("volume_divergence", cfg.volume_points))

    valid_resistance = [
        lvl for lvl in inputs.resistance_levels if lvl > inputs.entry_price
    ]
    valid_support = [lvl for lvl in inputs.support_levels if lvl < inputs.entry_price]
    if direction == "buy" and valid_resistance:
        nearest_resistance = min(valid_resistance)
        if inputs.current_price >= nearest_resistance:
            score += cfg.sr_points
            signals.append(SmartSignal("resistance_hit", cfg.sr_points))
    elif direction == "sell" and valid_support:
        nearest_support = max(valid_support)
        if inputs.current_price <= nearest_support:
            score += cfg.sr_points
            signals.append(SmartSignal("support_hit", cfg.sr_points))

    return score, tuple(signals)


def _recommendation_from_score(
    signal_score: int, pnl_pct: float, cfg: SmartExitConfig
) -> str:
    """Verbatim mapping (smart_exit.py:181-188)."""
    if pnl_pct < cfg.min_profit_pct:
        return "hold"
    if signal_score >= cfg.signal_threshold:
        return "exit_now"
    if signal_score >= cfg.warn_threshold:
        return "reduce"
    return "hold"


def evaluate_smart_exit_decision(
    inputs: SmartExitInputs, cfg: SmartExitConfig
) -> SmartExitDecision:
    """The ported gate + score + recommendation (smart_exit.py:268-275).

    The profit gate comes FIRST exactly like the legacy: below
    ``min_profit_pct`` the position is held WITHOUT scoring (the score
    stays 0 with no fired signals).
    """
    if inputs.direction == "buy":
        pnl_pct = (
            (inputs.current_price - inputs.entry_price) / inputs.entry_price * 100.0
        )
    else:
        pnl_pct = (
            (inputs.entry_price - inputs.current_price) / inputs.entry_price * 100.0
        )
    if pnl_pct < cfg.min_profit_pct:
        return SmartExitDecision(
            recommendation="hold", signal_score=0, signals=(), pnl_pct=pnl_pct
        )
    score, signals = _score_smart_exit_signals(inputs, cfg)
    return SmartExitDecision(
        recommendation=_recommendation_from_score(score, pnl_pct, cfg),
        signal_score=score,
        signals=signals,
        pnl_pct=pnl_pct,
    )
