"""Unit tests for BrokerExecutionAdapter security controls and fail-safe behavior."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.broker_execution.execution_adapter import BrokerExecutionAdapter
from agents.broker_execution.ibkr_gateway_client import (
    BrokerOrderNotSentError,
    BrokerOrderRejectedError,
    BrokerOrderUnknownOutcomeError,
    IBKRGatewayClient,
)
from agents.broker_execution.tests.fake_order_store import make_fake_order_store_client
from shared import risk_constants


@pytest.fixture
def mock_gateway_client():
    client = MagicMock(spec=IBKRGatewayClient)
    client.get_accounts = AsyncMock(return_value=[{"accountId": "U1234567"}])
    client.get_account_summary = AsyncMock(
        return_value={
            "totalcashvalue": {"amount": "20.00"},
            "netliquidation": {"amount": "20.00"},
        }
    )
    client.get_positions = AsyncMock(return_value=[])
    client.place_order = AsyncMock(
        return_value={
            "status": "submitted",
            "order_id": "999888",
            "reply_confirmed": False,
            "raw": [{"order_id": "999888"}],
        }
    )
    client.cancel_order = AsyncMock(return_value={"status": "cancelled"})
    client.get_order_status = AsyncMock(
        return_value={"order_id": "999888", "status": "Filled"}
    )
    return client


@pytest.fixture
def fake_order_store():
    """Fresh in-memory order-store client per test (write-ahead persistence seam)."""
    return make_fake_order_store_client()


@pytest.mark.asyncio
async def test_live_trading_disabled_blocks_network(mock_gateway_client):
    """Verify when LIVE_TRADING_ENABLED is False, place_order rejects immediately with zero network I/O."""
    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", False):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client, account_id="U1234567"
        )
        res = await adapter.place_order("AAPL", "BUY", notional=18.0)

        assert res["status"] == "rejected"
        assert res["reason"] == "live trading disabled"
        assert res["order_id"] is None
        # Verify gateway client place_order was NEVER called
        mock_gateway_client.place_order.assert_not_called()


@pytest.mark.asyncio
async def test_gateway_timeout_is_unknown_not_rejected(
    mock_gateway_client, fake_order_store
):
    """A timeout after dispatch leaves the outcome UNDETERMINED — never a rejection (B1/M1)."""
    mock_gateway_client.place_order.side_effect = BrokerOrderUnknownOutcomeError(
        "Timeout after dispatch: read timed out"
    )

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client,
            account_id="U1234567",
            supabase_client=fake_order_store,
        )
        res = await adapter.place_order("AAPL", "BUY", notional=18.0)

        assert res["status"] == "unknown"
        assert res["requires_reconciliation"] is True
        assert res["order_id"] is None
        assert res["client_order_id"]
        assert "Undetermined broker outcome" in res["reason"]
        # Exactly one submission attempt, no retry.
        assert mock_gateway_client.place_order.await_count == 1


@pytest.mark.asyncio
async def test_gateway_not_sent_rejects_order(mock_gateway_client, fake_order_store):
    """A connect-phase failure proves no live order exists -> rejection is safe."""
    mock_gateway_client.place_order.side_effect = BrokerOrderNotSentError(
        "ConnectError: Connection refused by gateway"
    )

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client,
            account_id="U1234567",
            supabase_client=fake_order_store,
        )
        res = await adapter.place_order("AAPL", "BUY", notional=18.0)

        assert res["status"] == "rejected"
        assert res["requires_reconciliation"] is False
        assert res["order_id"] is None


@pytest.mark.asyncio
async def test_broker_rejection_maps_to_rejected(mock_gateway_client, fake_order_store):
    """HTTP 200 + error body surfaces as an explicit rejection, not a submission (B2)."""
    mock_gateway_client.place_order.side_effect = BrokerOrderRejectedError(
        "Broker rejected order: error='Insufficient buying power'"
    )

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client,
            account_id="U1234567",
            supabase_client=fake_order_store,
        )
        res = await adapter.place_order("AAPL", "BUY", notional=18.0)

        assert res["status"] == "rejected"
        assert res["order_id"] is None
        assert res["requires_reconciliation"] is False


@pytest.mark.asyncio
async def test_unexpected_exception_is_unknown(mock_gateway_client, fake_order_store):
    """An unexpected failure after dispatch must not be downgraded to a rejection."""
    mock_gateway_client.place_order.side_effect = RuntimeError("boom")

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client,
            account_id="U1234567",
            supabase_client=fake_order_store,
        )
        res = await adapter.place_order("AAPL", "BUY", notional=18.0)

        assert res["status"] == "unknown"
        assert res["requires_reconciliation"] is True


@pytest.mark.asyncio
async def test_missing_order_id_is_unknown_never_placeholder(
    mock_gateway_client, fake_order_store
):
    """No real order ID -> UNKNOWN. The literal "SUBMITTED" must never be an order_id."""
    mock_gateway_client.place_order.return_value = {
        "status": "submitted",
        "order_id": None,
        "raw": [{"foo": "bar"}],
    }

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client,
            account_id="U1234567",
            supabase_client=fake_order_store,
        )
        res = await adapter.place_order("AAPL", "BUY", notional=18.0)

        assert res["status"] == "unknown"
        assert res["order_id"] is None
        assert res["requires_reconciliation"] is True


@pytest.mark.asyncio
async def test_notional_below_min_rejected_locally(mock_gateway_client):
    """Verify order with notional $10.00 (< $15.00 min) is rejected locally without Gateway call."""
    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client, account_id="U1234567"
        )
        res = await adapter.place_order("AAPL", "BUY", notional=10.0)

        assert res["status"] == "rejected"
        assert "outside allowed live trading limits" in res["reason"]
        mock_gateway_client.place_order.assert_not_called()


@pytest.mark.asyncio
async def test_notional_above_max_rejected_locally(mock_gateway_client):
    """Verify order with notional $25.00 (> $20.00 max) is rejected locally without Gateway call."""
    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client, account_id="U1234567"
        )
        res = await adapter.place_order("AAPL", "BUY", notional=25.0)

        assert res["status"] == "rejected"
        assert "outside allowed live trading limits" in res["reason"]
        mock_gateway_client.place_order.assert_not_called()


@pytest.mark.asyncio
async def test_max_concurrent_positions_rejected_locally(mock_gateway_client):
    """Verify order is rejected locally when active positions count equals MAX_LIVE_CONCURRENT_POSITIONS (1)."""
    mock_gateway_client.get_positions.return_value = [
        {"ticker": "MSFT", "position": 1.0, "mktPrice": 400.0, "mktValue": 400.0}
    ]

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client, account_id="U1234567"
        )
        res = await adapter.place_order("AAPL", "BUY", notional=18.0)

        assert res["status"] == "rejected"
        assert "Max concurrent live positions limit reached" in res["reason"]
        mock_gateway_client.place_order.assert_not_called()


@pytest.mark.asyncio
async def test_successful_order_placement(mock_gateway_client, fake_order_store):
    """Verify successful order placement when all checks pass and LIVE_TRADING_ENABLED is True."""
    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client,
            account_id="U1234567",
            supabase_client=fake_order_store,
        )
        res = await adapter.place_order("AAPL", "BUY", notional=18.0)

        assert res["status"] == "submitted"
        assert res["order_id"] == "999888"
        assert res["reason"] is None
        assert res["requires_reconciliation"] is False
        mock_gateway_client.place_order.assert_called_once()


@pytest.mark.asyncio
async def test_client_order_id_is_attached_and_unique(
    mock_gateway_client, fake_order_store
):
    """Each submission carries a fresh client_order_id (cOID) for broker-side idempotency."""
    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client,
            account_id="U1234567",
            supabase_client=fake_order_store,
        )
        first = await adapter.place_order("AAPL", "BUY", notional=18.0)
        second = await adapter.place_order("AAPL", "BUY", notional=18.0)

    sent_payload = mock_gateway_client.place_order.call_args[0][1]
    assert sent_payload["orders"][0]["cOID"] == second["client_order_id"]
    assert first["client_order_id"] != second["client_order_id"]


@pytest.mark.asyncio
async def test_cash_qty_and_quantity_are_mutually_exclusive(
    mock_gateway_client, fake_order_store
):
    """Verify orders do not send both cashQty and quantity simultaneously (P2-4)."""
    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client,
            account_id="U1234567",
            supabase_client=fake_order_store,
        )
        # With notional
        await adapter.place_order("AAPL", "BUY", notional=18.0, quantity=1.0)
        sent_payload = mock_gateway_client.place_order.call_args[0][1]["orders"][0]
        assert sent_payload["cashQty"] == 18.0
        assert sent_payload["quantity"] is None


@pytest.mark.asyncio
async def test_concurrent_place_orders_respect_concurrency_cap(
    mock_gateway_client, fake_order_store
):
    """Verify concurrent place_order calls are serialized by lock so concurrent cap is enforced (B4)."""
    import asyncio

    positions = []

    async def mock_get_positions(*args, **kwargs):
        return list(positions)

    async def mock_place_order(*args, **kwargs):
        await asyncio.sleep(0.01)
        positions.append(
            {
                "symbol": "AAPL",
                "position": 1.0,
                "market_price": 18.0,
                "market_value": 18.0,
            }
        )
        return {
            "status": "submitted",
            "order_id": "111222",
            "reply_confirmed": False,
            "raw": [{"order_id": "111222"}],
        }

    mock_gateway_client.get_positions.side_effect = mock_get_positions
    mock_gateway_client.place_order.side_effect = mock_place_order

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client,
            account_id="U1234567",
            supabase_client=fake_order_store,
        )
        results = await asyncio.gather(
            adapter.place_order("AAPL", "BUY", notional=18.0),
            adapter.place_order("MSFT", "BUY", notional=18.0),
        )

    statuses = [r["status"] for r in results]
    assert "submitted" in statuses
    assert "rejected" in statuses
    assert mock_gateway_client.place_order.call_count == 1


@pytest.mark.asyncio
async def test_get_order_status_parses_lifecycle(mock_gateway_client):
    """Verify get_order_status parses filled_qty, remaining_qty, avg_fill_price and status (B6)."""
    mock_gateway_client.get_order_status.return_value = {
        "order_id": "999888",
        "order_status": "Filled",
        "filled_qty": 1.5,
        "remaining_qty": 0.0,
        "avg_fill_price": 150.25,
    }
    adapter = BrokerExecutionAdapter(
        gateway_client=mock_gateway_client, account_id="U1234567"
    )
    res = await adapter.get_order_status("999888")
    assert res["status"] == "success"
    assert res["order_status"] == "filled"
    assert res["filled_qty"] == 1.5
    assert res["remaining_qty"] == 0.0
    assert res["avg_fill_price"] == 150.25


@pytest.mark.asyncio
async def test_persistence_failure_rejects_live_order_fail_closed(mock_gateway_client):
    """Write-ahead persistence failure with LIVE_TRADING_ENABLED=True must fail closed.

    A live order whose intent row cannot be persisted must never reach the
    broker: the adapter returns ``rejected`` (proven not-sent) with the
    fail-closed reason, and no gateway call is made.
    """
    broken_store = MagicMock(name="broken_order_store")
    broken_upsert = broken_store.table.return_value.upsert.return_value
    broken_upsert.execute.side_effect = RuntimeError("order store unavailable")

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        adapter = BrokerExecutionAdapter(
            gateway_client=mock_gateway_client,
            account_id="U1234567",
            supabase_client=broken_store,
        )
        res = await adapter.place_order("AAPL", "BUY", notional=18.0)

        assert res["status"] == "rejected"
        assert "Order intent persistence failed" in res["reason"]
        assert res["requires_reconciliation"] is False
        mock_gateway_client.place_order.assert_not_called()
