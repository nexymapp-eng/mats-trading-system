"""Unit tests for position reconciliation service and dynamic kill-switch."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.broker_execution.execution_adapter import BrokerExecutionAdapter
from agents.broker_execution.reconciliation import reconcile_positions
from shared import risk_constants


@pytest.fixture
def mock_adapter():
    adapter = MagicMock(spec=BrokerExecutionAdapter)
    adapter.get_open_positions = AsyncMock(
        return_value=[
            {
                "symbol": "AAPL",
                "position": 1.0,
                "market_price": 150.0,
                "market_value": 150.0,
            }
        ]
    )
    return adapter


@pytest.fixture
def mock_supabase():
    sb = MagicMock()
    table_mock = MagicMock()

    # Default trades query mock — must mirror the real trades schema
    # (direction, quantity, remaining_quantity, entry_price; no side/current_price)
    select_query_mock = MagicMock()
    eq_query_mock = MagicMock()
    execute_res_mock = MagicMock()
    execute_res_mock.data = [
        {
            "id": "trade-1",
            "symbol": "AAPL",
            "direction": "buy",
            "quantity": 1.0,
            "remaining_quantity": 1.0,
            "entry_price": 150.0,
        }
    ]

    eq_query_mock.execute.return_value = execute_res_mock
    select_query_mock.eq.return_value = eq_query_mock
    table_mock.select.return_value = select_query_mock
    table_mock.insert.return_value = MagicMock(execute=MagicMock())

    sb.table.return_value = table_mock
    return sb


@pytest.mark.asyncio
async def test_reconciliation_matching_positions(mock_adapter, mock_supabase):
    """Verify reconciliation cycle when DB trades match IBKR positions perfectly."""
    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        res = await reconcile_positions(
            adapter=mock_adapter, supabase_client=mock_supabase
        )

        assert res["status"] == "ok"
        assert res["total_mismatch_usd"] == 0.0
        assert risk_constants.LIVE_TRADING_ENABLED is True


@pytest.mark.asyncio
async def test_reconciliation_mismatch_triggers_killswitch(mock_adapter, mock_supabase):
    """Verify position discrepancy > $1.00 triggers critical system_alert and sets LIVE_TRADING_ENABLED = False."""
    # IBKR has NO open positions, but DB has 1 AAPL trade worth $150 -> $150 mismatch
    mock_adapter.get_open_positions.return_value = []

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        res = await reconcile_positions(
            adapter=mock_adapter, supabase_client=mock_supabase
        )

        assert res["status"] == "mismatch_detected"
        assert res["total_mismatch_usd"] == 150.0

        # Verify LIVE_TRADING_ENABLED was flipped to False
        assert risk_constants.LIVE_TRADING_ENABLED is False

        # Verify critical system_alert was inserted into Supabase
        mock_supabase.table.assert_any_call("system_alerts")


@pytest.mark.asyncio
async def test_reconciliation_short_positions_match(mock_adapter, mock_supabase):
    """Verify SELL (short) DB trades match signed negative IBKR positions.

    IBKR reports shorts as negative quantities while the DB stores a positive
    quantity with direction='sell'. Without sign handling the comparison would
    report a permanent 2x discrepancy and trip the kill-switch.
    """
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {
            "id": "trade-short",
            "symbol": "TSLA",
            "direction": "sell",
            "quantity": 2.0,
            "remaining_quantity": 2.0,
            "entry_price": 250.0,
        }
    ]
    mock_adapter.get_open_positions.return_value = [
        {
            "symbol": "TSLA",
            "position": -2.0,
            "market_price": 260.0,
            "market_value": -520.0,
        }
    ]

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        res = await reconcile_positions(
            adapter=mock_adapter, supabase_client=mock_supabase
        )

        assert res["status"] == "ok"
        assert res["total_mismatch_usd"] == 0.0
        assert risk_constants.LIVE_TRADING_ENABLED is True


@pytest.mark.asyncio
async def test_reconciliation_uses_remaining_quantity(mock_adapter, mock_supabase):
    """Verify partial closes are compared via remaining_quantity, not quantity."""
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {
            "id": "trade-partial",
            "symbol": "AAPL",
            "direction": "buy",
            "quantity": 2.0,
            "remaining_quantity": 0.5,
            "entry_price": 150.0,
        }
    ]
    mock_adapter.get_open_positions.return_value = [
        {"symbol": "AAPL", "position": 0.5, "market_price": 150.0, "market_value": 75.0}
    ]

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        res = await reconcile_positions(
            adapter=mock_adapter, supabase_client=mock_supabase
        )

        assert res["status"] == "ok"
        assert res["total_mismatch_usd"] == 0.0
        assert risk_constants.LIVE_TRADING_ENABLED is True


@pytest.mark.asyncio
async def test_reconciliation_kill_switch_persisted(mock_adapter, mock_supabase):
    """Verify a detected mismatch persists the kill switch to runtime_config."""
    mock_adapter.get_open_positions.return_value = []

    with (
        patch.object(risk_constants, "LIVE_TRADING_ENABLED", True),
        patch(
            "agents.broker_execution.reconciliation.persist_live_trading_enabled",
            return_value=None,
        ) as mock_persist,
    ):
        res = await reconcile_positions(
            adapter=mock_adapter, supabase_client=mock_supabase
        )

        assert res["status"] == "mismatch_detected"
        mock_persist.assert_called_once_with(False)


@pytest.mark.asyncio
async def test_reconciliation_db_query_failure_reports_error_without_killswitch(
    mock_adapter, mock_supabase
):
    """DB fetch failure -> error status, and NO false kill-switch.

    A Supabase outage is not evidence of a broker mismatch. Previously the
    empty DB map made every IBKR position look like a discrepancy and flipped
    LIVE_TRADING_ENABLED off falsely (even when DB and IBKR were actually in
    sync). The cycle must report an error and leave the flag untouched.
    """
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.side_effect = Exception(
        "boom"
    )
    mock_adapter.get_open_positions.return_value = [
        {
            "symbol": "AAPL",
            "position": 1.0,
            "market_price": 150.0,
            "market_value": 150.0,
        }
    ]

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        res = await reconcile_positions(
            adapter=mock_adapter, supabase_client=mock_supabase
        )

        assert res["status"] == "error"
        assert "Supabase" in res["reason"]
        assert res["total_mismatch_usd"] == 0.0
        # Kill-switch must NOT trip: live trading stays enabled.
        assert risk_constants.LIVE_TRADING_ENABLED is True
        # No critical alert is written for a Supabase outage.
        assert not any(
            call.args[0] == "system_alerts"
            for call in mock_supabase.table.call_args_list
        )


@pytest.mark.asyncio
async def test_reconciliation_db_query_failure_no_positions_also_error(
    mock_adapter, mock_supabase
):
    """Even with no IBKR positions, a DB fetch failure is an error, not 'ok'."""
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.side_effect = Exception(
        "boom"
    )
    mock_adapter.get_open_positions.return_value = []

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        res = await reconcile_positions(
            adapter=mock_adapter, supabase_client=mock_supabase
        )

        assert res["status"] == "error"
        assert res["total_mismatch_usd"] == 0.0
        assert risk_constants.LIVE_TRADING_ENABLED is True


@pytest.mark.asyncio
async def test_reconciliation_recent_trade_within_grace_window_ignored(
    mock_adapter, mock_supabase
):
    """A trade registered in DB seconds ago is within grace window and does NOT trip kill-switch (B3)."""
    from datetime import UTC, datetime

    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {
            "id": "trade-new",
            "symbol": "AAPL",
            "direction": "buy",
            "quantity": 1.0,
            "remaining_quantity": 1.0,
            "entry_price": 150.0,
            "created_at": datetime.now(tz=UTC).isoformat(),
        }
    ]
    # IBKR hasn't reflected it yet
    mock_adapter.get_open_positions.return_value = []

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        res = await reconcile_positions(
            adapter=mock_adapter, supabase_client=mock_supabase, grace_seconds=60
        )

        assert res["status"] == "ok"
        assert res["total_mismatch_usd"] == 0.0
        assert risk_constants.LIVE_TRADING_ENABLED is True


@pytest.mark.asyncio
async def test_reconciliation_system_alerts_payload_schema(mock_adapter, mock_supabase):
    """Verify system_alerts insertion payload includes required title and valid category without details key (N1)."""
    from datetime import UTC, datetime, timedelta

    old_time = (datetime.now(tz=UTC) - timedelta(seconds=120)).isoformat()
    mock_supabase.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {
            "id": "trade-old",
            "symbol": "AAPL",
            "direction": "buy",
            "quantity": 1.0,
            "remaining_quantity": 1.0,
            "entry_price": 150.0,
            "created_at": old_time,
        }
    ]
    mock_adapter.get_open_positions.return_value = []

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        res = await reconcile_positions(
            adapter=mock_adapter, supabase_client=mock_supabase, grace_seconds=30
        )
        assert res["status"] == "mismatch_detected"

        # Check system_alerts insert call args
        insert_calls = mock_supabase.table.return_value.insert.call_args_list
        alert_payloads = [c[0][0] for c in insert_calls if "title" in c[0][0]]
        assert len(alert_payloads) == 1
        payload = alert_payloads[0]
        assert payload.get("title")
        assert payload["category"] == "broker_mismatch"
        assert payload["severity"] == "critical"
        assert "details" not in payload  # 'details' column does not exist in schema


@pytest.mark.asyncio
async def test_reconciliation_session_expired_does_not_trip_killswitch(
    mock_adapter, mock_supabase
):
    """An expired IBKR session aborts reconciliation as 'session_expired' without falsely tripping the kill-switch (defect B9)."""
    from agents.broker_execution.ibkr_gateway_client import BrokerSessionExpiredError

    mock_adapter.get_open_positions.side_effect = BrokerSessionExpiredError(
        "HTTP 401 Session Expired"
    )

    with patch.object(risk_constants, "LIVE_TRADING_ENABLED", True):
        res = await reconcile_positions(
            adapter=mock_adapter, supabase_client=mock_supabase
        )

        assert res["status"] == "session_expired"
        assert res["total_mismatch_usd"] == 0.0
        # Kill-switch must NOT be tripped because no actual mismatch was proven!
        assert risk_constants.LIVE_TRADING_ENABLED is True
