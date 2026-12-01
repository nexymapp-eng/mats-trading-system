"""Unit tests for Orchestrator REST API endpoints — Phase 8 (T045)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def client():
    """HTTPX async test client — patches startup side-effects."""
    from shared.auth import verify_api_key

    with (
        patch("agents.orchestrator.main._start_scheduler", new_callable=AsyncMock),
        patch("agents.orchestrator.main._stop_scheduler", new_callable=AsyncMock),
        patch("shared.supabase_client.get_supabase_client"),
    ):
        # Import AFTER patches so lifespan doesn't attempt real DB
        from agents.orchestrator.main import app

        app.dependency_overrides[verify_api_key] = lambda: "test-api-key"
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# GET /health
# ---------------------------------------------------------------------------
async def test_health_includes_all_5_scheduler_jobs(client):
    """/health includes all 5 APScheduler jobs and uptime_seconds."""
    mock_jobs = {
        "position_monitor": "running",
        "watchlist_scanner": "running",
        "daily_reset": "running",
        "alert_poller": "running",
        "daily_summary": "running",
    }
    with patch("agents.orchestrator.main._get_scheduler_state", return_value=mock_jobs):
        resp = await client.get("/health")

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "healthy"
    assert "uptime_seconds" in data
    assert set(data["scheduler_jobs"].keys()) == set(mock_jobs.keys())


# ---------------------------------------------------------------------------
# GET /portfolio
# ---------------------------------------------------------------------------
async def test_portfolio_endpoint_returns_all_fields(client):
    """/portfolio returns balance, PnL, halted flag, and open_positions_count."""
    portfolio = {
        "id": "port1",
        "current_balance": 98000.0,
        "initial_capital": 100000.0,
        "total_equity": 99000.0,
        "daily_pnl": -2000.0,
        "total_pnl": -2000.0,
        "is_trading_halted": False,
        "halt_reason": None,
    }

    def table_side_effect(name: str):
        tbl = MagicMock()
        if name == "portfolio":
            tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[portfolio]
            )
        elif name == "trades":
            tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[], count=3
            )
        return tbl

    mock_db = MagicMock()
    mock_db.table.side_effect = table_side_effect

    with patch("shared.supabase_client.get_supabase_client", return_value=mock_db):
        resp = await client.get("/portfolio")

    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    d = body["data"]
    assert d["current_balance"] == 98000.0
    assert d["daily_pnl"] == -2000.0
    assert d["open_positions_count"] == 3


async def test_portfolio_endpoint_not_found(client):
    """/portfolio returns 404 when portfolio table is empty."""
    mock_db = MagicMock()
    mock_db.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[]
    )

    with patch("shared.supabase_client.get_supabase_client", return_value=mock_db):
        resp = await client.get("/portfolio")

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


# ---------------------------------------------------------------------------
# GET /trades/active
# ---------------------------------------------------------------------------
async def test_trades_active_unrealized_pnl_calculated(client):
    """/trades/active computes unrealized_pnl for crypto trade."""
    trade = {
        "id": "t1",
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "stop_loss": 48500.0,
        "take_profit": 53000.0,
        "status": "open",
    }

    mock_db = MagicMock()
    mock_db.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[trade]
    )

    with (
        patch("shared.supabase_client.get_supabase_client", return_value=mock_db),
        patch("shared.price_fetcher.is_market_open", return_value=True),
        patch(
            "shared.price_fetcher.get_current_price",
            return_value=SimpleNamespace(price=52000.0),
        ),
    ):
        resp = await client.get("/trades/active")

    assert resp.status_code == 200
    trades = resp.json()["data"]["trades"]
    assert len(trades) == 1
    assert trades[0]["unrealized_pnl"] == pytest.approx(2000.0)
    assert trades[0]["market_closed"] is False


async def test_trades_active_stock_market_closed_returns_null(client):
    """/trades/active returns unrealized_pnl=None when stock market is closed."""
    trade = {
        "id": "t2",
        "symbol": "AAPL",
        "asset_type": "stock",
        "direction": "buy",
        "entry_price": 150.0,
        "quantity": 10.0,
        "stop_loss": 145.0,
        "take_profit": 160.0,
        "status": "open",
    }

    mock_db = MagicMock()
    mock_db.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[trade]
    )

    with (
        patch("shared.supabase_client.get_supabase_client", return_value=mock_db),
        patch("shared.price_fetcher.is_market_open", return_value=False),
    ):
        resp = await client.get("/trades/active")

    assert resp.status_code == 200
    t = resp.json()["data"]["trades"][0]
    assert t["unrealized_pnl"] is None
    assert t["market_closed"] is True


# ---------------------------------------------------------------------------
# GET /trades/history
# ---------------------------------------------------------------------------
async def test_trades_history_pagination(client):
    """/trades/history?limit=2 returns 2 trades with correct total."""
    closed_trades = [
        {"id": f"t{i}", "symbol": "BTCUSDT", "status": "closed", "pnl": 100.0}
        for i in range(2)
    ]

    mock_db = MagicMock()
    (
        mock_db.table.return_value.select.return_value.eq.return_value.order.return_value.range.return_value.execute.return_value
    ) = MagicMock(data=closed_trades, count=10)

    with patch("shared.supabase_client.get_supabase_client", return_value=mock_db):
        resp = await client.get("/trades/history?limit=2&offset=0")

    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["total"] == 10
    assert body["limit"] == 2
    assert len(body["trades"]) == 2


# ---------------------------------------------------------------------------
# POST /notifications/send
# ---------------------------------------------------------------------------
async def test_notifications_send_success(client):
    """POST /notifications/send delivers to Telegram and marks alert as sent."""
    payload = {
        "alert_id": "alert123",
        "severity": "critical",
        "category": "circuit_breaker",
        "title": "Test Alert",
        "message": "Test message",
    }

    mock_db = MagicMock()
    mock_db.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[]
    )

    with (
        patch("shared.supabase_client.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.telegram_bot.TelegramNotifier") as mock_cls,
    ):
        inst = mock_cls.return_value
        inst.send_message = AsyncMock(return_value=True)
        resp = await client.post("/notifications/send", json=payload)

    assert resp.status_code == 200
    assert resp.json()["data"]["telegram_sent"] is True
    assert resp.json()["data"]["alert_id"] == "alert123"


async def test_notifications_send_telegram_failure(client):
    """POST /notifications/send returns 503 when Telegram is unreachable."""
    payload = {
        "alert_id": "alert456",
        "severity": "error",
        "category": "system",
        "title": "Failing Alert",
        "message": "Cannot reach Telegram",
    }

    with patch("agents.orchestrator.telegram_bot.TelegramNotifier") as mock_cls:
        inst = mock_cls.return_value
        inst.send_message = AsyncMock(return_value=False)
        resp = await client.post("/notifications/send", json=payload)

    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "TELEGRAM_UNAVAILABLE"


async def test_close_trade_rpc_failure_returns_409(client):
    """Manual close must fail the request when close_trade_atomic rejects."""
    trade_id = str(uuid4())
    trade = {
        "id": trade_id,
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "direction": "buy",
        "status": "open",
        "entry_price": 50000.0,
        "quantity": 1.0,
        "remaining_quantity": 1.0,
        "original_quantity": 1.0,
        "realized_pnl": 0.0,
        "portfolio_id": str(uuid4()),
    }
    mock_db = MagicMock()
    mock_db.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[trade]
    )
    mock_db.rpc.return_value.execute.return_value = MagicMock(
        data=[{"success": False, "error_msg": "Portfolio not found for realization"}]
    )

    with (
        patch("shared.supabase_client.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.telegram_bot.TelegramNotifier") as notifier_cls,
    ):
        notifier_cls.return_value.send_message = AsyncMock(return_value=True)
        resp = await client.post(
            f"/trades/{trade_id}/close",
            json={"exit_price": "51000", "close_reason": "manual_close"},
        )

    assert resp.status_code == 409
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "CLOSE_TRADE_FAILED"
    notifier_cls.return_value.send_message.assert_not_called()
