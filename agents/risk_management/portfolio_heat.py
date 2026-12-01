"""Portfolio heat calculations for the risk management agent."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from shared.portfolio import get_active_portfolio
from shared.risk_constants import (
    PORTFOLIO_HEAT_CRITICAL_PCT,
    PORTFOLIO_HEAT_HOT_PCT,
    PORTFOLIO_HEAT_WARM_PCT,
)
from shared.supabase_client import get_supabase_client
from shared.utils import safe_decimal


def classify_portfolio_heat(heat_pct: Decimal) -> str:
    """Map current exposure percentage to a heat label."""
    if heat_pct >= PORTFOLIO_HEAT_CRITICAL_PCT:
        return "critical"
    if heat_pct >= PORTFOLIO_HEAT_HOT_PCT:
        return "hot"
    if heat_pct >= PORTFOLIO_HEAT_WARM_PCT:
        return "warm"
    return "cool"


def get_portfolio_balance() -> Decimal:
    """Fetch the current portfolio balance from Supabase.

    Raises on any failure — the caller must fail closed. A missing balance
    previously degraded to balance=0 -> heat=0 -> trade approval during a
    database outage (fail-open).
    """
    client = get_supabase_client()
    portfolio = get_active_portfolio(client, "current_balance")
    if not portfolio:
        raise RuntimeError("active portfolio not found — refusing to compute balance")
    return safe_decimal(portfolio.get("current_balance"))


def calculate_portfolio_heat(
    portfolio_balance: Decimal | None = None,
) -> dict[str, Any]:
    """Measure account risk based on open trades of the ACTIVE portfolio.

    heat_pct is the potential loss if every open trade hits its stop-loss,
    as a percentage of balance (risk-at-stop) — not gross notional exposure.
    remaining_quantity is used so partially-closed trades stop inflating risk.
    A gross-exposure backstop keeps the previous conservative behaviour:
    if gross notional ever reaches the critical threshold, heat is critical.
    """
    balance = (
        portfolio_balance if portfolio_balance is not None else get_portfolio_balance()
    )
    if balance <= 0:
        raise RuntimeError(f"portfolio balance is {balance} — refusing to compute heat")
    client = get_supabase_client()

    portfolio = get_active_portfolio(client, "id")
    if not portfolio:
        raise RuntimeError("active portfolio not found — refusing to compute heat")

    result = (
        client.table("trades")
        .select("direction, quantity, remaining_quantity, entry_price, stop_loss")
        .eq("status", "open")
        .eq("portfolio_id", portfolio["id"])
        .execute()
    )
    open_trades = result.data or []

    total_risk_exposed = Decimal("0")
    max_potential_loss = Decimal("0")

    for trade in open_trades:
        remaining = trade.get("remaining_quantity")
        quantity = safe_decimal(
            remaining if remaining is not None else trade.get("quantity")
        )
        entry_price = safe_decimal(trade.get("entry_price"))
        stop_loss = safe_decimal(trade.get("stop_loss"))
        direction = str(trade.get("direction") or "buy").lower()

        total_risk_exposed += quantity * entry_price

        if direction == "buy":
            max_potential_loss += max(
                Decimal("0"), quantity * (entry_price - stop_loss)
            )
        else:
            max_potential_loss += max(
                Decimal("0"), quantity * (stop_loss - entry_price)
            )

    gross_pct = (
        (total_risk_exposed / balance) * Decimal("100") if balance > 0 else Decimal("0")
    )
    risk_at_stop_pct = (
        (max_potential_loss / balance) * Decimal("100") if balance > 0 else Decimal("0")
    )

    # Primary metric is risk-at-stop; gross exposure is a critical backstop so
    # this change can never make the system more permissive than before.
    if gross_pct >= PORTFOLIO_HEAT_CRITICAL_PCT:
        heat_level = "critical"
    else:
        heat_level = classify_portfolio_heat(risk_at_stop_pct)

    return {
        "portfolio_balance": balance,
        "total_risk_exposed": total_risk_exposed,
        "max_potential_loss": max_potential_loss,
        "heat_pct": risk_at_stop_pct,
        "gross_exposure_pct": gross_pct,
        "heat_level": heat_level,
        "open_positions_count": len(open_trades),
    }
