"""Trading Workflow Engine for the Orchestrator agent.

Implements the 5-step sequential decision process:
1. Shariah Check (Blocking)
2. Technical Analysis
3. News/Sentiment Analysis
4. Signal Weighting
5. Risk Check & Execution

Constitution Principle V: Shariah compliance is Step 1.
Constitution Principle IV: Fail Safe, no retries.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from agents.orchestrator.btc_proxy import get_btc_market_bias
from agents.orchestrator.risk_manager import RiskManager
from agents.orchestrator.telegram_bot import TelegramNotifier
from shared.config import (
    BROKER_AGENT_HOST,
    BROKER_PORT,
    EXECUTION_MODE,
    MATS_API_KEY,
    NEWS_AGENT_HOST,
    NEWS_PORT,
    RISK_AGENT_HOST,
    RISK_PORT,
    SHARIAH_AGENT_HOST,
    SHARIAH_PORT,
    TECHNICAL_AGENT_HOST,
    TECHNICAL_PORT,
)
from shared.funding_rate_fetcher import get_funding_rate
from shared.logger import log as db_log
from shared.logger import system_alert
from shared.models import PendingTrade, TradingDecision
from shared.portfolio import get_active_portfolio
from shared.risk_constants import (
    BTC_BEARISH_PENALTY,
    BTC_BEARISH_THRESHOLD_BONUS,
    BTC_BULLISH_SCORE_BONUS,
    BTC_EXCLUDED_SYMBOLS,
    BTC_FILTER_APPLIES_TO,
    BTC_FILTER_ENABLED,
    BTC_STRONG_BEARISH_HARD_REJECT,
    BTC_STRONG_BEARISH_OVERRIDE_MIN_BULLISH_TFS,
    BTC_STRONG_BEARISH_OVERRIDE_MIN_TECHNICAL_CONFIDENCE,
    BTC_STRONG_BEARISH_SIZE_MULTIPLIER,
    BTC_STRONG_BEARISH_THRESHOLD_BONUS,
    BUY_RSI_MAX,
    BUY_RSI_MIN,
    COOLDOWN_TIMEOUT_SECONDS,
    FUNDING_RATE_ENABLED,
    FUNDING_RATE_EXTREME_HARD_REJECT,
    FUNDING_RATE_HIGH_PENALTY,
    FUNDING_RATE_NEGATIVE_BONUS,
    MAX_PRETRADE_PENALTY,
    MAX_TOTAL_SCORE_PENALTY,
    MIN_ADX_FOR_TRADE,
    MIN_CONFIDENCE_THRESHOLD,
    MIN_SENTIMENT_CONFIDENCE,
    MIN_TECHNICAL_CONFIDENCE,
    MTF_ALL_ALIGNED_BONUS,
    MTF_ENABLED,
    MTF_NONE_ALIGNED_PENALTY,
    MTF_ONE_ALIGNED_PENALTY,
    MTF_TIMEFRAMES,
    MTF_TWO_ALIGNED_BONUS,
    PATTERN_SCORE_WEIGHT,
    PATTERN_STRONG_OPPOSITION_THRESHOLD,
    PRETRADE_BONUS_HIGH_VOLUME,
    PRETRADE_BONUS_SENTIMENT_CONFIRMS,
    PRETRADE_PENALTY_DOWNTREND_MTF_BEARISH,
    PRETRADE_PENALTY_DOWNTREND_MTF_BULLISH,
    PRETRADE_PENALTY_EMA9_BELOW_EMA21,
    PRETRADE_PENALTY_LOW_VOLUME,
    PRETRADE_PENALTY_PRICE_BELOW_EMA21,
    PRETRADE_PENALTY_PRIMARY_TF_BEARISH,
    PRETRADE_PENALTY_SENTIMENT_CONTRADICTS,
    PRETRADE_PENALTY_SR_PROXIMITY,
    REGIME_RANGING_THRESHOLD_BONUS,
    REJECT_ON_COUNTER_PATTERN,
    REQUIRE_EMA_ALIGNMENT,
    RISK_AGENT_TIMEOUT_SECONDS,
    SELL_RSI_MAX,
    SELL_RSI_MIN,
    SENTIMENT_SIGNAL_WEIGHT,
    SENTIMENT_TIMEOUT_SECONDS,
    TECHNICAL_SIGNAL_WEIGHT,
    TECHNICAL_TIMEOUT_SECONDS,
    TP1_RATIO,
    TP2_RATIO,
    WEAK_TREND_EFFECTIVE_THRESHOLD,
    WEAK_TREND_SCORE_PENALTY,
)
from shared.supabase_client import get_supabase_client
from shared.utils import safe_decimal


def _insert_trade_filter_alert(symbol: str, title_prefix: str, message: str) -> None:
    """Insert a trade_filter system_alert — centralised helper (fail-safe, non-blocking).

    Alert insertion is non-critical: if it fails we log and continue so that
    a logging hiccup never blocks the trading workflow.
    """
    try:
        client = get_supabase_client()
        client.table("system_alerts").insert(
            {
                "severity": "info",
                "category": "trade_filter",
                "title": f"{title_prefix}: {symbol}",
                "message": message,
                "created_at": datetime.now(UTC).isoformat(),
            }
        ).execute()
    except Exception as exc:
        # Intentionally broad: alert insertion is non-critical and must
        # never block the trading workflow regardless of error type.
        db_log(
            "warning",
            "orchestrator.workflow",
            f"Failed to insert trade_filter alert ({title_prefix}: {symbol}): {exc}",
        )


async def _reconcile_broker_rejected_trade(
    client,
    trade_id: str,
    quantity: Decimal,
    entry_price: Decimal,
) -> None:
    """Close a MATS-registered trade whose broker order was rejected.

    Live mode registers the trade via open_trade_atomic BEFORE sending the
    order to the broker. A confirmed broker rejection therefore leaves a
    ledger entry with no real position. Close it with net-zero PnL so the
    deployed capital returns to the portfolio and position monitoring never
    tracks a phantom position (LIVE-EXECUTION-DESIGN §4.4 case A).

    Best-effort: if the reconciliation close itself fails, emit a critical
    alert for operator review — never raise into the workflow.
    """
    try:
        rpc_resp = client.rpc(
            "close_trade_atomic",
            {
                "p_trade_id": trade_id,
                "p_close_type": "manual",
                "p_quantity": str(quantity),
                "p_close_price": str(entry_price),
                "p_realized_pnl": "0",
                "p_close_reason": "broker_submit_failed",
                "p_is_final": True,
                "p_is_manual": False,
            },
        ).execute()
        rpc_data = rpc_resp.data[0] if rpc_resp.data else {}
        if rpc_data.get("success"):
            db_log(
                "warning",
                "orchestrator.workflow",
                f"Reconciled trade {trade_id} after broker rejection "
                f"(net-zero close, capital returned to portfolio)",
            )
        else:
            msg = rpc_data.get("error_msg", "unknown")
            db_log(
                "error",
                "orchestrator.workflow",
                f"Reconcile close rejected for trade {trade_id}: {msg}",
            )
            system_alert(
                severity="critical",
                category="broker_execution",
                title=f"Reconcile close rejected: {trade_id}",
                message=(
                    f"Broker rejected order after registration; "
                    f"close_trade_atomic also rejected: {msg}"
                ),
                agent_name="orchestrator",
            )
    except Exception as exc:
        db_log(
            "error",
            "orchestrator.workflow",
            f"Reconcile close failed for trade {trade_id}: {exc}",
        )
        system_alert(
            severity="critical",
            category="broker_execution",
            title=f"Reconcile close failed: {trade_id}",
            message=(
                f"Broker rejected order after registration; "
                f"reconciliation close failed: {exc}"
            ),
            agent_name="orchestrator",
        )


# ───────────────────────────────────────────────────────────────────────────
# Strategy-1: Mandatory Trend Filter (Hard Filter)
# ───────────────────────────────────────────────────────────────────────────


def mandatory_trend_filter(
    tech_data: dict,
    direction: str,
) -> tuple[bool, str]:
    """Hard filter: reject trade if trend conditions are not met.

    Uses RSI bounds from risk_constants (BUY_RSI_MIN/MAX, SELL_RSI_MIN/MAX).
    Requires at least 2 of 4 conditions to fail before rejecting (soft approach).

    Returns:
        (passed, rejection_reason)  — rejection_reason is empty when passed.
    """
    curr_price = float(tech_data.get("current_price") or 0)
    ema9 = float(tech_data.get("ema_9") or 0)
    ema21 = float(tech_data.get("ema_21") or 0)
    macd_hist = float(tech_data.get("macd_histogram") or 0)
    macd_val = float(tech_data.get("macd_value") or 0)
    macd_sig = float(tech_data.get("macd_signal") or 0)
    rsi = float(tech_data.get("rsi") or 50)

    if not REQUIRE_EMA_ALIGNMENT:
        return True, ""

    failures: list[str] = []

    if direction == "BUY":
        if curr_price > 0 and ema21 > 0 and curr_price < ema21 * 0.99:
            gap = (curr_price - ema21) / ema21 * 100
            failures.append(f"Price/EMA21 gap: {gap:+.2f}% (min required: -1.00%)")
        if ema9 > 0 and ema21 > 0 and ema9 < ema21 * 0.995:
            gap = (ema9 - ema21) / ema21 * 100
            failures.append(f"EMA9/EMA21 gap: {gap:+.2f}% (min required: -0.50%)")
        if macd_hist < 0 and macd_val <= macd_sig:
            failures.append(
                f"MACD bearish (hist={macd_hist:+.4f}, line vs signal: {macd_val:.4f} <= {macd_sig:.4f})"
            )
        if rsi < BUY_RSI_MIN or rsi > BUY_RSI_MAX:
            failures.append(
                f"RSI {rsi:.1f} outside BUY zone [{BUY_RSI_MIN}-{BUY_RSI_MAX}]"
            )

    elif direction == "SELL":
        if curr_price > 0 and ema21 > 0 and curr_price > ema21 * 1.01:
            gap = (curr_price - ema21) / ema21 * 100
            failures.append(f"Price/EMA21 gap: {gap:+.2f}% (max allowed: +1.00%)")
        if ema9 > 0 and ema21 > 0 and ema9 > ema21 * 1.005:
            gap = (ema9 - ema21) / ema21 * 100
            failures.append(f"EMA9/EMA21 gap: {gap:+.2f}% (max allowed: +0.50%)")
        if macd_hist > 0 and macd_val >= macd_sig:
            failures.append(
                f"MACD bullish (hist={macd_hist:+.4f}, line vs signal: {macd_val:.4f} >= {macd_sig:.4f})"
            )
        if rsi < SELL_RSI_MIN or rsi > SELL_RSI_MAX:
            failures.append(
                f"RSI {rsi:.1f} outside SELL zone [{SELL_RSI_MIN}-{SELL_RSI_MAX}]"
            )

    # Require at least 2 failures to reject (single failure = soft warning, not block)
    if len(failures) >= 2:
        reason = "trend_filter_failed: " + "; ".join(failures)
        return False, reason

    return True, ""


def apply_pre_trade_filters(
    tech_report: dict,
    sent_report: dict,
    direction: str,
    symbol: str,
) -> tuple[bool, list[str], list[tuple[str, int]]]:
    """
    Returns: (passed, hard_rejections, soft_penalties)
    hard_rejections = trade blocked entirely
    soft_penalties = (name, points) reduce score but do not block
    """
    rejections = []
    penalties = []

    tech_conf = float(tech_report.get("confidence") or 0)
    sent_conf = float(sent_report.get("confidence") or 0)
    adx_raw = tech_report.get("adx")
    adx = float(adx_raw) if adx_raw is not None else None
    tech_dir = str(tech_report.get("direction") or "neutral")
    sent_sent = str(sent_report.get("sentiment") or "neutral")
    ema9 = float(tech_report.get("ema_9") or 0)
    ema21 = float(tech_report.get("ema_21") or 1)
    curr_price = float(tech_report.get("current_price") or 0)

    volume_sig = (tech_report.get("volume_analysis") or {}).get("signal", "normal")

    if adx is not None and adx < MIN_ADX_FOR_TRADE:
        rejections.append(
            f"ADX {adx:.1f} below {MIN_ADX_FOR_TRADE} - market too choppy"
        )

    if tech_conf < MIN_TECHNICAL_CONFIDENCE:
        rejections.append(
            f"Technical confidence {tech_conf:.0f}% below "
            f"minimum {MIN_TECHNICAL_CONFIDENCE}%"
        )

    # Task E3: Enforce AI Confidence directly (already using MIN_TECHNICAL_CONFIDENCE=60)
    # Adding explicit check just in case constants drift
    from shared.risk_constants import MIN_AI_CONFIDENCE_THRESHOLD

    if tech_conf < MIN_AI_CONFIDENCE_THRESHOLD:
        rejections.append(
            f"AI Confidence {tech_conf:.0f}% below absolute threshold {MIN_AI_CONFIDENCE_THRESHOLD}%"
        )

    if direction == "BUY":
        mtf_consensus = str(tech_report.get("mtf_consensus") or "neutral")
        if tech_dir == "bearish" and sent_sent in ("bearish", "very_bearish"):
            if mtf_consensus == "bullish":
                penalties.append(
                    (
                        "primary_tf_bearish_vs_mtf_bullish",
                        PRETRADE_PENALTY_PRIMARY_TF_BEARISH,
                    )
                )
            else:
                rejections.append(
                    "Both technical and sentiment bearish - no BUY signal"
                )

    if sent_conf < MIN_SENTIMENT_CONFIDENCE:
        penalties.append(("low_sent_conf", 5))

    if direction == "BUY":
        mtf_consensus = str(tech_report.get("mtf_consensus") or "neutral")
        if curr_price > 0 and ema21 > 0:
            if curr_price < ema21 and ema9 < ema21:
                dt_penalty = (
                    PRETRADE_PENALTY_DOWNTREND_MTF_BULLISH
                    if mtf_consensus == "bullish"
                    else PRETRADE_PENALTY_DOWNTREND_MTF_BEARISH
                )
                penalties.append(("downtrend_both", dt_penalty))
            elif curr_price < ema21:
                penalties.append(
                    ("price_below_ema21", PRETRADE_PENALTY_PRICE_BELOW_EMA21)
                )
            elif ema9 < ema21:
                penalties.append(
                    ("ema9_below_ema21", PRETRADE_PENALTY_EMA9_BELOW_EMA21)
                )

    if volume_sig == "low":
        penalties.append(("low_volume", PRETRADE_PENALTY_LOW_VOLUME))
    elif volume_sig == "high":
        penalties.append(("high_volume", PRETRADE_BONUS_HIGH_VOLUME))

    bullish_sentiments = {"bullish", "very_bullish"}
    bearish_sentiments = {"bearish", "very_bearish"}

    # Task E6: S/R Proximity Filter
    if direction == "BUY" and curr_price > 0:
        resistance_levels = tech_report.get("resistance_levels") or []
        valid_res = [r for r in resistance_levels if r > curr_price]
        if valid_res:
            nearest_res = min(valid_res)
            dist_pct = (nearest_res - curr_price) / curr_price * 100
            if dist_pct <= 0.2:
                penalties.append(("sr_proximity", PRETRADE_PENALTY_SR_PROXIMITY))

    if direction == "BUY":
        if sent_sent in bullish_sentiments:
            penalties.append(("sentiment_confirms", PRETRADE_BONUS_SENTIMENT_CONFIRMS))
        elif sent_sent in bearish_sentiments:
            penalties.append(
                ("sentiment_contradicts", PRETRADE_PENALTY_SENTIMENT_CONTRADICTS)
            )

    _ = symbol
    passed = len(rejections) == 0
    return passed, rejections, penalties


def _can_override_strong_btc_bearish_filter(
    tech_report: dict[str, Any],
    sent_report: dict[str, Any],
) -> tuple[bool, list[str]]:
    """Allow only clearly strong altcoin setups to trade against weak BTC context."""
    blockers: list[str] = []

    direction = str(tech_report.get("direction") or "neutral")
    tech_conf = float(tech_report.get("confidence") or 0)
    bullish_tf_count = int(tech_report.get("bullish_tf_count") or 0)
    vwap_signal = str(tech_report.get("vwap_signal") or "unavailable")
    market_regime = str(tech_report.get("market_regime") or "TRENDING")
    sentiment = str(sent_report.get("sentiment") or "neutral")

    if direction != "bullish":
        blockers.append("technical direction is not bullish")
    if tech_conf < BTC_STRONG_BEARISH_OVERRIDE_MIN_TECHNICAL_CONFIDENCE:
        blockers.append(
            f"technical confidence {tech_conf:.0f}% < "
            f"{BTC_STRONG_BEARISH_OVERRIDE_MIN_TECHNICAL_CONFIDENCE}%"
        )
    if bullish_tf_count < BTC_STRONG_BEARISH_OVERRIDE_MIN_BULLISH_TFS:
        blockers.append(
            f"bullish TFs {bullish_tf_count} < "
            f"{BTC_STRONG_BEARISH_OVERRIDE_MIN_BULLISH_TFS}"
        )
    if vwap_signal == "below":
        blockers.append("price remains below VWAP")
    if market_regime in {"RANGING", "HIGH_VOLATILITY"}:
        blockers.append(f"market regime is {market_regime}")
    if sentiment in {"bearish", "very_bearish"}:
        blockers.append(f"sentiment is {sentiment}")

    return len(blockers) == 0, blockers


def _build_partial_profit_plan(
    direction: str,
    entry_price: Decimal,
    stop_loss: Decimal,
    quantity: Decimal,
) -> dict[str, Decimal]:
    risk_distance = abs(entry_price - stop_loss)
    if direction.lower() == "buy":
        tp1_price = entry_price + risk_distance
        tp2_price = entry_price + (risk_distance * Decimal("2"))
    else:
        tp1_price = entry_price - risk_distance
        tp2_price = entry_price - (risk_distance * Decimal("2"))

    return {
        "tp1_price": tp1_price,
        "tp2_price": tp2_price,
        "tp1_close_qty": quantity * TP1_RATIO,
        "tp2_close_qty": quantity * TP2_RATIO,
    }


class WorkflowEngine:
    """Executes the core MATS trading decision workflow."""

    def __init__(self) -> None:
        self.risk_manager = RiskManager()
        self._http_client: httpx.AsyncClient | None = None

    async def _get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=SENTIMENT_TIMEOUT_SECONDS)
        return self._http_client

    async def close(self) -> None:
        """Close the internal HTTP client."""
        if self._http_client and not self._http_client.is_closed:
            await self._http_client.aclose()
            self._http_client = None

    async def __aenter__(self) -> WorkflowEngine:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()

    async def _call_agent(
        self, method: str, url: str, timeout: int = SENTIMENT_TIMEOUT_SECONDS, **kwargs
    ) -> httpx.Response:
        try:
            headers = kwargs.get("headers") or {}
            if MATS_API_KEY:
                headers.setdefault("X-API-Key", MATS_API_KEY)
                kwargs["headers"] = headers
            client = await self._get_http_client()
            response = await client.request(method, url, timeout=timeout, **kwargs)
            response.raise_for_status()
            return response
        # RE-RAISE: log and propagate to caller; the caller decides fail-open
        # vs fail-closed based on which agent and what step of the workflow.
        except httpx.HTTPStatusError as e:
            db_log(
                "error",
                "orchestrator.workflow",
                f"Agent HTTP error {e.response.status_code} at {url}",
            )
            raise
        # RE-RAISE: network-level failure (DNS, connection refused, etc.);
        # caller handles per-context fail-open or fail-closed.
        except httpx.RequestError as e:
            db_log("error", "orchestrator.workflow", f"Agent request failed: {e}")
            raise

    async def _check_risk_cooldown(
        self,
        symbol: str,
    ) -> tuple[bool, dict[str, object] | None]:
        """Ask the risk agent whether the symbol is blocked from re-entry."""
        cooldown_url = f"http://{RISK_AGENT_HOST}:{RISK_PORT}/cooldown/check/{symbol}"
        try:
            response = await self._call_agent(
                "GET",
                cooldown_url,
                timeout=COOLDOWN_TIMEOUT_SECONDS,
            )
            data = response.json()
            return bool(data.get("is_blocked")), data
        # FAIL-CLOSED: cooldown agent unreachable (connection refused / DNS) —
        # block the trade. Rationale (P2.4): a down risk agent means we cannot
        # verify re-entry cooldown; proceeding could re-enter a symbol that is
        # still cooling down. Timeout stays fail-open (documented below).
        except httpx.ConnectError as exc:
            db_log(
                "error",
                "orchestrator.workflow",
                f"Cooldown agent unreachable (ConnectError) for {symbol} — fail-closed: {exc}",
            )
            _insert_trade_filter_alert(
                symbol,
                "Cooldown agent down",
                f"Risk agent unreachable; trade blocked (fail-closed): {exc}",
            )
            return True, {"reason": "cooldown_agent_unreachable"}
        # FAIL-OPEN: cooldown check timed out — proceed without cooldown
        # validation. Rationale: blocking a valid re-entry due to a transient
        # agent timeout would miss trading opportunities. The cooldown agent
        # will catch up on the next cycle.
        except httpx.TimeoutException:
            db_log(
                "warning",
                "orchestrator.workflow",
                f"Cooldown check timeout for {symbol}, proceeding without cooldown validation",
            )
            return False, None
        # FAIL-OPEN: cooldown check failed (HTTP error, bad JSON, etc.) —
        # proceed without cooldown validation. Same rationale as timeout.
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            db_log(
                "warning",
                "orchestrator.workflow",
                f"Cooldown check failed for {symbol}, proceeding (fail-open): {exc}",
            )
            return False, None

    async def _check_correlation(
        self,
        symbol: str,
        asset_type: str,
    ) -> tuple[bool, dict[str, object] | None]:
        """Ask the risk agent whether the symbol is highly correlated with an open position."""
        correlation_url = f"http://{RISK_AGENT_HOST}:{RISK_PORT}/correlation/check/{symbol}?asset_type={asset_type}"
        try:
            response = await self._call_agent(
                "GET",
                correlation_url,
                timeout=COOLDOWN_TIMEOUT_SECONDS,
            )
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("allowed"), bool):
                raise ValueError("invalid correlation response")
            return data["allowed"], data
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            db_log(
                "warning",
                "orchestrator.workflow",
                f"[CORRELATION] Check failed closed: {exc}",
            )
            return False, {
                "allowed": False,
                "size_multiplier": 0.0,
                "reason": "correlation_check_failed",
                "error": True,
            }

    async def _request_risk_assessment(
        self,
        payload: dict[str, object],
    ) -> dict[str, object] | None:
        """Call the risk agent for dynamic sizing and SL/TP overrides."""
        assess_url = f"http://{RISK_AGENT_HOST}:{RISK_PORT}/assess"
        try:
            response = await self._call_agent(
                "POST",
                assess_url,
                timeout=RISK_AGENT_TIMEOUT_SECONDS,
                json=payload,
            )
            return response.json()
        # FAIL-CLOSED: risk assessment agent unreachable (connection refused /
        # DNS) — reject the trade. Rationale (P2.4): without the risk agent we
        # cannot compute dynamic SL/TP or verify portfolio heat; proceeding
        # with static defaults would bypass critical risk controls. Timeout
        # stays fail-open (documented below) because a slow response is less
        # severe than a dead agent.
        except httpx.ConnectError as exc:
            db_log(
                "error",
                "orchestrator.workflow",
                f"Risk assessment agent unreachable (ConnectError) — fail-closed: {exc}",
            )
            _insert_trade_filter_alert(
                str(payload.get("symbol", "?")),
                "Risk agent down",
                f"Risk assessment agent unreachable; trade rejected (fail-closed): {exc}",
            )
            return {
                "approved": False,
                "rejection_reason": "Risk agent unreachable (ConnectError) — fail-closed",
            }
        # FAIL-CLOSED (N5): risk assessment timed out — reject the trade. Rationale:
        # Without the risk agent we cannot compute dynamic SL/TP or verify portfolio
        # heat; proceeding with static defaults would bypass critical risk controls.
        except httpx.TimeoutException as exc:
            db_log(
                "error",
                "orchestrator.workflow",
                f"Risk assessment timeout — fail-closed: {exc}",
            )
            _insert_trade_filter_alert(
                str(payload.get("symbol", "?")),
                "Risk agent timeout",
                f"Risk assessment timed out; trade rejected (fail-closed): {exc}",
            )
            return {
                "approved": False,
                "rejection_reason": "Risk assessment timeout — fail-closed",
            }
        # FAIL-CLOSED (N5): risk assessment failed (HTTP error, bad JSON, etc.) — reject the trade.
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            db_log(
                "error",
                "orchestrator.workflow",
                f"Risk assessment failed ({type(exc).__name__}) — fail-closed: {exc}",
            )
            _insert_trade_filter_alert(
                str(payload.get("symbol", "?")),
                "Risk agent error",
                f"Risk assessment failed ({type(exc).__name__}); trade rejected (fail-closed): {exc}",
            )
            return {
                "approved": False,
                "rejection_reason": f"Risk assessment failed ({type(exc).__name__}) — fail-closed",
            }

    async def run_workflow(self, symbol: str, asset_type: str) -> TradingDecision:
        """Execute the 5-step trading workflow for a single asset."""
        start_time = time.time()
        decision = TradingDecision(
            symbol=symbol,
            asset_type=asset_type,
            action="HOLD",
        )

        try:
            # NOTE (FIX-5): Circuit breaker check moved to Step 6 (before trade execution).
            # Steps 1-5 (analysis & reporting) always run regardless of CB status.

            # Step 0.5: Cooldown / existing open trade check
            is_blocked, cooldown_data = await self._check_risk_cooldown(symbol)
            if is_blocked:
                reason = str((cooldown_data or {}).get("reason") or "cooldown_blocked")
                unblocks_at = (cooldown_data or {}).get("unblocks_at")
                if reason == "existing_open_trade":
                    rejection_reason = "existing_open_trade"
                elif unblocks_at:
                    rejection_reason = f"cooldown_active until {unblocks_at}"
                else:
                    rejection_reason = reason
                decision.action = "REJECTED"
                decision.rejection_reason = rejection_reason
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            # Step 1: Shariah Check
            shariah_url = (
                f"http://{SHARIAH_AGENT_HOST}:{SHARIAH_PORT}/compliance/{symbol}"
            )
            try:
                resp = await self._call_agent("GET", shariah_url)
                body = resp.json()
                if not isinstance(body, dict) or body.get("success") is not True:
                    raise ValueError(
                        f"Shariah API error: {body.get('error') if isinstance(body, dict) else 'invalid response'}"
                    )

                shariah_data = body.get("data")
                if not isinstance(shariah_data, dict) or not isinstance(
                    shariah_data.get("status"), str
                ):
                    raise ValueError("invalid Shariah response data")
                decision.shariah_status = shariah_data["status"]
                decision.shariah_confidence = safe_decimal(
                    shariah_data.get("confidence"), default=Decimal("0")
                )
                shariah_check_id = shariah_data.get("id")

            except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                # FAIL-CLOSED: Shariah agent unreachable or failed -> reject the
                # trade. Rationale: Shariah compliance is a hard gate per MATS
                # Constitution Principle IV. Cannot enter a trade without halal
                # confirmation — admin must investigate the agent outage.
                decision.action = "REJECTED"
                decision.rejection_reason = f"Shariah check failed/timeout: {e}"
                telegram_notifier = TelegramNotifier()
                await telegram_notifier.send_agent_down(
                    "shariah_compliance", SHARIAH_PORT
                )
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            if decision.shariah_status != "halal":
                db_log(
                    "info",
                    "orchestrator.workflow",
                    f"[DIAG] {symbol}: Shariah status={decision.shariah_status} → REJECTED",
                )
                decision.action = "REJECTED"
                decision.rejection_reason = decision.shariah_status
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            btc_context: dict[str, Any] = {}
            funding_context: dict[str, Any] = {}
            rationale_parts: list[str] = []
            btc_direction = "neutral"
            btc_confidence = Decimal("0")
            btc_size_multiplier = Decimal("1")

            # Step 1.5: BTC Dominance Check
            if (
                BTC_FILTER_ENABLED
                and asset_type in BTC_FILTER_APPLIES_TO
                and symbol.upper()
                not in {item.upper() for item in BTC_EXCLUDED_SYMBOLS}
            ):
                try:
                    btc_context = await get_btc_market_bias()
                    btc_direction = str(btc_context.get("bias") or "neutral")
                    btc_confidence = safe_decimal(
                        btc_context.get("confidence"),
                        default=Decimal("0"),
                    )
                    decision.btc_trend_direction = btc_direction
                    decision.btc_trend_confidence = btc_confidence

                    if not btc_context.get("available", True):
                        db_log(
                            "warning",
                            "orchestrator.workflow",
                            f"BTC proxy fetch failed for {symbol}: {btc_context.get('reason', 'Unknown')}",
                        )
                # FAIL-OPEN: BTC trend check failed — set neutral context.
                # Rationale: BTC proxy is a confidence modifier, not a gate.
                # Missing BTC data reduces confidence but does not block the trade.
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                    db_log(
                        "warning",
                        "orchestrator.workflow",
                        f"BTC trend check failed for {symbol}: {exc}",
                    )
                    btc_context = {
                        "bias": "neutral",
                        "confidence": 0,
                        "available": False,
                        "reason": str(exc),
                    }

            # Step 1.7: Funding Rate Check (long-bias pre-filter for crypto)
            if FUNDING_RATE_ENABLED and asset_type == "crypto":
                try:
                    funding_context = await asyncio.to_thread(get_funding_rate, symbol)
                    funding_rate = safe_decimal(
                        funding_context.get("funding_rate"), default=Decimal("0")
                    )
                    decision.funding_rate = funding_rate
                    decision.funding_assessment = str(
                        funding_context.get("assessment") or "normal"
                    )

                    if funding_context.get("error"):
                        db_log(
                            "warning",
                            "orchestrator.workflow",
                            f"Funding rate fetch failed for {symbol}: {funding_context['error']}",
                        )
                    elif (
                        decision.funding_assessment == "extreme"
                        and FUNDING_RATE_EXTREME_HARD_REJECT
                    ):
                        rejection = (
                            f"Extreme funding rate ({float(funding_rate) * 100:.4f}%) "
                            "- market overlevered long, high reversal risk"
                        )
                        decision.action = "HOLD"
                        decision.rejection_reason = rejection
                        decision.workflow_duration_seconds = time.time() - start_time
                        _insert_trade_filter_alert(symbol, "Funding filter", rejection)
                        return decision
                # FAIL-OPEN: funding rate check failed — set normal assessment.
                # Rationale: funding rate is a pre-filter for crypto longs,
                # not a hard gate. Missing data defaults to "normal" (no reject).
                except (
                    ValueError,
                    TypeError,
                    RuntimeError,
                    ConnectionError,
                    OSError,
                ) as exc:
                    db_log(
                        "warning",
                        "orchestrator.workflow",
                        f"Funding rate check failed for {symbol}: {exc}",
                    )
                    funding_context = {
                        "funding_rate": 0.0,
                        "assessment": "normal",
                        "cached": False,
                        "error": str(exc),
                    }

            # Step 2a: Collect news first (must run before sentiment analysis)
            collect_url = f"http://{NEWS_AGENT_HOST}:{NEWS_PORT}/collect"
            collect_payload = {
                "symbol": symbol,
                "asset_type": asset_type,
                "sources": ["rss", "binance", "yahoo_finance"],
            }
            try:
                await self._call_agent("POST", collect_url, json=collect_payload)
            except Exception as e:
                # Intentionally broad: news collection is non-critical (best-effort).
                # If it fails for any reason — HTTP error, timeout, DNS, or unexpected
                # runtime error — the workflow continues without fresh news data.
                db_log(
                    "warning",
                    "orchestrator.workflow",
                    f"News collection failed for {symbol}: {e}",
                )

            # Steps 2b & 3: Technical and Sentiment Analysis (Concurrent)
            tech_mtf_mode = MTF_ENABLED
            tech_url = f"http://{TECHNICAL_AGENT_HOST}:{TECHNICAL_PORT}/analyze"
            tech_payload = {
                "symbol": symbol,
                "asset_type": asset_type,
                "timeframes": MTF_TIMEFRAMES,
            }
            sent_url = f"http://{NEWS_AGENT_HOST}:{NEWS_PORT}/analyze"
            sent_payload = {"symbol": symbol, "asset_type": asset_type}

            tech_task = asyncio.create_task(
                self._call_agent(
                    "POST",
                    tech_url,
                    json=tech_payload,
                    timeout=TECHNICAL_TIMEOUT_SECONDS,
                )
            )
            sent_task = asyncio.create_task(
                self._call_agent(
                    "POST",
                    sent_url,
                    json=sent_payload,
                    timeout=SENTIMENT_TIMEOUT_SECONDS,
                )
            )

            try:
                tech_resp, sent_resp = await asyncio.gather(
                    tech_task, sent_task, return_exceptions=True
                )
                # Check if either returned an exception
                if isinstance(tech_resp, Exception):
                    raise tech_resp
                if isinstance(sent_resp, Exception):
                    raise sent_resp
            # FAIL-CLOSED: analysis agents (technical + sentiment) failed or
            # timed out — reject the trade. Rationale: without market analysis
            # data, we cannot make an informed entry decision. Proceeding would
            # be equivalent to blind gambling. Both agents must succeed.
            except (
                httpx.HTTPError,
                ValueError,
                KeyError,
                TypeError,
                RuntimeError,
            ) as e:
                error_msg = f"Analysis agents failed/timeout: {type(e).__name__}: {e}"
                if hasattr(e, "response") and e.response is not None:
                    error_msg += f" (status: {e.response.status_code})"
                db_log("ERROR", "orchestrator.workflow", error_msg)
                decision.action = "REJECTED"
                decision.rejection_reason = error_msg
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            tech_body = tech_resp.json()
            sent_body = sent_resp.json()

            if not tech_body.get("success"):
                decision.action = "REJECTED"
                decision.rejection_reason = "Technical analysis failed"
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            if not sent_body.get("success"):
                decision.action = "REJECTED"
                decision.rejection_reason = "Sentiment analysis failed"
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            # Extract technical data
            tech_data = tech_body.get("data", {})
            decision.mtf_alignment_score = safe_decimal(
                tech_data.get("mtf_score", 0.0),
                default=Decimal("0"),
            )
            decision.mtf_overall_direction = tech_data.get("mtf_consensus", "neutral")

            # Task E5: Graduated MTF filter
            if tech_mtf_mode:
                mtf_direction = decision.mtf_overall_direction or "mixed"
                mtf_score = float(decision.mtf_alignment_score or 0)
                btf_count = int(tech_data.get("bullish_tf_count") or 0)

                db_log(
                    "info",
                    "orchestrator.workflow",
                    f"[DIAG] {symbol}: MTF direction={mtf_direction} btf_count={btf_count}/3 "
                    f"mtf_score={mtf_score:.0f} btc={decision.btc_trend_direction}",
                )

                # mixed (btf=1): عقوبة نقاط لكن لا رفض
                # strong_bullish أو bullish (btf>=2): مكافأة

            decision.technical_direction = (
                decision.mtf_overall_direction
                if tech_mtf_mode and decision.mtf_overall_direction != "unavailable"
                else tech_data.get("direction")
            )
            decision.technical_confidence = safe_decimal(
                tech_data.get("confidence"), default=Decimal("0")
            )
            decision.technical_report_id = tech_data.get("id")
            atr = safe_decimal(tech_data.get("atr"), default=Decimal("0"))

            # Get current_price with fallback to price_fetcher if unavailable/invalid
            current_price = safe_decimal(
                tech_data.get("current_price"), default=Decimal("0")
            )
            if current_price <= 0:
                # Fallback: fetch live price from price_fetcher
                from shared.price_fetcher import get_current_price

                try:
                    price_result = await asyncio.to_thread(
                        get_current_price, symbol, asset_type
                    )
                    # S3/F13-1 (Fail-Closed): previous_close / historical /
                    # delayed prices must never seed entry & SL/TP
                    # calculations as if they were live quotes. A stale
                    # result is treated exactly like a failed fetch — the
                    # downstream guard `if current_price <= 0` rejects/skips.
                    if getattr(price_result, "is_stale", False):
                        raise RuntimeError(
                            f"price_fetcher returned a stale price for {symbol} "
                            f"(source={price_result.source})"
                        )
                    current_price = safe_decimal(
                        price_result.price, default=Decimal("0")
                    )
                    db_log(
                        "INFO",
                        "orchestrator.workflow",
                        f"Used price_fetcher fallback for {symbol}",
                        price=str(current_price),
                        source=price_result.source,
                        is_stale=price_result.is_stale,
                    )
                # FAIL-CLOSED (downstream): price_fetcher fallback failed — set
                # price=0. The downstream guard `if current_price <= 0` will
                # reject/skip the trade. Rationale: without a valid price, we
                # cannot compute SL/TP or position size. Zero price = no trade.
                except (
                    ValueError,
                    TypeError,
                    RuntimeError,
                    ConnectionError,
                    OSError,
                ) as e:
                    db_log(
                        "ERROR",
                        "orchestrator.workflow",
                        f"price_fetcher fallback failed for {symbol}",
                        error=str(e),
                    )
                    current_price = Decimal("0")
            if current_price <= 0:
                if asset_type in ("stock", "us_stock"):
                    db_log(
                        "warning",
                        "orchestrator.workflow",
                        f"Cannot get price for {symbol} (market may be closed) - skipping trade",
                    )
                    decision.action = "SKIPPED"
                    decision.rejection_reason = "Price unavailable - US market may be closed. Will retry next scan."
                    decision.workflow_duration_seconds = time.time() - start_time
                    return decision
                decision.action = "REJECTED"
                decision.rejection_reason = "Unable to get valid current_price"
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            # Extract sentiment data
            sent_data = sent_body.get("data", {})
            decision.sentiment_direction = sent_data.get("sentiment")
            decision.sentiment_confidence = safe_decimal(
                sent_data.get("confidence"), default=Decimal("0")
            )
            decision.sentiment_report_id = sent_data.get("id")

            # Step 4: Combine signals
            tech_raw = tech_data.get("confidence")
            sent_raw = sent_data.get("confidence")
            tech_conf = float(tech_raw) if tech_raw is not None else 50
            sent_conf = float(sent_raw) if sent_raw is not None else 50
            raw_tech_dir = tech_data.get("direction", "neutral")
            # Use MTF consensus direction when MTF is enabled and available,
            # so the direction decision reflects multi-timeframe alignment.
            mtf_dir = decision.mtf_overall_direction
            if tech_mtf_mode and mtf_dir and mtf_dir not in ("unavailable", "mixed"):
                tech_dir = mtf_dir
            else:
                tech_dir = raw_tech_dir

            if tech_dir == "strong_bullish":
                tech_dir = "bullish"
            elif tech_dir == "strong_bearish":
                tech_dir = "bearish"

            # Step 4: Combine signals — determine direction
            sent = sent_data.get("sentiment", "neutral")
            db_log(
                "info",
                "orchestrator.workflow",
                f"[DIAG] {symbol}: raw_tech_dir={raw_tech_dir} mtf_dir={mtf_dir} "
                f"effective_dir={tech_dir} tech_conf={tech_conf:.0f} "
                f"sent={sent} sent_conf={sent_conf:.0f}",
            )

            if tech_dir == "bullish":
                proposed_direction = "BUY"
            elif tech_dir == "bearish":
                if sent in ("bullish", "very_bullish") and sent_conf >= 40:
                    proposed_direction = "BUY"
                    rationale_parts.append(
                        f"Tech bearish but sentiment bullish ({sent_conf:.0f}%) — attempting contrarian BUY"
                    )
                else:
                    db_log(
                        "info",
                        "orchestrator.workflow",
                        f"[DIAG] {symbol}: Tech bearish + sentiment={sent} → HOLD (no SHORT)",
                    )
                    decision.action = "HOLD"
                    decision.rejection_reason = f"Bearish signal (tech={tech_dir}, sent={sent}) — SHORT not implemented"
                    decision.workflow_duration_seconds = time.time() - start_time
                    return decision
            else:
                if sent in ("bullish", "very_bullish"):
                    proposed_direction = "BUY"
                elif sent in ("bearish", "very_bearish"):
                    db_log(
                        "info",
                        "orchestrator.workflow",
                        f"[DIAG] {symbol}: Tech neutral + sentiment bearish → HOLD",
                    )
                    decision.action = "HOLD"
                    decision.rejection_reason = (
                        f"No BUY signal (tech=neutral, sent={sent})"
                    )
                    decision.workflow_duration_seconds = time.time() - start_time
                    return decision
                else:
                    db_log(
                        "info",
                        "orchestrator.workflow",
                        f"[DIAG] {symbol}: Both neutral → HOLD",
                    )
                    decision.action = "HOLD"
                    decision.rejection_reason = "No clear directional signal"
                    decision.workflow_duration_seconds = time.time() - start_time
                    return decision

            # Step 4.5: Mandatory Trend Filter (Strategy-1)
            trend_ok, trend_reason = mandatory_trend_filter(
                tech_data, proposed_direction
            )
            if not trend_ok:
                db_log(
                    "warning",
                    "orchestrator.workflow",
                    f"Trend filter rejected {symbol}: {trend_reason}",
                )
                _insert_trade_filter_alert(symbol, "Trend filter", trend_reason)

                decision.action = "HOLD"
                decision.rejection_reason = trend_reason
                decision.technical_confidence = Decimal(str(tech_conf))
                decision.technical_direction = tech_dir
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            # Step 4.6: Counter-pattern rejection (Strategy-4)
            pattern_score = float(tech_data.get("pattern_score") or 0)
            threshold = float(PATTERN_STRONG_OPPOSITION_THRESHOLD)
            if (
                REJECT_ON_COUNTER_PATTERN
                and abs(pattern_score) > threshold
                and (
                    (proposed_direction == "BUY" and pattern_score < -threshold)
                    or (proposed_direction == "SELL" and pattern_score > threshold)
                )
            ):
                counter_reason = (
                    f"Counter-pattern rejection: pattern_score={pattern_score:.2f} "
                    f"strongly opposes {proposed_direction}"
                )
                db_log(
                    "warning",
                    "orchestrator.workflow",
                    f"Pattern rejected {symbol}: {counter_reason}",
                )
                _insert_trade_filter_alert(symbol, "Counter-pattern", counter_reason)

                decision.action = "HOLD"
                decision.rejection_reason = counter_reason
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            # Step 4.7: Correlation Check (Task B - graduated)
            # >=0.85 -> hard reject | 0.70-0.85 -> allow at 40% size | <0.70 -> full size
            corr_allowed, corr_data = await self._check_correlation(symbol, asset_type)
            correlation_size_multiplier = float(
                (corr_data or {}).get("size_multiplier", 1.0)
            )

            if not corr_allowed:
                conflicting = (corr_data or {}).get("conflicting_symbol", "unknown")
                corr_val = (corr_data or {}).get("correlation", 0.0)
                rejection_msg = f"Correlation rejection: correlated with {conflicting} (corr={corr_val:.2f})"
                db_log(
                    "warning",
                    "orchestrator.workflow",
                    f"Correlation hard-reject {symbol}: {rejection_msg}",
                )
                _insert_trade_filter_alert(symbol, "Correlation filter", rejection_msg)
                decision.action = "HOLD"
                decision.rejection_reason = rejection_msg
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            if correlation_size_multiplier < 1.0:
                # Soft reduce — log warning, continue with reduced size
                soft_msg = (corr_data or {}).get(
                    "reason", f"size reduced to {correlation_size_multiplier:.0%}"
                )
                db_log(
                    "warning",
                    "orchestrator.workflow",
                    f"Correlation soft-reduce {symbol}: {soft_msg}",
                )
                rationale_parts.append(f"⚠️ Corr soft-reduce: {soft_msg}")
                _insert_trade_filter_alert(symbol, "Correlation soft-reduce", soft_msg)

            # Step 5: Apply filters
            passed, rejections, penalties = apply_pre_trade_filters(
                tech_data, sent_data, proposed_direction, symbol
            )

            if not passed:
                rejection_message = " | ".join(rejections)
                db_log(
                    "warning",
                    "orchestrator.workflow",
                    f"Trade filtered: {symbol} - {rejection_message}",
                )

                _insert_trade_filter_alert(symbol, "Trade filtered", rejection_message)

                decision.action = "HOLD"
                decision.rejection_reason = rejection_message
                decision.technical_confidence = Decimal(str(tech_conf))
                decision.technical_direction = tech_dir
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            # Step 5.5: BTC market context gate
            if (
                btc_context.get("available", True)
                and btc_direction == "bearish"
                and btc_confidence > Decimal("75")
            ):
                override_allowed, override_blockers = (
                    _can_override_strong_btc_bearish_filter(
                        tech_data,
                        sent_data,
                    )
                )
                if BTC_STRONG_BEARISH_HARD_REJECT and not override_allowed:
                    rejection_message = (
                        f"BTC market filter: strong BTC downtrend "
                        f"({float(btc_confidence):.0f}%) and setup is not strong enough "
                        f"({'; '.join(override_blockers)})"
                    )
                    db_log(
                        "warning",
                        "orchestrator.workflow",
                        f"{symbol}: {rejection_message}",
                    )
                    _insert_trade_filter_alert(symbol, "BTC filter", rejection_message)
                    decision.action = "HOLD"
                    decision.rejection_reason = rejection_message
                    decision.technical_confidence = Decimal(str(tech_conf))
                    decision.technical_direction = tech_dir
                    decision.workflow_duration_seconds = time.time() - start_time
                    return decision

                btc_size_multiplier = BTC_STRONG_BEARISH_SIZE_MULTIPLIER
                rationale_parts.append(
                    "BTC strong-bearish context: "
                    f"threshold +{BTC_STRONG_BEARISH_THRESHOLD_BONUS} "
                    f"and size {int(BTC_STRONG_BEARISH_SIZE_MULTIPLIER * 100)}%"
                )

            # Step 6: Combined score with penalties + pattern weight
            pattern_score = float(tech_data.get("pattern_score") or 0)
            pattern_conf = max(0.0, min(100.0, 50 + pattern_score * 50))

            raw_score = (
                TECHNICAL_SIGNAL_WEIGHT * Decimal(str(tech_conf))
                + SENTIMENT_SIGNAL_WEIGHT * Decimal(str(sent_conf))
                + PATTERN_SCORE_WEIGHT * Decimal(str(pattern_conf))
            )

            penalty_total = sum(points for _, points in penalties if points > 0)
            bonus_total = sum(abs(points) for _, points in penalties if points < 0)

            if penalty_total > MAX_PRETRADE_PENALTY:
                penalty_total = MAX_PRETRADE_PENALTY

            combined_score = float(raw_score) - penalty_total + bonus_total
            if penalties:
                rationale_parts.append(f"Pre-trade filters applied: {penalties}")

            # --- Market Regime (Task A + E2) ---
            market_regime = tech_data.get("market_regime", "TRENDING")
            regime_adjustment = float(tech_data.get("regime_score_adjustment", 0.0))

            if market_regime == "HIGH_VOLATILITY":
                decision.action = "REJECTED"
                decision.rejection_reason = "high_volatility_regime"
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            combined_score += regime_adjustment
            if regime_adjustment:
                rationale_parts.append(
                    f"Market regime adjustment {regime_adjustment:+.1f}"
                )

            # Task E2: WEAK_TREND regime (ADX 20-25)
            if market_regime == "RANGING":
                effective_threshold = (
                    MIN_CONFIDENCE_THRESHOLD + REGIME_RANGING_THRESHOLD_BONUS
                )
            elif market_regime == "WEAK_TREND":
                effective_threshold = WEAK_TREND_EFFECTIVE_THRESHOLD
                rationale_parts.append(
                    f"WEAK_TREND regime (penalty {float(WEAK_TREND_SCORE_PENALTY):+.1f} via regime adjustment)"
                )
            else:
                effective_threshold = MIN_CONFIDENCE_THRESHOLD

            # --- VWAP ---
            vwap_adjustment = float(tech_data.get("vwap_score_adjustment", 0.0))
            combined_score += vwap_adjustment
            if vwap_adjustment:
                rationale_parts.append(f"VWAP adjustment {vwap_adjustment:+.1f}")

            # --- MTF (Task E5: graduated scoring) ---
            bullish_tf_count = int(tech_data.get("bullish_tf_count") or 0)
            if bullish_tf_count == 3:
                mtf_adjustment = MTF_ALL_ALIGNED_BONUS
                rationale_parts.append(
                    f"MTF bonus +{MTF_ALL_ALIGNED_BONUS:.0f} (3/3 TFs bullish)"
                )
            elif bullish_tf_count == 2:
                mtf_adjustment = MTF_TWO_ALIGNED_BONUS
                rationale_parts.append(
                    f"MTF bonus +{MTF_TWO_ALIGNED_BONUS:.0f} (2/3 TFs bullish)"
                )
            elif bullish_tf_count == 1:
                mtf_adjustment = MTF_ONE_ALIGNED_PENALTY
                rationale_parts.append(
                    f"MTF penalty {MTF_ONE_ALIGNED_PENALTY:.0f} (1/3 TFs bullish)"
                )
            else:
                mtf_adjustment = MTF_NONE_ALIGNED_PENALTY
                rationale_parts.append(
                    f"MTF penalty {MTF_NONE_ALIGNED_PENALTY:.0f} (0/3 TFs bullish)"
                )
            combined_score += mtf_adjustment

            # Task A: Cap total negative adjustments at MAX_TOTAL_SCORE_PENALTY (-15)
            # Prevents compounding penalties (RANGING + VWAP + MTF) from making score impossible
            # NOTE: regime_adjustment already includes the WEAK_TREND penalty (P1.2),
            # so it is not added separately here.
            total_negative_adj = (
                min(0.0, regime_adjustment)
                + min(0.0, vwap_adjustment)
                + min(0.0, mtf_adjustment)
            )
            if total_negative_adj < MAX_TOTAL_SCORE_PENALTY:
                cap_correction = MAX_TOTAL_SCORE_PENALTY - total_negative_adj
                combined_score += cap_correction  # add back the excess penalty
                rationale_parts.append(
                    f"⚠️ Penalty cap applied: adj was {total_negative_adj:+.1f} → capped at {MAX_TOTAL_SCORE_PENALTY:+.1f}"
                )

            # --- BTC Trend Filter Score Adjustment ---
            if btc_context.get("available", True):
                if btc_direction == "bearish" and btc_confidence > Decimal("75"):
                    effective_threshold += BTC_STRONG_BEARISH_THRESHOLD_BONUS
                    rationale_parts.append(
                        "BTC threshold raised "
                        f"+{BTC_STRONG_BEARISH_THRESHOLD_BONUS} "
                        f"(confidence {float(btc_confidence):.0f}%)"
                    )
                elif btc_direction == "bearish":
                    combined_score -= BTC_BEARISH_PENALTY
                    effective_threshold += BTC_BEARISH_THRESHOLD_BONUS
                    rationale_parts.append(
                        f"BTC bearish penalty -{BTC_BEARISH_PENALTY} "
                        f"and threshold +{BTC_BEARISH_THRESHOLD_BONUS} "
                        f"(confidence {float(btc_confidence):.0f}%)"
                    )
                elif btc_direction == "bullish":
                    combined_score += float(BTC_BULLISH_SCORE_BONUS)
                    rationale_parts.append(
                        f"BTC bullish bonus +{float(BTC_BULLISH_SCORE_BONUS):.0f}"
                    )

            # --- Funding Rate Score Adjustment ---
            funding_assessment = str(funding_context.get("assessment") or "normal")
            if not funding_context.get("error"):
                if funding_assessment == "high":
                    combined_score -= FUNDING_RATE_HIGH_PENALTY
                    rationale_parts.append(
                        f"Funding rate penalty -{FUNDING_RATE_HIGH_PENALTY} "
                        f"({funding_context.get('funding_rate')})"
                    )
                elif funding_assessment == "negative":
                    combined_score += FUNDING_RATE_NEGATIVE_BONUS
                    rationale_parts.append(
                        f"Funding rate bonus +{FUNDING_RATE_NEGATIVE_BONUS} "
                        f"({funding_context.get('funding_rate')})"
                    )

            combined_score = round(combined_score, 2)

            db_log(
                "info",
                "orchestrator.workflow",
                f"{symbol}: raw={float(raw_score):.1f} "
                f"penalties=-{penalty_total} bonus=+{bonus_total} "
                f"regime_adj={regime_adjustment} vwap_adj={vwap_adjustment} mtf_adj={mtf_adjustment} "
                f"market_regime={market_regime} vwap_pct={tech_data.get('vwap_distance_pct')} mtf_cons={tech_data.get('mtf_consensus')} "
                f"final={combined_score:.1f} "
                f"threshold={effective_threshold}",
            )

            decision.combined_score = Decimal(str(combined_score))
            # Build structured rationale — always populated, AI-independent
            btc_info = (
                f" | BTC: {decision.btc_trend_direction} "
                f"{float(decision.btc_trend_confidence):.0f}%"
                if btc_context.get("bias")
                else ""
            )
            funding_info = (
                f" | Funding: {decision.funding_assessment} ({float(decision.funding_rate) * 100:.4f}%)"
                if asset_type == "crypto"
                else ""
            )

            base_rationale = (
                f"Score: {combined_score:.1f}/{effective_threshold} | "
                f"Regime: {market_regime} (adj: {regime_adjustment:+.1f}) | "
                f"VWAP: {tech_data.get('vwap_signal', 'N/A')} "
                f"({float(tech_data.get('vwap_distance_pct', 0)):+.1f}%) "
                f"(adj: {vwap_adjustment:+.1f}) | "
                f"MTF: {tech_data.get('mtf_consensus', 'N/A')} "
                f"{tech_data.get('bullish_tf_count', 0)}/3 "
                f"(score: {float(decision.mtf_alignment_score):.0f}%, adj: {mtf_adjustment:+.1f})"
                f"{btc_info}{funding_info}"
            )
            pre_filters = "; ".join(rationale_parts) if rationale_parts else ""
            ai_summary = tech_data.get("ai_summary") or ""
            if ai_summary and len(ai_summary) > 20:
                decision.decision_rationale = (
                    base_rationale
                    + (f" | Filters: {pre_filters}" if pre_filters else "")
                    + f" | AI: {ai_summary[:200]}"
                )
            else:
                decision.decision_rationale = base_rationale + (
                    f" | Filters: {pre_filters}" if pre_filters else ""
                )

            if combined_score < effective_threshold:
                decision.action = "HOLD"
                decision.rejection_reason = (
                    f"Score {combined_score:.1f} below "
                    f"threshold {effective_threshold} "
                    f"(penalties: {penalties})"
                )
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            # Score passed - proceed to risk checks
            proposed_action = proposed_direction

            # RiskManager runs checks:
            risk_result = await self.risk_manager.run_all_checks(
                entry_price=current_price,
                direction=proposed_action,
                atr=atr,
                asset_type=asset_type,
            )

            decision.risk_check_passed = (
                risk_result.position_size_ok
                and risk_result.concurrent_positions_ok
                and risk_result.daily_loss_ok
            )

            if not decision.risk_check_passed:
                decision.action = "REJECTED"
                decision.risk_rejection_reason = risk_result.rejection_reason
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            # Step 6a (FIX-5): Circuit breaker check — blocks EXECUTION only.
            # Reports (Steps 1-5) have already been generated above.
            cb_halted, cb_reason = await self.risk_manager.check_circuit_breaker()
            if cb_halted:
                decision.action = "HOLD"
                decision.rejection_reason = f"Circuit breaker active — trade signal valid but execution blocked: {cb_reason}"
                decision.workflow_duration_seconds = time.time() - start_time
                db_log(
                    "info",
                    "orchestrator.workflow",
                    f"{symbol}: Signal valid (score={decision.combined_score}) "
                    f"but CB blocked execution: {cb_reason}",
                )
                return decision

            # Step 6a-2: Manual trading pause check (operator kill-switch).
            # Like the circuit breaker, this blocks EXECUTION only — reports
            # (Steps 1-5) have already been generated above.
            paused, pause_reason = await self.risk_manager.check_trading_paused()
            if paused:
                decision.action = "HOLD"
                decision.rejection_reason = f"Trading paused by operator — signal valid but execution blocked: {pause_reason}"
                decision.workflow_duration_seconds = time.time() - start_time
                db_log(
                    "info",
                    "orchestrator.workflow",
                    f"{symbol}: Signal valid (score={decision.combined_score}) "
                    f"but trading paused: {pause_reason}",
                )
                return decision

            # Step 6.5: Risk agent assessment (preferred) with graceful fallback
            risk_assessment = await self._request_risk_assessment(
                {
                    "symbol": symbol,
                    "asset_type": asset_type,
                    "direction": proposed_action.lower(),
                    "confidence_score": combined_score,
                    "technical_report": tech_data,
                    "sentiment_report": sent_data,
                    "market_regime": tech_data.get("market_regime", "TRENDING"),
                }
            )

            if risk_assessment is None or not isinstance(risk_assessment, dict):
                decision.action = "REJECTED"
                decision.risk_rejection_reason = (
                    "Risk assessment unavailable — fail-closed"
                )
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            decision.risk_assessment_id = risk_assessment.get("risk_assessment_id")
            if not risk_assessment.get("approved", False):
                decision.action = "REJECTED"
                decision.risk_rejection_reason = str(
                    risk_assessment.get("rejection_reason") or "risk_agent_rejected"
                )
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            # Task G: Entry Confirmation Check (Pending Entries)
            from agents.orchestrator.entry_confirmation import (
                needs_confirmation,
                save_pending_entry,
            )

            conf_result = await needs_confirmation(
                tech_report=tech_data,
                direction=proposed_action,
                combined_score=combined_score,
                effective_threshold=effective_threshold,
            )

            if conf_result.get("needs_wait"):
                await save_pending_entry(
                    symbol=symbol,
                    asset_type=asset_type,
                    direction=proposed_action,
                    tech_report_id=decision.technical_report_id,
                    sentiment_report_id=decision.sentiment_report_id,
                    combined_score=combined_score,
                    effective_threshold=effective_threshold,
                    decision_rationale=decision.decision_rationale,
                    trigger_reason=conf_result.get("reason", "unknown"),
                )
                decision.action = "HOLD"
                decision.rejection_reason = (
                    f"Pending confirmation: {conf_result.get('reason')}"
                )
                decision.workflow_duration_seconds = time.time() - start_time
                db_log(
                    "info",
                    "orchestrator.workflow",
                    f"{symbol} placed in pending_entries: {conf_result.get('reason')}",
                )
                return decision

            # All checks passed! Proceed to execution
            decision.action = proposed_action
            decision.stop_loss_price = (
                safe_decimal(
                    risk_assessment.get("stop_loss"),
                    default=risk_result.stop_loss_price or Decimal("0"),
                )
                if risk_assessment is not None
                else risk_result.stop_loss_price
            )
            decision.take_profit_price = (
                safe_decimal(
                    risk_assessment.get("take_profit"),
                    default=risk_result.take_profit_price or Decimal("0"),
                )
                if risk_assessment is not None
                else risk_result.take_profit_price
            )
            decision.position_size_usd = (
                safe_decimal(
                    risk_assessment.get("recommended_capital"),
                    default=risk_result.position_size_usd or Decimal("0"),
                )
                if risk_assessment is not None
                else risk_result.position_size_usd
            )

            if not decision.position_size_usd or decision.position_size_usd <= 0:
                decision.action = "REJECTED"
                decision.risk_rejection_reason = "Invalid position size returned"
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            quantity = (
                decision.position_size_usd / current_price
                if current_price
                else Decimal(0)
            )

            # Task B: Apply correlation size multiplier if soft-reduce was triggered
            if correlation_size_multiplier < 1.0:
                original_qty = quantity
                quantity = quantity * Decimal(str(correlation_size_multiplier))
                decision.position_size_usd = quantity * current_price
                db_log(
                    "info",
                    "orchestrator.workflow",
                    f"{symbol}: Corr soft-reduce applied: qty {float(original_qty):.6f} → "
                    f"{float(quantity):.6f} ({correlation_size_multiplier:.0%})",
                )

            if btc_size_multiplier < Decimal("1"):
                original_qty = quantity
                quantity = quantity * btc_size_multiplier
                decision.position_size_usd = quantity * current_price
                db_log(
                    "info",
                    "orchestrator.workflow",
                    f"{symbol}: BTC context size reduction applied: qty {float(original_qty):.6f} → "
                    f"{float(quantity):.6f} ({int(btc_size_multiplier * 100)}%)",
                )

            # Fetch the active portfolio once and reuse it for both the
            # capital-limit decision and the portfolio-id lookup below —
            # avoids a second get_active_portfolio round-trip per analyze.
            client = get_supabase_client()
            portfolio = get_active_portfolio(client, "id, current_balance")
            if not portfolio:
                decision.action = "REJECTED"
                decision.risk_rejection_reason = "No active portfolio found"
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            portfolio_id = portfolio["id"]

            # Capital limit check (reuses the portfolio row fetched above)
            (
                capital_allowed,
                adjusted_qty,
                capital_msg,
            ) = await self.risk_manager.check_capital_limit(
                quantity, current_price, portfolio_row=portfolio
            )

            if not capital_allowed:
                db_log(
                    "warning",
                    "orchestrator.workflow",
                    f"Trade rejected — capital limit: {capital_msg}",
                )
                decision.action = "REJECTED"
                decision.risk_rejection_reason = capital_msg
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            if adjusted_qty != quantity:
                # Quantity was adjusted — recalculate position value
                quantity = adjusted_qty
                decision.position_size_usd = quantity * current_price
                db_log(
                    "info",
                    "orchestrator.workflow",
                    f"Using adjusted quantity: {quantity} (Value: ${decision.position_size_usd:.2f})",
                )

            # Get asset_id from Supabase
            asset_resp = (
                client.table("assets").select("id").eq("symbol", symbol).execute()
            )
            if not asset_resp.data:
                decision.action = "REJECTED"
                decision.risk_rejection_reason = f"Asset {symbol} not found in DB"
                decision.workflow_duration_seconds = time.time() - start_time
                return decision

            asset_id = asset_resp.data[0]["id"]

            partial_profit_plan = _build_partial_profit_plan(
                direction=proposed_action.lower(),
                entry_price=current_price,
                stop_loss=decision.stop_loss_price or Decimal("0"),
                quantity=quantity,
            )
            tp1_price = (
                safe_decimal(
                    risk_assessment.get("tp1_price"),
                    default=partial_profit_plan["tp1_price"],
                )
                if risk_assessment is not None
                else partial_profit_plan["tp1_price"]
            )
            tp2_price = (
                safe_decimal(
                    risk_assessment.get("tp2_price"),
                    default=partial_profit_plan["tp2_price"],
                )
                if risk_assessment is not None
                else partial_profit_plan["tp2_price"]
            )

            # ── ATR-based TP1 / TP2 / TP3 (Task 5B) ─────────────────────────
            atr_val = safe_decimal(tech_data.get("atr"), default=Decimal("0"))
            if risk_assessment is not None and risk_assessment.get("tp1"):
                tp1_val = safe_decimal(risk_assessment.get("tp1"))
                tp2_val = safe_decimal(risk_assessment.get("tp2"))
                tp3_val = safe_decimal(risk_assessment.get("tp3"))
            elif atr_val > 0:
                if proposed_action.upper() == "BUY":
                    tp1_val = current_price + (atr_val * Decimal("1.5"))
                    tp2_val = current_price + (atr_val * Decimal("3.0"))
                    tp3_val = current_price + (atr_val * Decimal("5.0"))
                else:
                    tp1_val = current_price - (atr_val * Decimal("1.5"))
                    tp2_val = current_price - (atr_val * Decimal("3.0"))
                    tp3_val = current_price - (atr_val * Decimal("5.0"))
            else:
                tp1_val = tp2_val = tp3_val = None

            mtf_alignment = tech_data.get("mtf_alignment") or {}
            if not isinstance(mtf_alignment, dict):
                mtf_alignment = {}
            mtf_4h = mtf_alignment.get("4h", {})
            if not isinstance(mtf_4h, dict):
                mtf_4h = {}
            mtf_1h = mtf_alignment.get("1h", {})
            if not isinstance(mtf_1h, dict):
                mtf_1h = {}
            mtf_15m = mtf_alignment.get("15m", {})
            if not isinstance(mtf_15m, dict):
                mtf_15m = {}
            # Prepend score to the rich rationale already built above (Regime/VWAP/MTF).
            # Do NOT overwrite with a bare fallback string — preserve the full detail.
            existing_rationale = decision.decision_rationale or ""
            decision.decision_rationale = (
                f"Score {combined_score:.1f}/{effective_threshold}; "
                + existing_rationale
            )

            # ── Idempotency key (Phase 2) ───────────────────────────────────
            # Deterministic per analysis cycle: symbol + direction + report IDs.
            # Prevents duplicate trade insertion on workflow retry / concurrent
            # scan races. The UNIQUE partial index on trades(idempotency_key) is
            # the DB-level guard; this key is the application-side identifier.
            idempotency_key = (
                f"{symbol}:{proposed_action.lower()}:"
                f"{decision.technical_report_id or 'no-tech'}:"
                f"{decision.sentiment_report_id or 'no-sent'}"
            )

            payload = {
                "portfolio_id": portfolio_id,
                "asset_id": asset_id,
                "symbol": symbol,
                "asset_type": asset_type,
                "direction": proposed_action.lower(),
                "status": "open",
                "entry_price": str(current_price),
                "quantity": str(quantity),
                "original_quantity": str(quantity),
                "remaining_quantity": str(quantity),
                "realized_pnl": "0",
                "stop_loss": str(decision.stop_loss_price),
                "take_profit": str(decision.take_profit_price)
                if decision.take_profit_price
                else None,
                "tp1_price": str(tp1_price),
                "tp2_price": str(tp2_price),
                "tp1_hit": False,
                "tp2_hit": False,
                "trailing_sl_active": False,
                "trailing_stop_active": False,
                "technical_report_id": decision.technical_report_id,
                "sentiment_report_id": decision.sentiment_report_id,
                "shariah_check_id": shariah_check_id,
                "decision_score": str(decision.combined_score),
                "decision_rationale": decision.decision_rationale,
                "risk_assessment_id": decision.risk_assessment_id,
                "btc_trend_at_entry": btc_direction,
                "btc_ema9_at_entry": btc_context.get("btc_ema9"),
                "btc_ema21_at_entry": btc_context.get("btc_ema21"),
                "funding_rate_at_entry": funding_context.get("funding_rate"),
                "mtf_4h_direction": mtf_4h.get("direction"),
                "mtf_4h_confidence": mtf_4h.get("confidence"),
                "mtf_1h_direction": mtf_1h.get("direction"),
                "mtf_1h_confidence": mtf_1h.get("confidence"),
                "mtf_15m_direction": mtf_15m.get("direction"),
                "mtf_15m_confidence": mtf_15m.get("confidence"),
                "mtf_alignment_score": float(decision.mtf_alignment_score)
                if decision.mtf_alignment_score is not None
                else None,
                # ── ATR-based TP levels (Task 5B) ────────────────────────────
                "tp1": float(tp1_val) if tp1_val is not None else None,
                "tp2": float(tp2_val) if tp2_val is not None else None,
                "tp3": float(tp3_val) if tp3_val is not None else None,
                "market_regime_at_entry": tech_data.get("market_regime", "TRENDING"),
                "idempotency_key": idempotency_key,
            }

            try:
                capital_deployed = current_price * quantity

                # Step 7a: Register the trade in MATS FIRST via open_trade_atomic.
                # Registering before routing to the broker guarantees a broker
                # order can never leave an untracked open position: if the DB
                # insertion fails, no order is sent. If the broker then rejects
                # the order, the registered trade is reconciled by closing it
                # with net-zero PnL (LIVE-EXECUTION-DESIGN §4.4 case A).
                rpc_resp = client.rpc(
                    "open_trade_atomic",
                    {
                        "p_trade": payload,
                        "p_capital": str(capital_deployed),
                    },
                ).execute()
                rpc_data = rpc_resp.data[0] if rpc_resp.data else {}

                if not rpc_data.get("success"):
                    raise RuntimeError(
                        f"open_trade_atomic rejected: "
                        f"{rpc_data.get('error_msg', 'unknown')}"
                    )

                decision.trade_executed = True
                decision.trade_id = rpc_data["trade_id"]

                if rpc_data.get("is_duplicate"):
                    db_log(
                        "info",
                        "orchestrator.workflow",
                        f"Idempotency: duplicate trade prevented for {symbol}, "
                        f"using existing trade {decision.trade_id} "
                        f"(key={idempotency_key})",
                    )
                    decision.workflow_duration_seconds = time.time() - start_time
                    return decision

                # Step 7b: Live Execution Routing via Broker Execution Agent (Port 8006)
                if EXECUTION_MODE == "live":
                    broker_url = f"http://{BROKER_AGENT_HOST}:{BROKER_PORT}/order"
                    broker_order_payload = {
                        "symbol": symbol,
                        "side": proposed_action,
                        "quantity": float(quantity),
                        "notional": float(capital_deployed),
                        "order_type": "MKT",
                    }
                    try:
                        db_log(
                            "info",
                            "orchestrator.workflow",
                            f"Live execution mode active. Calling broker_execution at {broker_url}: {broker_order_payload}",
                        )
                        broker_resp = await self._call_agent(
                            "POST",
                            broker_url,
                            json=broker_order_payload,
                            timeout=30,
                        )
                        broker_body = broker_resp.json()
                        broker_status = str(broker_body.get("status") or "").lower()
                        needs_reconciliation = (
                            bool(broker_body.get("requires_reconciliation"))
                            or broker_status == "unknown"
                        )

                        if needs_reconciliation:
                            # UNDETERMINED broker outcome: a live order may
                            # exist. Mandatory rules 12/15/16 of the repair
                            # plan: never convert UNKNOWN into a rejection and
                            # never close the trade internally at entry price.
                            # The trade stays open and is left to broker
                            # reconciliation.
                            unknown_reason = (
                                f"Live broker outcome UNDETERMINED for {symbol}: "
                                f"{broker_body.get('reason', 'unknown')} "
                                f"(client_order_id={broker_body.get('client_order_id')})"
                            )
                            db_log("error", "orchestrator.workflow", unknown_reason)
                            system_alert(
                                severity="critical",
                                category="broker_execution",
                                title=f"Broker outcome undetermined: {symbol}",
                                message=(
                                    f"{unknown_reason}. Trade {decision.trade_id} left "
                                    f"OPEN pending broker reconciliation — no retry issued, "
                                    f"no internal close performed."
                                ),
                                agent_name="orchestrator",
                            )
                        elif (
                            broker_resp.status_code != 200
                            or broker_status != "submitted"
                        ):
                            rej_reason = f"Live broker execution rejected: {broker_body.get('reason', 'Unknown error')}"
                            db_log("warning", "orchestrator.workflow", rej_reason)
                            _insert_trade_filter_alert(
                                symbol, "Live broker rejected", rej_reason
                            )
                            # Reconcile the already-registered trade: close it
                            # with net-zero PnL so no phantom position is
                            # monitored (LIVE-EXECUTION-DESIGN §4.4 case A).
                            # Safe ONLY because the broker proved no live order
                            # exists (status='rejected', never 'unknown').
                            await _reconcile_broker_rejected_trade(
                                client, decision.trade_id, quantity, current_price
                            )
                            decision.action = "REJECTED"
                            decision.rejection_reason = rej_reason
                            decision.workflow_duration_seconds = (
                                time.time() - start_time
                            )
                            return decision
                        else:
                            db_log(
                                "info",
                                "orchestrator.workflow",
                                f"Live broker order submitted successfully: "
                                f"order_id={broker_body.get('order_id')}",
                            )
                    except httpx.ConnectError as exc:
                        # Connection to the broker agent was never established:
                        # no order could have been sent, so closing the
                        # registered trade is proven safe.
                        rej_reason = f"Broker agent unreachable (ConnectError): {exc}"
                        db_log("error", "orchestrator.workflow", rej_reason)
                        _insert_trade_filter_alert(
                            symbol, "Live broker unreachable", rej_reason
                        )
                        await _reconcile_broker_rejected_trade(
                            client, decision.trade_id, quantity, current_price
                        )
                        decision.action = "REJECTED"
                        decision.rejection_reason = rej_reason
                        decision.workflow_duration_seconds = time.time() - start_time
                        return decision
                    except Exception as exc:
                        # Timeout / HTTP error / unparseable body after the
                        # request was dispatched: the broker agent may already
                        # have submitted a live order. Mandatory rule 15: a
                        # live-order timeout is NOT a rejection. Leave the trade
                        # open for reconciliation instead of closing it.
                        unknown_reason = (
                            f"Live broker call outcome UNDETERMINED for {symbol}: "
                            f"{type(exc).__name__}: {exc}"
                        )
                        db_log("error", "orchestrator.workflow", unknown_reason)
                        system_alert(
                            severity="critical",
                            category="broker_execution",
                            title=f"Broker call undetermined: {symbol}",
                            message=(
                                f"{unknown_reason}. Trade {decision.trade_id} left OPEN "
                                f"pending broker reconciliation — no retry issued, no "
                                f"internal close performed."
                            ),
                            agent_name="orchestrator",
                        )

                new_balance = safe_decimal(
                    rpc_data.get("new_balance"), default=Decimal("0")
                )
                db_log(
                    "info",
                    "orchestrator.workflow",
                    f"Atomic open {symbol}: capital=${float(capital_deployed):.2f}, "
                    f"new_balance=${float(new_balance):.2f}",
                )

                # Notify Telegram
                telegram_notifier = TelegramNotifier()
                await telegram_notifier.send_trade_opened(
                    symbol=symbol,
                    direction=proposed_action,
                    entry_price=current_price,
                    position_size_usd=decision.position_size_usd,
                    stop_loss=decision.stop_loss_price,
                    take_profit=decision.take_profit_price,
                )

            except Exception as e:
                # FAIL-SAFE: catch-all for trade execution block — covers DB
                # insert errors, idempotency conflicts, and unexpected failures.
                # The automatic trade is REJECTED (fail-closed). The JSONL
                # fallback file is written as AUDIT EVIDENCE ONLY — it is not an
                # executable retry queue, because replaying with stale market
                # context would be unsafe. A critical system_alert is emitted so
                # the operator can review and re-enter manually if warranted.
                # Idempotency conflicts are handled separately below.
                error_str = str(e).lower()

                # ── Idempotency conflict (Phase 2) ──────────────────────────
                # A unique constraint violation on idempotency_key means a
                # duplicate trade was already inserted for this analysis cycle
                # (retry or concurrent race). Fetch the existing trade instead
                # of creating a fallback PendingTrade.
                if (
                    "unique" in error_str
                    or "duplicate" in error_str
                    or "23505" in str(e)
                ):
                    existing = (
                        client.table("trades")
                        .select("id")
                        .eq("idempotency_key", idempotency_key)
                        .limit(1)
                        .execute()
                    )
                    if existing.data:
                        decision.trade_executed = True
                        decision.trade_id = existing.data[0]["id"]
                        db_log(
                            "info",
                            "orchestrator.workflow",
                            f"Idempotency: duplicate trade prevented for {symbol}, "
                            f"using existing trade {decision.trade_id} "
                            f"(key={idempotency_key})",
                        )
                        decision.workflow_duration_seconds = time.time() - start_time
                        return decision

                    db_log(
                        "error",
                        "orchestrator.workflow",
                        f"Unique violation but existing trade not found "
                        f"for key {idempotency_key}: {e}",
                    )

                # Automatic workflow trades fail closed on atomic-open failure.
                # JSONL remains audit evidence only; it is not an executable
                # retry queue for stale market context.
                db_log(
                    "error",
                    "orchestrator.workflow",
                    f"open_trade_atomic failed for {symbol}: {e}. "
                    "Rejecting automatic trade and writing audit fallback only.",
                )
                system_alert(
                    severity="critical",
                    category="trade_execution",
                    title=f"Atomic trade open failed: {symbol}",
                    message=(
                        f"Automatic trade rejected because open_trade_atomic failed. "
                        f"symbol={symbol}, action={proposed_action}, "
                        f"idempotency_key={idempotency_key}, "
                        f"technical_report_id={decision.technical_report_id}, "
                        f"sentiment_report_id={decision.sentiment_report_id}, "
                        f"shariah_check_id={shariah_check_id}, "
                        f"risk_assessment_id={decision.risk_assessment_id}, "
                        f"score={decision.combined_score}"
                    ),
                    agent_name="orchestrator",
                )
                p_trade = PendingTrade(
                    portfolio_id=portfolio_id,
                    asset_id=asset_id,
                    symbol=symbol,
                    asset_type=asset_type,
                    direction=proposed_action.lower(),
                    entry_price=current_price,
                    quantity=quantity,
                    stop_loss=decision.stop_loss_price,
                    take_profit=decision.take_profit_price,
                    technical_report_id=decision.technical_report_id,
                    sentiment_report_id=decision.sentiment_report_id,
                    shariah_check_id=shariah_check_id,
                    decision_score=decision.combined_score,
                    decision_rationale=decision.decision_rationale,
                    risk_assessment_id=decision.risk_assessment_id,
                    remaining_quantity=quantity,
                    original_quantity=quantity,
                    realized_pnl=Decimal("0"),
                    tp1_price=tp1_price,
                    tp2_price=tp2_price,
                    tp1_hit=False,
                    tp2_hit=False,
                    trailing_stop_active=False,
                    btc_trend_at_entry=btc_direction,
                    btc_ema9_at_entry=safe_decimal(
                        btc_context.get("btc_ema9"), default=Decimal("0")
                    ),
                    btc_ema21_at_entry=safe_decimal(
                        btc_context.get("btc_ema21"), default=Decimal("0")
                    ),
                    funding_rate_at_entry=safe_decimal(
                        funding_context.get("funding_rate"),
                        default=Decimal("0"),
                    ),
                    mtf_4h_direction=mtf_4h.get("direction"),
                    mtf_4h_confidence=safe_decimal(
                        mtf_4h.get("confidence"), default=Decimal("0")
                    ),
                    mtf_1h_direction=mtf_1h.get("direction"),
                    mtf_1h_confidence=safe_decimal(
                        mtf_1h.get("confidence"), default=Decimal("0")
                    ),
                    mtf_15m_direction=mtf_15m.get("direction"),
                    mtf_15m_confidence=safe_decimal(
                        mtf_15m.get("confidence"), default=Decimal("0")
                    ),
                    mtf_alignment_score=decision.mtf_alignment_score,
                    validated_at=datetime.now(UTC),
                    idempotency_key=idempotency_key,
                )
                from agents.orchestrator.pending_trades import write_pending

                await write_pending(p_trade.model_dump(mode="json"))
                decision.action = "REJECTED"
                decision.rejection_reason = (
                    "Atomic trade open failed; automatic execution rejected. "
                    "Audit fallback saved for operator review only."
                )

            decision.workflow_duration_seconds = time.time() - start_time
            return decision

        except Exception as e:
            # Last-resort fail-safe: any uncaught exception rejects the trade
            # to prevent executing with unknown state. This is intentionally
            # broad — it is the outermost guard around the entire workflow.
            import traceback

            tb = traceback.format_exc()
            db_log(
                "ERROR",
                "orchestrator.workflow",
                f"Unhandled workflow exception: {e}\n{tb}",
            )
            decision.action = "REJECTED"
            decision.rejection_reason = (
                "Workflow failed unexpectedly; automatic execution rejected. "
                "Review the internal workflow logs."
            )
            decision.workflow_duration_seconds = time.time() - start_time
            return decision
