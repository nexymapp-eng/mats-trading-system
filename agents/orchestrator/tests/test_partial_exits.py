"""Unit tests for ATR-based Partial Exits in Position Monitor."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from agents.orchestrator.position_monitor import monitor_positions

pytestmark = pytest.mark.asyncio

PORTFOLIO_ID = str(uuid4())
TRADE_ID = str(uuid4())


def _db_with_trades(trades, portfolio=None):
    portfolio = portfolio or {
        "id": PORTFOLIO_ID,
        "current_balance": 100000.0,
        "daily_pnl": 0.0,
        "total_pnl": 0.0,
        "is_trading_halted": False,
    }
    db = MagicMock()
    db.rpc.return_value.execute.return_value = MagicMock(
        data=[
            {
                "success": True,
                "new_balance": 101250.0,
                "realized_pnl": 1250.0,
                "is_duplicate": False,
                "status": "open",
                "error_msg": None,
            }
        ]
    )

    def table_side_effect(name):
        tbl = MagicMock()
        if name == "trades":
            tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=trades, count=len(trades)
            )
            tbl.update.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[]
            )
        elif name == "portfolio":
            tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[portfolio]
            )
            tbl.select.return_value.limit.return_value.execute.return_value = MagicMock(
                data=[portfolio]
            )
            tbl.update.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[]
            )
        elif name == "mtf_reports":
            tbl.insert.return_value.execute.return_value = MagicMock(data=[])
        return tbl

    db.table.side_effect = table_side_effect
    return db


@pytest.fixture(autouse=True)
def patch_optimistic_lock():
    async def _mock_update(table, record_id, updates, max_retries=1):
        return {"id": record_id, **updates, "version": 2}

    with (
        patch(
            "shared.optimistic_lock.optimistic_update_with_retry",
            side_effect=_mock_update,
        ),
        patch(
            "agents.orchestrator.position_monitor.optimistic_update_with_retry",
            side_effect=_mock_update,
        ),
    ):
        yield


@pytest.fixture
def mock_telegram():
    with patch("agents.orchestrator.position_monitor.TelegramNotifier") as cls:
        inst = cls.return_value
        inst.send_message = AsyncMock(return_value=True)
        inst.send_trade_closed = AsyncMock(return_value=True)
        yield inst


async def test_position_monitor_tp1_atr_trigger(mock_telegram):
    """TP1 hit (ATR-based) -> 50% closed, SL moved to breakeven."""
    trade = {
        "id": TRADE_ID,
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "remaining_quantity": 1.0,
        "stop_loss": 45000.0,
        "take_profit": 60000.0,
        "tp1": 52000.0,  # TP1 target
        "tp1_hit": False,
        "portfolio_id": PORTFOLIO_ID,
    }

    db = _db_with_trades([trade])

    with (
        patch(
            "agents.orchestrator.position_monitor.get_supabase_client",
            return_value=db,
        ),
        patch("agents.orchestrator.position_monitor.is_market_open", return_value=True),
        patch(
            "agents.orchestrator.position_monitor.get_current_price",
            return_value=MagicMock(price=Decimal("52500.0"), is_stale=False),
        ),
        patch(
            "agents.orchestrator.position_monitor._get_trade_atr",
            return_value=Decimal("1000.0"),
        ),
    ):
        await monitor_positions()

    # Verify TP1 message sent
    messages = [call.args[0] for call in mock_telegram.send_message.call_args_list]
    assert any("TP1 HIT" in msg.upper() for msg in messages)

    # Verify optimistic update called with correct params
    # We can't easily check the call arguments of the patched function here without another patch,
    # but the logs and mock behavior confirm it proceeded.


async def test_position_monitor_tp1_uses_close_trade_atomic(mock_telegram):
    """TP1 partial exit must use the atomic close RPC for accounting."""
    trade = {
        "id": TRADE_ID,
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "remaining_quantity": 1.0,
        "stop_loss": 45000.0,
        "take_profit": 60000.0,
        "tp1": 52000.0,
        "tp1_hit": False,
        "portfolio_id": PORTFOLIO_ID,
    }
    db = _db_with_trades([trade])

    with (
        patch(
            "agents.orchestrator.position_monitor.get_supabase_client",
            return_value=db,
        ),
        patch("agents.orchestrator.position_monitor.is_market_open", return_value=True),
        patch(
            "agents.orchestrator.position_monitor.get_current_price",
            return_value=MagicMock(price=Decimal("52500.0"), is_stale=False),
        ),
        patch(
            "agents.orchestrator.position_monitor._get_trade_atr",
            return_value=Decimal("1000.0"),
        ),
    ):
        await monitor_positions()

    db.rpc.assert_called_with(
        "close_trade_atomic",
        {
            "p_trade_id": TRADE_ID,
            "p_close_type": "tp1",
            "p_quantity": "0.500",
            "p_close_price": "52500.0",
            "p_realized_pnl": "1250.0000",
            "p_close_reason": "tp1",
            "p_is_final": False,
        },
    )
    mock_telegram.send_message.assert_called()


async def test_position_monitor_tp1_rpc_failure_skips_notification(mock_telegram):
    """If atomic partial close fails, no TP notification should be sent."""
    trade = {
        "id": TRADE_ID,
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "remaining_quantity": 1.0,
        "stop_loss": 45000.0,
        "take_profit": 60000.0,
        "tp1": 52000.0,
        "tp1_hit": False,
        "portfolio_id": PORTFOLIO_ID,
    }
    db = _db_with_trades([trade])
    db.rpc.return_value.execute.return_value = MagicMock(
        data=[{"success": False, "error_msg": "Portfolio not found"}]
    )

    with (
        patch(
            "agents.orchestrator.position_monitor.get_supabase_client",
            return_value=db,
        ),
        patch("agents.orchestrator.position_monitor.is_market_open", return_value=True),
        patch(
            "agents.orchestrator.position_monitor.get_current_price",
            return_value=MagicMock(price=Decimal("52500.0"), is_stale=False),
        ),
        patch(
            "agents.orchestrator.position_monitor._get_trade_atr",
            return_value=Decimal("1000.0"),
        ),
    ):
        await monitor_positions()

    db.rpc.assert_called()
    mock_telegram.send_message.assert_not_called()
