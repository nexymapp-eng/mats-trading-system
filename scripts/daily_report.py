"""MATS daily report.

Builds a once-per-day performance summary and sends it to Telegram.
Designed to run locally on Windows or through Task Scheduler.

Run with:
    python scripts/daily_report.py
"""

from __future__ import annotations

import asyncio
import html
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.config import (  # noqa: E402 â€” after sys.path bootstrap
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
)
from shared.supabase_client import get_supabase_client  # noqa: E402

# Lazy client init (SM10 cleanup): the old module-level
# `SUPABASE = get_supabase_client()` connected at import time, which made
# the module unimportable without live credentials and blocked unit tests.
_SUPABASE: Any = None


def _get_supabase() -> Any:
    """Return the process-wide Supabase client, creating it on first use."""
    global _SUPABASE
    if _SUPABASE is None:
        _SUPABASE = get_supabase_client()
    return _SUPABASE


def _to_float(value: Any, default: float = 0.0) -> float:
    """Convert Supabase values to float without raising."""
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _escape(value: Any) -> str:
    """Escape dynamic text for Telegram HTML mode."""
    return html.escape(str(value), quote=False)


async def send_telegram(message: str) -> None:
    """Send a Telegram message if chat configuration is available."""
    if not TELEGRAM_CHAT_ID:
        print("Telegram skipped: TELEGRAM_CHAT_ID is not set.")
        return

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            url,
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": message,
                "parse_mode": "HTML",
            },
        )
        response.raise_for_status()


def get_report_window() -> tuple[datetime, datetime]:
    """Return the previous UTC day as the reporting window."""
    today_start = datetime.now(tz=UTC).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    yesterday_start = today_start - timedelta(days=1)
    return yesterday_start, today_start


# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# SM10: stats classification
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# close_reason values actually written by the system (verified against
# position_monitor.py, smart_exit.py, workflow.py, and the manual close
# endpoints in orchestrator/main.py):
#   "stop_loss", "trailing", "full_tp", "tp3_full_exit", "smart_exit",
#   "broker_submit_failed", and free-form reasons from manual closes.
# The old buckets referenced "take_profit" (never written) and ignored
# smart_exit / manual / broker_submit_failed closures entirely.
STOP_LOSS_CLOSE_REASONS: frozenset[str] = frozenset({"stop_loss", "trailing"})
TAKE_PROFIT_CLOSE_REASONS: frozenset[str] = frozenset({"full_tp", "tp3_full_exit"})
SMART_EXIT_CLOSE_REASONS: frozenset[str] = frozenset({"smart_exit"})


def classify_trade_pnl(pnl: float) -> str:
    """Classify a trade outcome: "WIN", "LOSS", or "BE" (breakeven).

    SM10: a zero-PnL trade is breakeven â€” the old code folded it into the
    loser bucket, inflating losses and deflating the avg-loss figure.
    """
    if pnl > 0:
        return "WIN"
    if pnl < 0:
        return "LOSS"
    return "BE"


def split_outcomes(
    trades: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Split closed trades into (winners, losers, breakeven)."""
    winners: list[dict[str, Any]] = []
    losers: list[dict[str, Any]] = []
    breakeven: list[dict[str, Any]] = []
    for trade in trades:
        outcome = classify_trade_pnl(_to_float(trade.get("pnl")))
        if outcome == "WIN":
            winners.append(trade)
        elif outcome == "LOSS":
            losers.append(trade)
        else:
            breakeven.append(trade)
    return winners, losers, breakeven


def count_close_reason_buckets(trades: list[dict[str, Any]]) -> dict[str, int]:
    """Count closures per bucket, matching the close_reason values actually written.

    Anything outside the known buckets (manual closes, broker_submit_failed,
    free-form reasons) is reported under "other" instead of being dropped.
    """
    buckets = {"stop_loss": 0, "take_profit": 0, "smart_exit": 0, "other": 0}
    for trade in trades:
        reason = trade.get("close_reason")
        if reason in STOP_LOSS_CLOSE_REASONS:
            buckets["stop_loss"] += 1
        elif reason in TAKE_PROFIT_CLOSE_REASONS:
            buckets["take_profit"] += 1
        elif reason in SMART_EXIT_CLOSE_REASONS:
            buckets["smart_exit"] += 1
        else:
            buckets["other"] += 1
    return buckets


async def fetch_closed_trades(
    window_start: datetime,
    window_end: datetime,
) -> list[dict[str, Any]]:
    """Return trades closed during the reporting window."""
    result = (
        _get_supabase()
        .table("trades")
        .select("symbol,pnl,pnl_pct,close_reason,decision_score,entry_price,exit_price")
        .eq("status", "closed")
        .gte("closed_at", window_start.isoformat())
        .lt("closed_at", window_end.isoformat())
        .execute()
    )
    return list(result.data or [])


async def fetch_portfolio_snapshot() -> dict[str, Any]:
    """Return the default portfolio row."""
    result = (
        _get_supabase()
        .table("portfolio")
        .select("current_balance,total_pnl,daily_pnl")
        .eq("name", "default")
        .limit(1)
        .execute()
    )
    if result.data:
        return result.data[0]
    return {}


async def fetch_open_trades() -> list[dict[str, Any]]:
    """Return open positions."""
    result = (
        _get_supabase()
        .table("trades")
        .select("symbol,decision_score")
        .eq("status", "open")
        .execute()
    )
    return list(result.data or [])


async def generate_report() -> None:
    """Build and send the daily report."""
    window_start, window_end = get_report_window()
    trades = await fetch_closed_trades(window_start, window_end)

    # SM10: breakeven (pnl == 0) is its own outcome â€” not a loser.
    winners, losers, breakeven = split_outcomes(trades)
    total_pnl = sum(_to_float(trade.get("pnl")) for trade in trades)

    win_rate = (len(winners) / len(trades) * 100) if trades else 0.0
    avg_win = (
        sum(_to_float(trade.get("pnl")) for trade in winners) / len(winners)
        if winners
        else 0.0
    )
    avg_loss = (
        sum(_to_float(trade.get("pnl")) for trade in losers) / len(losers)
        if losers
        else 0.0
    )

    # SM10: buckets match the close_reason values actually written by the
    # system; anything else (manual / broker_submit_failed / free-form)
    # surfaces under "other" instead of silently disappearing.
    close_buckets = count_close_reason_buckets(trades)

    portfolio = await fetch_portfolio_snapshot()
    open_trades = await fetch_open_trades()

    report_date = window_start.strftime("%B %d, %Y")
    outcome_summary = f"{len(winners)}W / {len(losers)}L"
    if breakeven:
        outcome_summary += f" / {len(breakeven)}BE"
    report = (
        f"<b>MATS Daily Report - {report_date}</b>\n\n"
        "<b>Current Portfolio Snapshot</b>\n"
        f"Balance: ${_to_float(portfolio.get('current_balance')):,.2f}\n"
        f"Daily PnL: ${_to_float(portfolio.get('daily_pnl')):+,.2f}\n"
        f"Total PnL: ${_to_float(portfolio.get('total_pnl')):+,.2f}\n\n"
        f"<b>Closed Trades ({len(trades)})</b>\n"
        f"Window PnL: ${total_pnl:+,.2f}\n"
        f"Win Rate: {win_rate:.0f}% ({outcome_summary})\n"
        f"Avg Winner: ${avg_win:+,.2f}\n"
        f"Avg Loser: ${avg_loss:+,.2f}\n"
        f"Closed by SL: {close_buckets['stop_loss']} | "
        f"by TP: {close_buckets['take_profit']} | "
        f"smart-exit: {close_buckets['smart_exit']} | "
        f"other: {close_buckets['other']}"
    )

    if trades:
        report += "\n\n<b>Trade Details</b>"
        for trade in sorted(
            trades, key=lambda item: _to_float(item.get("pnl")), reverse=True
        ):
            pnl = _to_float(trade.get("pnl"))
            symbol = _escape(trade.get("symbol", "?"))
            reason = _escape(trade.get("close_reason", "unknown"))
            label = classify_trade_pnl(pnl)
            report += f"\n{label} {symbol}: ${pnl:+,.2f} ({reason})"

    if open_trades:
        symbols = ", ".join(_escape(trade.get("symbol", "?")) for trade in open_trades)
        report += f"\n\n<b>Open Positions ({len(open_trades)})</b>\n{symbols}"

    report += "\n\n<i>MATS Auto-Report</i>"

    await send_telegram(report)
    print("Daily report sent.")
    print(report)


if __name__ == "__main__":
    asyncio.run(generate_report())
