"""Performance Metrics Module for Monitoring Agent.

Calculates trading performance metrics from closed trades:
- Win rate: winning_trades / total_trades * 100
- Sharpe ratio: mean(returns) / std(returns) * sqrt(252)
- Max drawdown: most negative % from cumulative P&L peak
- Average trade duration: mean(closed_at - opened_at) in hours

Metrics are persisted to the performance_metrics table in Supabase.
Scheduled daily at METRICS_SCHEDULE_HOUR via APScheduler.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from shared.logger import log
from shared.portfolio import get_active_portfolio
from shared.supabase_client import get_supabase_client

AGENT_NAME = "monitoring"


# ---------------------------------------------------------------------------
# Metric calculation helpers
# ---------------------------------------------------------------------------
def calculate_win_rate(winning: int, total: int) -> Decimal:
    """Calculate win rate as a percentage.

    Args:
        winning: Number of winning trades.
        total: Total number of trades.

    Returns:
        Win rate as Decimal (0-100). Returns 0 if total is 0.
    """
    if total == 0:
        return Decimal("0")
    return Decimal(str(round(winning / total * 100, 2)))


def calculate_sharpe_ratio(returns: list[Decimal]) -> Decimal:
    """Calculate annualized Sharpe ratio from per-trade percentage returns.

    Uses sqrt(252) for annualization (trading days).
    If std is 0, returns 0.0 (no volatility = no meaningful Sharpe).

    Returns must be per-trade PERCENTAGE returns (e.g. 2.5 for +2.5%), not
    dollar PnL — dollar PnL makes a $1000 trade and a $10 trade statistically
    equal (CODE_REVIEW_FINDINGS 7.3).

    Args:
        returns: List of per-trade return percent Decimal values.

    Returns:
        Annualized Sharpe ratio as Decimal. Returns 0.0 if insufficient data.
    """
    if len(returns) < 2:
        return Decimal("0")

    floats = [float(v) for v in returns]
    mean_return = sum(floats) / len(floats)
    variance = sum((r - mean_return) ** 2 for r in floats) / len(floats)
    std = math.sqrt(variance)

    if std == 0:
        return Decimal("0")

    sharpe = (mean_return / std) * math.sqrt(252)
    return Decimal(str(round(sharpe, 4)))


def calculate_max_drawdown(returns: list[Decimal]) -> Decimal:
    """Calculate maximum drawdown from an equity curve of percentage returns.

    Builds an equity curve starting at 100 and compounding each per-trade
    return: equity_n = equity_(n-1) * (1 + r_n / 100). Drawdown is measured
    from the running equity peak, so a consistently losing streak (where the
    old dollar-PnL version's peak stayed at 0 and reported no drawdown) now
    reports a real negative drawdown (CODE_REVIEW_FINDINGS 7.3).

    Args:
        returns: List of per-trade return percent Decimal values in
            chronological order (e.g. 2.5 for +2.5%).

    Returns:
        Max drawdown as Decimal percentage (negative or zero). 0 if no data.
    """
    if not returns:
        return Decimal("0")

    equity = Decimal("100")
    peak = equity
    max_dd = Decimal("0")

    for ret in returns:
        equity = equity * (Decimal("1") + Decimal(str(ret)) / Decimal("100"))
        if equity > peak:
            peak = equity
        if peak > 0:
            drawdown = (equity - peak) / peak * 100
            if drawdown < max_dd:
                max_dd = drawdown

    return Decimal(str(round(float(max_dd), 4)))


def calculate_avg_duration(trades: list[dict[str, Any]]) -> Decimal:
    """Calculate average trade duration in hours.

    Args:
        trades: List of trade dicts with opened_at and closed_at fields.

    Returns:
        Average duration in hours as Decimal. Returns 0 if no trades.
    """
    if not trades:
        return Decimal("0")

    total_hours = 0.0
    count = 0

    for trade in trades:
        opened = trade.get("opened_at")
        closed = trade.get("closed_at")
        if opened and closed:
            # Parse ISO format datetime strings
            if isinstance(opened, str):
                opened = datetime.fromisoformat(opened.replace("Z", "+00:00"))
            if isinstance(closed, str):
                closed = datetime.fromisoformat(closed.replace("Z", "+00:00"))
            duration = (closed - opened).total_seconds() / 3600
            total_hours += duration
            count += 1

    if count == 0:
        return Decimal("0")

    return Decimal(str(round(total_hours / count, 2)))


# ---------------------------------------------------------------------------
# Main metrics calculation
# ---------------------------------------------------------------------------
async def calculate_metrics(period: str = "daily") -> dict[str, Any] | None:
    """Calculate and persist performance metrics for the given period.

    Args:
        period: One of "daily", "weekly", "monthly".

    Returns:
        Calculated metrics dict, or None if no trades exist for the period.
    """
    try:
        client = get_supabase_client()

        # Determine period start
        now = datetime.now(tz=UTC)
        if period == "daily":
            period_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        elif period == "weekly":
            period_start = (now - timedelta(days=now.weekday())).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
        elif period == "monthly":
            period_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            period_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

        portfolio = get_active_portfolio(client, "id")

        if not portfolio:
            log("WARNING", AGENT_NAME, "No active portfolio found")
            return None

        portfolio_id = portfolio["id"]

        # Get closed trades for the period (ordered chronologically for deterministic drawdown)
        trades_result = (
            client.table("trades")
            .select("*")
            .eq("status", "closed")
            .gte("closed_at", period_start.isoformat())
            .order("closed_at", desc=False)
            .execute()
        )

        trades = trades_result.data if trades_result.data else []

        if not trades:
            log(
                "WARNING",
                AGENT_NAME,
                "No closed trades for period — skipping metrics",
                period=period,
                period_start=period_start.isoformat(),
            )
            return None

        # Calculate metrics
        total_trades = len(trades)
        winning_trades = sum(
            1 for t in trades if t.get("pnl") and Decimal(str(t["pnl"])) > 0
        )
        losing_trades = total_trades - winning_trades

        win_rate = calculate_win_rate(winning_trades, total_trades)

        pnl_values = [
            Decimal(str(t.get("pnl", 0))) for t in trades if t.get("pnl") is not None
        ]
        total_pnl = sum(pnl_values) if pnl_values else Decimal("0")

        # Sharpe and drawdown must use per-trade PERCENTAGE returns, not dollar
        # PnL, so a $1000 trade and a $10 trade are not treated as equal. Use
        # the stored pnl_pct when present; otherwise derive it from PnL and the
        # position notional.
        returns: list[Decimal] = []
        for t in trades:
            raw_pct = t.get("pnl_pct")
            if raw_pct is not None:
                returns.append(Decimal(str(raw_pct)))
                continue
            notional = Decimal(str(t.get("entry_price", 0) or 0)) * Decimal(
                str(t.get("quantity", 0) or 0)
            )
            raw_pnl = t.get("pnl")
            if raw_pnl is not None and notional > 0:
                returns.append((Decimal(str(raw_pnl)) / notional) * Decimal("100"))

        sharpe_ratio = calculate_sharpe_ratio(returns)
        max_drawdown = calculate_max_drawdown(returns)
        avg_duration = calculate_avg_duration(trades)

        # Persist to performance_metrics (with idempotency)
        metrics_row = {
            "portfolio_id": portfolio_id,
            "period": period,
            "period_start": period_start.isoformat(),
            "total_trades": total_trades,
            "winning_trades": winning_trades,
            "losing_trades": losing_trades,
            "win_rate": float(win_rate),
            "total_pnl": float(total_pnl),
            "sharpe_ratio": float(sharpe_ratio),
            "max_drawdown": float(max_drawdown),
            "avg_trade_duration_hours": float(avg_duration),
        }

        existing = (
            client.table("performance_metrics")
            .select("id")
            .eq("portfolio_id", portfolio_id)
            .eq("period", period)
            .eq("period_start", period_start.isoformat())
            .limit(1)
            .execute()
        )
        if existing.data:
            result = (
                client.table("performance_metrics")
                .update(metrics_row)
                .eq("id", existing.data[0]["id"])
                .execute()
            )
        else:
            result = client.table("performance_metrics").insert(metrics_row).execute()

        log(
            "INFO",
            AGENT_NAME,
            "Performance metrics calculated and persisted",
            period=period,
            total_trades=total_trades,
            win_rate=str(win_rate),
            sharpe_ratio=str(sharpe_ratio),
        )

        return result.data[0] if result.data else metrics_row

    except Exception as exc:
        log("ERROR", AGENT_NAME, "Failed to calculate metrics", error=str(exc))
        return None


# ---------------------------------------------------------------------------
# Scheduled job wrapper
# ---------------------------------------------------------------------------
async def calculate_daily_metrics() -> None:
    """Scheduled job wrapper for daily metrics calculation.

    Called by APScheduler at METRICS_SCHEDULE_HOUR.
    Wraps calculate_metrics with error handling.
    """
    log("INFO", AGENT_NAME, "Scheduled daily metrics calculation started")
    try:
        result = await calculate_metrics("daily")
        if result is None:
            log("INFO", AGENT_NAME, "Daily metrics — no trades to calculate")
        else:
            log("INFO", AGENT_NAME, "Daily metrics calculation completed")
    except Exception as exc:
        log("ERROR", AGENT_NAME, "Daily metrics calculation failed", error=str(exc))
