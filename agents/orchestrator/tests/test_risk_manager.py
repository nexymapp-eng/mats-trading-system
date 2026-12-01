"""Unit tests for RiskManager — Phase 4 (T027).

Covers:
- check_position_size (2% limit)
- check_concurrent_positions (capital-based)
- check_circuit_breaker (10% daily loss)
- trigger_circuit_breaker (halts portfolio, sends Telegram)
- daily_reset (midnight cron)
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.orchestrator.risk_manager import RiskManager
from agents.orchestrator.scanner import daily_reset

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PORTFOLIO_ID = "portfolio-1"


def _make_db(portfolio=None, trades=None):
    """Return a wired MagicMock Supabase client.

    Args:
        portfolio: dict to override default portfolio row.
        trades: list of dicts with at least 'entry_price' and 'quantity' keys
                representing open trades. If None, no open trades.
    """
    db = MagicMock()
    portfolio_row = {
        "id": PORTFOLIO_ID,
        "current_balance": 100000.0,
        "daily_pnl": 0.0,
        "initial_capital": 100000.0,
        "halt_reason": None,
        "is_trading_halted": False,
    }
    if portfolio:
        portfolio_row.update(portfolio)

    def table_side(name):
        tbl = MagicMock()

        if name == "portfolio":
            # New pattern: .eq("is_active", True).execute() returns list (defect S2)
            tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[portfolio_row]
            )
            tbl.update.return_value.limit.return_value.execute.return_value = MagicMock(
                data=[]
            )

        elif name == "trades":
            # Trades now filtered by TWO .eq() calls: status=open AND portfolio_id (defect S2)
            # MagicMock: .eq().eq().execute() — chained return_value
            tbl.select.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(
                data=trades or [], count=len(trades or [])
            )
            # Also handle single .eq() for check_position_size (no portfolio_id filter needed there)
            tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=trades or [], count=len(trades or [])
            )

        elif name == "system_alerts":
            tbl.insert.return_value.execute.return_value = MagicMock(
                data=[{"id": "alert1"}]
            )

        return tbl

    db.table.side_effect = table_side
    return db


def _trade(entry_price, quantity, remaining_quantity=None):
    """Helper to build an open-trade row dict.

    remaining_quantity mirrors the DB column: None represents a legacy row
    (NULL) where the code must fall back to quantity. An explicit 0 means the
    position was fully closed out by partial exits and must NOT count toward
    deployed capital.
    """
    return {
        "entry_price": float(entry_price),
        "quantity": float(quantity),
        "remaining_quantity": (
            None if remaining_quantity is None else float(remaining_quantity)
        ),
    }


@pytest.fixture(autouse=True)
def patch_optimistic_updates():
    """Bypass shared optimistic-lock internals for unit tests."""

    async def _mock_update(table, record_id, updates, max_retries=1):
        return {"id": record_id, **updates, "version": 2}

    with (
        patch(
            "agents.orchestrator.risk_manager.optimistic_update_with_retry",
            side_effect=_mock_update,
        ),
        patch(
            "agents.orchestrator.scanner.optimistic_update_with_retry",
            side_effect=_mock_update,
        ),
    ):
        yield


# ---------------------------------------------------------------------------
# T027-1: Position size within 2% limit
# ---------------------------------------------------------------------------
async def test_risk_position_size_pass():
    """Balance $100k, 2% = $2000 — check passes, returns correct size."""
    portfolio = {"current_balance": 100000.0}
    db = _make_db(portfolio=portfolio)

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        ok, reason, size = await rm.check_position_size(Decimal("50000"), "crypto")

    assert ok is True
    assert reason == ""
    assert size == Decimal("2000.0")  # 100000 * 0.02


# ---------------------------------------------------------------------------
# T027-2: Concurrent positions — capital-based (replaces old count=5 limit)
# ---------------------------------------------------------------------------
async def test_risk_concurrent_capital_exhausted():
    """Deployed capital at the $30k cap → reject."""
    trades = [_trade(Decimal("6000"), Decimal("1"))] * 5  # 5 * $6,000 = $30,000
    db = _make_db(trades=trades)

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        ok, reason = await rm.check_concurrent_positions()

    assert ok is False
    assert "capital limit reached" in reason


async def test_risk_concurrent_more_than_five_allowed():
    """6 open trades with available capital → pass (old count limit was 5).

    Live MAX_OPEN_POSITIONS_CAPITAL=$10,000 (documented in risk_constants.py).
    6 trades * $1,000 = $6,000 deployed; $10k cap -> $4k available >= min $50.
    """
    trades = [_trade(Decimal("1000"), Decimal("1"))] * 6  # 6 * $1,000 = $6,000
    db = _make_db(trades=trades)

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        ok, _reason = await rm.check_concurrent_positions()

    assert ok is True


async def test_risk_concurrent_sanity_cap():
    """≥ 20 open trades → reject via sanity cap regardless of capital."""
    # Tiny trades so capital isn't the bottleneck
    trades = [_trade(Decimal("1"), Decimal("1"))] * 20
    db = _make_db(trades=trades)

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        ok, reason = await rm.check_concurrent_positions()

    assert ok is False
    assert "sanity cap" in reason


async def test_risk_concurrent_no_open_trades():
    """No open trades → pass with full capital available."""
    db = _make_db(trades=[])

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        ok, _reason = await rm.check_concurrent_positions()

    assert ok is True


async def test_risk_concurrent_uses_remaining_quantity():
    """Partially closed trades must not inflate deployed capital.

    5 trades * $6,000 notional would exhaust the $10k cap, but each has only
    10% remaining → $3,000 deployed → still room to trade.
    """
    trades = [_trade(Decimal("6000"), Decimal("1"), Decimal("0.1"))] * 5
    db = _make_db(trades=trades)

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        ok, _reason = await rm.check_concurrent_positions()

    assert ok is True


# ---------------------------------------------------------------------------
# check_capital_limit — remaining_quantity + actual balance (PART 4)
# ---------------------------------------------------------------------------
async def test_capital_limit_ignores_fully_closed_remaining_quantity():
    """remaining_quantity=0 → trade contributes nothing to deployed capital.

    Without the fix, quantity would be used and the $10k cap would look fully
    consumed, rejecting a perfectly fundable trade.
    """
    trades = [_trade(Decimal("10000"), Decimal("1"), Decimal("0"))]
    db = _make_db(trades=trades)

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        ok, quantity, _reason = await rm.check_capital_limit(
            proposed_quantity=Decimal("0.01"), entry_price=Decimal("50000")
        )

    # Deployed = 0, so the full $500 proposal fits as-is.
    assert ok is True
    assert quantity == Decimal("0.01")


async def test_capital_limit_falls_back_to_quantity_when_remaining_is_null():
    """Legacy rows with NULL remaining_quantity still count via quantity."""
    trades = [_trade(Decimal("9990"), Decimal("1"), None)]
    db = _make_db(trades=trades)

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        ok, quantity, reason = await rm.check_capital_limit(
            proposed_quantity=Decimal("0.01"), entry_price=Decimal("50000")
        )

    # $9,990 of the $10k cap deployed → $10 available < $50 min → reject.
    assert ok is False
    assert quantity == Decimal("0")
    assert "Capital limit reached" in reason


async def test_capital_limit_bounded_by_actual_balance():
    """Available capital is capped by current_balance, not just the strategy cap.

    No trades deployed (cap says $10k free) but the account only holds $300,
    so a $5,000 proposal must be sized down to $300 worth.
    """
    db = _make_db(portfolio={"current_balance": 300.0}, trades=[])

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        ok, quantity, reason = await rm.check_capital_limit(
            proposed_quantity=Decimal("0.1"), entry_price=Decimal("50000")
        )

    assert ok is True
    # 300 / 50000 = 0.006 — sized down to the real balance.
    assert quantity == Decimal("0.006")
    assert "sized down" in reason.lower()


async def test_capital_limit_fails_closed_when_portfolio_missing():
    """get_active_portfolio returning nothing → fail CLOSED, never approve."""
    db = _make_db(trades=[])

    with (
        patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db),
        patch(
            "agents.orchestrator.risk_manager.get_active_portfolio",
            return_value=None,
        ),
    ):
        rm = RiskManager()
        ok, quantity, reason = await rm.check_capital_limit(
            proposed_quantity=Decimal("0.01"), entry_price=Decimal("50000")
        )

    assert ok is False
    assert quantity == Decimal("0")
    assert "portfolio unavailable" in reason


# ---------------------------------------------------------------------------
# T027-3: Circuit breaker — daily loss ≥ 10%
# ---------------------------------------------------------------------------
async def test_risk_circuit_breaker_triggers_on_loss():
    """daily_pnl=-10500, initial=100000 → loss=10.5% → check returns (True, reason)."""
    portfolio = {
        "is_trading_halted": False,
        "daily_pnl": -10500.0,
        "initial_capital": 100000.0,
        "halt_reason": None,
    }
    db = _make_db(portfolio=portfolio)

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        is_halted, reason = await rm.check_circuit_breaker()

    assert is_halted is True
    assert "daily loss" in reason.lower() or "exceeds" in reason.lower()


async def test_risk_circuit_breaker_already_halted():
    """is_trading_halted=True → check immediately returns (True, halt_reason)."""
    portfolio = {
        "is_trading_halted": True,
        "daily_pnl": -5000.0,
        "initial_capital": 100000.0,
        "halt_reason": "Manual halt",
    }
    db = _make_db(portfolio=portfolio)

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        is_halted, reason = await rm.check_circuit_breaker()

    assert is_halted is True
    assert reason == "Manual halt"


async def test_risk_circuit_breaker_below_threshold():
    """daily_pnl=-5000, initial=100000 → loss=5% (below 10%) → (False, '')."""
    portfolio = {
        "is_trading_halted": False,
        "daily_pnl": -5000.0,
        "initial_capital": 100000.0,
        "halt_reason": None,
    }
    db = _make_db(portfolio=portfolio)

    with patch("agents.orchestrator.risk_manager.get_supabase_client", return_value=db):
        rm = RiskManager()
        is_halted, _reason = await rm.check_circuit_breaker()

    assert is_halted is False


# ---------------------------------------------------------------------------
# T027-4: trigger_circuit_breaker → portfolio halted, SystemAlert created
# ---------------------------------------------------------------------------
async def test_risk_trigger_circuit_breaker_halts_portfolio():
    """trigger_circuit_breaker sets is_trading_halted=True and creates SystemAlert."""
    mock_db = _make_db()
    mock_telegram = AsyncMock()
    mock_telegram.send_circuit_breaker_triggered = AsyncMock()

    with (
        patch(
            "agents.orchestrator.risk_manager.get_supabase_client", return_value=mock_db
        ),
        patch("agents.orchestrator.risk_manager.system_alert") as mock_alert,
    ):
        rm = RiskManager(telegram_notifier=mock_telegram)
        await rm.trigger_circuit_breaker(Decimal("-10500"))

    # Portfolio update was called (on any table call)
    mock_db.table.assert_called()
    # System alert created
    mock_alert.assert_called_once()
    call_kwargs = mock_alert.call_args.kwargs
    assert call_kwargs["severity"] == "critical"
    assert call_kwargs["category"] == "circuit_breaker"
    # Telegram notification sent
    mock_telegram.send_circuit_breaker_triggered.assert_called_once_with(
        Decimal("-10500")
    )


# ---------------------------------------------------------------------------
# T027-5: daily_reset — resets portfolio at midnight UTC
# ---------------------------------------------------------------------------
async def test_risk_daily_reset_clears_pnl():
    """daily_reset sets daily_pnl=0 and is_trading_halted=False."""
    portfolio = {"is_trading_halted": False, "daily_pnl": -3000.0}
    db = _make_db(portfolio=portfolio)

    with (
        patch("agents.orchestrator.scanner.get_supabase_client", return_value=db),
        patch(
            "agents.orchestrator.scanner.optimistic_update_with_retry",
            new_callable=AsyncMock,
        ) as mock_update,
    ):
        await daily_reset()

    mock_update.assert_called_once()
    update_payload = mock_update.call_args.kwargs["updates"]
    assert update_payload["is_trading_halted"] is False
    assert update_payload["daily_pnl"] == 0.0


async def test_risk_circuit_breaker_reset_sends_telegram():
    """daily_reset sends Telegram notification when circuit breaker was active."""
    portfolio = {"is_trading_halted": True, "daily_pnl": -10500.0}
    db = _make_db(portfolio=portfolio)

    with (
        patch("agents.orchestrator.scanner.get_supabase_client", return_value=db),
        patch(
            "agents.orchestrator.scanner.optimistic_update_with_retry",
            new_callable=AsyncMock,
        ),
        patch("agents.orchestrator.scanner.TelegramNotifier") as mock_cls,
    ):
        inst = mock_cls.return_value
        inst.send_circuit_breaker_reset = AsyncMock()
        await daily_reset()

    inst.send_circuit_breaker_reset.assert_called_once_with(Decimal("-10500.0"))


# ---------------------------------------------------------------------------
# ATR calculations (pure math — no DB)
# ---------------------------------------------------------------------------
async def test_calculate_stop_loss_buy():
    """BUY: SL = entry - ATR * current stop-loss multiplier."""
    rm = RiskManager()
    sl = rm.calculate_stop_loss(Decimal("50000"), "buy", Decimal("1000"))
    assert sl == Decimal("48000.0")


async def test_calculate_stop_loss_sell():
    """SELL: SL = entry + ATR * current stop-loss multiplier."""
    rm = RiskManager()
    sl = rm.calculate_stop_loss(Decimal("50000"), "sell", Decimal("1000"))
    assert sl == Decimal("52000.0")


async def test_calculate_take_profit_buy():
    """BUY: TP = entry + ATR * 3.0 (2:1 R/R)."""
    rm = RiskManager()
    tp = rm.calculate_take_profit(Decimal("50000"), "buy", Decimal("1000"))
    assert tp == Decimal("53000.0")
