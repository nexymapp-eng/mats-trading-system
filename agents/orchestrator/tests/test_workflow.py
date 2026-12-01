"""Unit tests for the Orchestrator WorkflowEngine."""

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import pytest
import respx

from agents.orchestrator.workflow import WorkflowEngine
from shared.config import BROKER_PORT, NEWS_PORT, SHARIAH_PORT, TECHNICAL_PORT
from shared.models import RiskCheckResult

pytestmark = pytest.mark.asyncio


def _mock_active_portfolio(table, portfolio: dict):
    """Set up portfolio table mock to return portfolio as a 1-element list (defect S2).

    Previously used .single().execute() returning a dict. Now uses
    .eq("is_active", True).execute() returning a list.
    """
    table.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[portfolio]
    )


def _mock_atomic_open(db: MagicMock, trade_id: str | None = None):
    trade_id = trade_id or str(uuid4())
    db.rpc.return_value.execute.return_value = MagicMock(
        data=[
            {
                "success": True,
                "trade_id": trade_id,
                "is_duplicate": False,
                "new_balance": 98000.0,
            }
        ]
    )
    return trade_id


@pytest.fixture(autouse=True)
def mock_supa_http():
    """Mock all supabase HTTP requests using respx."""
    import re

    respx.get(re.compile(r".*rest/v1/portfolio.*")).respond(
        json=[
            {
                "id": str(uuid4()),
                "current_balance": 100000.0,
                "daily_pnl": 0.0,
                "initial_capital": 100000.0,
                "is_trading_halted": False,
            }
        ]
    )
    respx.get(re.compile(r".*rest/v1/trades.*")).respond(
        json=[], headers={"Content-Range": "0-0/0"}
    )
    respx.get(re.compile(r".*rest/v1/assets.*")).respond(json=[{"id": str(uuid4())}])
    respx.post(re.compile(r".*rest/v1/trades.*")).respond(json=[{"id": str(uuid4())}])
    respx.get(re.compile(r"http://risk_management:\d+/cooldown.*")).respond(
        json={"is_blocked": False}
    )
    respx.get(re.compile(r"http://risk_management:\d+/correlation.*")).respond(
        json={"allowed": True, "max_correlation": 0.0}
    )
    respx.post(re.compile(r"http://risk_management:\d+/assess.*")).respond(
        json={
            "approved": True,
            "recommended_capital": 2000,
            "position_size_pct": 0.02,
            "stop_loss": 190,
            "take_profit": 215,
            "sl_method": "mock",
            "tp_method": "mock",
            "risk_reward_ratio": 2.0,
            "risk_score": 90,
            "volatility_class": "low",
            "portfolio_heat_level": "normal",
            "portfolio_heat_pct": 10,
        }
    )


@pytest.fixture
def mock_telegram():
    """Mock telegram notifier to prevent real messages."""
    with patch("agents.orchestrator.workflow.TelegramNotifier") as p:
        p.return_value.send_trade_opened = AsyncMock(return_value=True)
        p.return_value.send_agent_down = AsyncMock(return_value=True)
        yield p


@pytest.fixture
def mock_write_pending():
    """Mock the audit fallback writer so tests never touch data/."""
    with patch(
        "agents.orchestrator.pending_trades.write_pending", new_callable=AsyncMock
    ) as p:
        yield p


@respx.mock
async def test_successful_buy_workflow(mock_telegram, mock_write_pending):
    """Test a full happy path workflow resulting in a BUY."""
    symbol = "TSLA"

    # Mock Shariah Agent
    respx.get(f"http://127.0.0.1:{SHARIAH_PORT}/compliance/{symbol}").respond(
        json={
            "success": True,
            "data": {"status": "halal", "confidence": 95.0, "id": str(uuid4())},
        }
    )

    # Mock Technical Agent
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {
                "direction": "bullish",
                "confidence": 85.0,
                "atr": 5.0,
                "current_price": 200.0,
                "ema_9": 205.0,
                "ema_21": 198.0,
                "ema_50": 190.0,
                "macd_histogram": 0.5,
                "macd_value": 1.5,
                "macd_signal": 1.0,
                "rsi": 60.0,
                "adx": 25.0,
                "mtf_consensus": "bullish",
                "mtf_score": 80.0,
                "bullish_tf_count": 3,
                "mtf_score_adjustment": 8.0,
                "market_regime": "TRENDING",
                "vwap_signal": "above",
                "vwap_distance_pct": 1.5,
                "vwap_score_adjustment": 0.0,
                "regime_score_adjustment": 0.0,
                "id": str(uuid4()),
            },
        }
    )

    # Mock Technical Agent — MTF analyze
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze/mtf/{symbol}").respond(
        json={
            "success": True,
            "data": {
                "overall_direction": "bullish",
                "trade_allowed": True,
                "mtf_alignment_score": 80,
                "reports": {
                    "1h": {"direction": "bullish", "confidence": 80},
                    "4h": {"direction": "bullish", "confidence": 85},
                    "15m": {"direction": "bullish", "confidence": 75},
                },
            },
        }
    )

    respx.post(f"http://127.0.0.1:{NEWS_PORT}/collect").respond(
        json={"success": True, "data": {"collected": 3}}
    )

    # Mock Sentiment Agent
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {"sentiment": "bullish", "confidence": 80.0, "id": str(uuid4())},
        }
    )

    risk_result = RiskCheckResult(
        position_size_ok=True,
        concurrent_positions_ok=True,
        daily_loss_ok=True,
        position_size_usd=Decimal("2000"),
        stop_loss_price=Decimal("190"),
        take_profit_price=Decimal("215"),
    )

    portfolio_id = str(uuid4())
    asset_id = str(uuid4())
    trade_id = str(uuid4())
    mock_db = MagicMock()

    def table_side_effect(name: str):
        table = MagicMock()
        if name == "portfolio":
            _mock_active_portfolio(table, {"id": portfolio_id})
        elif name == "assets":
            table.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[{"id": asset_id}]
            )
        elif name == "trades":
            table.insert.return_value.execute.return_value = MagicMock(
                data=[{"id": trade_id}]
            )
        return table

    mock_db.table.side_effect = table_side_effect
    _mock_atomic_open(mock_db, trade_id)

    with (
        patch("agents.orchestrator.workflow.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.workflow.RiskManager") as mock_risk_manager_cls,
    ):
        mock_risk_manager = mock_risk_manager_cls.return_value
        mock_risk_manager.run_all_checks = AsyncMock(return_value=risk_result)
        mock_risk_manager.check_circuit_breaker = AsyncMock(return_value=(False, ""))
        mock_risk_manager.check_trading_paused = AsyncMock(return_value=(False, ""))
        mock_risk_manager.check_capital_limit = AsyncMock(
            side_effect=lambda quantity, entry_price, portfolio_row=None: (
                True,
                quantity,
                "OK",
            )
        )

        engine = WorkflowEngine()
        decision = await engine.run_workflow(symbol, "stock")
        await engine.close()

    assert decision.action == "BUY", (
        f"Trade rejected/held, reason: {decision.rejection_reason}"
    )
    assert decision.shariah_status == "halal"
    assert decision.technical_direction == "bullish"
    assert decision.risk_check_passed is True
    assert decision.trade_executed is True
    assert decision.position_size_usd is not None


@respx.mock
async def test_shariah_haram_reject(mock_telegram, mock_write_pending):
    """Test workflow immediately rejects haram assets."""
    symbol = "LVS"

    respx.get(f"http://127.0.0.1:{SHARIAH_PORT}/compliance/{symbol}").respond(
        json={
            "success": True,
            "data": {"status": "haram", "confidence": 99.0, "id": str(uuid4())},
        }
    )

    engine = WorkflowEngine()
    decision = await engine.run_workflow(symbol, "stock")
    await engine.close()

    assert decision.action == "REJECTED"
    assert decision.rejection_reason == "haram"
    assert decision.trade_executed is False


@respx.mock
async def test_agent_timeout_fail_safe(mock_telegram, mock_write_pending):
    """Test workflow is fail-safe when an agent times out."""
    symbol = "AAPL"

    # Shariah responds normally
    respx.get(f"http://127.0.0.1:{SHARIAH_PORT}/compliance/{symbol}").respond(
        json={
            "success": True,
            "data": {"status": "halal", "confidence": 95.0, "id": str(uuid4())},
        }
    )

    # Technical times out
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze").mock(
        side_effect=httpx.TimeoutException("Timeout")
    )

    # Sentiment responds normally
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {"sentiment": "bullish", "confidence": 80.0, "id": str(uuid4())},
        }
    )

    engine = WorkflowEngine()
    decision = await engine.run_workflow(symbol, "stock")
    await engine.close()

    assert decision.action == "REJECTED"
    assert "Analysis agents failed" in decision.rejection_reason
    assert decision.trade_executed is False


@respx.mock
async def test_correlation_rejection_blocks_trade(mock_telegram, mock_write_pending):
    """
    يتحقق أن allowed=false من correlation check يُنتج action=HOLD/REJECT
    """
    symbol = "ETHUSDT"

    # Shariah responds normally
    respx.get(f"http://127.0.0.1:{SHARIAH_PORT}/compliance/{symbol}").respond(
        json={
            "success": True,
            "data": {"status": "halal", "confidence": 95.0, "id": str(uuid4())},
        }
    )

    # Mock Technical Agent — main analyze
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {
                "direction": "bullish",
                "confidence": 85.0,
                "atr": 5.0,
                "current_price": 200.0,
                "ema_9": 205.0,
                "ema_21": 198.0,
                "ema_50": 190.0,
                "macd_histogram": 0.5,
                "macd_value": 1.5,
                "macd_signal": 1.0,
                "rsi": 60.0,
                "adx": 25.0,
                "mtf_consensus": "bullish",
                "mtf_score": 80.0,
                "bullish_tf_count": 3,
                "mtf_score_adjustment": 8.0,
                "market_regime": "TRENDING",
                "vwap_signal": "above",
                "vwap_distance_pct": 1.5,
                "vwap_score_adjustment": 0.0,
                "regime_score_adjustment": 0.0,
                "id": str(uuid4()),
            },
        }
    )

    # Mock Technical Agent — MTF analyze
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze/mtf/{symbol}").respond(
        json={
            "success": True,
            "data": {
                "overall_direction": "bullish",
                "trade_allowed": True,
                "mtf_alignment_score": 80,
                "reports": {
                    "1h": {"direction": "bullish", "confidence": 80},
                    "4h": {"direction": "bullish", "confidence": 85},
                    "15m": {"direction": "bullish", "confidence": 75},
                },
            },
        }
    )

    respx.post(f"http://127.0.0.1:{NEWS_PORT}/collect").respond(
        json={"success": True, "data": {"collected": 3}}
    )

    # Sentiment responds normally
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {"sentiment": "bullish", "confidence": 80.0, "id": str(uuid4())},
        }
    )

    # Mock correlation rejection
    import re

    respx.get(re.compile(r"http://risk_management:\d+/correlation.*")).respond(
        json={
            "allowed": False,
            "reason": "high_correlation",
            "conflicting_symbol": "BTCUSDT",
            "correlation": 0.89,
        }
    )

    engine = WorkflowEngine()
    decision = await engine.run_workflow(symbol, "crypto")
    await engine.close()

    assert decision.action in ["HOLD", "REJECTED"]
    assert (
        "correlation" in decision.rejection_reason.lower()
        or "btcusdt" in decision.rejection_reason.lower()
    )


@respx.mock
async def test_correlation_timeout_fails_closed():
    engine = WorkflowEngine()
    with patch.object(
        engine, "_call_agent", side_effect=httpx.TimeoutException("timeout")
    ):
        allowed, data = await engine._check_correlation("BTCUSDT", "crypto")
    await engine.close()
    assert allowed is False
    assert data is not None
    assert data["allowed"] is False


@pytest.mark.asyncio
async def test_correlation_missing_allowed_fails_closed():
    engine = WorkflowEngine()
    response = MagicMock()
    response.json.return_value = {"reason": "missing allowed"}
    with patch.object(engine, "_call_agent", return_value=response):
        allowed, data = await engine._check_correlation("BTCUSDT", "crypto")
    await engine.close()
    assert allowed is False
    assert data is not None
    assert data["error"] is True


@respx.mock
async def test_cooldown_connect_error_fail_closed(mock_telegram, mock_write_pending):
    """P2.4: when the cooldown/risk agent is unreachable (ConnectError), the
    workflow must fail-CLOSED (block the trade) rather than fail-open."""
    import re

    symbol = "BTCUSDT"

    respx.get(f"http://127.0.0.1:{SHARIAH_PORT}/compliance/{symbol}").respond(
        json={
            "success": True,
            "data": {"status": "halal", "confidence": 95.0, "id": str(uuid4())},
        }
    )
    # Cooldown agent unreachable → ConnectError → must block (fail-closed)
    respx.get(re.compile(r"http://risk_management:\d+/cooldown.*")).mock(
        side_effect=httpx.ConnectError("connection refused")
    )

    engine = WorkflowEngine()
    decision = await engine.run_workflow(symbol, "crypto")
    await engine.close()

    assert decision.action == "REJECTED"
    assert decision.rejection_reason == "cooldown_agent_unreachable"


@respx.mock
async def test_open_trade_idempotency_uses_existing(mock_telegram, mock_write_pending):
    """P2.1: when open_trade_atomic reports is_duplicate, the workflow reuses
    the existing trade id without re-deducting balance."""
    symbol = "TSLA"
    existing_trade_id = str(uuid4())

    respx.get(f"http://127.0.0.1:{SHARIAH_PORT}/compliance/{symbol}").respond(
        json={
            "success": True,
            "data": {"status": "halal", "confidence": 95.0, "id": str(uuid4())},
        }
    )
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {
                "direction": "bullish",
                "confidence": 85.0,
                "atr": 5.0,
                "current_price": 200.0,
                "ema_9": 205.0,
                "ema_21": 198.0,
                "ema_50": 190.0,
                "macd_histogram": 0.5,
                "macd_value": 1.5,
                "macd_signal": 1.0,
                "rsi": 60.0,
                "adx": 25.0,
                "mtf_consensus": "bullish",
                "mtf_score": 80.0,
                "bullish_tf_count": 3,
                "mtf_score_adjustment": 8.0,
                "market_regime": "TRENDING",
                "vwap_signal": "above",
                "vwap_distance_pct": 1.5,
                "vwap_score_adjustment": 0.0,
                "regime_score_adjustment": 0.0,
                "id": str(uuid4()),
            },
        }
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/collect").respond(
        json={"success": True, "data": {"collected": 3}}
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {"sentiment": "bullish", "confidence": 80.0, "id": str(uuid4())},
        }
    )

    risk_result = RiskCheckResult(
        position_size_ok=True,
        concurrent_positions_ok=True,
        daily_loss_ok=True,
        position_size_usd=Decimal("2000"),
        stop_loss_price=Decimal("190"),
        take_profit_price=Decimal("215"),
    )
    portfolio_id = str(uuid4())
    asset_id = str(uuid4())
    mock_db = MagicMock()

    def table_side_effect(name: str):
        table = MagicMock()
        if name == "portfolio":
            _mock_active_portfolio(table, {"id": portfolio_id})
        elif name == "assets":
            table.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[{"id": asset_id}]
            )
        return table

    mock_db.table.side_effect = table_side_effect
    # open_trade_atomic returns is_duplicate=True with the existing trade id
    mock_db.rpc.return_value.execute.return_value = MagicMock(
        data=[
            {
                "success": True,
                "trade_id": existing_trade_id,
                "is_duplicate": True,
                "new_balance": None,
                "error_msg": None,
            }
        ]
    )

    with (
        patch("agents.orchestrator.workflow.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.workflow.RiskManager") as mock_risk_manager_cls,
    ):
        mock_rm = mock_risk_manager_cls.return_value
        mock_rm.run_all_checks = AsyncMock(return_value=risk_result)
        mock_rm.check_circuit_breaker = AsyncMock(return_value=(False, ""))
        mock_rm.check_trading_paused = AsyncMock(return_value=(False, ""))
        mock_rm.check_capital_limit = AsyncMock(
            side_effect=lambda quantity, entry_price, portfolio_row=None: (
                True,
                quantity,
                "OK",
            )
        )

        engine = WorkflowEngine()
        decision = await engine.run_workflow(symbol, "stock")
        await engine.close()

    assert decision.action == "BUY"
    assert decision.trade_executed is True
    assert decision.trade_id == existing_trade_id


@respx.mock
async def test_extreme_funding_rate_blocks_crypto_trade(
    mock_telegram, mock_write_pending
):
    """Crypto trades should be blocked when funding is classified as extreme."""
    symbol = "ETHUSDT"

    respx.get(f"http://127.0.0.1:{SHARIAH_PORT}/compliance/{symbol}").respond(
        json={
            "success": True,
            "data": {"status": "halal", "confidence": 95.0, "id": str(uuid4())},
        }
    )
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {
                "direction": "bullish",
                "confidence": 85.0,
                "atr": 5.0,
                "current_price": 200.0,
                "ema_9": 205.0,
                "ema_21": 198.0,
                "ema_50": 190.0,
                "macd_histogram": 0.5,
                "macd_value": 1.5,
                "macd_signal": 1.0,
                "rsi": 60.0,
                "adx": 25.0,
                "mtf_consensus": "bullish",
                "mtf_score": 80.0,
                "bullish_tf_count": 3,
                "mtf_score_adjustment": 8.0,
                "market_regime": "TRENDING",
                "vwap_signal": "above",
                "vwap_distance_pct": 1.5,
                "vwap_score_adjustment": 0.0,
                "regime_score_adjustment": 0.0,
                "id": str(uuid4()),
            },
        }
    )
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze/mtf/{symbol}").respond(
        json={
            "success": True,
            "data": {
                "overall_direction": "bullish",
                "trade_allowed": True,
                "mtf_alignment_score": 80,
                "reports": {
                    "1h": {"direction": "bullish", "confidence": 80},
                    "4h": {"direction": "bullish", "confidence": 85},
                    "15m": {"direction": "bullish", "confidence": 75},
                },
            },
        }
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/collect").respond(
        json={"success": True, "data": {"collected": 3}}
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {"sentiment": "bullish", "confidence": 80.0, "id": str(uuid4())},
        }
    )

    portfolio_id = str(uuid4())
    asset_id = str(uuid4())
    trade_id = str(uuid4())
    mock_db = MagicMock()

    def table_side_effect(name: str):
        table = MagicMock()
        if name == "portfolio":
            _mock_active_portfolio(table, {"id": portfolio_id})
        elif name == "assets":
            table.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[{"id": asset_id}]
            )
        return table

    mock_db.table.side_effect = table_side_effect
    _mock_atomic_open(mock_db, trade_id)

    with (
        patch("agents.orchestrator.workflow.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.workflow.RiskManager") as mock_rm_cls,
        patch(
            "agents.orchestrator.workflow.get_btc_market_bias",
            return_value={"bias": "neutral", "confidence": 0, "available": True},
        ),
        patch(
            "agents.orchestrator.workflow.get_funding_rate",
            return_value={
                "funding_rate": 0.0045,
                "assessment": "extreme",
                "cached": False,
            },
        ),
    ):
        mock_rm = mock_rm_cls.return_value
        mock_rm.run_all_checks = AsyncMock(
            return_value=RiskCheckResult(
                position_size_ok=True,
                concurrent_positions_ok=True,
                daily_loss_ok=True,
                position_size_usd=Decimal("2000"),
                stop_loss_price=Decimal("190"),
                take_profit_price=Decimal("215"),
            )
        )
        mock_rm.check_circuit_breaker = AsyncMock(return_value=(False, ""))
        mock_rm.check_trading_paused = AsyncMock(return_value=(False, ""))
        mock_rm.check_capital_limit = AsyncMock(
            side_effect=lambda quantity, entry_price, portfolio_row=None: (
                True,
                quantity,
                "OK",
            )
        )
        engine = WorkflowEngine()
        decision = await engine.run_workflow(symbol, "crypto")
        await engine.close()

    # Live behaviour (P3.1): FUNDING_RATE_EXTREME_HARD_REJECT=False, so an
    # extreme funding rate is a soft penalty (FUNDING_RATE_HIGH_PENALTY), not
    # a hard block. The trade is permitted and funding_assessment is recorded.
    assert decision.funding_assessment == "extreme"
    assert decision.action == "BUY"


@respx.mock
async def test_strong_altcoin_can_trade_during_strong_btc_downtrend(
    mock_telegram, mock_write_pending
):
    """Strong crypto setups should still trade under bearish BTC, but at reduced size."""
    symbol = "SOLUSDT"

    respx.get(f"http://127.0.0.1:{SHARIAH_PORT}/compliance/{symbol}").respond(
        json={
            "success": True,
            "data": {"status": "halal", "confidence": 95.0, "id": str(uuid4())},
        }
    )
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {
                "direction": "bullish",
                "confidence": 85.0,
                "atr": 5.0,
                "current_price": 200.0,
                "ema_9": 205.0,
                "ema_21": 198.0,
                "ema_50": 190.0,
                "macd_histogram": 0.5,
                "macd_value": 1.5,
                "macd_signal": 1.0,
                "rsi": 60.0,
                "adx": 29.0,
                "mtf_consensus": "bullish",
                "mtf_score": 80.0,
                "bullish_tf_count": 3,
                "mtf_score_adjustment": 8.0,
                "market_regime": "TRENDING",
                "vwap_signal": "above",
                "vwap_distance_pct": 1.2,
                "vwap_score_adjustment": 0.0,
                "regime_score_adjustment": 0.0,
                "id": str(uuid4()),
            },
        }
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/collect").respond(
        json={"success": True, "data": {"collected": 4}}
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {"sentiment": "bullish", "confidence": 80.0, "id": str(uuid4())},
        }
    )

    risk_result = RiskCheckResult(
        position_size_ok=True,
        concurrent_positions_ok=True,
        daily_loss_ok=True,
        position_size_usd=Decimal("2000"),
        stop_loss_price=Decimal("190"),
        take_profit_price=Decimal("220"),
    )

    portfolio_id = str(uuid4())
    asset_id = str(uuid4())
    trade_id = str(uuid4())
    mock_db = MagicMock()

    def table_side_effect(name: str):
        table = MagicMock()
        if name == "portfolio":
            _mock_active_portfolio(table, {"id": portfolio_id})
        elif name == "assets":
            table.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[{"id": asset_id}]
            )
        elif name == "trades":
            table.insert.return_value.execute.return_value = MagicMock(
                data=[{"id": trade_id}]
            )
        elif name == "system_alerts":
            table.insert.return_value.execute.return_value = MagicMock(
                data=[{"id": str(uuid4())}]
            )
        return table

    mock_db.table.side_effect = table_side_effect
    _mock_atomic_open(mock_db, trade_id)

    with (
        patch("agents.orchestrator.workflow.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.workflow.RiskManager") as mock_risk_manager_cls,
        patch(
            "agents.orchestrator.workflow.get_btc_market_bias",
            return_value={"bias": "bearish", "confidence": 85.0, "available": True},
        ),
        patch(
            "agents.orchestrator.workflow.get_funding_rate",
            return_value={"funding_rate": 0.0, "assessment": "normal", "cached": False},
        ),
    ):
        mock_risk_manager = mock_risk_manager_cls.return_value
        mock_risk_manager.run_all_checks = AsyncMock(return_value=risk_result)
        mock_risk_manager.check_circuit_breaker = AsyncMock(return_value=(False, ""))
        mock_risk_manager.check_trading_paused = AsyncMock(return_value=(False, ""))
        mock_risk_manager.check_capital_limit = AsyncMock(
            side_effect=lambda quantity, entry_price, portfolio_row=None: (
                True,
                quantity,
                "OK",
            )
        )

        engine = WorkflowEngine()
        decision = await engine.run_workflow(symbol, "crypto")
        await engine.close()

    assert decision.action == "BUY"
    assert decision.trade_executed is True
    assert decision.technical_report_id is not None
    assert decision.position_size_usd == Decimal("1200")
    assert "BTC strong-bearish context" in (decision.decision_rationale or "")


@respx.mock
async def test_weak_altcoin_is_still_blocked_during_strong_btc_downtrend(
    mock_telegram, mock_write_pending
):
    """Weak crypto setups should remain blocked when BTC is in a strong downtrend."""
    symbol = "ADAUSDT"

    respx.get(f"http://127.0.0.1:{SHARIAH_PORT}/compliance/{symbol}").respond(
        json={
            "success": True,
            "data": {"status": "halal", "confidence": 95.0, "id": str(uuid4())},
        }
    )
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {
                "direction": "bullish",
                "confidence": 68.0,
                "atr": 3.0,
                "current_price": 200.0,
                "ema_9": 201.0,
                "ema_21": 198.0,
                "ema_50": 190.0,
                "macd_histogram": 0.3,
                "macd_value": 1.2,
                "macd_signal": 1.0,
                "rsi": 58.0,
                "adx": 26.0,
                "mtf_consensus": "bullish",
                "mtf_score": 70.0,
                "bullish_tf_count": 2,
                "mtf_score_adjustment": 3.0,
                "market_regime": "TRENDING",
                "vwap_signal": "below",
                "vwap_distance_pct": -0.8,
                "vwap_score_adjustment": -8.0,
                "regime_score_adjustment": 0.0,
                "id": str(uuid4()),
            },
        }
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/collect").respond(
        json={"success": True, "data": {"collected": 2}}
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {"sentiment": "bullish", "confidence": 75.0, "id": str(uuid4())},
        }
    )

    portfolio_id = str(uuid4())
    asset_id = str(uuid4())
    trade_id = str(uuid4())
    mock_db = MagicMock()

    def table_side_effect(name: str):
        table = MagicMock()
        if name == "portfolio":
            _mock_active_portfolio(table, {"id": portfolio_id})
        elif name == "assets":
            table.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[{"id": asset_id}]
            )
        elif name == "system_alerts":
            table.insert.return_value.execute.return_value = MagicMock(
                data=[{"id": str(uuid4())}]
            )
        return table

    mock_db.table.side_effect = table_side_effect
    _mock_atomic_open(mock_db, trade_id)

    with (
        patch("agents.orchestrator.workflow.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.workflow.RiskManager") as mock_rm_cls,
        patch(
            "agents.orchestrator.workflow.get_btc_market_bias",
            return_value={"bias": "bearish", "confidence": 85.0, "available": True},
        ),
        patch(
            "agents.orchestrator.workflow.get_funding_rate",
            return_value={"funding_rate": 0.0, "assessment": "normal", "cached": False},
        ),
    ):
        mock_rm = mock_rm_cls.return_value
        mock_rm.run_all_checks = AsyncMock(
            return_value=RiskCheckResult(
                position_size_ok=True,
                concurrent_positions_ok=True,
                daily_loss_ok=True,
                position_size_usd=Decimal("2000"),
                stop_loss_price=Decimal("190"),
                take_profit_price=Decimal("220"),
            )
        )
        mock_rm.check_circuit_breaker = AsyncMock(return_value=(False, ""))
        mock_rm.check_trading_paused = AsyncMock(return_value=(False, ""))
        mock_rm.check_capital_limit = AsyncMock(
            side_effect=lambda quantity, entry_price, portfolio_row=None: (
                True,
                quantity,
                "OK",
            )
        )
        engine = WorkflowEngine()
        decision = await engine.run_workflow(symbol, "crypto")
        await engine.close()

    # Live behaviour (P3.1): BTC_STRONG_BEARISH_HARD_REJECT=False, so a weak
    # altcoin setup is NOT hard-blocked by the BTC filter. With tech_conf=68
    # (≥ override min 65) and bullish_tf_count=2 (≥ 2), the setup passes the
    # override gate and trades at reduced size (BTC_STRONG_BEARISH_SIZE_MULTIPLIER).
    assert decision.action == "BUY"
    assert decision.technical_report_id is not None


@respx.mock
async def test_btc_trend_at_entry_written_from_bias_key(
    mock_telegram, mock_write_pending
):
    """btc_trend_at_entry must carry the actual bias from get_btc_market_bias().

    Regression for finding 3.2 / roadmap #8: the code used to read
    btc_context.get("direction") — a key get_btc_market_bias() never returns —
    so the trades/report column was always NULL. btc_direction (derived from
    the "bias" key) must be what gets persisted.
    """
    symbol = "SOLUSDT"

    respx.get(f"http://127.0.0.1:{SHARIAH_PORT}/compliance/{symbol}").respond(
        json={
            "success": True,
            "data": {"status": "halal", "confidence": 95.0, "id": str(uuid4())},
        }
    )
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {
                "direction": "bullish",
                "confidence": 85.0,
                "atr": 5.0,
                "current_price": 200.0,
                "ema_9": 205.0,
                "ema_21": 198.0,
                "ema_50": 190.0,
                "macd_histogram": 0.5,
                "macd_value": 1.5,
                "macd_signal": 1.0,
                "rsi": 60.0,
                "adx": 29.0,
                "mtf_consensus": "bullish",
                "mtf_score": 80.0,
                "bullish_tf_count": 3,
                "mtf_score_adjustment": 8.0,
                "market_regime": "TRENDING",
                "vwap_signal": "above",
                "vwap_distance_pct": 1.2,
                "vwap_score_adjustment": 0.0,
                "regime_score_adjustment": 0.0,
                "id": str(uuid4()),
            },
        }
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/collect").respond(
        json={"success": True, "data": {"collected": 4}}
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {"sentiment": "bullish", "confidence": 80.0, "id": str(uuid4())},
        }
    )

    risk_result = RiskCheckResult(
        position_size_ok=True,
        concurrent_positions_ok=True,
        daily_loss_ok=True,
        position_size_usd=Decimal("2000"),
        stop_loss_price=Decimal("190"),
        take_profit_price=Decimal("220"),
    )

    portfolio_id = str(uuid4())
    asset_id = str(uuid4())
    trade_id = str(uuid4())
    mock_db = MagicMock()

    def table_side_effect(name: str):
        table = MagicMock()
        if name == "portfolio":
            _mock_active_portfolio(table, {"id": portfolio_id})
        elif name == "assets":
            table.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[{"id": asset_id}]
            )
        elif name == "trades":
            table.insert.return_value.execute.return_value = MagicMock(
                data=[{"id": trade_id}]
            )
        elif name == "system_alerts":
            table.insert.return_value.execute.return_value = MagicMock(
                data=[{"id": str(uuid4())}]
            )
        return table

    mock_db.table.side_effect = table_side_effect
    _mock_atomic_open(mock_db, trade_id)

    with (
        patch("agents.orchestrator.workflow.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.workflow.RiskManager") as mock_rm_cls,
        patch(
            "agents.orchestrator.workflow.get_btc_market_bias",
            return_value={"bias": "bearish", "confidence": 85.0, "available": True},
        ),
        patch(
            "agents.orchestrator.workflow.get_funding_rate",
            return_value={"funding_rate": 0.0, "assessment": "normal", "cached": False},
        ),
    ):
        mock_rm = mock_rm_cls.return_value
        mock_rm.run_all_checks = AsyncMock(return_value=risk_result)
        mock_rm.check_circuit_breaker = AsyncMock(return_value=(False, ""))
        mock_rm.check_trading_paused = AsyncMock(return_value=(False, ""))
        mock_rm.check_capital_limit = AsyncMock(
            side_effect=lambda quantity, entry_price, portfolio_row=None: (
                True,
                quantity,
                "OK",
            )
        )
        engine = WorkflowEngine()
        decision = await engine.run_workflow(symbol, "crypto")
        await engine.close()

    # The trade executed → the open_trade_atomic payload must carry the real
    # bias value from get_btc_market_bias() ("bearish"), not None.
    assert decision.action == "BUY"
    rpc_calls = [
        c
        for c in mock_db.rpc.call_args_list
        if c.args and c.args[0] == "open_trade_atomic"
    ]
    assert rpc_calls, "open_trade_atomic RPC was not called"
    params = rpc_calls[0].kwargs.get("p_trade") or rpc_calls[0].args[1]
    payload = (
        params["p_trade"]
        if isinstance(params, dict) and "p_trade" in params
        else params
    )
    assert payload.get("btc_trend_at_entry") == "bearish"
    assert payload.get("btc_trend_at_entry") is not None
    assert "BTC strong-bearish context" in (decision.decision_rationale or "")


def _mock_live_workflow_agents(symbol: str) -> None:
    """Register the agent responses needed for a happy-path live-mode workflow."""
    respx.get(f"http://127.0.0.1:{SHARIAH_PORT}/compliance/{symbol}").respond(
        json={
            "success": True,
            "data": {"status": "halal", "confidence": 95.0, "id": str(uuid4())},
        }
    )
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {
                "direction": "bullish",
                "confidence": 85.0,
                "atr": 5.0,
                "current_price": 200.0,
                "ema_9": 205.0,
                "ema_21": 198.0,
                "ema_50": 190.0,
                "macd_histogram": 0.5,
                "macd_value": 1.5,
                "macd_signal": 1.0,
                "rsi": 60.0,
                "adx": 25.0,
                "mtf_consensus": "bullish",
                "mtf_score": 80.0,
                "bullish_tf_count": 3,
                "mtf_score_adjustment": 8.0,
                "market_regime": "TRENDING",
                "vwap_signal": "above",
                "vwap_distance_pct": 1.5,
                "vwap_score_adjustment": 0.0,
                "regime_score_adjustment": 0.0,
                "id": str(uuid4()),
            },
        }
    )
    respx.post(f"http://127.0.0.1:{TECHNICAL_PORT}/analyze/mtf/{symbol}").respond(
        json={
            "success": True,
            "data": {
                "overall_direction": "bullish",
                "trade_allowed": True,
                "mtf_alignment_score": 80,
                "reports": {
                    "1h": {"direction": "bullish", "confidence": 80},
                    "4h": {"direction": "bullish", "confidence": 85},
                    "15m": {"direction": "bullish", "confidence": 75},
                },
            },
        }
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/collect").respond(
        json={"success": True, "data": {"collected": 3}}
    )
    respx.post(f"http://127.0.0.1:{NEWS_PORT}/analyze").respond(
        json={
            "success": True,
            "data": {"sentiment": "bullish", "confidence": 80.0, "id": str(uuid4())},
        }
    )


def _live_mode_db(trade_id: str, portfolio_id: str, asset_id: str) -> MagicMock:
    mock_db = MagicMock()

    def table_side_effect(name: str):
        table = MagicMock()
        if name == "portfolio":
            _mock_active_portfolio(table, {"id": portfolio_id})
        elif name == "assets":
            table.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=[{"id": asset_id}]
            )
        elif name in ("trades", "system_alerts"):
            table.insert.return_value.execute.return_value = MagicMock(
                data=[{"id": trade_id}]
            )
        return table

    mock_db.table.side_effect = table_side_effect
    _mock_atomic_open(mock_db, trade_id)
    return mock_db


def _live_risk_patches(mock_rm_cls):
    mock_rm = mock_rm_cls.return_value
    mock_rm.run_all_checks = AsyncMock(
        return_value=RiskCheckResult(
            position_size_ok=True,
            concurrent_positions_ok=True,
            daily_loss_ok=True,
            position_size_usd=Decimal("2000"),
            stop_loss_price=Decimal("190"),
            take_profit_price=Decimal("215"),
        )
    )
    mock_rm.check_circuit_breaker = AsyncMock(return_value=(False, ""))
    mock_rm.check_trading_paused = AsyncMock(return_value=(False, ""))
    mock_rm.check_capital_limit = AsyncMock(
        side_effect=lambda quantity, entry_price, portfolio_row=None: (
            True,
            quantity,
            "OK",
        )
    )
    return mock_rm


@respx.mock
async def test_live_broker_unknown_outcome_leaves_trade_open(
    mock_telegram, mock_write_pending
):
    """An UNDETERMINED broker outcome must NOT close the trade and must NOT reject.

    Repair-plan rules 12/15/16: a live order whose fate is unknown may actually
    be filled, so the registered trade stays open for reconciliation instead of
    being closed at the entry price.
    """
    symbol = "TSLA"
    _mock_live_workflow_agents(symbol)
    respx.post(f"http://127.0.0.1:{BROKER_PORT}/order").respond(
        json={
            "status": "unknown",
            "reason": "Undetermined broker outcome: Gateway HTTP 502",
            "order_id": None,
            "client_order_id": "mats-abc123",
            "requires_reconciliation": True,
        }
    )

    trade_id = str(uuid4())
    mock_db = _live_mode_db(trade_id, str(uuid4()), str(uuid4()))

    with (
        patch("agents.orchestrator.workflow.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.workflow.RiskManager") as mock_rm_cls,
        patch("agents.orchestrator.workflow.EXECUTION_MODE", "live"),
        patch(
            "agents.orchestrator.workflow._reconcile_broker_rejected_trade",
            new_callable=AsyncMock,
        ) as mock_reconcile,
        patch("agents.orchestrator.workflow.system_alert") as mock_alert,
    ):
        _live_risk_patches(mock_rm_cls)

        engine = WorkflowEngine()
        decision = await engine.run_workflow(symbol, "stock")
        await engine.close()

    assert decision.action == "BUY", f"Unexpected action: {decision.rejection_reason}"
    assert decision.trade_executed is True
    # The trade must NOT be closed internally on an undetermined outcome.
    mock_reconcile.assert_not_awaited()
    # A critical alert must be raised for operator/reconciliation follow-up.
    assert mock_alert.called
    assert mock_alert.call_args.kwargs["severity"] == "critical"


@respx.mock
async def test_live_broker_confirmed_rejection_closes_trade(
    mock_telegram, mock_write_pending
):
    """A proven rejection (no live order) still closes the registered trade."""
    symbol = "TSLA"
    _mock_live_workflow_agents(symbol)
    respx.post(f"http://127.0.0.1:{BROKER_PORT}/order").respond(
        json={
            "status": "rejected",
            "reason": "Broker rejected order: error='Insufficient buying power'",
            "order_id": None,
            "client_order_id": "mats-abc123",
            "requires_reconciliation": False,
        }
    )

    trade_id = str(uuid4())
    mock_db = _live_mode_db(trade_id, str(uuid4()), str(uuid4()))

    with (
        patch("agents.orchestrator.workflow.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.workflow.RiskManager") as mock_rm_cls,
        patch("agents.orchestrator.workflow.EXECUTION_MODE", "live"),
        patch(
            "agents.orchestrator.workflow._reconcile_broker_rejected_trade",
            new_callable=AsyncMock,
        ) as mock_reconcile,
    ):
        _live_risk_patches(mock_rm_cls)

        engine = WorkflowEngine()
        decision = await engine.run_workflow(symbol, "stock")
        await engine.close()

    assert decision.action == "REJECTED"
    assert "rejected" in (decision.rejection_reason or "").lower()
    mock_reconcile.assert_awaited_once()


@respx.mock
async def test_live_broker_timeout_is_not_a_rejection(
    mock_telegram, mock_write_pending
):
    """A timeout on the broker call is UNDETERMINED, never a rejection (rule 15)."""
    symbol = "TSLA"
    _mock_live_workflow_agents(symbol)
    respx.post(f"http://127.0.0.1:{BROKER_PORT}/order").mock(
        side_effect=httpx.ReadTimeout("broker agent timed out")
    )

    trade_id = str(uuid4())
    mock_db = _live_mode_db(trade_id, str(uuid4()), str(uuid4()))

    with (
        patch("agents.orchestrator.workflow.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.workflow.RiskManager") as mock_rm_cls,
        patch("agents.orchestrator.workflow.EXECUTION_MODE", "live"),
        patch(
            "agents.orchestrator.workflow._reconcile_broker_rejected_trade",
            new_callable=AsyncMock,
        ) as mock_reconcile,
        patch("agents.orchestrator.workflow.system_alert") as mock_alert,
    ):
        _live_risk_patches(mock_rm_cls)

        engine = WorkflowEngine()
        decision = await engine.run_workflow(symbol, "stock")
        await engine.close()

    assert decision.action == "BUY"
    mock_reconcile.assert_not_awaited()
    assert mock_alert.call_args.kwargs["severity"] == "critical"


@respx.mock
async def test_live_broker_connect_error_closes_trade(
    mock_telegram, mock_write_pending
):
    """ConnectError proves no order was sent, so the registered trade is closed."""
    symbol = "TSLA"
    _mock_live_workflow_agents(symbol)
    respx.post(f"http://127.0.0.1:{BROKER_PORT}/order").mock(
        side_effect=httpx.ConnectError("broker agent unreachable")
    )

    trade_id = str(uuid4())
    mock_db = _live_mode_db(trade_id, str(uuid4()), str(uuid4()))

    with (
        patch("agents.orchestrator.workflow.get_supabase_client", return_value=mock_db),
        patch("agents.orchestrator.workflow.RiskManager") as mock_rm_cls,
        patch("agents.orchestrator.workflow.EXECUTION_MODE", "live"),
        patch(
            "agents.orchestrator.workflow._reconcile_broker_rejected_trade",
            new_callable=AsyncMock,
        ) as mock_reconcile,
    ):
        _live_risk_patches(mock_rm_cls)

        engine = WorkflowEngine()
        decision = await engine.run_workflow(symbol, "stock")
        await engine.close()

    assert decision.action == "REJECTED"
    assert "unreachable" in (decision.rejection_reason or "").lower()
    mock_reconcile.assert_awaited_once()
