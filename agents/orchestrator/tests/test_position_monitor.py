"""Unit tests for Position Monitor — Phase 5 (T031)."""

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
    """Return a MagicMock Supabase client that handles all query patterns."""
    portfolio = portfolio or {
        "id": PORTFOLIO_ID,
        "current_balance": 100000.0,
        "daily_pnl": 0.0,
        "total_pnl": 0.0,
        "is_trading_halted": False,
    }

    db = MagicMock()
    # Default close_trade_atomic response — used by both partial (tp1/tp2)
    # and final (stop_loss/trailing/full_tp) closes.
    db.rpc.return_value.execute.return_value = MagicMock(
        data=[
            {
                "success": True,
                "new_balance": 100000.0,
                "realized_pnl": 0.0,
                "is_duplicate": False,
                "status": "closed",
                "error_msg": None,
            }
        ]
    )

    def table_side_effect(name):
        tbl = MagicMock()

        # ---- trades ----
        if name == "trades":
            # SELECT * WHERE status=open
            tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=trades, count=len(trades)
            )
            # UPDATE ... eq ... execute
            tbl.update.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[]
            )

        # ---- portfolio ----
        elif name == "portfolio":
            # SELECT ... eq(id).execute  (used inside close logic)
            tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[portfolio]
            )
            # SELECT ... limit(1).execute  (used in _update_total_equity)
            tbl.select.return_value.limit.return_value.execute.return_value = MagicMock(
                data=[portfolio]
            )
            tbl.update.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[]
            )
            tbl.update.return_value.limit.return_value.execute.return_value = MagicMock(
                data=[]
            )

        return tbl

    db.table.side_effect = table_side_effect
    return db


@pytest.fixture(autouse=True)
def patch_optimistic_lock():
    """Make optimistic_update_with_retry transparent for these tests."""

    async def _mock_update(table, record_id, updates, max_retries=1):
        return {"id": record_id, **updates, "version": 2}

    with patch(
        "agents.orchestrator.position_monitor.optimistic_update_with_retry",
        side_effect=_mock_update,
    ):
        yield


@pytest.fixture(autouse=True)
def patch_atr():
    """Stub out _get_trade_atr so tests don't need Supabase for ATR lookups."""
    with patch(
        "agents.orchestrator.position_monitor._get_trade_atr",
        new_callable=AsyncMock,
        return_value=None,
    ):
        yield


@pytest.fixture
def mock_telegram():
    with patch("agents.orchestrator.position_monitor.TelegramNotifier") as cls:
        inst = cls.return_value
        inst.send_trade_closed = AsyncMock(return_value=True)
        yield inst


# ---------------------------------------------------------------------------
# T031-1: SL trigger → trade closed
# ---------------------------------------------------------------------------
async def test_position_monitor_sl_trigger(mock_telegram):
    """Price drops below stop_loss → trade closed with reason 'stop_loss'."""
    trade = {
        "id": TRADE_ID,
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "stop_loss": 49000.0,
        "take_profit": 55000.0,
        "portfolio_id": PORTFOLIO_ID,
    }

    with (
        patch(
            "agents.orchestrator.position_monitor.get_supabase_client",
            return_value=_db_with_trades([trade]),
        ),
        patch("agents.orchestrator.position_monitor.is_market_open", return_value=True),
        patch(
            "agents.orchestrator.position_monitor.get_current_price",
            return_value=MagicMock(price=Decimal("48500.0"), is_stale=False),
        ),
    ):
        await monitor_positions()

    mock_telegram.send_trade_closed.assert_called_once()
    _, kw = mock_telegram.send_trade_closed.call_args
    assert kw["trigger"] == "stop_loss"
    assert kw["pnl"] == Decimal("-1500.0")  # (48500-50000)*1


# ---------------------------------------------------------------------------
# T031-2: TP trigger → trade closed
# ---------------------------------------------------------------------------
async def test_position_monitor_tp_trigger(mock_telegram):
    """Price rises above take_profit → trade closed with reason 'take_profit'."""
    trade = {
        "id": TRADE_ID,
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "stop_loss": 49000.0,
        "take_profit": 55000.0,
        "portfolio_id": PORTFOLIO_ID,
    }

    with (
        patch(
            "agents.orchestrator.position_monitor.get_supabase_client",
            return_value=_db_with_trades([trade]),
        ),
        patch("agents.orchestrator.position_monitor.is_market_open", return_value=True),
        patch(
            "agents.orchestrator.position_monitor.get_current_price",
            return_value=MagicMock(price=Decimal("56000.0"), is_stale=False),
        ),
    ):
        await monitor_positions()

    mock_telegram.send_trade_closed.assert_called_once()
    _, kw = mock_telegram.send_trade_closed.call_args
    assert kw["trigger"] == "full_tp"  # position_monitor uses 'full_tp' for TP closure
    assert kw["pnl"] == Decimal("6000.0")  # (56000-50000)*1


async def test_position_monitor_legacy_tp1_uses_atomic_close(mock_telegram):
    trade = {
        "id": TRADE_ID,
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "remaining_quantity": 1.0,
        "stop_loss": 49000.0,
        "take_profit": 60000.0,
        "tp1_price": 55000.0,
        "portfolio_id": PORTFOLIO_ID,
    }
    db = _db_with_trades([trade])
    db.rpc.return_value.execute.return_value = MagicMock(
        data=[{"success": True, "is_duplicate": False}]
    )
    mock_telegram.send_message = AsyncMock()

    with (
        patch(
            "agents.orchestrator.position_monitor.get_supabase_client",
            return_value=db,
        ),
        patch(
            "shared.optimistic_lock.optimistic_update_with_retry",
            new_callable=AsyncMock,
        ),
        patch("agents.orchestrator.position_monitor.is_market_open", return_value=True),
        patch(
            "agents.orchestrator.position_monitor.get_current_price",
            return_value=MagicMock(price=Decimal("56000.0"), is_stale=False),
        ),
    ):
        await monitor_positions()

    db.rpc.assert_called_once_with(
        "close_trade_atomic",
        {
            "p_trade_id": TRADE_ID,
            "p_close_type": "tp1",
            "p_quantity": "0.500",
            "p_close_price": "56000.0",
            "p_realized_pnl": "3000.0000",
            "p_close_reason": "tp1",
            "p_is_final": False,
        },
    )


async def test_position_monitor_final_close_uses_close_trade_atomic(mock_telegram):
    """Stop-loss final close must go through close_trade_atomic (p_is_final=True).

    Previously _close_remaining_position split the accounting across three
    separate writes (audit insert + trades update + portfolio update) and
    never bumped trades.version; the atomic RPC now owns the whole final
    close in one transaction.
    """
    trade = {
        "id": TRADE_ID,
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "remaining_quantity": 1.0,
        "stop_loss": 49000.0,
        "take_profit": 55000.0,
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
            return_value=MagicMock(price=Decimal("48500.0"), is_stale=False),
        ),
    ):
        await monitor_positions()

    db.rpc.assert_called_once_with(
        "close_trade_atomic",
        {
            "p_trade_id": TRADE_ID,
            "p_close_type": "stop_loss",
            "p_quantity": "1.0",
            "p_close_price": "48500.0",
            "p_realized_pnl": "-1500.00",
            "p_close_reason": "stop_loss",
            "p_is_final": True,
            "p_total_pnl": "-1500.00",
            "p_total_pnl_pct": "-3.00",
        },
    )
    mock_telegram.send_trade_closed.assert_called_once()


async def test_position_monitor_final_close_rpc_rejection_skips_notification(
    mock_telegram,
):
    """If close_trade_atomic rejects the final close, no telegram is sent."""
    trade = {
        "id": TRADE_ID,
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "remaining_quantity": 1.0,
        "stop_loss": 49000.0,
        "take_profit": 55000.0,
        "portfolio_id": PORTFOLIO_ID,
    }
    db = _db_with_trades([trade])
    db.rpc.return_value.execute.return_value = MagicMock(
        data=[
            {"success": False, "error_msg": "Close quantity exceeds remaining quantity"}
        ]
    )

    with (
        patch(
            "agents.orchestrator.position_monitor.get_supabase_client",
            return_value=db,
        ),
        patch("agents.orchestrator.position_monitor.is_market_open", return_value=True),
        patch(
            "agents.orchestrator.position_monitor.get_current_price",
            return_value=MagicMock(price=Decimal("48500.0"), is_stale=False),
        ),
    ):
        await monitor_positions()

    db.rpc.assert_called_once()
    mock_telegram.send_trade_closed.assert_not_called()


# ---------------------------------------------------------------------------
# T031-3: Stock market closed → price not fetched, trade not closed
# ---------------------------------------------------------------------------
async def test_position_monitor_stock_market_closed(mock_telegram):
    """Stock trade skipped when market is closed — price_fetcher never called."""
    trade = {
        "id": TRADE_ID,
        "symbol": "AAPL",
        "asset_type": "stock",
        "direction": "buy",
        "entry_price": 150.0,
        "quantity": 10.0,
        "stop_loss": 140.0,
        "take_profit": 165.0,
        "portfolio_id": PORTFOLIO_ID,
    }

    with (
        patch(
            "agents.orchestrator.position_monitor.get_supabase_client",
            return_value=_db_with_trades([trade]),
        ),
        patch(
            "agents.orchestrator.position_monitor.is_market_open", return_value=False
        ),
        patch(
            "agents.orchestrator.position_monitor.get_current_price",
        ) as mock_price,
    ):
        await monitor_positions()

    mock_price.assert_not_called()
    mock_telegram.send_trade_closed.assert_not_called()


# ---------------------------------------------------------------------------
# T031-4: Price fetch failure → trade NOT closed
# ---------------------------------------------------------------------------
async def test_position_monitor_price_fetch_failure(mock_telegram):
    """Price fetch exception → trade skipped gracefully, WARNING logged."""
    trade = {
        "id": TRADE_ID,
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "stop_loss": 49000.0,
        "take_profit": 55000.0,
        "portfolio_id": PORTFOLIO_ID,
    }

    with (
        patch(
            "agents.orchestrator.position_monitor.get_supabase_client",
            return_value=_db_with_trades([trade]),
        ),
        patch("agents.orchestrator.position_monitor.is_market_open", return_value=True),
        patch(
            "agents.orchestrator.position_monitor.get_current_price",
            side_effect=Exception("API timeout"),
        ),
    ):
        await monitor_positions()

    mock_telegram.send_trade_closed.assert_not_called()
