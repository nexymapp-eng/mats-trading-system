"""AI-powered analysis summary via Gemma.

Aggregates indicator data into a structured prompt, calls the shared AI client,
and caches successful responses for one hour.

Constitution Principle IV: On Gemma failure, degrade safely to rule-based output.
"""

from __future__ import annotations

import json
from typing import Any

from core.config.params import get_params
from core.strategy.timeframes import timeframe_matrix

from shared.ai_cache import cache_response, get_cached_response
from shared.ai_client import generate
from shared.logger import log

AGENT_NAME = "technical_analysis"
AI_CACHE_KEY_PREFIX = "tech"
AI_CACHE_TTL_HOURS = 1


def rule_based_fallback(indicators: Any) -> dict[str, Any]:
    """Deterministic rule-based direction/confidence helper."""
    if hasattr(indicators, "model_dump"):
        ind_dict = indicators.model_dump()
    elif isinstance(indicators, dict):
        ind_dict = indicators
    else:
        ind_dict = vars(indicators)

    rsi_raw = ind_dict.get("rsi")
    macd_hist_raw = ind_dict.get("macd_histogram")
    ema9_raw = ind_dict.get("ema_9")
    ema21_raw = ind_dict.get("ema_21")
    rsi = float(50 if rsi_raw is None else rsi_raw)
    macd_hist = float(0 if macd_hist_raw is None else macd_hist_raw)
    ema9 = float(0 if ema9_raw is None else ema9_raw)
    ema21 = float(1 if ema21_raw is None else ema21_raw)

    score = 0
    signals = 0

    if rsi_raw is not None:
        if rsi > 55:
            score += 1
        elif rsi < 45:
            score -= 1
        signals += 1

    if macd_hist_raw is not None:
        if macd_hist > 0:
            score += 1
        elif macd_hist < 0:
            score -= 1
        signals += 1

    if ema9_raw is not None and ema21_raw is not None:
        if ema9 > ema21:
            score += 1
        elif ema9 < ema21:
            score -= 1
        signals += 1

    if signals == 0:
        return {"direction": "neutral", "confidence": 50.0}

    ratio = score / signals
    if ratio > 0.33:
        direction = "bullish"
        confidence = 55.0 + (ratio * 15)
    elif ratio < -0.33:
        direction = "bearish"
        confidence = 55.0 + (abs(ratio) * 15)
    else:
        direction = "neutral"
        confidence = 50.0

    return {"direction": direction, "confidence": round(min(confidence, 70.0), 1)}


def _build_fallback_analysis(indicators: Any, reason: str) -> dict[str, Any]:
    """Build a deterministic fallback payload when AI is unavailable."""
    fallback = rule_based_fallback(indicators)
    direction = fallback["direction"]

    if direction == "bullish":
        scenarios = {
            "bullish_probability": 55,
            "bearish_probability": 20,
            "neutral_probability": 25,
        }
    elif direction == "bearish":
        scenarios = {
            "bullish_probability": 20,
            "bearish_probability": 55,
            "neutral_probability": 25,
        }
    else:
        scenarios = {
            "bullish_probability": 25,
            "bearish_probability": 25,
            "neutral_probability": 50,
        }

    return {
        **fallback,
        "summary": "Rule-based fallback used because AI analysis was unavailable.",
        "key_risk": f"AI unavailable: {reason}",
        "scenarios": scenarios,
        "pattern_score": 0.0,
        "pattern_summary": [],
        "is_cached": False,
        "ai_available": False,
        "fallback_reason": reason,
    }


def _indicator_value(indicators: Any, name: str) -> Any:
    """Read a value from an indicators object/dict by name, or None."""
    try:
        if indicators is None:
            return None
        if isinstance(indicators, dict):
            return indicators.get(name)
        return getattr(indicators, name, None)
    except Exception:
        return None


def _safe_float_str(value: Any, ndigits: int = 4) -> str | None:
    """Convert a value to a rounded float string, or None on failure."""
    try:
        if value is None:
            return None
        return f"{round(float(value), ndigits)}"
    except (TypeError, ValueError):
        return None


def _build_cache_key(
    symbol: str,
    timeframe: str,
    indicators: Any = None,
    df: Any = None,
    pattern_score: float = 0.0,
) -> str:
    """Build cache key including a market-state fingerprint.

    Including the fingerprint prevents stale Gemma predictions from being
    reused when candles, indicators, regime, or patterns have changed. Fields
    are rounded coarsely so the cache still hits within the same candle while
    invalidating on meaningful market-context changes.
    """
    parts: list[str] = []

    # Latest candle close + timestamp — strongest freshness signal.
    if df is not None:
        try:
            if hasattr(df, "iloc") and len(df) > 0:
                last_row = df.iloc[-1]
                close_col = None
                for cand in ("close", "Close"):
                    if cand in df.columns:
                        close_col = cand
                        break
                if close_col is not None:
                    close_str = _safe_float_str(last_row[close_col], ndigits=6)
                    if close_str is not None:
                        parts.append(f"c={close_str}")
                if hasattr(df, "index") and len(df.index) > 0:
                    parts.append(f"t={df.index[-1]}")
        except Exception:
            pass

    rsi = _safe_float_str(_indicator_value(indicators, "rsi"), ndigits=1)
    macd_hist = _safe_float_str(
        _indicator_value(indicators, "macd_histogram"), ndigits=4
    )
    ema21 = _safe_float_str(_indicator_value(indicators, "ema_21"), ndigits=4)
    regime = _indicator_value(indicators, "market_regime")
    mtf_consensus = _indicator_value(indicators, "mtf_consensus")

    if rsi is not None:
        parts.append(f"rsi={rsi}")
    if macd_hist is not None:
        parts.append(f"mh={macd_hist}")
    if ema21 is not None:
        parts.append(f"e21={ema21}")
    if isinstance(regime, str) and regime:
        parts.append(f"reg={regime}")
    if isinstance(mtf_consensus, str) and mtf_consensus:
        parts.append(f"mtf={mtf_consensus}")

    try:
        parts.append(f"ps={round(float(pattern_score), 4)}")
    except (TypeError, ValueError):
        parts.append("ps=0.0")

    fingerprint = "|".join(parts)
    return f"{AI_CACHE_KEY_PREFIX}:{symbol}:{timeframe}:{fingerprint}"


def build_analysis_prompt(
    symbol: str,
    timeframe: str,
    indicators: Any,
    df: Any | None,
    pattern_summary: list[dict[str, str]] | None = None,
    support_levels: list[float] | None = None,
    resistance_levels: list[float] | None = None,
) -> str:
    """Build the Gemini prompt for technical analysis.

    Args:
        pattern_summary: Optional list of detected patterns with descriptions
            from ``score_patterns()``.  Each entry has keys
            ``name``, ``signal``, ``strength``, ``desc``.
    """
    if hasattr(indicators, "model_dump"):
        indicators = indicators.model_dump()
    elif not isinstance(indicators, dict):
        indicators = vars(indicators)

    rsi = float(indicators.get("rsi") or 50)
    macd_hist = float(indicators.get("macd_histogram") or 0)
    macd_val = float(indicators.get("macd_value") or 0)
    macd_signal = float(indicators.get("macd_signal") or 0)
    adx = float(indicators.get("adx") or 0)
    ema9 = float(indicators.get("ema_9") or 0)
    ema21 = float(indicators.get("ema_21") or 0)
    ema50 = float(indicators.get("ema_50") or 0)
    ema200 = float(indicators.get("ema_200") or 0)
    atr = float(indicators.get("atr") or 0)

    has_df = df is not None and len(df) > 0
    current_price = float(df["close"].iloc[-1]) if has_df else 0.0

    if has_df and "volume" in df.columns and len(df) >= 20:
        curr_vol = float(df["volume"].iloc[-1])
        avg_vol = float(df["volume"].tail(20).mean())
        vol_ratio = round(curr_vol / avg_vol, 2) if avg_vol > 0 else 1.0
    else:
        vol_ratio = 1.0

    above_ema9 = current_price > ema9
    above_ema21 = current_price > ema21
    above_ema50 = current_price > ema50
    ema9_vs_21 = "above" if ema9 > ema21 else "below"

    rule_score = 0
    if rsi > 55:
        rule_score += 1
    elif rsi < 45:
        rule_score -= 1
    if macd_hist > 0:
        rule_score += 1
    elif macd_hist < 0:
        rule_score -= 1
    if ema9 > ema21:
        rule_score += 1
    elif ema9 < ema21:
        rule_score -= 1
    if above_ema21:
        rule_score += 1
    else:
        rule_score -= 1

    if rule_score >= 2:
        rule_hint = "bullish"
    elif rule_score <= -2:
        rule_hint = "bearish"
    else:
        rule_hint = "neutral"

    # Task D: Last 4 Candles Context
    last_4_candles_text = "N/A"
    if has_df and len(df) >= 4:
        recent = df.tail(4)
        c_lines = []
        for _, row in recent.iterrows():
            c_lines.append(
                f"  - O:{row['open']:.2f} H:{row['high']:.2f} L:{row['low']:.2f} C:{row['close']:.2f} V:{row.get('volume', 0):.0f}"
            )
        last_4_candles_text = "\n".join(c_lines)

    # Task E1: S/R Proximity check for RANGING
    at_sr = False
    if current_price > 0:
        all_levels = (support_levels or []) + (resistance_levels or [])
        for lvl in all_levels:
            if abs(current_price - lvl) / current_price * 100 < 0.5:
                at_sr = True
                break

    # Build candlestick pattern section for the prompt (Strategy-3)
    if pattern_summary:
        patterns_text = "\n".join(
            f"  - {p['name']}: {p['desc']} [signal={p['signal']}, strength={p['strength']}]"
            for p in pattern_summary
        )
    else:
        patterns_text = "  (none detected)"

    market_regime = indicators.get("market_regime", "UNKNOWN")
    regime_details = indicators.get("regime_details", "N/A")
    vwap = indicators.get("vwap", "N/A")
    vwap_dist = float(indicators.get("vwap_distance_pct") or 0)
    vwap_signal = indicators.get("vwap_signal", "N/A")
    mtf_consensus = indicators.get("mtf_consensus", "N/A")
    bullish_tf_count = int(indicators.get("bullish_tf_count") or 0)
    mtf_alignment = indicators.get("mtf_alignment") or {}
    # FIX-A7: the denominator and the rendered rows come from the params
    # matrix (strategy.execution_timeframes via the single reader) — never
    # hardcoded. Known legacy gap until the legacy path is decomposed: the
    # numerator still counts the legacy scan frames (risk_constants
    # MTF_TIMEFRAMES), so a scanned frame outside the params matrix (4h)
    # feeds the consensus without a row, and a params frame the legacy scan
    # does not cover (5m) renders honestly as N/A.
    #
    # C1 (P0-16-F1): the params read happens HERE, in the calling layer —
    # core/strategy/timeframes.py takes the matrix as an argument and reads
    # no file, so the pure package stays pure.
    exec_tfs = timeframe_matrix(get_params().strategy).execution
    mtf_rows = "\n".join(
        f"  * {tf}:  {mtf_alignment.get(tf, 'N/A')}" for tf in exec_tfs
    )

    market_context = f"""
MARKET CONTEXT:
- Market Regime: {market_regime} ({regime_details})
- VWAP: {vwap} | Distance: {vwap_dist:+.2f}% | Signal: {vwap_signal}
- Multi-Timeframe Consensus: {mtf_consensus} ({bullish_tf_count}/{len(exec_tfs)} bullish timeframes)
{mtf_rows}
"""

    additional_rules = f"""
MARKET REGIME RULES (MANDATORY):
- If market_regime is RANGING:
  * Price is AT support/resistance ({at_sr}): Confidence MUST NOT exceed 60%, suggest reversal if supported.
  * Price is NOT at support/resistance ({not at_sr}): Default to 'neutral' direction with 45% confidence, UNLESS indicators give a CLEAR signal. Priority order: a clear indicator signal (RSI>55 AND MACD positive AND price above EMA21 for bullish; RSI<45 AND MACD negative AND price below EMA21 for bearish) OVERRIDES the ranging-neutral default. Do NOT default to neutral merely because the market is ranging when such a clear signal is present.
- If market_regime is WEAK_TREND (ADX 20-25):
  * Confidence MUST NOT exceed 65%. Signal is possible but weak.
  * Reduce position size in summary recommendation.
  * Mention "weak trend — use tight stop loss" in summary.
- If VWAP distance > +3%: price is overextended above VWAP
  * Warn about overextension risk in summary
  * Reduce your confidence by 10 points
- If bullish_tf_count < 2 for a bullish signal:
  * Confidence MUST NOT exceed 65%
  * Mention timeframe divergence in summary

VOLUME RULES (MANDATORY):
- If volume ratio < 0.8: The signal lacks volume confirmation. Deduct 10 points from confidence and state "signal without volume" in the summary.
- If volume ratio >= 1.5: Strong volume confirmation. Add 5 points to confidence.
"""

    output_format = """Respond ONLY with valid JSON, no markdown, no explanation:
{
  "direction": "bullish" | "bearish" | "neutral",
  "confidence": <integer 0-100>,
  "summary": "<2-3 sentences max>",
  "key_risk": "<main risk that would invalidate this trade>",
  "scenarios": {
    "bullish_probability": <integer 0-100>,
    "bearish_probability": <integer 0-100>,
    "neutral_probability": <integer 0-100>
  }
}

VALIDATION: bullish_probability + bearish_probability + neutral_probability MUST equal 100."""

    prompt = f"""Analyze {symbol} technical data for {timeframe} timeframe.

DATA:
Price: {current_price:.4f}
RSI(14): {rsi:.1f}
MACD histogram: {macd_hist:+.4f}
MACD line vs Signal: {"MACD > Signal (bullish)" if macd_val > macd_signal else "MACD < Signal (bearish)"}
ADX: {adx:.1f}
EMA9: {ema9:.4f} ({ema9_vs_21} EMA21)
EMA21: {ema21:.4f}
EMA50: {ema50:.4f}
EMA200: {ema200:.4f}
Price above EMA9: {above_ema9}
Price above EMA21: {above_ema21}
Price above EMA50: {above_ema50}
Volume ratio vs 20-avg: {vol_ratio}x
ATR: {atr:.4f}
Rule-based hint: {rule_hint}
{market_context}
LAST 4 CANDLES:
{last_4_candles_text}

CANDLESTICK PATTERN ANALYSIS:
Detected patterns:
{patterns_text}

Pattern interpretation rules you MUST follow:
- If patterns are predominantly BEARISH (Shooting Star, Hanging Man, Evening Star,
  Dark Cloud Cover, Bearish Engulfing, Three Black Crows, Gravestone Doji):
  These indicate HIGH PROBABILITY of price DECLINE. Do NOT suggest bullish direction.

- If patterns are predominantly BULLISH (Hammer, Morning Star, Piercing Line,
  Bullish Engulfing, Three White Soldiers, Dragonfly Doji):
  These indicate HIGH PROBABILITY of price RISE. Confirm bullish if trend supports.

- If DOJI patterns appear after a strong trend: HIGH PROBABILITY of REVERSAL.
  Adjust confidence DOWN to 50-55% — market is uncertain.

- CRITICAL: If the price is BELOW EMA21 AND EMA9 < EMA21,
  direction MUST be 'bearish' regardless of other signals.
{additional_rules}
TASK: Give direction and confidence based on DATA, PATTERNS, and MARKET CONTEXT.

CONFIDENCE GUIDE:
- 75-85: Strong signal, most indicators agree
- 65-74: Moderate signal, majority agree
- 55-64: Weak signal, slight lean one direction
- 45-54: Neutral, mixed signals

Do NOT default to neutral just because market is ranging when a clear signal is present.
If RSI>55 AND MACD positive AND price above EMA21: that IS bullish (overrides ranging default).
If RSI<45 AND MACD negative AND price below EMA21: that IS bearish (overrides ranging default).

{output_format}"""

    _ = macd_val
    return prompt


def _build_prompt(
    symbol: str,
    timeframe: str,
    indicators: Any,
    df: Any | None,
    pattern_summary: list[dict[str, str]] | None = None,
) -> str:
    """Backward-compatible wrapper for older callers."""
    return build_analysis_prompt(
        symbol=symbol,
        timeframe=timeframe,
        indicators=indicators,
        df=df,
        pattern_summary=pattern_summary,
    )


def _parse_gemma_response(response_text: str) -> dict[str, Any]:
    """Parse Gemma's JSON response, handling both old and new schema."""
    text = response_text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        lines = [line for line in lines if not line.strip().startswith("```")]
        text = "\n".join(lines)

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}") + 1
        if start >= 0 and end > start:
            try:
                parsed = json.loads(text[start:end])
            except json.JSONDecodeError as e:
                raise ValueError(
                    f"Could not parse Gemini response as JSON. Error: {e}. Raw text: {text}"
                ) from None
        else:
            raise ValueError(
                f"Could not parse Gemini response as JSON. Raw text: {text}"
            ) from None

    if (
        "direction" not in parsed
        or "confidence" not in parsed
        or "summary" not in parsed
    ):
        raise ValueError(
            f"Missing required fields in Gemini response: {list(parsed.keys())}"
        )

    if parsed["direction"] not in ("bullish", "bearish", "neutral"):
        parsed["direction"] = "neutral"

    try:
        conf = float(parsed["confidence"])
        parsed["confidence"] = max(0, min(100, conf))
    except (ValueError, TypeError):
        parsed["confidence"] = 50.0

    # Merge key_risk into summary (new schema)
    key_risk = parsed.get("key_risk", "")
    summary = parsed.get("summary", "")
    if key_risk and key_risk not in summary:
        parsed["summary"] = f"{summary} Key Risk: {key_risk}"

    # Validate + normalise scenarios (new schema)
    scenarios = parsed.get("scenarios", {})
    if scenarios and isinstance(scenarios, dict):
        bull = int(scenarios.get("bullish_probability") or 0)
        bear = int(scenarios.get("bearish_probability") or 0)
        neut = int(scenarios.get("neutral_probability") or 0)
        total = bull + bear + neut
        if total != 100 and total > 0:
            # Normalise so they sum to 100
            bull = round(bull / total * 100)
            bear = round(bear / total * 100)
            neut = 100 - bull - bear
            scenarios = {
                "bullish_probability": bull,
                "bearish_probability": bear,
                "neutral_probability": neut,
            }
        parsed["scenarios"] = scenarios

    return parsed


async def analyze(
    symbol: str,
    timeframe: str,
    indicators: Any,
    patterns: list[Any],
    fibonacci: Any,
    support_levels: list[float],
    resistance_levels: list[float],
    df: Any | None = None,
    pattern_summary: list[dict[str, str]] | None = None,
    pattern_score: float = 0.0,
) -> dict[str, Any]:
    """Get AI analysis summary for technical data.

    Args:
        pattern_summary: From ``score_patterns().pattern_summary``.
        pattern_score: Normalised pattern score in [-1,+1].
    """
    _ = fibonacci
    _ = support_levels
    _ = resistance_levels

    cache_key = _build_cache_key(
        symbol,
        timeframe,
        indicators=indicators,
        df=df,
        pattern_score=pattern_score,
    )

    try:
        cached = get_cached_response(cache_key)
        if cached is not None:
            log(
                "INFO",
                AGENT_NAME,
                "AI cache hit -- skipping Gemma call",
                symbol=symbol,
                timeframe=timeframe,
            )
            return {**cached, "is_cached": True}
    except Exception:
        pass

    prompt = build_analysis_prompt(
        symbol=symbol,
        timeframe=timeframe,
        indicators=indicators,
        df=df,
        pattern_summary=pattern_summary,
        support_levels=support_levels,
        resistance_levels=resistance_levels,
    )

    try:
        response_text = await generate(prompt)
    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "AI analysis failed -- using rule-based fallback",
            symbol=symbol,
            timeframe=timeframe,
            error=str(exc),
        )
        return _build_fallback_analysis(indicators, str(exc))

    try:
        parsed = _parse_gemma_response(response_text)
    except ValueError as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "AI response parsing failed -- using rule-based fallback",
            symbol=symbol,
            timeframe=timeframe,
            error=str(exc),
        )
        return _build_fallback_analysis(indicators, str(exc))

    # ── Strategy-2: apply pattern_score adjustments to confidence ──────
    ai_direction = parsed.get("direction", "neutral")
    ai_confidence = float(parsed.get("confidence", 50))

    # P1.3: direction-aware pattern confidence. Increase confidence only when
    # pattern direction AGREES with AI direction; penalize when it opposes.
    # (Previously a positive pattern_score always added confidence even for
    # bearish AI predictions, and vice versa.)
    pattern_dir: str | None = None
    if pattern_score > 0.3:
        pattern_dir = "bullish"
    elif pattern_score < -0.3:
        pattern_dir = "bearish"

    if pattern_dir is not None and ai_direction in ("bullish", "bearish"):
        if pattern_dir == ai_direction:
            ai_confidence += 5
        else:
            ai_confidence -= 5

    # If pattern_score strongly opposes the AI direction, penalise heavily
    if abs(pattern_score) > 0.6 and (
        (ai_direction == "bullish" and pattern_score < -0.6)
        or (ai_direction == "bearish" and pattern_score > 0.6)
    ):
        ai_confidence -= 10
        log(
            "WARNING",
            AGENT_NAME,
            "Pattern score strongly opposes AI direction",
            symbol=symbol,
            ai_direction=ai_direction,
            pattern_score=pattern_score,
        )

    parsed["confidence"] = max(0, min(100, round(ai_confidence, 1)))
    parsed["pattern_score"] = pattern_score
    parsed["pattern_summary"] = pattern_summary or []
    # ──────────────────────────────────────────────────────────────────

    try:
        cache_response(
            cache_key,
            {**parsed, "ai_available": True},
            ttl_hours=AI_CACHE_TTL_HOURS,
        )
    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Failed to cache AI response",
            symbol=symbol,
            timeframe=timeframe,
            error=str(exc),
        )

    log(
        "INFO",
        AGENT_NAME,
        "AI analysis complete",
        symbol=symbol,
        timeframe=timeframe,
        direction=parsed["direction"],
        confidence=parsed["confidence"],
        pattern_score=pattern_score,
    )

    return {**parsed, "is_cached": False, "ai_available": True}
