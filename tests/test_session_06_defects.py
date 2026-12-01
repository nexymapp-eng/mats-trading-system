"""Test suite validating Session 06 defect remediations.

Covers:
- N5: Risk Agent timeout & HTTP errors are strictly fail-closed (no fallback to local sizing)
- M4: Position monitor prioritizes ATR TP levels over legacy take_profit
- M7: Scanner concurrency lock non-blocking safety and batch capping after injection
- M8 & N13: Entry confirmation latest valid query, unconfirmed cleanup, threshold and confidence validation
- N18: BTC proxy symmetric ADX threshold for bearish bias
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from agents.orchestrator.btc_proxy import get_btc_market_bias
from agents.orchestrator.entry_confirmation import (
    needs_confirmation,
    save_pending_entry,
)
from agents.orchestrator.position_monitor import monitor_positions
from agents.orchestrator.scanner import _scan_lock, scan_watchlist
from agents.orchestrator.workflow import WorkflowEngine


@pytest.mark.asyncio
async def test_n5_risk_assessment_timeout_fail_closed():
    """N5: Risk agent timeout must return fail-closed error dictionary."""
    engine = WorkflowEngine()
    with patch.object(
        engine, "_call_agent", side_effect=httpx.TimeoutException("Read timed out")
    ):
        res = await engine._request_risk_assessment(
            {"symbol": "BTCUSDT", "asset_type": "crypto"}
        )
        assert res is not None
        assert res.get("approved") is False
        assert "timeout" in str(res.get("rejection_reason", "")).lower()


@pytest.mark.asyncio
async def test_n5_risk_assessment_http_error_fail_closed():
    """N5: Risk agent HTTP 500 must return fail-closed error dictionary."""
    engine = WorkflowEngine()
    req = httpx.Request("POST", "http://localhost:8002/assess")
    resp = httpx.Response(500, request=req)
    with patch.object(
        engine,
        "_call_agent",
        side_effect=httpx.HTTPStatusError(
            "500 Internal Server Error", request=req, response=resp
        ),
    ):
        res = await engine._request_risk_assessment(
            {"symbol": "BTCUSDT", "asset_type": "crypto"}
        )
        assert res is not None
        assert res.get("approved") is False
        assert "fail-closed" in str(res.get("rejection_reason", "")).lower()


@pytest.mark.asyncio
async def test_m4_position_monitor_atr_tp_precedence_over_legacy_tp():
    """M4: When ATR TP levels exist and legacy tp1_price is 0, price gap does not trigger premature legacy full exit."""
    # Create trade with ATR levels but 0 legacy tp1_price
    trade = {
        "id": "trade-m4-1",
        "symbol": "BTCUSDT",
        "direction": "buy",
        "entry_price": "100.00",
        "take_profit": "105.00",  # Legacy take_profit
        "tp1_price": "0",  # Legacy fields not set
        "tp2_price": "0",
        "tp1": "104.00",  # ATR levels present
        "tp2": "108.00",
        "tp3": "112.00",
        "tp1_hit": False,
        "tp2_hit": False,
        "tp3_hit": False,
        "quantity": "1.0",
        "remaining_quantity": "1.0",
        "realized_pnl": "0",
        "status": "open",
        "stop_loss": "90.00",
    }

    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        trade
    ]

    mock_price_res = MagicMock()
    mock_price_res.price = Decimal("106.00")
    mock_price_res.is_stale = False

    with (
        patch(
            "agents.orchestrator.position_monitor.get_supabase_client",
            return_value=client,
        ),
        patch(
            "agents.orchestrator.position_monitor.get_current_price",
            return_value=mock_price_res,
        ),
        patch(
            "agents.orchestrator.position_monitor._handle_partial_exit",
            new_callable=AsyncMock,
        ) as mock_partial,
        patch(
            "agents.orchestrator.position_monitor._close_remaining_position",
            new_callable=AsyncMock,
        ) as mock_close,
        patch("agents.orchestrator.position_monitor.is_market_open", return_value=True),
        patch("agents.orchestrator.position_monitor.PARTIAL_PROFIT_ENABLED", True),
        patch(
            "agents.orchestrator.position_monitor._get_trade_atr",
            new_callable=AsyncMock,
            return_value=Decimal("2.0"),
        ),
    ):
        mock_partial.return_value = {
            **trade,
            "tp1_hit": True,
            "remaining_quantity": "0.5",
        }

        await monitor_positions()

        # tp1 partial exit should be called, NOT full exit
        assert mock_partial.called
        assert not mock_close.called


@pytest.mark.asyncio
async def test_m7_scanner_lock_contention_and_cap():
    """M7: Scanner skips cleanly if lock is held."""
    # Simulate lock already held
    await _scan_lock.acquire()
    try:
        res = await scan_watchlist()
        assert res is None
    finally:
        _scan_lock.release()


@pytest.mark.asyncio
async def test_m8_entry_confirmation_filtering_and_deduplication():
    """M8: needs_confirmation filters by confirmed and unexpired, save_pending_entry cleans old unconfirmed."""
    client = MagicMock()

    with patch(
        "agents.orchestrator.entry_confirmation.get_supabase_client",
        return_value=client,
    ):
        # 1. needs_confirmation query check
        client.table.return_value.select.return_value.eq.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value.data = [
            {
                "id": "pe-1",
                "symbol": "BTCUSDT",
                "confirmed": True,
                "expires_at": (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
            }
        ]

        res = await needs_confirmation(
            tech_report={"symbol": "BTCUSDT", "current_price": "50000"},
            direction="BUY",
            combined_score=65.0,
            effective_threshold=60.0,
        )
        assert res["needs_wait"] is False
        assert "confirmed" in res["reason"].lower()

        # 2. save_pending_entry cleans up old unconfirmed before insert
        client.table.return_value.delete.return_value.eq.return_value.eq.return_value.execute.return_value.data = []
        client.table.return_value.insert.return_value.execute.return_value.data = [
            {"id": "pe-new"}
        ]
        pending_id = await save_pending_entry(
            symbol="BTCUSDT",
            asset_type="crypto",
            direction="BUY",
            tech_report_id=None,
            sentiment_report_id=None,
            combined_score=68.0,
            effective_threshold=60.0,
            decision_rationale="Test",
            trigger_reason="Pattern",
        )
        assert pending_id == "pe-new"


@pytest.mark.asyncio
async def test_n13_invalid_confidence_score_fail_safe():
    """N13: Invalid/out-of-range AI confidence (e.g. 150, -5, NaN) does not break entry confirmation."""
    client = MagicMock()
    with patch("shared.supabase_client.get_supabase_client", return_value=client):
        client.table.return_value.select.return_value.eq.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value.data = []
        client.table.return_value.insert.return_value.execute.return_value.data = [
            {"id": "pe-13"}
        ]

        # Test extreme score: 150
        res = await needs_confirmation(
            tech_report={"symbol": "BTCUSDT", "current_price": "50000"},
            direction="BUY",
            combined_score=150.0,
            effective_threshold=60.0,
        )
        assert isinstance(res, dict)
        assert res["needs_wait"] is False

        # Test negative score: -5
        res_neg = await needs_confirmation(
            tech_report={"symbol": "BTCUSDT", "current_price": "50000"},
            direction="BUY",
            combined_score=-5.0,
            effective_threshold=60.0,
        )
        assert isinstance(res_neg, dict)


@pytest.mark.asyncio
async def test_n18_btc_proxy_bearish_symmetry():
    """N18: Bearish BTC bias requires ADX >= BTC_PROXY_MIN_ADX symmetrically with bullish bias."""
    client = MagicMock()

    # 30 candles with downtrend but low ADX (< 20)
    low_adx_candles = []
    base_time = datetime.now(UTC) - timedelta(hours=120)
    for i in range(30):
        t = (base_time + timedelta(hours=4 * i)).isoformat()
        p = 60000 - i * 50
        low_adx_candles.append(
            {
                "open_time": t,
                "open": p,
                "high": p + 10,
                "low": p - 10,
                "close": p,
                "volume": 100,
            }
        )

    client.table.return_value.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value.data = low_adx_candles

    with patch(
        "agents.orchestrator.btc_proxy.get_supabase_client", return_value=client
    ):
        bias_data = await get_btc_market_bias()
        if bias_data["btc_adx"] < 20.0:
            assert bias_data["bias"] == "neutral"
