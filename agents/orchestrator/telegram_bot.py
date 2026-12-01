"""Telegram notification handler for the Orchestrator agent.

Implements reliable notification delivery:
- Immediate send via send_message()
- APScheduler job: poll_and_send_alerts (retries failed alerts)
- APScheduler job: daily_summary_job (daily trading digest)

Constitution Principle III: Log Everything — all Telegram outcomes logged.
Constitution Principle IV: Fail Safe — Telegram failure never crashes the app.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from telegram import Bot
from telegram.error import TelegramError

from shared.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from shared.logger import log
from shared.logger import log as db_log
from shared.portfolio import get_active_portfolio
from shared.supabase_client import get_supabase_client


def _escape_md(text: str) -> str:
    """Escape MarkdownV1 special characters in dynamic content.

    In Telegram MarkdownV1, only _ and [ need escaping inside text.
    Asterisks used for bold/italic are intentional and NOT escaped here.
    """
    return text.replace("_", r"\_").replace("[", "\\[")


class TelegramNotifier:
    """Handles all Telegram notifications for the Orchestrator.

    All methods are non-blocking and never raise exceptions.
    On Telegram API failure, log WARNING and return False.
    """

    def __init__(self) -> None:
        """Initialize the Telegram bot client."""
        self._bot: Bot | None = None
        self._chat_id: str | None = TELEGRAM_CHAT_ID

    @property
    def bot(self) -> Bot | None:
        """Lazily initialize the Bot instance."""
        if self._bot is None and TELEGRAM_BOT_TOKEN:
            self._bot = Bot(token=TELEGRAM_BOT_TOKEN)
        return self._bot

    async def send_message(self, text: str) -> bool:
        """Send a text message to the configured Telegram chat.

        Args:
            text: Message content (Markdown supported).

        Returns:
            True if message sent successfully, False otherwise.
        """
        if not self.bot or not self._chat_id:
            db_log(
                "warning",
                "orchestrator.telegram",
                "Telegram not configured (missing token or chat_id)",
            )
            return False

        try:
            await self.bot.send_message(
                chat_id=self._chat_id,
                text=text,
                parse_mode="Markdown",
            )
            db_log(
                "info", "orchestrator.telegram", "Telegram message sent successfully"
            )
            return True
        except TelegramError as e:
            db_log("warning", "orchestrator.telegram", f"Telegram API error: {e}")
            return False
        except Exception as e:
            db_log(
                "warning", "orchestrator.telegram", f"Unexpected Telegram error: {e}"
            )
            return False

    async def send_trade_opened(
        self,
        symbol: str,
        direction: str,
        entry_price: Decimal,
        position_size_usd: Decimal,
        stop_loss: Decimal,
        take_profit: Decimal | None = None,
    ) -> bool:
        """Notify that a new paper trade has been opened.

        Args:
            symbol: Trading symbol (e.g., BTCUSDT)
            direction: Trade direction (BUY or SELL)
            entry_price: Entry price
            position_size_usd: Position size in USD
            stop_loss: Stop-loss price
            take_profit: Take-profit price (optional)

        Returns:
            True if sent successfully, False otherwise.
        """
        direction_emoji = "🟢" if direction.upper() == "BUY" else "🔴"
        tp_line = f"\n🎯 Take Profit: ${take_profit:.2f}" if take_profit else ""

        message = (
            f"{direction_emoji} *Trade Opened*\n\n"
            f"📊 Symbol: `{symbol}`\n"
            f"📈 Direction: {direction.upper()}\n"
            f"💵 Entry: ${entry_price:.2f}\n"
            f"💰 Size: ${position_size_usd:.2f}\n"
            f"🛡️ Stop Loss: ${stop_loss:.2f}{tp_line}"
        )

        success = await self.send_message(message)
        if success:
            log(
                "INFO",
                "orchestrator",
                f"Trade opened notification sent: {symbol} {direction}",
                symbol=symbol,
                direction=direction,
                entry_price=str(entry_price),
            )
        return success

    async def send_trade_closed(
        self,
        symbol: str,
        exit_price: Decimal,
        pnl: Decimal,
        pnl_pct: Decimal,
        trigger: str,
    ) -> bool:
        """Notify that a trade has been closed.

        Args:
            symbol: Trading symbol
            exit_price: Exit price
            pnl: Profit/loss in USD (negative for loss)
            pnl_pct: Profit/loss as percentage
            trigger: Close reason (stop_loss, full_tp, trailing, manual_close, etc.)

        Returns:
            True if sent successfully, False otherwise.
        """
        is_loss = pnl < 0
        pnl_emoji = "🔴" if is_loss else "🟢"
        trigger_emoji = "🛡️ SL" if trigger == "stop_loss" else "🎯 TP"

        message = (
            f"{pnl_emoji} *Trade Closed ({trigger_emoji})*\n\n"
            f"📊 Symbol: `{symbol}`\n"
            f"💵 Exit: ${exit_price:.2f}\n"
            f"{'📉' if is_loss else '📈'} P&L: ${pnl:.2f} ({pnl_pct:+.2f}%)"
        )

        success = await self.send_message(message)
        if success:
            log(
                "INFO",
                "orchestrator",
                f"Trade closed notification sent: {symbol} {trigger}",
                symbol=symbol,
                exit_price=str(exit_price),
                pnl=str(pnl),
                trigger=trigger,
            )
        return success

    async def send_circuit_breaker_triggered(self, daily_pnl: Decimal) -> bool:
        """Notify that the circuit breaker has been triggered.

        Args:
            daily_pnl: Current daily P&L (negative, triggering the breaker)

        Returns:
            True if sent successfully, False otherwise.
        """
        message = (
            f"🚨 *CIRCUIT BREAKER TRIGGERED*\n\n"
            f"📉 Daily Loss: ${daily_pnl:.2f}\n"
            f"⏸️ All trading halted until midnight UTC\n"
            f"🔄 Auto-reset scheduled at 00:00 UTC"
        )

        return await self.send_message(message)

    async def send_circuit_breaker_reset(self, previous_pnl: Decimal) -> bool:
        """Notify that the circuit breaker has been reset.

        Args:
            previous_pnl: Previous day's P&L (negative)

        Returns:
            True if sent successfully, False otherwise.
        """
        message = (
            f"🔄 *Circuit Breaker Reset*\n\n"
            f"📊 Previous day loss: ${previous_pnl:.2f}\n"
            f"✅ Trading resumed\n"
            f"🕐 Daily P&L reset to $0.00"
        )

        return await self.send_message(message)

    async def send_agent_down(self, agent_name: str, port: int) -> bool:
        """Notify that an agent is unreachable.

        Args:
            agent_name: Name of the down agent
            port: Agent's port number

        Returns:
            True if sent successfully, False otherwise.
        """
        message = (
            f"⚠️ *Agent Down*\n\n"
            f"📛 Agent: `{agent_name}`\n"
            f"🔌 Port: {port}\n"
            f"🚫 Trades involving this agent are blocked"
        )

        return await self.send_message(message)

    async def send_daily_summary(
        self,
        total_trades: int,
        daily_pnl: Decimal,
        win_rate: float,
        open_positions_count: int,
    ) -> bool:
        """Send the daily trading summary.

        Args:
            total_trades: Number of trades today
            daily_pnl: Today's profit/loss
            win_rate: Win rate percentage (0-100)
            open_positions_count: Number of currently open positions

        Returns:
            True if sent successfully, False otherwise.
        """
        pnl_emoji = "📈" if daily_pnl >= 0 else "📉"

        message = (
            f"📊 *Daily Trading Summary*\n\n"
            f"🔄 Total Trades: {total_trades}\n"
            f"{pnl_emoji} Daily P&L: ${daily_pnl:.2f}\n"
            f"🏆 Win Rate: {win_rate:.1f}%\n"
            f"💼 Open Positions: {open_positions_count}"
        )

        return await self.send_message(message)


# ---------------------------------------------------------------------------
# APScheduler Job Functions
# ---------------------------------------------------------------------------


async def poll_and_send_alerts() -> None:
    """APScheduler job: Poll unsent system_alerts and deliver via Telegram.

    Runs every 60 seconds. Queries up to 10 unsent alerts per cycle.
    On Telegram failure, leaves telegram_sent=false for retry next cycle.

    Implements T037.
    """
    try:
        client = get_supabase_client()

        # Query unsent alerts, ordered by creation time
        result = (
            client.table("system_alerts")
            .select("*")
            .eq("telegram_sent", False)
            .order("created_at", desc=False)
            .limit(10)
            .execute()
        )

        alerts = result.data or []
        if not alerts:
            db_log("debug", "orchestrator.telegram", "No unsent alerts to deliver")
            return

        log(
            "INFO",
            "orchestrator",
            f"Polling {len(alerts)} unsent alerts",
            alert_count=len(alerts),
        )

        notifier = TelegramNotifier()
        sent_count = 0

        for alert in alerts:
            alert_id = alert["id"]
            severity = alert["severity"]
            title = alert["title"]
            message_text = alert.get("message", "")

            # Compose notification
            # The info emoji is an intentional Telegram icon for info severity.
            severity_emoji = {
                "critical": "🚨",
                "error": "❌",
                "warning": "⚠️",
                "info": "ℹ️",  # noqa: RUF001
            }
            emoji = severity_emoji.get(severity, "📢")

            safe_title = _escape_md(title)
            safe_message = _escape_md(message_text)
            notification = f"{emoji} *{safe_title}*\n\n{safe_message}"

            success = await notifier.send_message(notification)

            if success:
                # Mark as sent
                (
                    client.table("system_alerts")
                    .update({"telegram_sent": True})
                    .eq("id", alert_id)
                    .execute()
                )
                sent_count += 1
                db_log(
                    "info",
                    "orchestrator.telegram",
                    f"Alert {alert_id} delivered and marked sent",
                )
            else:
                db_log(
                    "warning",
                    "orchestrator.telegram",
                    f"Failed to deliver alert {alert_id}, will retry next cycle",
                )

        log(
            "INFO",
            "orchestrator",
            f"Alert polling cycle complete: {sent_count}/{len(alerts)} delivered",
            sent_count=sent_count,
            total_alerts=len(alerts),
        )

    except Exception as e:
        db_log("error", "orchestrator.telegram", f"Error in poll_and_send_alerts: {e}")
        log(
            "ERROR",
            "orchestrator",
            f"Alert polling failed: {e}",
            error=str(e),
        )


async def daily_summary_job() -> None:
    """APScheduler job: Send daily trading summary via Telegram.

    Runs at 21:00 UTC. Aggregates today's trading performance.

    Implements T038.
    """
    try:
        client = get_supabase_client()

        # Get today's date in UTC (midnight to now)
        today_start = datetime.now(UTC).replace(
            hour=0, minute=0, second=0, microsecond=0
        )

        # Query closed trades from today
        result = (
            client.table("trades")
            .select("*")
            .eq("status", "closed")
            .gte("closed_at", today_start.isoformat())
            .execute()
        )

        trades = result.data or []
        total_trades = len(trades)

        # Calculate win rate (safe against SQL NULL in pnl)
        winning_trades = sum(1 for t in trades if float(t.get("pnl") or 0) > 0)
        win_rate = (winning_trades / total_trades * 100) if total_trades > 0 else 0.0

        # Get portfolio daily_pnl
        portfolio = get_active_portfolio(client, "*")

        daily_pnl = (
            Decimal(str(portfolio.get("daily_pnl", 0))) if portfolio else Decimal("0")
        )

        # Count open positions
        open_result = (
            client.table("trades")
            .select("id", count="exact")
            .eq("status", "open")
            .execute()
        )
        open_positions_count = open_result.count or 0

        # Send summary
        notifier = TelegramNotifier()
        success = await notifier.send_daily_summary(
            total_trades=total_trades,
            daily_pnl=daily_pnl,
            win_rate=win_rate,
            open_positions_count=open_positions_count,
        )

        log(
            "INFO",
            "orchestrator",
            f"Daily summary sent: {total_trades} trades, ${daily_pnl} P&L, {win_rate:.1f}% win rate",
            total_trades=total_trades,
            daily_pnl=str(daily_pnl),
            win_rate=win_rate,
            telegram_sent=success,
        )

    except Exception as e:
        db_log("error", "orchestrator.telegram", f"Error in daily_summary_job: {e}")
        log(
            "ERROR",
            "orchestrator",
            f"Daily summary job failed: {e}",
            error=str(e),
        )
