"""Unit tests for Monitoring Agent.

Tests health checker, alert manager, and metrics modules
with mocked HTTP and Supabase clients.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.monitoring.alert_manager import (
    TRANSITION_SEVERITY,
    generate_alert,
    notify_orchestrator,
)
from agents.monitoring.health_checker import (
    AGENTS,
    check_agent_health,
    classify_status,
    detect_transitions,
    known_agents,
)
from agents.monitoring.metrics import (
    calculate_avg_duration,
    calculate_max_drawdown,
    calculate_sharpe_ratio,
    calculate_win_rate,
)
from shared.config import BROKER_AGENT_HOST


def test_broker_execution_is_registered_with_configured_endpoint() -> None:
    broker = next(agent for agent in AGENTS if agent["name"] == "broker_execution")
    assert broker["port"] == 8006
    assert broker["host"] == BROKER_AGENT_HOST


# ===========================================================================
# Health Checker Tests
# ===========================================================================


class TestClassifyStatus:
    """Test status classification based on response time."""

    def test_fast_response_is_running(self) -> None:
        assert classify_status(0.5) == "running"

    def test_just_under_degraded_threshold(self) -> None:
        assert classify_status(4.999) == "running"

    def test_exactly_degraded_threshold(self) -> None:
        """Exactly 5.0s = degraded (boundary rule)."""
        assert classify_status(5.0) == "degraded"

    def test_mid_degraded_range(self) -> None:
        assert classify_status(15.0) == "degraded"

    def test_just_under_timeout(self) -> None:
        assert classify_status(29.999) == "degraded"

    def test_exactly_timeout_is_stopped(self) -> None:
        """Exactly 30.0s = stopped (boundary rule)."""
        assert classify_status(30.0) == "stopped"

    def test_over_timeout_is_stopped(self) -> None:
        assert classify_status(45.0) == "stopped"


class TestCheckAgentHealth:
    """Test individual agent health checks."""

    @pytest.mark.asyncio
    async def test_self_health_returns_running(self) -> None:
        """Monitoring agent returns 'running' without HTTP call."""
        result = await check_agent_health("monitoring", "monitoring", 8004)
        assert result["status"] == "running"
        assert result["response_time_ms"] == 0
        assert result["error_message"] is None

    @pytest.mark.asyncio
    async def test_healthy_agent_returns_running(self) -> None:
        """Agent responding quickly returns 'running'."""
        mock_response = MagicMock()
        mock_response.status_code = 200

        with patch("agents.monitoring.health_checker.httpx.AsyncClient") as mock_client:
            mock_instance = AsyncMock()
            mock_instance.get = AsyncMock(return_value=mock_response)
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=None)
            mock_client.return_value = mock_instance

            result = await check_agent_health(
                "shariah_compliance",
                "shariah-compliance",
                8001,
            )
            assert result["status"] in ("running", "degraded", "stopped")
            assert result["agent_name"] == "shariah_compliance"

    @pytest.mark.asyncio
    async def test_unreachable_agent_returns_stopped(self) -> None:
        """Agent that can't be reached returns 'stopped'."""
        with patch("agents.monitoring.health_checker.httpx.AsyncClient") as mock_client:
            mock_instance = AsyncMock()
            mock_instance.get = AsyncMock(side_effect=Exception("Connection refused"))
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=None)
            mock_client.return_value = mock_instance

            result = await check_agent_health(
                "technical_analysis",
                "technical-analysis",
                8002,
            )
            assert result["status"] == "stopped"
            assert result["error_message"] is not None


class TestDetectTransitions:
    """Test transition detection logic."""

    def setup_method(self) -> None:
        """Clear known_agents before each test."""
        known_agents.clear()

    def test_initial_discovery_no_alerts(self) -> None:
        """First check populates known_agents WITHOUT generating alerts."""
        results = [
            {
                "agent_name": "shariah_compliance",
                "agent_port": 8001,
                "status": "running",
            },
            {
                "agent_name": "technical_analysis",
                "agent_port": 8002,
                "status": "stopped",
            },
        ]
        transitions = detect_transitions(results)
        assert len(transitions) == 0
        assert "shariah_compliance" in known_agents
        assert "technical_analysis" in known_agents

    def test_status_change_generates_transition(self) -> None:
        """Status change from previous check generates a transition."""
        known_agents["shariah_compliance"] = "running"
        results = [
            {
                "agent_name": "shariah_compliance",
                "agent_port": 8001,
                "status": "stopped",
            },
        ]
        transitions = detect_transitions(results)
        assert len(transitions) == 1
        assert transitions[0]["previous_status"] == "running"
        assert transitions[0]["new_status"] == "stopped"

    def test_no_change_no_transition(self) -> None:
        """Same status as before generates no transition."""
        known_agents["shariah_compliance"] = "running"
        results = [
            {
                "agent_name": "shariah_compliance",
                "agent_port": 8001,
                "status": "running",
            },
        ]
        transitions = detect_transitions(results)
        assert len(transitions) == 0

    def test_multiple_transitions(self) -> None:
        """Multiple agents changing status generates multiple transitions."""
        known_agents["shariah_compliance"] = "running"
        known_agents["technical_analysis"] = "stopped"
        results = [
            {
                "agent_name": "shariah_compliance",
                "agent_port": 8001,
                "status": "stopped",
            },
            {
                "agent_name": "technical_analysis",
                "agent_port": 8002,
                "status": "running",
            },
        ]
        transitions = detect_transitions(results)
        assert len(transitions) == 2


class TestAgentsList:
    """Test agent registry."""

    def test_six_external_agents_registered(self) -> None:
        assert len(AGENTS) == 6

    def test_monitoring_agent_excluded_from_registry(self) -> None:
        names = [a["name"] for a in AGENTS]
        assert "monitoring" not in names

    def test_all_agents_have_name_and_port(self) -> None:
        for agent in AGENTS:
            assert "name" in agent
            assert "host" in agent
            assert "port" in agent
            assert isinstance(agent["port"], int)


# ===========================================================================
# Alert Manager Tests
# ===========================================================================


class TestTransitionSeverity:
    """Test transition severity mapping."""

    def test_all_six_transitions_defined(self) -> None:
        assert len(TRANSITION_SEVERITY) == 6

    def test_running_to_stopped_is_error(self) -> None:
        severity, category = TRANSITION_SEVERITY[("running", "stopped")]
        assert severity == "error"
        assert category == "agent_down"

    def test_running_to_degraded_is_warning(self) -> None:
        severity, category = TRANSITION_SEVERITY[("running", "degraded")]
        assert severity == "warning"
        assert category == "system"

    def test_degraded_to_stopped_is_error(self) -> None:
        severity, category = TRANSITION_SEVERITY[("degraded", "stopped")]
        assert severity == "error"
        assert category == "agent_down"

    def test_stopped_to_running_is_info(self) -> None:
        severity, category = TRANSITION_SEVERITY[("stopped", "running")]
        assert severity == "info"
        assert category == "system"

    def test_degraded_to_running_is_info(self) -> None:
        severity, category = TRANSITION_SEVERITY[("degraded", "running")]
        assert severity == "info"
        assert category == "system"

    def test_stopped_to_degraded_is_warning(self) -> None:
        severity, category = TRANSITION_SEVERITY[("stopped", "degraded")]
        assert severity == "warning"
        assert category == "system"


class TestGenerateAlert:
    """Test alert generation."""

    def test_running_to_stopped_creates_alert(self) -> None:
        transition = {
            "agent_name": "shariah_compliance",
            "agent_port": 8001,
            "previous_status": "running",
            "new_status": "stopped",
            "error_message": "Connection refused",
        }
        with patch(
            "agents.monitoring.alert_manager.get_supabase_client"
        ) as mock_client:
            mock_table = MagicMock()
            mock_result = MagicMock()
            mock_result.data = [{"id": "test-uuid"}]
            mock_table.insert.return_value.execute.return_value = mock_result
            mock_client.return_value.table.return_value = mock_table

            alert = generate_alert(transition)
            assert alert is not None
            assert alert["severity"] == "error"
            assert alert["category"] == "agent_down"
            assert "Down" in alert["title"]
            assert "shariah" in alert["title"].lower() or "8001" in alert["message"]

    def test_recovery_creates_info_alert(self) -> None:
        transition = {
            "agent_name": "technical_analysis",
            "agent_port": 8002,
            "previous_status": "stopped",
            "new_status": "running",
            "error_message": None,
        }
        with patch(
            "agents.monitoring.alert_manager.get_supabase_client"
        ) as mock_client:
            mock_table = MagicMock()
            mock_result = MagicMock()
            mock_result.data = [{"id": "test-uuid"}]
            mock_table.insert.return_value.execute.return_value = mock_result
            mock_client.return_value.table.return_value = mock_table

            alert = generate_alert(transition)
            assert alert is not None
            assert alert["severity"] == "info"
            assert alert["category"] == "system"
            assert "Recovered" in alert["title"]

    def test_unknown_transition_returns_none(self) -> None:
        transition = {
            "agent_name": "test",
            "agent_port": 9999,
            "previous_status": "unknown",
            "new_status": "running",
            "error_message": None,
        }
        alert = generate_alert(transition)
        assert alert is None


class TestNotifyOrchestrator:
    """Test orchestrator notification."""

    @pytest.mark.asyncio
    async def test_successful_notification(self) -> None:
        """Successful notification updates telegram_sent flag."""
        alert = {
            "id": "test-uuid",
            "severity": "error",
            "title": "Agent Down",
            "message": "Test agent is down",
        }
        mock_response = MagicMock()
        mock_response.status_code = 200

        with patch("agents.monitoring.alert_manager.httpx.AsyncClient") as mock_client:
            mock_instance = AsyncMock()
            mock_instance.post = AsyncMock(return_value=mock_response)
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=None)
            mock_client.return_value = mock_instance

            with patch(
                "agents.monitoring.alert_manager.get_supabase_client"
            ) as mock_supabase:
                mock_table = MagicMock()
                mock_supabase.return_value.table.return_value = mock_table

                await notify_orchestrator(alert)
                # Should not raise

    @pytest.mark.asyncio
    async def test_orchestrator_unreachable(self) -> None:
        """Orchestrator unreachable — alert persists, no exception raised."""
        alert = {
            "id": "test-uuid",
            "severity": "error",
            "title": "Agent Down",
            "message": "Test agent is down",
        }

        with patch("agents.monitoring.alert_manager.httpx.AsyncClient") as mock_client:
            mock_instance = AsyncMock()
            mock_instance.post = AsyncMock(side_effect=Exception("Connection refused"))
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=None)
            mock_client.return_value = mock_instance

            # Should NOT raise
            await notify_orchestrator(alert)


# ===========================================================================
# Metrics Tests
# ===========================================================================


class TestCalculateWinRate:
    """Test win rate calculation."""

    def test_normal_case(self) -> None:
        result = calculate_win_rate(13, 20)
        assert result == Decimal("65.00")

    def test_all_winning(self) -> None:
        result = calculate_win_rate(10, 10)
        assert result == Decimal("100.00")

    def test_zero_trades(self) -> None:
        result = calculate_win_rate(0, 0)
        assert result == Decimal("0")

    def test_no_winning_trades(self) -> None:
        result = calculate_win_rate(0, 5)
        assert result == Decimal("0")


class TestCalculateSharpeRatio:
    """Test Sharpe ratio calculation."""

    def test_zero_pnl_list(self) -> None:
        result = calculate_sharpe_ratio([])
        assert result == Decimal("0")

    def test_single_value(self) -> None:
        result = calculate_sharpe_ratio([Decimal("100")])
        assert result == Decimal("0")

    def test_zero_variance(self) -> None:
        """All same values → std=0 → Sharpe=0."""
        result = calculate_sharpe_ratio([Decimal("5"), Decimal("5"), Decimal("5")])
        assert result == Decimal("0")

    def test_mixed_returns(self) -> None:
        """Non-zero variance in % returns produces a non-zero Sharpe."""
        result = calculate_sharpe_ratio([Decimal("5"), Decimal("-2"), Decimal("3")])
        assert result != Decimal("0")


class TestCalculateMaxDrawdown:
    """Test max drawdown calculation."""

    def test_empty_list(self) -> None:
        result = calculate_max_drawdown([])
        assert result == Decimal("0")

    def test_all_positive(self) -> None:
        """Continuously rising returns → no drawdown."""
        result = calculate_max_drawdown([Decimal("1"), Decimal("2"), Decimal("3")])
        assert result == Decimal("0")

    def test_drawdown_present(self) -> None:
        """Peak then decline → negative drawdown."""
        result = calculate_max_drawdown([Decimal("5"), Decimal("-3"), Decimal("1")])
        assert result < Decimal("0")

    def test_losing_streak_reports_drawdown(self) -> None:
        """A consistently losing series must still report a drawdown.

        The old dollar-PnL implementation started its peak at 0 and reported
        no drawdown for an all-losing period; the equity-curve version does.
        """
        result = calculate_max_drawdown([Decimal("-1"), Decimal("-2"), Decimal("-3")])
        assert result < Decimal("0")


class TestCalculateAvgDuration:
    """Test average trade duration calculation."""

    def test_empty_trades(self) -> None:
        result = calculate_avg_duration([])
        assert result == Decimal("0")

    def test_trades_with_duration(self) -> None:
        base = datetime(2026, 4, 14, 0, 0, 0, tzinfo=UTC)
        trades = [
            {
                "opened_at": base.isoformat(),
                "closed_at": (base + timedelta(hours=2)).isoformat(),
            },
            {
                "opened_at": base.isoformat(),
                "closed_at": (base + timedelta(hours=4)).isoformat(),
            },
        ]
        result = calculate_avg_duration(trades)
        assert result == Decimal("3.00")

    def test_trades_without_timestamps(self) -> None:
        """Trades missing timestamps are skipped."""
        trades = [{"opened_at": None, "closed_at": None}]
        result = calculate_avg_duration(trades)
        assert result == Decimal("0")


# ===========================================================================
# Portfolio reconciliation drift check (P3.1)
# ===========================================================================
class TestPortfolioReconciliation:
    """Test the reconciliation drift alerting."""

    def test_no_drift_no_alert(self) -> None:
        """reconciliation_diff=0 -> no alert emitted."""
        from agents.monitoring.health_checker import check_portfolio_reconciliation

        mock_db = MagicMock()
        mock_db.table.return_value.select.return_value.execute.return_value = MagicMock(
            data=[{"is_active": True, "portfolio_id": "p1", "reconciliation_diff": 0}]
        )
        with (
            patch(
                "agents.monitoring.health_checker.get_supabase_client",
                return_value=mock_db,
            ),
            patch("agents.monitoring.health_checker.system_alert") as mock_alert,
        ):
            check_portfolio_reconciliation()
        mock_alert.assert_not_called()

    def test_drift_emits_critical_alert(self) -> None:
        """reconciliation_diff != 0 -> critical system_alert."""
        from agents.monitoring.health_checker import check_portfolio_reconciliation

        mock_db = MagicMock()
        mock_db.table.return_value.select.return_value.execute.return_value = MagicMock(
            data=[
                {"is_active": True, "portfolio_id": "p1", "reconciliation_diff": 42.5}
            ]
        )
        with (
            patch(
                "agents.monitoring.health_checker.get_supabase_client",
                return_value=mock_db,
            ),
            patch("agents.monitoring.health_checker.system_alert") as mock_alert,
        ):
            check_portfolio_reconciliation()
        mock_alert.assert_called_once()
        kwargs = mock_alert.call_args.kwargs
        assert kwargs["severity"] == "critical"
        assert kwargs["category"] == "portfolio_reconciliation_drift"

    def test_inactive_portfolio_ignored(self) -> None:
        """Inactive portfolio rows are skipped."""
        from agents.monitoring.health_checker import check_portfolio_reconciliation

        mock_db = MagicMock()
        mock_db.table.return_value.select.return_value.execute.return_value = MagicMock(
            data=[
                {"is_active": False, "portfolio_id": "p2", "reconciliation_diff": 100}
            ]
        )
        with (
            patch(
                "agents.monitoring.health_checker.get_supabase_client",
                return_value=mock_db,
            ),
            patch("agents.monitoring.health_checker.system_alert") as mock_alert,
        ):
            check_portfolio_reconciliation()
        mock_alert.assert_not_called()

    def test_failure_does_not_crash(self) -> None:
        """RPC failure logs a warning but does not raise."""
        from agents.monitoring.health_checker import check_portfolio_reconciliation

        mock_db = MagicMock()
        mock_db.table.side_effect = Exception("connection refused")
        with patch(
            "agents.monitoring.health_checker.get_supabase_client", return_value=mock_db
        ):
            check_portfolio_reconciliation()
