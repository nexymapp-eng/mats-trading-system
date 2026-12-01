"""Legacy MTF alignment consensus — verbatim port (session P1-5, owner order).

The multi-timeframe consensus the live scanner published with every tech
report, ported verbatim from ``agents/technical_analysis/indicators.py:
301-358`` (``calculate_mtf_alignment``): per-timeframe direction votes
(close vs EMA21 and MACD-histogram sign), then the legacy consensus
mapping (``strong_bullish`` / ``bullish`` / ``bearish`` / ``mixed`` /
``neutral`` / ``unavailable``). Two documented deviations, both carried
over from the session's owner-approved port scope:

1. The legacy ``MTF_TIMEFRAMES`` constant (``["4h", "1h", "15m"]``,
   audit §15 defect) is NOT reproduced — the timeframe set travels as an
   argument, built from ``params.strategy.execution_timeframes`` (FIX-A7:
   one matrix from params, read by one code path).
2. The legacy ``mtf_score_adjustment`` bonuses/penalties are NOT ported —
   the audit's dead-code finding (``workflow.py:376-387``) proved the
   legacy computed but never applied them, and the composition port
   (``score.py``) carries no MTF adjustment either.

A timeframe is ``unavailable`` iff its key is absent from ``tf_data`` —
the replay equivalent of a scanner running before that timeframe had any
closed bar. A present timeframe votes exactly like the legacy: both
comparisons false (flat tape, or a NaN that flowed through) → neutral.

C1/C6: no I/O and no clock — identical inputs yield an identical
consensus string.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["TfAlignmentInput", "mtf_consensus"]


@dataclass(frozen=True)
class TfAlignmentInput:
    """One timeframe's alignment votes — all values required (C6).

    The caller omits the timeframe's KEY entirely when the replay has no
    fully-closed bar for it (→ ``unavailable``, the legacy ``tf_data``
    missing-key behaviour); a present key always carries real floats.
    """

    close: float
    ema21: float
    macd_hist: float


def mtf_consensus(
    tf_data: Mapping[str, TfAlignmentInput],
    timeframes: Sequence[str],
) -> str:
    """The legacy consensus mapping, verbatim (indicators.py:301-349).

    Args:
        tf_data: Per-timeframe votes; a missing key means that timeframe
            is ``unavailable`` (no closed bar yet in the replay).
        timeframes: The timeframe set to vote over (from params — R5).

    Returns:
        The legacy consensus string: ``strong_bullish`` when every
        available timeframe is bullish, ``bullish`` when ≥ 2 are bullish
        and bullish dominates, ``bearish`` when every available timeframe
        is bearish or ≥ 2 are bearish and bearish dominates, ``mixed``
        when any vote exists but neither side dominates, ``neutral`` when
        votes exist but all are flat, and ``unavailable`` when no
        timeframe voted at all.
    """
    alignment: dict[str, str] = {}
    bullish_count = 0
    bearish_count = 0

    for tf in timeframes:
        info = tf_data.get(tf)
        if info is None:
            alignment[tf] = "unavailable"
            continue
        if info.close > info.ema21 and info.macd_hist > 0:
            alignment[tf] = "bullish"
            bullish_count += 1
        elif info.close < info.ema21 and info.macd_hist < 0:
            alignment[tf] = "bearish"
            bearish_count += 1
        else:
            alignment[tf] = "neutral"

    available = sum(1 for v in alignment.values() if v != "unavailable")

    if available == 0:
        return "unavailable"
    if bullish_count == available:
        return "strong_bullish"
    if bullish_count >= 2 and bullish_count > bearish_count:
        return "bullish"
    if bearish_count == available:
        return "bearish"
    if bearish_count >= 2 and bearish_count > bullish_count:
        return "bearish"
    if bullish_count > 0 or bearish_count > 0:
        return "mixed"
    return "neutral"
