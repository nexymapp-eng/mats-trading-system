"""Dynamic position sizing logic for the risk management agent."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from agents.risk_management.portfolio_heat import calculate_portfolio_heat
from shared.config import EXECUTION_MODE
from shared.logger import log
from shared.risk_constants import (
    CONFIDENCE_TIER_HIGH,
    CONFIDENCE_TIER_LOW,
    CONFIDENCE_TIER_MEDIUM,
    HEAT_SIZE_COOL,
    HEAT_SIZE_CRITICAL,
    HEAT_SIZE_HOT,
    HEAT_SIZE_WARM,
    HIGH_VOLATILITY_REGIME_CAPITAL_MULTIPLIER,
    MAX_LIVE_ORDER_NOTIONAL_USD,
    MAX_POSITION_SIZE_PCT,
    MAX_TRADE_CAPITAL,
    MAX_TRADE_CAPITAL_PCT,
    MIN_LIVE_ORDER_NOTIONAL_USD,
    MIN_TRADE_CAPITAL,
    PORTFOLIO_HEAT_CRITICAL_PCT,
    PORTFOLIO_HEAT_HOT_PCT,
    PORTFOLIO_HEAT_WARM_PCT,
    RANGING_REGIME_CAPITAL_MULTIPLIER,
    SIZE_MULTIPLIER_BELOW_MIN,
    SIZE_MULTIPLIER_HIGH_CONFIDENCE,
    SIZE_MULTIPLIER_LOW_CONFIDENCE,
    SIZE_MULTIPLIER_MEDIUM_CONFIDENCE,
    VOLATILITY_SIZE_EXTREME,
    VOLATILITY_SIZE_HIGH,
    VOLATILITY_SIZE_LOW,
    VOLATILITY_SIZE_NORMAL,
    VOLATILITY_TIER_EXTREME_ATR_PCT,
    VOLATILITY_TIER_HIGH_ATR_PCT,
    VOLATILITY_TIER_LOW_ATR_PCT,
    WIN_RATE_COLD,
    WIN_RATE_COLD_MULTIPLIER,
    WIN_RATE_HOT,
    WIN_RATE_HOT_MULTIPLIER,
    WIN_RATE_LOOKBACK_TRADES,
)
from shared.supabase_client import get_supabase_client
from shared.utils import safe_decimal


def _confidence_multiplier(confidence_score: Decimal) -> Decimal:
    if confidence_score >= CONFIDENCE_TIER_HIGH:
        return SIZE_MULTIPLIER_HIGH_CONFIDENCE
    if confidence_score >= CONFIDENCE_TIER_MEDIUM:
        return SIZE_MULTIPLIER_MEDIUM_CONFIDENCE
    if confidence_score >= CONFIDENCE_TIER_LOW:
        return SIZE_MULTIPLIER_LOW_CONFIDENCE
    return SIZE_MULTIPLIER_BELOW_MIN


def classify_volatility(atr_pct: Decimal) -> tuple[str, Decimal]:
    """Classify ATR percentage and return the matching multiplier."""
    if atr_pct > VOLATILITY_TIER_EXTREME_ATR_PCT:
        return "extreme", VOLATILITY_SIZE_EXTREME
    if atr_pct > VOLATILITY_TIER_HIGH_ATR_PCT:
        return "high", VOLATILITY_SIZE_HIGH
    if atr_pct > VOLATILITY_TIER_LOW_ATR_PCT:
        return "medium", VOLATILITY_SIZE_NORMAL
    return "low", VOLATILITY_SIZE_LOW


def _heat_multiplier(current_exposure_pct: Decimal) -> Decimal:
    if current_exposure_pct > PORTFOLIO_HEAT_CRITICAL_PCT:
        return HEAT_SIZE_CRITICAL
    if current_exposure_pct > PORTFOLIO_HEAT_HOT_PCT:
        return HEAT_SIZE_HOT
    if current_exposure_pct > PORTFOLIO_HEAT_WARM_PCT:
        return HEAT_SIZE_WARM
    return HEAT_SIZE_COOL


def _streak_multiplier() -> tuple[Decimal, Decimal | None]:
    """Calculate win-rate adjustment from the last 10 closed trades.

    The specification describes a `+0.1` / `-0.2` adjustment while also
    multiplying by `streak_adj`, so this function interprets the values as
    multiplicative adjustments: `1.1x` on strong streaks and `0.8x` on weak ones.
    Queries are scoped to the active portfolio_id to avoid cross-portfolio contamination (defect S2).
    """
    from shared.portfolio import get_active_portfolio

    client = get_supabase_client()
    portfolio = get_active_portfolio(client, "id")
    portfolio_id = portfolio.get("id") if portfolio else None

    q = (
        client.table("trades")
        .select("pnl")
        .eq("status", "closed")
        .order("closed_at", desc=True)
        .limit(WIN_RATE_LOOKBACK_TRADES)
    )
    if portfolio_id:
        q = q.eq("portfolio_id", str(portfolio_id))
    result = q.execute()

    rows = result.data or []
    if not rows:
        return Decimal("1.0"), None

    wins = sum(1 for row in rows if safe_decimal(row.get("pnl")) > 0)
    win_rate = (Decimal(wins) / Decimal(len(rows))) * Decimal("100")

    if win_rate > WIN_RATE_HOT:
        return WIN_RATE_HOT_MULTIPLIER, win_rate
    if win_rate < WIN_RATE_COLD:
        return WIN_RATE_COLD_MULTIPLIER, win_rate
    return Decimal("1.0"), win_rate


def calculate_dynamic_position_size(
    symbol: str,
    confidence_score: Decimal | float | int,
    atr: Decimal | float | int,
    current_price: Decimal | float | int,
    portfolio_balance: Decimal | float | int,
    open_positions_count: int | None = None,
    market_regime: str = "TRENDING",
    portfolio_heat: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Calculate position size using confidence, volatility, heat, and streaks.

    Args:
        portfolio_heat: Pre-computed ``calculate_portfolio_heat`` result. When
            provided, the heat query is NOT re-run (the caller — the risk
            agent's /assess handler — already computed it), avoiding a
            duplicate DB query per assessment.
    """
    confidence = safe_decimal(confidence_score)
    atr_value = safe_decimal(atr)
    price = safe_decimal(current_price)
    balance = safe_decimal(portfolio_balance)

    if price <= 0 or balance <= 0:
        return {
            "symbol": symbol,
            "position_size_pct": Decimal("0"),
            "recommended_capital": Decimal("0"),
            "volatility_class": "low",
            "atr_pct": Decimal("0"),
            "current_exposure_pct": Decimal("0"),
            "open_positions_count": open_positions_count or 0,
            "win_rate_last_10": None,
        }

    base_fraction = min(
        Decimal(str(MAX_POSITION_SIZE_PCT)) * _confidence_multiplier(confidence),
        Decimal(str(MAX_TRADE_CAPITAL_PCT)),
    )

    atr_pct = (atr_value / price) * Decimal("100") if atr_value > 0 else Decimal("0")
    volatility_class, volatility_multiplier = classify_volatility(atr_pct)

    if portfolio_heat is not None:
        heat_info = portfolio_heat
    else:
        heat_info = calculate_portfolio_heat(balance)
    current_exposure_pct = safe_decimal(heat_info["heat_pct"])
    heat_multiplier = _heat_multiplier(current_exposure_pct)
    streak_multiplier, win_rate_last_10 = _streak_multiplier()

    final_fraction = (
        base_fraction * volatility_multiplier * heat_multiplier * streak_multiplier
    )

    calculated_capital = balance * final_fraction

    # Live-mode band: the broker only accepts orders in
    # [MIN_LIVE_ORDER_NOTIONAL_USD, MAX_LIVE_ORDER_NOTIONAL_USD] ($15-$20).
    # The paper floor (MIN_TRADE_CAPITAL = $200) is above the live ceiling, so
    # sizing against it made live trading impossible by design
    # (CODE_REVIEW_FINDINGS 7.4). In live mode the recommendation is clamped
    # to the broker's band instead.
    if EXECUTION_MODE == "live":
        min_capital = MIN_LIVE_ORDER_NOTIONAL_USD
        max_capital = MAX_LIVE_ORDER_NOTIONAL_USD
    else:
        min_capital = MIN_TRADE_CAPITAL
        max_capital = min(
            MAX_TRADE_CAPITAL, balance * Decimal(str(MAX_TRADE_CAPITAL_PCT))
        )

    recommended_capital = max(calculated_capital, min_capital)
    if max_capital > 0:
        recommended_capital = min(recommended_capital, max_capital)

    # Market Regime Capital Multiplier
    if market_regime == "RANGING":
        recommended_capital = recommended_capital * RANGING_REGIME_CAPITAL_MULTIPLIER
        log(
            "INFO",
            "risk_management.sizer",
            f"[SIZER] RANGING market — position halved: ${recommended_capital:.2f}",
        )
    elif market_regime == "HIGH_VOLATILITY":
        recommended_capital = (
            recommended_capital * HIGH_VOLATILITY_REGIME_CAPITAL_MULTIPLIER
        )
        log(
            "INFO",
            "risk_management.sizer",
            f"[SIZER] HIGH_VOLATILITY — position reduced 70%: ${recommended_capital:.2f}",
        )

    # Re-enforce BOTH bounds after the regime multiplier: a small account must
    # never end up sized ABOVE the absolute trade cap.
    if EXECUTION_MODE == "live":
        max_allowed = MAX_LIVE_ORDER_NOTIONAL_USD
        min_allowed = MIN_LIVE_ORDER_NOTIONAL_USD
    else:
        max_allowed = min(
            MAX_TRADE_CAPITAL, balance * Decimal(str(MAX_TRADE_CAPITAL_PCT))
        )
        min_allowed = MIN_TRADE_CAPITAL
    recommended_capital = min(max(min_allowed, recommended_capital), max_allowed)

    position_size_pct = final_fraction * Decimal("100")

    return {
        "symbol": symbol,
        "position_size_pct": position_size_pct,
        "recommended_capital": recommended_capital,
        "volatility_class": volatility_class,
        "atr_pct": atr_pct,
        "current_exposure_pct": current_exposure_pct,
        "open_positions_count": heat_info["open_positions_count"]
        if open_positions_count is None
        else open_positions_count,
        "win_rate_last_10": win_rate_last_10,
        "base_size_pct": base_fraction * Decimal("100"),
        "volatility_multiplier": volatility_multiplier,
        "heat_multiplier": heat_multiplier,
        "streak_multiplier": streak_multiplier,
    }
