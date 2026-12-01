"""Unit tests for Scanner — Phase 6 (T036)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from agents.orchestrator.scanner import _scan_lock, scan_watchlist

pytestmark = pytest.mark.asyncio

PORTFOLIO_ID = str(uuid4())


def make_mock_db(is_halted=False, watchlist_assets=None):
    db = MagicMock()

    # portfolio check — new pattern: .eq("is_active", True).execute() returns list (defect S2)
    portfolio_row = {"is_trading_halted": is_halted, "id": PORTFOLIO_ID}
    db.table.return_value.select.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[portfolio_row])
    )

    # watchlist
    assets = watchlist_assets or []
    db.table("watchlist").select("*").eq("is_active", True).order(
        "priority", desc=True
    ).execute.return_value = MagicMock(data=assets)

    # watchlist update (last_scanned_at)
    db.table(
        "watchlist"
    ).update.return_value.eq.return_value.execute.return_value = MagicMock(data=[])

    return db


# ---------------------------------------------------------------------------
# T036-1: Circuit breaker active → scan halted
# ---------------------------------------------------------------------------
async def test_scanner_circuit_breaker_halts_scan():
    """CIRCUIT_BREAKER_HALTS_SCANNING=True halts the whole scan cycle.

    The constant was defined but never applied (CODE_REVIEW_FINDINGS 7.5);
    now an active breaker stops the scanner before any report is generated.
    """
    mock_db = make_mock_db(is_halted=True)

    with (
        patch("agents.orchestrator.scanner.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.scanner.WorkflowEngine") as mock_engine,
    ):
        result = await scan_watchlist()

    assert result is None
    mock_engine.assert_not_called()


# ---------------------------------------------------------------------------
# T036-1b: Breaker active but constant off → reports still generated
# ---------------------------------------------------------------------------
async def test_scanner_circuit_breaker_reports_only_when_constant_off():
    """With CIRCUIT_BREAKER_HALTS_SCANNING=False the breaker only gates execution."""
    mock_db = make_mock_db(is_halted=True)

    with (
        patch("agents.orchestrator.scanner.CIRCUIT_BREAKER_HALTS_SCANNING", False),
        patch("agents.orchestrator.scanner.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.scanner.WorkflowEngine") as mock_engine,
    ):
        result = await scan_watchlist()

    assert result is not None
    assert result.assets_scanned == 0
    assert result.reports_generated == 0
    mock_engine.assert_not_called()


# ---------------------------------------------------------------------------
# T036-2: Concurrency lock held → scan skipped with WARNING
# ---------------------------------------------------------------------------
async def test_scanner_concurrency_lock():
    """If _scan_lock is held, scan_watchlist returns None with a WARNING."""
    mock_db = make_mock_db(is_halted=False)

    async def hold_lock_and_scan():
        async with _scan_lock:
            # While lock is held, invoke scan_watchlist from another coroutine
            with patch(
                "agents.orchestrator.scanner.get_supabase_client", return_value=mock_db
            ):
                result = await scan_watchlist()
            return result

    result = await hold_lock_and_scan()
    assert result is None


# ---------------------------------------------------------------------------
# T036-3: Asset exception → scan continues, agent_failures incremented
# ---------------------------------------------------------------------------
async def test_scanner_asset_failure_continues():
    """First asset raises exception → second asset still processed, agent_failures=1."""
    asset1 = {
        "id": str(uuid4()),
        "symbol": "FAILS",
        "asset_type": "crypto",
        "priority": 2,
    }
    asset2 = {
        "id": str(uuid4()),
        "symbol": "AAPL",
        "asset_type": "stock",
        "priority": 1,
    }
    mock_db = make_mock_db(is_halted=False, watchlist_assets=[asset1, asset2])

    # Build two different decision mocks
    good_decision = MagicMock()
    good_decision.action = "HOLD"
    good_decision.rejection_reason = None
    good_decision.trade_executed = False

    engine_instance = MagicMock()
    engine_instance.run_workflow = AsyncMock(
        side_effect=[Exception("Technical agent down"), good_decision]
    )

    with (
        patch("agents.orchestrator.scanner.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.scanner.WorkflowEngine") as mock_engine_cls,
    ):
        mock_engine_cls.return_value.__aenter__ = AsyncMock(
            return_value=engine_instance
        )
        mock_engine_cls.return_value.__aexit__ = AsyncMock(return_value=None)

        result = await scan_watchlist()

    assert result is not None
    assert result.assets_scanned == 2
    assert result.agent_failures == 1
    assert len(result.decisions) == 1
    assert result.decisions[0].symbol == "AAPL"


# ---------------------------------------------------------------------------
# Bonus: Successful scan with two assets
# ---------------------------------------------------------------------------
async def test_scanner_success_two_assets():
    """Two active assets → both processed, ScanResult has 2 decisions."""
    asset1 = {
        "id": str(uuid4()),
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "priority": 2,
    }
    asset2 = {
        "id": str(uuid4()),
        "symbol": "AAPL",
        "asset_type": "stock",
        "priority": 1,
    }
    mock_db = make_mock_db(is_halted=False, watchlist_assets=[asset1, asset2])

    def make_decision(action="HOLD"):
        d = MagicMock()
        d.action = action
        d.rejection_reason = None
        d.trade_executed = False
        return d

    engine_instance = MagicMock()
    engine_instance.run_workflow = AsyncMock(
        side_effect=[make_decision("BUY"), make_decision("HOLD")]
    )

    with (
        patch("agents.orchestrator.scanner.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.scanner.WorkflowEngine") as mock_engine_cls,
    ):
        mock_engine_cls.return_value.__aenter__ = AsyncMock(
            return_value=engine_instance
        )
        mock_engine_cls.return_value.__aexit__ = AsyncMock(return_value=None)

        result = await scan_watchlist()

    assert result is not None
    assert result.assets_scanned == 2
    assert result.agent_failures == 0
    assert result.decisions[0].symbol == "BTCUSDT"
    assert result.decisions[0].action == "BUY"
    assert result.decisions[1].symbol == "AAPL"
    assert result.decisions[1].action == "HOLD"


async def test_scanner_skips_recently_scanned_assets():
    """Recent watchlist rows should not re-run workflow every cycle."""
    recent = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    asset = {
        "id": str(uuid4()),
        "symbol": "BTCUSDT",
        "asset_type": "crypto",
        "priority": 2,
        "scan_interval_minutes": 15,
        "last_scanned_at": recent,
    }
    mock_db = make_mock_db(is_halted=False, watchlist_assets=[asset])

    with (
        patch("agents.orchestrator.scanner.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.scanner.WorkflowEngine") as mock_engine,
    ):
        result = await scan_watchlist()

    assert result is not None
    assert result.assets_scanned == 0
    assert result.reports_generated == 0
    mock_engine.assert_not_called()


async def test_scanner_limits_due_assets_per_cycle():
    """Scanner should spread due symbols across cycles instead of bursting all."""
    stale = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    assets = [
        {
            "id": str(uuid4()),
            "symbol": f"SYM{i}USDT",
            "asset_type": "crypto",
            "priority": i,
            "scan_interval_minutes": 15,
            "last_scanned_at": stale,
        }
        for i in range(6)
    ]
    mock_db = make_mock_db(is_halted=False, watchlist_assets=assets)

    def make_decision():
        d = MagicMock()
        d.action = "HOLD"
        d.rejection_reason = None
        d.trade_executed = False
        return d

    engine_instance = MagicMock()
    engine_instance.run_workflow = AsyncMock(return_value=make_decision())

    with (
        patch("agents.orchestrator.scanner.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.scanner.SCANNER_MAX_ASSETS_PER_CYCLE", 2),
        patch("agents.orchestrator.scanner.WorkflowEngine") as mock_engine_cls,
    ):
        mock_engine_cls.return_value.__aenter__ = AsyncMock(
            return_value=engine_instance
        )
        mock_engine_cls.return_value.__aexit__ = AsyncMock(return_value=None)

        result = await scan_watchlist()

    assert result is not None
    assert result.assets_scanned == 2
    assert engine_instance.run_workflow.await_count == 2
