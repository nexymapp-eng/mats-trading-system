"""MATS auto-monitor.

Runs continuously, checks local agent health plus portfolio state every
5 minutes, and sends consolidated Telegram alerts.

Run with:
    python scripts/monitor.py
"""

from __future__ import annotations

import asyncio
import html
import sys
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.config import (  # noqa: E402 — after sys.path bootstrap
    AGENT_HOST,
    BROKER_PORT,
    MONITORING_PORT,
    NEWS_PORT,
    ORCHESTRATOR_PORT,
    RISK_PORT,
    SHARIAH_PORT,
    TECHNICAL_PORT,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
)
from shared.supabase_client import get_supabase_client  # noqa: E402

CHECK_INTERVAL_SECONDS = 300
BALANCE_ALERT_THRESHOLD = 98_000.0
RESTART_DELAY_SECONDS = 30

# Log file for Telegram delivery failures (never re-sent via Telegram)
FAILURE_LOG_PATH = Path(__file__).resolve().parent / "monitor_failures.log"

AGENT_PORTS: dict[str, int] = {
    "orchestrator": ORCHESTRATOR_PORT,
    "shariah_compliance": SHARIAH_PORT,
    "technical_analysis": TECHNICAL_PORT,
    "news_sentiment": NEWS_PORT,
    "monitoring": MONITORING_PORT,
    "risk_management": RISK_PORT,
    "broker_execution": BROKER_PORT,
}

AGENT_LABELS: dict[str, str] = {
    "orchestrator": "orchestrator",
    "shariah_compliance": "shariah",
    "technical_analysis": "technical",
    "news_sentiment": "news",
    "monitoring": "monitoring",
    "risk_management": "risk",
    "broker_execution": "broker",
}

SUPABASE = get_supabase_client()


def _to_float(value: Any, default: float = 0.0) -> float:
    """Convert a Supabase value to float without raising."""
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _escape(value: Any) -> str:
    """Escape dynamic text for Telegram HTML mode."""
    return html.escape(str(value), quote=False)


def _truncate(value: Any, limit: int = 120) -> str:
    """Trim long alert text to keep Telegram messages compact."""
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return f"{text[: limit - 3].rstrip()}..."


def _log_failure(error_msg: str) -> None:
    """Log a Telegram delivery failure to a local file (never via Telegram).

    This prevents the recursive crash where a Telegram error triggers
    another Telegram send which also fails.
    """
    try:
        timestamp = datetime.now(tz=UTC).isoformat()
        with open(FAILURE_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"[{timestamp}] {error_msg}\n")
    except Exception:
        # Last resort — print to stderr
        print(
            f"[FAILURE LOG ERROR] Could not write to {FAILURE_LOG_PATH}",
            file=sys.stderr,
        )


async def send_telegram(message: str) -> bool:
    """Send a Telegram message; return True ONLY on confirmed delivery.

    On failure, logs to monitor_failures.log instead of re-sending
    via Telegram (which would cause recursive ConnectTimeout crashes).
    Returns False when the chat is not configured or delivery fails so
    callers never treat a failed notification as delivered (defect F11-3).
    """
    if not TELEGRAM_CHAT_ID:
        print("Telegram skipped: TELEGRAM_CHAT_ID is not set.")
        return False

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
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
    except httpx.ConnectTimeout:
        _log_failure("ConnectTimeout: Telegram API unreachable (connection timed out)")
        return False
    except httpx.ReadTimeout:
        _log_failure("ReadTimeout: Telegram API did not respond in time")
        return False
    except httpx.ConnectError as e:
        _log_failure(f"ConnectError: Cannot connect to Telegram API — {e}")
        return False
    except Exception as e:
        _log_failure(f"Unexpected Telegram error: {type(e).__name__}: {e}")
        return False
    return True


async def _check_agent(name: str, port: int) -> str | None:
    """Return agent name when unhealthy, otherwise None."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"http://{AGENT_HOST}:{port}/health")
        if response.status_code == 200:
            return None
    except Exception:
        return name
    return name


async def check_agents() -> list[str]:
    """Return a sorted list of unhealthy agents."""
    tasks = [_check_agent(name, port) for name, port in AGENT_PORTS.items()]
    results = await asyncio.gather(*tasks)
    unhealthy = [name for name in results if name is not None]
    return sorted(unhealthy)


async def check_portfolio() -> dict[str, Any]:
    """Return the default portfolio row, or an empty dict."""
    result = (
        SUPABASE.table("portfolio")
        .select("current_balance,daily_pnl,total_pnl,is_trading_halted")
        .eq("name", "default")
        .limit(1)
        .execute()
    )
    if result.data:
        return result.data[0]
    return {}


async def check_open_trades() -> list[dict[str, Any]]:
    """Return currently open trades."""
    result = (
        SUPABASE.table("trades")
        .select("id,symbol,entry_price,stop_loss,take_profit,decision_score,opened_at")
        .eq("status", "open")
        .execute()
    )
    return list(result.data or [])


async def check_recent_closes(since: datetime) -> list[dict[str, Any]]:
    """Return trades closed since the provided UTC timestamp."""
    result = (
        SUPABASE.table("trades")
        .select("id,symbol,pnl,pnl_pct,close_reason,exit_price,closed_at")
        .eq("status", "closed")
        .gte("closed_at", since.isoformat())
        .order("closed_at")
        .execute()
    )
    return list(result.data or [])


async def check_critical_alerts() -> list[dict[str, Any]]:
    """Return the most recent unread critical or error alerts."""
    result = (
        SUPABASE.table("system_alerts")
        .select("id,severity,title,message")
        .in_("severity", ["critical", "error"])
        .eq("is_read", False)
        .order("created_at", desc=True)
        .limit(5)
        .execute()
    )
    return list(result.data or [])


def _build_opening_state(
    open_trades: list[dict[str, Any]],
    portfolio: dict[str, Any],
) -> dict[str, Any]:
    """Create the initial monitor state."""
    balance = _to_float(portfolio.get("current_balance"))
    return {
        "num_trades": len(open_trades),
        "balance": balance,
        "halted": bool(portfolio.get("is_trading_halted", False)),
        "low_balance": balance < BALANCE_ALERT_THRESHOLD,
        "unhealthy_agents": tuple(),
        "last_checked_at": datetime.now(tz=UTC)
        - timedelta(seconds=CHECK_INTERVAL_SECONDS),
        "seen_closed_trade_ids": set(),
    }


async def run_checks(prev_state: dict[str, Any]) -> dict[str, Any]:
    """Run monitor checks and send Telegram alerts when state changes."""
    started_at = datetime.now(tz=UTC)
    alert_lines: list[str] = []

    unhealthy = await check_agents()
    previous_unhealthy = set(prev_state.get("unhealthy_agents", ()))
    current_unhealthy = set(unhealthy)

    if current_unhealthy and current_unhealthy != previous_unhealthy:
        labels = [AGENT_LABELS.get(name, name) for name in unhealthy]
        alert_lines.append(f"AGENTS DOWN: {', '.join(labels)}")
    elif previous_unhealthy and not current_unhealthy:
        alert_lines.append(
            "AGENTS RECOVERED: all monitored services are healthy again."
        )

    portfolio = await check_portfolio()
    balance = _to_float(portfolio.get("current_balance"))
    daily_pnl = _to_float(portfolio.get("daily_pnl"))
    halted = bool(portfolio.get("is_trading_halted", False))
    low_balance = balance < BALANCE_ALERT_THRESHOLD

    if halted and not prev_state.get("halted", False):
        alert_lines.append(f"CIRCUIT BREAKER ACTIVE\nDaily PnL: ${daily_pnl:+,.2f}")
    elif prev_state.get("halted", False) and not halted:
        alert_lines.append("CIRCUIT BREAKER CLEARED")

    if low_balance and not prev_state.get("low_balance", False):
        alert_lines.append(f"BALANCE LOW: ${balance:,.2f}")
    elif prev_state.get("low_balance", False) and not low_balance:
        alert_lines.append(f"BALANCE RECOVERED: ${balance:,.2f}")

    open_trades = await check_open_trades()
    num_trades = len(open_trades)
    previous_num_trades = int(prev_state.get("num_trades", num_trades))

    recent_closes = await check_recent_closes(prev_state["last_checked_at"])
    seen_closed_trade_ids = set(prev_state.get("seen_closed_trade_ids", set()))
    new_recent_closes = [
        trade
        for trade in recent_closes
        if trade.get("id") and trade["id"] not in seen_closed_trade_ids
    ]

    if num_trades < previous_num_trades and not new_recent_closes:
        closed_count = previous_num_trades - num_trades
        alert_lines.append(f"POSITIONS CLOSED: {closed_count}")

    for trade in new_recent_closes:
        pnl = _to_float(trade.get("pnl"))
        pnl_pct = _to_float(trade.get("pnl_pct"))
        symbol = _escape(trade.get("symbol", "?"))
        reason = _escape(trade.get("close_reason", "unknown"))
        outcome = "WIN" if pnl > 0 else "LOSS"
        alert_lines.append(
            f"{outcome}: {symbol}\n"
            f"PnL: ${pnl:+,.2f} ({pnl_pct:+.1f}%)\n"
            f"Reason: {reason}"
        )

    critical_alerts = await check_critical_alerts()
    for alert in critical_alerts:
        severity = _escape(str(alert.get("severity", "error")).upper())
        title = _escape(alert.get("title", "System alert"))
        message = _escape(_truncate(alert.get("message", "")))
        alert_lines.append(f"{severity}: {title}\n{message}")

    local_time = started_at.astimezone().strftime("%H:%M:%S")
    if alert_lines:
        message = f"<b>MATS Alert - {local_time}</b>\n\n" + "\n\n".join(alert_lines)
        delivered = await send_telegram(message)
        summaries = " | ".join(line.splitlines()[0] for line in alert_lines)
        if delivered:
            # F11-3: critical alerts are marked read ONLY after confirmed
            # Telegram delivery. On failure they stay unread and are retried
            # on the next cycle instead of being silently lost.
            for alert in critical_alerts:
                if alert.get("id"):
                    (
                        SUPABASE.table("system_alerts")
                        .update({"is_read": True})
                        .eq("id", alert["id"])
                        .execute()
                    )
            print(f"[{local_time}] Sent {len(alert_lines)} alert(s): {summaries}")
        else:
            print(
                f"[{local_time}] Telegram delivery FAILED — "
                f"{len(critical_alerts)} critical alert(s) remain unread "
                "and will be retried next cycle."
            )
    else:
        print(
            f"[{local_time}] OK - "
            f"{num_trades} open trade(s), "
            f"balance ${balance:,.2f}, "
            f"daily PnL ${daily_pnl:+,.2f}"
        )

    updated_seen_ids = {
        trade["id"] for trade in new_recent_closes if trade.get("id") is not None
    }

    return {
        "num_trades": num_trades,
        "balance": balance,
        "halted": halted,
        "low_balance": low_balance,
        "unhealthy_agents": tuple(unhealthy),
        "last_checked_at": started_at,
        "seen_closed_trade_ids": updated_seen_ids,
    }


async def main() -> None:
    """Start the monitor loop with crash-proof restart logic."""
    while True:
        try:
            print("MATS monitor started. Press Ctrl+C to stop.")
            print(f"Checking every {CHECK_INTERVAL_SECONDS} seconds...")

            # Reconnection: re-initialize state each restart
            try:
                open_trades = await check_open_trades()
                portfolio = await check_portfolio()
            except Exception as init_err:
                _log_failure(
                    f"Initialization failed (will retry in {RESTART_DELAY_SECONDS}s): {init_err}"
                )
                print(
                    f"Initialization failed: {init_err} — retrying in {RESTART_DELAY_SECONDS}s"
                )
                await asyncio.sleep(RESTART_DELAY_SECONDS)
                continue

            prev_state = _build_opening_state(open_trades, portfolio)

            await send_telegram(
                "<b>MATS Monitor Started</b>\n"
                f"Watching {len(open_trades)} open position(s).\n"
                "Alerts will be sent for local agent, trade, and portfolio issues."
            )

            while True:
                try:
                    prev_state = await run_checks(prev_state)
                except Exception as exc:
                    # Log the error to file — DO NOT send via Telegram
                    # (that would cause recursive ConnectTimeout crashes)
                    error_msg = f"Monitor check failed: {type(exc).__name__}: {exc}"
                    _log_failure(error_msg)
                    print(error_msg)

                await asyncio.sleep(CHECK_INTERVAL_SECONDS)

        except KeyboardInterrupt:
            print("\nMonitor stopped by user.")
            break
        except Exception as fatal_exc:
            # Outer crash guard — log to file, never Telegram
            error_detail = (
                f"FATAL monitor crash: {type(fatal_exc).__name__}: {fatal_exc}\n"
                f"{traceback.format_exc()}"
            )
            _log_failure(error_detail)
            print(f"{error_detail}\nRestarting in {RESTART_DELAY_SECONDS}s...")
            await asyncio.sleep(RESTART_DELAY_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
