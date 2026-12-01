"""Smart-exit analysis for profitable open trades."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx

from shared.asset_types import resolve_asset_type
from shared.config import ORCHESTRATOR_HOST, ORCHESTRATOR_PORT
from shared.logger import log
from shared.price_fetcher import get_current_price
from shared.risk_constants import (
    MIN_PROFIT_FOR_SMART_EXIT_PCT,
    PATTERN_CONFIRM_THRESHOLD,
    SENTIMENT_REPORT_LOOKBACK_MINUTES,
    SMART_EXIT_EMA_POINTS,
    SMART_EXIT_PATTERN_POINTS,
    SMART_EXIT_RSI_OVERBOUGHT,
    SMART_EXIT_RSI_OVERSOLD,
    SMART_EXIT_RSI_POINTS,
    SMART_EXIT_SENTIMENT_POINTS,
    SMART_EXIT_SIGNAL_THRESHOLD,
    SMART_EXIT_SR_POINTS,
    SMART_EXIT_VOLUME_POINTS,
    SMART_EXIT_WARN_THRESHOLD,
    TECHNICAL_REPORT_LOOKBACK_MINUTES,
)
from shared.supabase_client import get_supabase_client
from shared.utils import safe_decimal

AGENT_NAME = "risk_management.smart_exit"

# Per-symbol consecutive skip counter for degraded-state alerting (P3.2).
# A trade is "skipped" when smart-exit cannot run (price-fetch failure or
# missing reports). After SKIP_ALERT_THRESHOLD consecutive skips for the same
# symbol, a system_alert is emitted so the operator knows smart exit is not
# protecting that position.
_SKIP_COUNTER: dict[str, int] = {}
SKIP_ALERT_THRESHOLD = 3


def _record_smart_exit_skip(symbol: str, reason: str) -> None:
    """Log a per-trade skip reason and emit a degraded alert when repeated."""
    log(
        "WARNING",
        AGENT_NAME,
        f"Smart-exit skipped for {symbol}: {reason}",
        symbol=symbol,
        skip_reason=reason,
    )
    count = _SKIP_COUNTER.get(symbol, 0) + 1
    _SKIP_COUNTER[symbol] = count
    if count == SKIP_ALERT_THRESHOLD:
        try:
            client = get_supabase_client()
            client.table("system_alerts").insert(
                {
                    "severity": "warning",
                    "category": "smart_exit",
                    "title": f"Smart exit degraded: {symbol}",
                    "message": (
                        f"Smart-exit has skipped {symbol} {count} consecutive "
                        f"cycles (last reason: {reason}). Position is not being "
                        f"actively protected by smart-exit analysis."
                    ),
                    "created_at": datetime.now(tz=UTC).isoformat(),
                }
            ).execute()
        except Exception as exc:
            log(
                "ERROR",
                AGENT_NAME,
                f"Failed to record smart-exit system_alert for {symbol}: {exc}",
                symbol=symbol,
                error=str(exc),
            )


def _clear_smart_exit_skip(symbol: str) -> None:
    """Reset the skip counter when smart-exit runs successfully for a symbol."""
    _SKIP_COUNTER.pop(symbol, None)


def _parse_levels(levels: list[Any] | None) -> list[Decimal]:
    parsed: list[Decimal] = []
    for level in levels or []:
        value = safe_decimal(level)
        if value > 0:
            parsed.append(value)
    return parsed


def _sentiment_is_negative(sentiment: str, direction: str) -> bool:
    if direction == "buy":
        return sentiment in {"bearish", "very_bearish"}
    return sentiment in {"bullish", "very_bullish"}


def _score_smart_exit_signals(
    payload: dict[str, Any],
) -> tuple[int, list[dict[str, Any]]]:
    direction = str(payload.get("direction") or "buy").lower()
    entry_price = safe_decimal(payload.get("entry_price"))
    current_price = safe_decimal(payload.get("current_price"))
    technical = payload.get("technical_report") or {}
    sentiment_report = payload.get("sentiment_report") or {}
    signals: list[dict[str, Any]] = []
    score = 0

    pattern_score = safe_decimal(technical.get("pattern_score"))
    if direction == "buy" and pattern_score <= -PATTERN_CONFIRM_THRESHOLD:
        score += SMART_EXIT_PATTERN_POINTS
        signals.append(
            {"signal": "bearish_pattern", "points": SMART_EXIT_PATTERN_POINTS}
        )
    elif direction == "sell" and pattern_score >= PATTERN_CONFIRM_THRESHOLD:
        score += SMART_EXIT_PATTERN_POINTS
        signals.append(
            {"signal": "bullish_pattern", "points": SMART_EXIT_PATTERN_POINTS}
        )

    rsi = safe_decimal(technical.get("rsi"))
    if direction == "buy" and rsi >= SMART_EXIT_RSI_OVERBOUGHT:
        score += SMART_EXIT_RSI_POINTS
        signals.append({"signal": "rsi_overbought", "points": SMART_EXIT_RSI_POINTS})
    elif direction == "sell" and rsi <= SMART_EXIT_RSI_OVERSOLD:
        score += SMART_EXIT_RSI_POINTS
        signals.append({"signal": "rsi_oversold", "points": SMART_EXIT_RSI_POINTS})

    ema_9 = safe_decimal(technical.get("ema_9"))
    ema_21 = safe_decimal(technical.get("ema_21"))
    if (direction == "buy" and ema_9 < ema_21) or (
        direction == "sell" and ema_9 > ema_21
    ):
        score += SMART_EXIT_EMA_POINTS
        signals.append({"signal": "ema_crossover", "points": SMART_EXIT_EMA_POINTS})

    sentiment = str(sentiment_report.get("sentiment") or "neutral").lower()
    if _sentiment_is_negative(sentiment, direction):
        score += SMART_EXIT_SENTIMENT_POINTS
        signals.append(
            {"signal": "negative_sentiment", "points": SMART_EXIT_SENTIMENT_POINTS}
        )

    volume_trend = str(technical.get("volume_trend") or "").lower()
    if (
        direction == "buy"
        and current_price > entry_price
        and volume_trend == "decreasing"
    ):
        score += SMART_EXIT_VOLUME_POINTS
        signals.append(
            {"signal": "volume_divergence", "points": SMART_EXIT_VOLUME_POINTS}
        )

    resistance_levels = _parse_levels(technical.get("resistance_levels"))
    support_levels = _parse_levels(technical.get("support_levels"))
    if direction == "buy":
        nearest_resistance = min(
            (level for level in resistance_levels if level > entry_price),
            default=None,
        )
        if nearest_resistance is not None and current_price >= nearest_resistance:
            score += SMART_EXIT_SR_POINTS
            signals.append({"signal": "resistance_hit", "points": SMART_EXIT_SR_POINTS})
    else:
        nearest_support = max(
            (level for level in support_levels if level < entry_price), default=None
        )
        if nearest_support is not None and current_price <= nearest_support:
            score += SMART_EXIT_SR_POINTS
            signals.append({"signal": "support_hit", "points": SMART_EXIT_SR_POINTS})

    return score, signals


def _recommendation_from_score(signal_score: int, pnl_pct: Decimal) -> str:
    if pnl_pct < MIN_PROFIT_FOR_SMART_EXIT_PCT:
        return "hold"
    if signal_score >= SMART_EXIT_SIGNAL_THRESHOLD:
        return "exit_now"
    if signal_score >= SMART_EXIT_WARN_THRESHOLD:
        return "reduce"
    return "hold"


async def _request_trade_close(trade_id: str, signal_id: str) -> bool:
    from shared.config import MATS_API_KEY

    # Without MATS_API_KEY the orchestrator's /trades/{id}/close endpoint
    # rejects with 401. Sending an empty X-API-Key header used to fail every
    # scheduled cycle; skip the close explicitly instead.
    if not MATS_API_KEY:
        log(
            "WARNING",
            AGENT_NAME,
            f"MATS_API_KEY not set — cannot dispatch smart-exit close for {trade_id}",
        )
        return False

    close_url = (
        f"http://{ORCHESTRATOR_HOST}:{ORCHESTRATOR_PORT}/trades/{trade_id}/close"
    )
    payload = {
        "close_reason": "smart_exit",
        "is_manual": False,
        "operator_rationale": "Closed by Smart Exit signal",
        "smart_exit_signal_id": signal_id,
    }
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.post(
            close_url,
            json=payload,
            headers={"X-API-Key": MATS_API_KEY},
        )
        response.raise_for_status()
    return True


def _persist_signal(
    trade_id: str,
    symbol: str,
    recommendation: str,
    signal_score: int,
    triggered_exit: bool,
    technical_report: dict[str, Any],
    sentiment_report: dict[str, Any],
    signals: list[dict[str, Any]],
) -> str:
    client = get_supabase_client()
    payload = {
        "trade_id": trade_id,
        "symbol": symbol,
        "recommendation": recommendation,
        "signal_score": signal_score,
        "triggered_exit": triggered_exit,
        "technical_report_id": technical_report.get("id"),
        "sentiment_report_id": sentiment_report.get("id"),
        "details": {
            "signals": signals,
            "technical_snapshot": {
                "rsi": technical_report.get("rsi"),
                "pattern_score": technical_report.get("pattern_score"),
                "ema_9": technical_report.get("ema_9"),
                "ema_21": technical_report.get("ema_21"),
                "volume_trend": technical_report.get("volume_trend"),
            },
            "sentiment_snapshot": {
                "sentiment": sentiment_report.get("sentiment"),
                "confidence": sentiment_report.get("confidence"),
            },
        },
    }
    result = client.table("smart_exit_signals").insert(payload).execute()
    return str(result.data[0]["id"])


async def evaluate_smart_exit(
    payload: dict[str, Any],
    *,
    dispatch_close: bool = True,
) -> dict[str, Any]:
    """Evaluate a single profitable trade and optionally dispatch a close request."""
    pnl_pct = safe_decimal(payload.get("pnl_pct"))
    recommendation = "hold"
    signal_score = 0
    signals: list[dict[str, Any]] = []

    if pnl_pct >= MIN_PROFIT_FOR_SMART_EXIT_PCT:
        signal_score, signals = _score_smart_exit_signals(payload)
        recommendation = _recommendation_from_score(signal_score, pnl_pct)

    signal_id = _persist_signal(
        trade_id=str(payload["trade_id"]),
        symbol=str(payload["symbol"]),
        recommendation=recommendation,
        signal_score=signal_score,
        triggered_exit=recommendation == "exit_now",
        technical_report=payload.get("technical_report") or {},
        sentiment_report=payload.get("sentiment_report") or {},
        signals=signals,
    )

    close_requested = False
    if recommendation == "exit_now" and dispatch_close:
        close_requested = await _request_trade_close(
            str(payload["trade_id"]), signal_id
        )

    return {
        "trade_id": str(payload["trade_id"]),
        "recommendation": recommendation,
        "signal_score": signal_score,
        "signal_id": signal_id,
        "close_requested": close_requested,
        "signals": signals,
    }


def _latest_report(
    table_name: str,
    symbol: str,
    minutes: int,
) -> dict[str, Any] | None:
    client = get_supabase_client()
    cutoff = (datetime.now(tz=UTC) - timedelta(minutes=minutes)).isoformat()
    result = (
        client.table(table_name)
        .select("*")
        .eq("symbol", symbol.upper())
        .gte("created_at", cutoff)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    return result.data[0] if result.data else None


def _recent_signal_exists(client: Any, trade_id: str, window_seconds: int = 90) -> bool:
    """True if a smart_exit_signals row for this trade was written recently.

    Acts as a shared DB-backed lock between the orchestrator's position
    monitor (which evaluates the same trades every minute) and this agent's
    scheduled sweep. Whichever path runs first in a window wins; the other
    skips, so both stop duplicating signals and close attempts.
    """
    try:
        cutoff = (datetime.now(tz=UTC) - timedelta(seconds=window_seconds)).isoformat()
        result = (
            client.table("smart_exit_signals")
            .select("id")
            .eq("trade_id", trade_id)
            .gte("created_at", cutoff)
            .limit(1)
            .execute()
        )
        return bool(result.data)
    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            f"Could not check recent smart-exit signals for {trade_id}: {exc}",
        )
        return False


async def check_all_open_trades() -> list[dict[str, Any]]:
    """Scheduled sweep that reuses the smart-exit logic for open trades.

    Per-trade error isolation: a DB failure, price-fetch failure, or 5xx from
    the orchestrator for one trade must never abort the whole cycle — each
    trade is processed independently and failures are logged and skipped.
    """
    try:
        client = get_supabase_client()
        result = client.table("trades").select("*").eq("status", "open").execute()
        open_trades = result.data or []
    except Exception as exc:
        log(
            "ERROR",
            AGENT_NAME,
            f"Scheduled smart-exit sweep aborted: failed to load open trades: {exc}",
        )
        return []

    recommendations: list[dict[str, Any]] = []

    for trade in open_trades:
        trade_id = str(trade.get("id") or "")
        symbol = str(trade.get("symbol") or "")
        try:
            # Shared lock: if the position monitor already evaluated this
            # trade within the window, skip it this cycle.
            if _recent_signal_exists(client, trade_id):
                log(
                    "INFO",
                    AGENT_NAME,
                    f"Smart-exit already evaluated for {symbol} recently — skipping",
                )
                continue

            asset_type = resolve_asset_type(symbol, trade.get("asset_type"))
            price_result = await asyncio.to_thread(
                get_current_price, symbol, asset_type
            )
            # S3/F13-1 (Fail-Closed): a stale price must not drive exit
            # decisions — defer smart-exit evaluation until a fresh quote.
            if getattr(price_result, "is_stale", False):
                log(
                    "INFO",
                    AGENT_NAME,
                    f"Stale price for {symbol} (source={price_result.source}) — smart-exit deferred",
                )
                _record_smart_exit_skip(
                    symbol, "stale price — smart-exit deferred until fresh quote"
                )
                continue
            entry_price = safe_decimal(trade.get("entry_price"))
            current_price = safe_decimal(price_result.price)
            direction = str(trade.get("direction") or "buy").lower()
            if entry_price <= 0:
                _record_smart_exit_skip(symbol, f"invalid entry_price ({entry_price})")
                continue

            if direction == "buy":
                pnl_pct = ((current_price - entry_price) / entry_price) * Decimal("100")
            else:
                pnl_pct = ((entry_price - current_price) / entry_price) * Decimal("100")

            if pnl_pct < MIN_PROFIT_FOR_SMART_EXIT_PCT:
                # Below profit threshold — smart-exit intentionally not applicable.
                continue

            technical_report = _latest_report(
                "technical_reports", symbol, TECHNICAL_REPORT_LOOKBACK_MINUTES
            )
            sentiment_report = _latest_report(
                "sentiment_reports", symbol, SENTIMENT_REPORT_LOOKBACK_MINUTES
            )
            if not technical_report or not sentiment_report:
                missing = []
                if not technical_report:
                    missing.append("technical_report")
                if not sentiment_report:
                    missing.append("sentiment_report")
                _record_smart_exit_skip(
                    symbol, f"missing recent report(s): {', '.join(missing)}"
                )
                continue

            _clear_smart_exit_skip(symbol)
            recommendations.append(
                await evaluate_smart_exit(
                    {
                        "trade_id": trade_id,
                        "symbol": symbol,
                        "direction": direction,
                        "entry_price": trade.get("entry_price"),
                        "current_price": str(current_price),
                        "stop_loss": trade.get("stop_loss"),
                        "take_profit": trade.get("take_profit"),
                        "pnl_pct": str(pnl_pct),
                        "technical_report": technical_report,
                        "sentiment_report": sentiment_report,
                    },
                    dispatch_close=True,
                )
            )
        except Exception as exc:
            log(
                "WARNING",
                AGENT_NAME,
                f"Smart-exit failed for {symbol} — skipping this cycle: {exc}",
            )
            _record_smart_exit_skip(symbol, f"evaluation failed: {exc}")

    return recommendations
