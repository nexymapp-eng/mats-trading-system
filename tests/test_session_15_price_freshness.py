"""SESSION 15 — Market Price Integrity (S3 / F13-1).

Validates that stale prices (previous_close / historical / delayed fallback)
are clearly classified and can never reach SL/TP/trailing/partial-exit/
close paths as if they were live market prices.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from agents.orchestrator.position_monitor import monitor_positions

from shared.price_fetcher import (
    PriceFreshness,
    PriceResult,
    _fetch_crypto_price,
    _fetch_stock_price,
    _stock_freshness,
)

pytestmark = pytest.mark.asyncio

PORTFOLIO_ID = str(uuid4())
TRADE_ID = str(uuid4())


def _now() -> datetime:
    return datetime.now(tz=UTC)


def _price_result(
    price: str,
    is_stale: bool,
    source: str,
    freshness: PriceFreshness | None = None,
) -> PriceResult:
    return PriceResult(
        price=Decimal(price),
        is_stale=is_stale,
        source=source,
        fetched_at=_now(),
        freshness=freshness,
    )


def _db_with_trades(trades, portfolio=None):
    """MagicMock Supabase client handling the query patterns the monitor uses."""
    portfolio = portfolio or {
        "id": PORTFOLIO_ID,
        "current_balance": 100000.0,
        "is_trading_halted": False,
    }
    db = MagicMock()
    db.rpc.return_value.execute.return_value = MagicMock(
        data=[{"success": True, "is_duplicate": False, "error_msg": None}]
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
            tbl.update.return_value.limit.return_value.execute.return_value = MagicMock(
                data=[]
            )
        return tbl

    db.table.side_effect = table_side_effect
    return db


@pytest.fixture(autouse=True)
def _patch_monitor_internals():
    """Keep optimistic locking and Telegram transparent for monitor tests."""

    async def _mock_update(table, record_id, updates, max_retries=1):
        return {"id": record_id, **updates, "version": 2}

    with (
        patch(
            "agents.orchestrator.position_monitor.optimistic_update_with_retry",
            side_effect=_mock_update,
        ),
        patch(
            "agents.orchestrator.position_monitor._get_trade_atr",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch("agents.orchestrator.position_monitor.TelegramNotifier") as cls,
    ):
        cls.return_value.send_trade_closed = AsyncMock(return_value=True)
        cls.return_value.send_message = AsyncMock(return_value=True)
        yield


def _crypto_trade(**overrides) -> dict[str, Any]:
    trade = {
        "id": TRADE_ID,
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "remaining_quantity": 1.0,
        "realized_pnl": 0,
        "stop_loss": 49000.0,
        "take_profit": 55000.0,
        "portfolio_id": PORTFOLIO_ID,
    }
    trade.update(overrides)
    return trade


async def _run_monitor(trade, price, stale):
    """Run one monitor cycle with a (optionally stale) price quote."""
    db = _db_with_trades([trade])
    quote = MagicMock(price=Decimal(price), is_stale=stale, source="binance")
    with (
        patch(
            "agents.orchestrator.position_monitor.get_supabase_client",
            return_value=db,
        ),
        patch(
            "agents.orchestrator.position_monitor.get_current_price",
            return_value=quote,
        ),
        patch(
            "agents.orchestrator.position_monitor._close_remaining_position",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_close,
        patch(
            "agents.orchestrator.position_monitor._handle_partial_exit",
            new_callable=AsyncMock,
        ) as mock_partial,
        patch(
            "agents.orchestrator.position_monitor._update_trailing_stop_atr",
            new_callable=AsyncMock,
        ) as mock_trailing,
    ):
        await monitor_positions()
    return mock_close, mock_partial, mock_trailing


# ---------------------------------------------------------------------------
# 1. US stock primary live price → is_stale=False
# ---------------------------------------------------------------------------
async def test_us_stock_primary_live_price_is_not_stale() -> None:
    ticker = MagicMock()
    ticker.fast_info = {"last_price": "188.25", "previous_close": "180.00"}
    with (
        patch("yfinance.Ticker", return_value=ticker),
        patch("shared.price_fetcher.is_market_open", return_value=True),
    ):
        result = _fetch_stock_price("AAPL", _now())
    assert result.source == "yfinance_fast_info"
    assert result.is_stale is False
    assert result.freshness is PriceFreshness.LIVE
    assert result.is_live


# ---------------------------------------------------------------------------
# 2. US stock fallback to previous_close → is_stale=True (F13-1 core)
# ---------------------------------------------------------------------------
async def test_us_stock_previous_close_fallback_is_stale() -> None:
    ticker = MagicMock()
    ticker.fast_info = {"last_price": None, "previous_close": "180.00"}
    with (
        patch("yfinance.Ticker", return_value=ticker),
        patch("shared.price_fetcher.is_market_open", return_value=True),
    ):
        result = _fetch_stock_price("AAPL", _now())
    assert result.source == "yfinance_previous_close"
    assert result.is_stale is True
    assert result.freshness is PriceFreshness.PREVIOUS_CLOSE
    assert result.is_live is False


# ---------------------------------------------------------------------------
# 7. Crypto primary unavailable + no valid fallback → unavailable (raise)
# ---------------------------------------------------------------------------
async def test_crypto_unavailable_raises_and_never_returns_live_price() -> None:
    with (
        patch(
            "shared.price_fetcher.safe_urlopen",
            side_effect=Exception("connection refused"),
        ),
        pytest.raises(TimeoutError, match="price unavailable"),
    ):
        _fetch_crypto_price("BTCUSDT", _now())


# ---------------------------------------------------------------------------
# 9. Old/historical price (yfinance history fallback) → stale
# ---------------------------------------------------------------------------
async def test_us_stock_history_fallback_is_stale() -> None:
    import pandas as pd

    ticker = MagicMock()
    ticker.fast_info = {"last_price": 0, "previous_close": 0}
    ticker.history.return_value = pd.DataFrame({"Close": [100.0, 101.5]})
    with (
        patch("yfinance.Ticker", return_value=ticker),
        patch("shared.price_fetcher.is_market_open", return_value=True),
    ):
        result = _fetch_stock_price("AAPL", _now())
    assert result.source == "yfinance_history"
    assert result.is_stale is True
    assert result.freshness is PriceFreshness.STALE


# ---------------------------------------------------------------------------
# 10. Invalid / zero / negative prices → rejected
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad_price", ["0", "-5", "0.00"])
async def test_crypto_invalid_price_rejected(bad_price: str) -> None:
    payload = f'{{"symbol":"BTCUSDT","price":"{bad_price}"}}'.encode()
    mock_response = MagicMock()
    mock_response.read.return_value = payload
    mock_response.__enter__ = MagicMock(return_value=mock_response)
    mock_response.__exit__ = MagicMock(return_value=False)
    with (
        patch("shared.price_fetcher.safe_urlopen", return_value=mock_response),
        pytest.raises(TimeoutError, match="price unavailable"),
    ):
        _fetch_crypto_price("BTCUSDT", _now())


async def test_us_stock_invalid_price_falls_through_not_returned_live() -> None:
    # A zero last_price must fall through to previous_close (stale), never
    # be returned as a live quote.
    ticker = MagicMock()
    ticker.fast_info = {"last_price": "0", "previous_close": "180.00"}
    with (
        patch("yfinance.Ticker", return_value=ticker),
        patch("shared.price_fetcher.is_market_open", return_value=True),
    ):
        result = _fetch_stock_price("AAPL", _now())
    assert result.source == "yfinance_previous_close"
    assert result.is_stale is True


# ---------------------------------------------------------------------------
# Freshness classification consistency
# ---------------------------------------------------------------------------
async def test_freshness_classification_map() -> None:
    assert _stock_freshness("yfinance_fast_info", True) is PriceFreshness.LIVE
    assert (
        _stock_freshness("yfinance_fast_info", False) is PriceFreshness.PREVIOUS_CLOSE
    )
    assert (
        _stock_freshness("yfinance_previous_close", True)
        is PriceFreshness.PREVIOUS_CLOSE
    )
    assert _stock_freshness("yfinance_history", True) is PriceFreshness.STALE
    assert _stock_freshness("yfinance_info", True) is PriceFreshness.DELAYED
    assert _stock_freshness("anything_else", True) is PriceFreshness.STALE


async def test_price_result_backward_compatible_defaults() -> None:
    stale = PriceResult(
        price=Decimal("1"), is_stale=True, source="x", fetched_at=_now()
    )
    fresh = PriceResult(
        price=Decimal("1"), is_stale=False, source="x", fetched_at=_now()
    )
    assert stale.freshness is PriceFreshness.STALE
    assert fresh.freshness is PriceFreshness.LIVE
    assert stale.is_live is False
    assert fresh.is_live is True


# ---------------------------------------------------------------------------
# 3+4+6. Stale price must not trigger SL / TP / partial exit
# ---------------------------------------------------------------------------
async def test_stale_price_does_not_trigger_stop_loss() -> None:
    # 48000 < SL 49000 → a live price would close the trade.
    mock_close, mock_partial, mock_trailing = await _run_monitor(
        _crypto_trade(), "48000.0", stale=True
    )
    mock_close.assert_not_called()
    mock_partial.assert_not_called()
    mock_trailing.assert_not_called()


async def test_stale_price_does_not_trigger_take_profit() -> None:
    # 56000 > TP 55000 → a live price would close the trade at full TP.
    mock_close, _, _ = await _run_monitor(_crypto_trade(), "56000.0", stale=True)
    mock_close.assert_not_called()


async def test_stale_price_does_not_execute_partial_exit() -> None:
    trade = _crypto_trade(tp1=52000.0, tp1_hit=False)
    with patch("agents.orchestrator.position_monitor.PARTIAL_PROFIT_ENABLED", True):
        mock_close, mock_partial, _ = await _run_monitor(trade, "52500.0", stale=True)
    mock_partial.assert_not_called()
    mock_close.assert_not_called()


# ---------------------------------------------------------------------------
# 5. Stale price must not move the trailing stop
# ---------------------------------------------------------------------------
async def test_stale_price_does_not_move_trailing_stop() -> None:
    trade = _crypto_trade(
        trailing_stop_active=True,
        trailing_stop_price=49000.0,
        stop_loss=49000.0,
    )
    with patch(
        "agents.orchestrator.position_monitor._get_trade_atr",
        new_callable=AsyncMock,
        return_value=Decimal("1000.0"),
    ):
        mock_close, _, mock_trailing = await _run_monitor(trade, "48500.0", stale=True)
    mock_trailing.assert_not_called()
    mock_close.assert_not_called()


# ---------------------------------------------------------------------------
# 8. Fresh price within policy → drives normal decisions (sanity: the
#    fail-closed staleness guard must not over-block live quotes)
# ---------------------------------------------------------------------------
async def test_fresh_price_still_triggers_stop_loss() -> None:
    mock_close, _, _ = await _run_monitor(_crypto_trade(), "48000.0", stale=False)
    mock_close.assert_called_once()
    _, kwargs = mock_close.call_args
    assert kwargs["close_reason"] == "stop_loss"


# ---------------------------------------------------------------------------
# Entry confirmation fail-safe on stale price
# ---------------------------------------------------------------------------
async def test_entry_confirmation_stale_price_keeps_waiting() -> None:
    from agents.orchestrator.entry_confirmation import _candle_confirmed

    stale_quote = _price_result("180.00", True, "yfinance_previous_close")
    with (
        patch(
            "agents.orchestrator.entry_confirmation._entry_price_for",
            return_value=Decimal("100.00"),
        ),
        patch(
            "shared.price_fetcher.get_current_price",
            return_value=stale_quote,
        ),
    ):
        confirmed = await _candle_confirmed(
            MagicMock(), {"symbol": "AAPL", "direction": "buy"}
        )
    assert confirmed is False


# ---------------------------------------------------------------------------
# Risk-agent smart-exit sweep defers on stale price
# ---------------------------------------------------------------------------
async def test_smart_exit_sweep_skips_stale_price() -> None:
    from agents.risk_management.smart_exit import check_all_open_trades

    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[
            {
                "id": "trade-1",
                "symbol": "AAPL",
                "asset_type": "stock",
                "direction": "buy",
                "entry_price": "100.00",
                "stop_loss": "95.00",
            }
        ]
    )
    stale_quote = _price_result("180.00", True, "yfinance_previous_close")
    with (
        patch(
            "agents.risk_management.smart_exit.get_supabase_client",
            return_value=client,
        ),
        patch(
            "agents.risk_management.smart_exit._recent_signal_exists",
            return_value=False,
        ),
        patch(
            "shared.price_fetcher.get_current_price",
            return_value=stale_quote,
        ),
        patch("agents.risk_management.smart_exit._record_smart_exit_skip") as mock_skip,
        patch(
            "agents.risk_management.smart_exit.evaluate_smart_exit",
            new_callable=AsyncMock,
        ) as mock_eval,
    ):
        recommendations = await check_all_open_trades()

    assert recommendations == []
    mock_skip.assert_called_once()
    assert "stale price" in str(mock_skip.call_args)
    mock_eval.assert_not_called()
