"""Legacy score composition — verbatim port (session P1-5, owner order).

The combined 0-100 score the live scanner would publish, ported verbatim
from the legacy path: every branch that the legacy actually APPLIED, and
none of the dead ones. Source branches (line references in each helper):

- analyzer consensus — ``agents/technical_analysis/analyzer.py:44-70``:
  RSI/MACD/EMA9-21 availability-gated votes → direction + confidence.
- pre-trade soft filters — ``agents/orchestrator/workflow.py:286-390``:
  soft penalties/bonuses (never block); hard rejections (ADX / confidence
  minimums) reported separately, never folded into the score.
- composition — ``workflow.py:1244-1262``: pattern confidence, weighted
  raw score, penalty total capped at ``max_penalty``, then bonuses.
- regime adjustment — ``workflow.py:1274``: ``combined += adjustment``.
- final rounding — ``workflow.py:1378``: ``round(score, 2)``.

NOT ported (documented dead code in the legacy): the ``MTF_PRETRADE_*``
bonus/penalty constants (``shared/risk_constants.py:304-306``) — defined
but applied nowhere in the legacy path.

Replay-neutral rules (owner-approved E-B-1 scope, P1-5 report §8): inputs
the historical replay cannot reconstruct — sentiment confidence/direction,
S/R levels — are OPTIONAL, and their absence means the branch NEVER fires
(a penalty applies only when its evidence exists and is unfavourable;
``adx=None`` and ``sentiment_confidence=None`` skip their branches).

C1/C6: no I/O and no clock — every value arrives as an argument, every
threshold travels inside :class:`ScoreConfig` (built from ``params.yaml``
by the composition root — R5), and identical inputs yield a bit-identical
outcome.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "ScoreConfig",
    "ScoreInputs",
    "ScoreOutcome",
    "analyzer_confidence",
    "compose_score",
    "pattern_confidence",
]


@dataclass(frozen=True)
class ScoreConfig:
    """Every composition constant, passed in from ``params.yaml`` (R5)."""

    # signal weights (risk_constants.py:46-48)
    technical_weight: float
    sentiment_weight: float
    pattern_weight: float
    # consensus formula (analyzer.py:60-70)
    bullish_ratio: float
    base_confidence: float
    confidence_span: float
    neutral_confidence: float
    # hard-rejection minimums (risk_constants.py:53-55, 207)
    min_technical_confidence: float
    min_ai_confidence: float
    min_adx: float
    min_sentiment_confidence: float
    # soft penalties (+) and bonuses (carried as positive magnitudes)
    primary_tf_bearish: int
    low_sent_conf: int
    downtrend_mtf_bullish: int
    downtrend_mtf_bearish: int
    price_below_ema21: int
    ema9_below_ema21: int
    low_volume: int
    high_volume_bonus: int
    sr_proximity: int
    sentiment_confirms_bonus: int
    sentiment_contradicts: int
    max_penalty: int


@dataclass(frozen=True)
class ScoreInputs:
    """One candidate's composition inputs — None means historically absent."""

    current_price: float
    # analyzer consensus inputs (availability-gated, analyzer.py:33-58)
    rsi: float | None = None
    macd_hist: float | None = None
    ema9: float | None = None
    ema21: float | None = None
    # pattern layer (workflow.py:1244)
    pattern_score: float = 0.0  # score_patterns output, -1..1
    # context (workflow.py:296, 328, 346)
    mtf_consensus: str = "neutral"  # "bullish" | "bearish" | "neutral"
    adx: float | None = None  # None skips the ADX hard rejection
    volume_signal: str = "normal"  # "low" | "normal" | "high"
    regime_adjustment: float = 0.0  # tech_data.regime_score_adjustment
    # replay-unavailable layers — absent ⇒ branch never fires (report §8)
    sentiment_confidence: float | None = None
    sentiment: str | None = None  # "bullish"/"very_bullish"/"bearish"/...
    resistance_levels: tuple[float, ...] = ()


@dataclass(frozen=True)
class ScoreOutcome:
    """The composition result: score, hard rejections, applied penalties."""

    combined_score: float
    direction: str  # the consensus direction ("bullish"/"bearish"/"neutral")
    hard_rejections: tuple[str, ...]  # legacy blocks the trade entirely
    penalties: tuple[tuple[str, int], ...]  # soft, already inside the score


def analyzer_confidence(
    rsi: float | None,
    macd_hist: float | None,
    ema9: float | None,
    ema21: float | None,
) -> tuple[str, float]:
    """Consensus vote → (direction, confidence) — analyzer.py:44-70.

    Each indicator votes only when its value is AVAILABLE (None = no vote,
    the legacy's missing-report behaviour); a fully unavailable tape is
    neutral at the neutral confidence.
    """
    score = 0
    signals = 0
    if rsi is not None:
        score += 1 if rsi > 55 else (-1 if rsi < 45 else 0)
        signals += 1
    if macd_hist is not None:
        score += 1 if macd_hist > 0 else (-1 if macd_hist < 0 else 0)
        signals += 1
    if ema9 is not None and ema21 is not None:
        score += 1 if ema9 > ema21 else (-1 if ema9 < ema21 else 0)
        signals += 1
    if signals == 0:
        return "neutral", 50.0
    ratio = score / signals
    if ratio > 0.33:
        return "bullish", 55.0 + (ratio * 15)
    if ratio < -0.33:
        return "bearish", 55.0 + (abs(ratio) * 15)
    return "neutral", 50.0


def pattern_confidence(pattern_score: float) -> float:
    """Pattern score (-1..1) → 0-100 confidence — workflow.py:1244."""
    return max(0.0, min(100.0, 50 + pattern_score * 50))


def compose_score(inputs: ScoreInputs, cfg: ScoreConfig) -> ScoreOutcome:
    """The full legacy composition, verbatim (workflow.py:1244-1262, 1274)."""
    tech_dir, tech_conf = analyzer_confidence(
        inputs.rsi, inputs.macd_hist, inputs.ema9, inputs.ema21
    )
    pattern_conf = pattern_confidence(inputs.pattern_score)

    raw_score = (
        cfg.technical_weight * tech_conf
        + cfg.sentiment_weight * (inputs.sentiment_confidence or 0.0)
        + cfg.pattern_weight * pattern_conf
    )

    penalties: list[tuple[str, int]] = []
    hard_rejections: list[str] = []

    # Hard rejections (workflow.py:302-321) — reported, never scored.
    if inputs.adx is not None and inputs.adx < cfg.min_adx:
        hard_rejections.append(
            f"ADX {inputs.adx:.1f} below {cfg.min_adx} - market too choppy"
        )
    if tech_conf < cfg.min_technical_confidence:
        hard_rejections.append(
            f"Technical confidence {tech_conf:.0f}% below "
            f"minimum {cfg.min_technical_confidence}%"
        )
    if tech_conf < cfg.min_ai_confidence:
        hard_rejections.append(
            f"AI Confidence {tech_conf:.0f}% below absolute threshold "
            f"{cfg.min_ai_confidence}%"
        )

    # Soft penalties/bonuses (workflow.py:326-386), verbatim conditions.
    if (
        tech_dir == "bearish"
        and _is_bearish(inputs.sentiment)
        and inputs.mtf_consensus == "bullish"
    ):
        penalties.append(("primary_tf_bearish_vs_mtf_bullish", cfg.primary_tf_bearish))
    if (
        inputs.sentiment_confidence is not None
        and inputs.sentiment_confidence < cfg.min_sentiment_confidence
    ):
        penalties.append(("low_sent_conf", cfg.low_sent_conf))
    if inputs.current_price > 0:
        # Legacy effective defaults (workflow.py:299-300): a missing report
        # value read as ema9=0 / ema21=1 — reproduced verbatim, so an absent
        # EMA pair still lands in the conservative downtrend_both branch.
        ema9_eff = 0.0 if inputs.ema9 is None else inputs.ema9
        ema21_eff = 1.0 if inputs.ema21 is None else inputs.ema21
        if ema21_eff > 0:
            if inputs.current_price < ema21_eff and ema9_eff < ema21_eff:
                dt_penalty = (
                    cfg.downtrend_mtf_bullish
                    if inputs.mtf_consensus == "bullish"
                    else cfg.downtrend_mtf_bearish
                )
                penalties.append(("downtrend_both", dt_penalty))
            elif inputs.current_price < ema21_eff:
                penalties.append(("price_below_ema21", cfg.price_below_ema21))
            elif ema9_eff < ema21_eff:
                penalties.append(("ema9_below_ema21", cfg.ema9_below_ema21))
    if inputs.volume_signal == "low":
        penalties.append(("low_volume", cfg.low_volume))
    elif inputs.volume_signal == "high":
        penalties.append(("high_volume", -cfg.high_volume_bonus))
    if inputs.resistance_levels:
        valid_res = [r for r in inputs.resistance_levels if r > inputs.current_price]
        if valid_res:
            nearest_res = min(valid_res)
            dist_pct = (nearest_res - inputs.current_price) / inputs.current_price * 100
            if dist_pct <= 0.2:
                penalties.append(("sr_proximity", cfg.sr_proximity))
    if _is_bullish(inputs.sentiment):
        penalties.append(("sentiment_confirms", -cfg.sentiment_confirms_bonus))
    elif _is_bearish(inputs.sentiment):
        penalties.append(("sentiment_contradicts", cfg.sentiment_contradicts))

    penalty_total = sum(points for _, points in penalties if points > 0)
    bonus_total = sum(abs(points) for _, points in penalties if points < 0)
    if penalty_total > cfg.max_penalty:
        penalty_total = cfg.max_penalty

    combined = float(raw_score) - penalty_total + bonus_total
    combined += inputs.regime_adjustment
    combined = round(combined, 2)
    return ScoreOutcome(
        combined_score=combined,
        direction=tech_dir,
        hard_rejections=tuple(hard_rejections),
        penalties=tuple(penalties),
    )


def _is_bullish(sentiment: str | None) -> bool:
    return sentiment in ("bullish", "very_bullish")


def _is_bearish(sentiment: str | None) -> bool:
    return sentiment in ("bearish", "very_bearish")
