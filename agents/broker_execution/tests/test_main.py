"""Unit tests for Broker Execution Agent FastAPI endpoints."""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from agents.broker_execution.ibkr_gateway_client import BrokerOrderUnknownOutcomeError
from agents.broker_execution.main import adapter, app, gateway_client
from agents.broker_execution.tests.fake_order_store import make_fake_order_store_client
from shared import risk_constants


@pytest.fixture
def client():
    # Use TestClient without running Lifespan scheduler in background during unit tests
    from shared.auth import verify_api_key

    app.dependency_overrides[verify_api_key] = lambda: "test-api-key"
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


def test_health_endpoint_healthy(client):
    """Verify GET /health returns 3 distinct diagnostic fields when session is active."""
    mock_session = {
        "status": "active",
        "authenticated": True,
        "connected": True,
        "raw": {"authenticated": True, "connected": True},
    }
    with patch.object(
        gateway_client, "check_session_alive", new=AsyncMock(return_value=mock_session)
    ):
        res = client.get("/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "healthy"
        assert data["gateway_connected"] is True
        assert data["session_valid"] is True
        assert data["live_trading_enabled"] is False


def test_health_endpoint_disconnected(client):
    """Verify GET /health returns unhealthy state when gateway is disconnected."""
    mock_session = {
        "status": "disconnected",
        "authenticated": False,
        "connected": False,
        "error": "ConnectError",
    }
    with patch.object(
        gateway_client, "check_session_alive", new=AsyncMock(return_value=mock_session)
    ):
        res = client.get("/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "unhealthy"
        assert data["gateway_connected"] is False
        assert data["session_valid"] is False


def test_order_endpoint_live_disabled(client):
    """Verify POST /order returns status='rejected' when LIVE_TRADING_ENABLED is False."""
    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", False):
        payload = {"symbol": "AAPL", "side": "BUY", "notional": 18.0}
        res = client.post("/order", json=payload)
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "rejected"
        assert data["reason"] == "live trading disabled"


def test_order_endpoint_invalid_notional(client):
    """Verify POST /order rejects order with notional $10.00 (< $15.00 min)."""
    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        payload = {"symbol": "AAPL", "side": "BUY", "notional": 10.0}
        res = client.post("/order", json=payload)
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "rejected"
        assert "outside allowed live trading limits" in data["reason"]


def test_order_endpoint_gateway_timeout_is_unknown(client):
    """Verify POST /order reports an UNDETERMINED outcome when the gateway times out.

    A timeout after dispatch is never a rejection (defects B1/M1): the order may
    be live at IBKR, so the endpoint must flag it for reconciliation.
    """
    with (
        patch.object(risk_constants, "LIVE_TRADING_ENABLED", True),
        # In-memory order store: without it the fail-closed persistence gate
        # rejects the order before it reaches the mocked gateway.
        patch.object(adapter, "supabase_client", make_fake_order_store_client()),
        patch.object(adapter, "get_open_positions", new=AsyncMock(return_value=[])),
        patch.object(
            adapter, "_resolve_account_id", new=AsyncMock(return_value="U1234567")
        ),
        patch.object(
            gateway_client,
            "place_order",
            new=AsyncMock(
                side_effect=BrokerOrderUnknownOutcomeError(
                    "Timeout after dispatch: Read timed out"
                )
            ),
        ),
    ):
        payload = {"symbol": "AAPL", "side": "BUY", "notional": 18.0}
        res = client.post("/order", json=payload)
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "unknown"
        assert data["requires_reconciliation"] is True
        assert data["order_id"] is None


def test_balance_endpoint(client):
    """Verify GET /balance calls adapter and returns cash values."""
    mock_bal = {
        "status": "success",
        "account_id": "U1234567",
        "total_cash": 20.0,
        "buying_power": 20.0,
        "net_liquidation": 20.0,
        "raw": {},
    }
    with patch.object(
        adapter, "get_account_balance", new=AsyncMock(return_value=mock_bal)
    ):
        res = client.get("/balance")
        assert res.status_code == 200
        assert res.json() == mock_bal


def test_positions_endpoint(client):
    """Verify GET /positions calls adapter and returns position list."""
    mock_positions = [
        {
            "symbol": "AAPL",
            "position": 1.0,
            "market_price": 150.0,
            "market_value": 150.0,
        }
    ]
    with patch.object(
        adapter, "get_open_positions", new=AsyncMock(return_value=mock_positions)
    ):
        res = client.get("/positions")
        assert res.status_code == 200
        assert res.json() == mock_positions
