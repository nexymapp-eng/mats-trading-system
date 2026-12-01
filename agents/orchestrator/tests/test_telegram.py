"""Unit tests for Telegram alert polling & daily summary — Phase 7 (T040)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from agents.orchestrator.telegram_bot import daily_summary_job, poll_and_send_alerts

pytestmark = pytest.mark.asyncio

ALERT_ID_1 = str(uuid4())
ALERT_ID_2 = str(uuid4())


def _make_db(alerts=None, trades=None, portfolio=None):
    """Build a mocked Supabase client using return_value chains."""
    db = MagicMock()

    # system_alerts SELECT chain
    db.table.return_value.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value = MagicMock(
        data=alerts or []
    )
    # system_alerts UPDATE chain (marks telegram_sent=True)
    db.table.return_value.update.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[])
    )

    # trades SELECT for daily summary
    db.table.return_value.select.return_value.eq.return_value.gte.return_value.execute.return_value = MagicMock(
        data=trades or []
    )
    # trades SELECT for open count
    db.table.return_value.select.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[], count=0)
    )

    # portfolio SELECT for daily pnl — new pattern: .eq("is_active", True).execute() returns list (defect S2)
    db.table.return_value.select.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[portfolio] if portfolio else [])
    )

    return db


# ---------------------------------------------------------------------------
# T040-1: Poll alerts → 2 unsent alerts → both sent and marked True
# ---------------------------------------------------------------------------
async def test_alert_polling_sends_unsent():
    """2 unsent alerts → both delivered, both rows updated to telegram_sent=True."""
    alerts = [
        {
            "id": ALERT_ID_1,
            "severity": "critical",
            "category": "circuit_breaker",
            "title": "Alert 1",
            "message": "Something critical",
        },
        {
            "id": ALERT_ID_2,
            "severity": "warning",
            "category": "risk",
            "title": "Alert 2",
            "message": "Something warning",
        },
    ]
    db = _make_db(alerts=alerts)

    with (
        patch("agents.orchestrator.telegram_bot.get_supabase_client", return_value=db),
        patch("agents.orchestrator.telegram_bot.TelegramNotifier") as mock_cls,
    ):
        inst = mock_cls.return_value
        inst.send_message = AsyncMock(return_value=True)
        await poll_and_send_alerts()

    # send_message called twice
    assert inst.send_message.call_count == 2
    # Both alerts marked as sent — update was called on the db
    assert db.table.return_value.update.call_count == 2
    update_payload = db.table.return_value.update.call_args_list[0].args[0]
    assert update_payload["telegram_sent"] is True


# ---------------------------------------------------------------------------
# T040-2: Telegram failure → row NOT updated (retry next cycle)
# ---------------------------------------------------------------------------
async def test_alert_polling_retry_on_telegram_failure():
    """Telegram send fails → row telegram_sent stays False (not updated)."""
    alerts = [
        {
            "id": ALERT_ID_1,
            "severity": "error",
            "category": "test",
            "title": "Fail Alert",
            "message": "Will fail",
        },
    ]
    db = _make_db(alerts=alerts)

    with (
        patch("agents.orchestrator.telegram_bot.get_supabase_client", return_value=db),
        patch("agents.orchestrator.telegram_bot.TelegramNotifier") as mock_cls,
    ):
        inst = mock_cls.return_value
        inst.send_message = AsyncMock(return_value=False)  # Telegram fails
        await poll_and_send_alerts()

    inst.send_message.assert_called_once()
    # UPDATE must NOT have been called
    db.table.return_value.update.assert_not_called()


# ---------------------------------------------------------------------------
# T040-3: No unsent alerts → function exits early, no Telegram calls
# ---------------------------------------------------------------------------
async def test_alert_polling_no_alerts():
    """No unsent alerts → poll returns without sending anything."""
    db = _make_db(alerts=[])

    with (
        patch("agents.orchestrator.telegram_bot.get_supabase_client", return_value=db),
        patch("agents.orchestrator.telegram_bot.TelegramNotifier") as mock_cls,
    ):
        inst = mock_cls.return_value
        inst.send_message = AsyncMock()
        await poll_and_send_alerts()

    inst.send_message.assert_not_called()


# ---------------------------------------------------------------------------
# T040-4: Daily summary — win_rate computed correctly
# ---------------------------------------------------------------------------
async def test_daily_summary_computed_correctly():
    """3 trades (2 wins, 1 loss) → win_rate=66.7%, summary sent with correct values."""
    trades = [
        {"id": "t1", "pnl": 500.0},
        {"id": "t2", "pnl": 300.0},
        {"id": "t3", "pnl": -200.0},
    ]
    portfolio = {"daily_pnl": 600.0}
    db = _make_db(trades=trades, portfolio=portfolio)

    with (
        patch("agents.orchestrator.telegram_bot.get_supabase_client", return_value=db),
        patch("agents.orchestrator.telegram_bot.TelegramNotifier") as mock_cls,
    ):
        inst = mock_cls.return_value
        inst.send_daily_summary = AsyncMock(return_value=True)
        await daily_summary_job()

    inst.send_daily_summary.assert_called_once()
    _, kw = inst.send_daily_summary.call_args
    assert kw["total_trades"] == 3
    assert kw["daily_pnl"] == Decimal("600.0")
    assert abs(kw["win_rate"] - 66.666) < 1.0  # ≈ 66.7%


# ---------------------------------------------------------------------------
# T040-5: Daily summary — 0 trades → win_rate=0.0
# ---------------------------------------------------------------------------
async def test_daily_summary_zero_trades():
    """0 closed trades → win_rate=0.0, summary still sent."""
    portfolio = {"daily_pnl": 0.0}
    db = _make_db(trades=[], portfolio=portfolio)

    with (
        patch("agents.orchestrator.telegram_bot.get_supabase_client", return_value=db),
        patch("agents.orchestrator.telegram_bot.TelegramNotifier") as mock_cls,
    ):
        inst = mock_cls.return_value
        inst.send_daily_summary = AsyncMock(return_value=True)
        await daily_summary_job()

    _, kw = inst.send_daily_summary.call_args
    assert kw["total_trades"] == 0
    assert kw["win_rate"] == 0.0
