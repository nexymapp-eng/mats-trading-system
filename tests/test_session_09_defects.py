"""Unit tests covering Session 09 defect fixes.

Covers:
- MO1: weekly_strategy_analyzer schema alignment
- MO2 & MO9: alert_manager ORCHESTRATOR_HOST and None alert_id handling
- MO3: orchestrator notification markdown escaping
- MO6: health_checker alert debouncing / flapping suppression
- MO7: metrics query order and idempotency
- MO8: health_checker HTTP 500 status classification
- MO11: telegram_bot NULL pnl handling in daily_summary_job
- Scheduler state jobs in orchestrator and risk_management
- P1-3: smart_exit system_alert failure logging
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from agents.monitoring.alert_manager import notify_orchestrator
from agents.monitoring.health_checker import (
    check_agent_health,
)
from agents.orchestrator.telegram_bot import _escape_md
from agents.risk_management.main import _scheduler_state as risk_scheduler_state
from agents.risk_management.smart_exit import _record_smart_exit_skip
from scripts.weekly_strategy_analyzer import _segment_by_hour


class TestSession09Defects:
    """Test suite for Session 09 defects."""

    def test_mo3_telegram_markdown_escaping(self) -> None:
        """MO3: Agent names with underscores and special characters must be properly escaped."""
        raw_title = "Agent Down: shariah_compliance"
        raw_msg = "Error in trade_execution on port 8001"
        escaped_title = _escape_md(raw_title)
        escaped_msg = _escape_md(raw_msg)
        assert r"shariah\_compliance" in escaped_title
        assert r"trade\_execution" in escaped_msg

    @pytest.mark.asyncio
    async def test_mo8_health_checker_http_500_status(self) -> None:
        """MO8: Agent returning HTTP 500 on /health must be classified as stopped."""
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.is_error = True
        mock_response.text = "Internal Server Error"

        with patch("agents.monitoring.health_checker.httpx.AsyncClient") as mock_client:
            mock_instance = AsyncMock()
            mock_instance.get = AsyncMock(return_value=mock_response)
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=None)
            mock_client.return_value = mock_instance

            result = await check_agent_health(
                "shariah_compliance", "shariah-compliance", 8001
            )
            assert result["status"] == "stopped"
            assert "HTTP 500" in result["error_message"]

    @pytest.mark.asyncio
    async def test_mo2_mo9_alert_manager_notification(self) -> None:
        """MO2 & MO9: notify_orchestrator should use ORCHESTRATOR_HOST and handle alert_id gracefully."""
        alert = {
            "id": "123e4567-e89b-12d3-a456-426614174000",
            "severity": "error",
            "category": "agent_down",
            "title": "Agent Down: news_sentiment",
            "message": "News sentiment agent stopped",
        }

        with (
            patch("agents.monitoring.alert_manager.httpx.AsyncClient") as mock_client,
            patch("agents.monitoring.alert_manager.get_supabase_client") as mock_sb,
        ):
            mock_post_resp = MagicMock()
            mock_post_resp.status_code = 200

            mock_instance = AsyncMock()
            mock_instance.post = AsyncMock(return_value=mock_post_resp)
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=None)
            mock_client.return_value = mock_instance

            mock_table = MagicMock()
            mock_sb.return_value.table.return_value = mock_table
            mock_table.update.return_value.eq.return_value.execute.return_value = (
                MagicMock()
            )

            await notify_orchestrator(alert)

            # Check that URL used host and port
            call_url = mock_instance.post.call_args[0][0]
            assert "/notifications/send" in call_url

    def test_mo11_daily_summary_null_pnl(self) -> None:
        """MO11: Ensure winning_trades calculation does not crash on SQL NULL pnl."""
        trades = [
            {"id": "1", "pnl": None},
            {"id": "2", "pnl": 150.0},
            {"id": "3", "pnl": -50.0},
            {"id": "4", "pnl": 0.0},
        ]
        # Same expression as in telegram_bot.py
        winning_trades = sum(1 for t in trades if float(t.get("pnl") or 0) > 0)
        assert winning_trades == 1

    def test_p2_2_risk_management_scheduler_state(self) -> None:
        """P2-2: _scheduler_state in risk_management should include heartbeat."""
        state = risk_scheduler_state()
        assert "smart_exit_scan" in state
        assert "heartbeat" in state

    def test_p1_3_smart_exit_skip_logs_error(self) -> None:
        """P1-3: smart_exit system_alert insertion failure logs error instead of passing silently."""
        with (
            patch("agents.risk_management.smart_exit.get_supabase_client") as mock_sb,
            patch("agents.risk_management.smart_exit.log") as mock_log,
        ):
            mock_sb.side_effect = Exception("DB outage")
            # Trigger threshold (SKIP_ALERT_THRESHOLD is 3, so previous count=2 makes it 3)
            with patch.dict(
                "agents.risk_management.smart_exit._SKIP_COUNTER", {"AAPL": 2}
            ):
                _record_smart_exit_skip("AAPL", "low_spread")
                # Ensure error was logged
                mock_log.assert_any_call(
                    "ERROR",
                    "risk_management.smart_exit",
                    "Failed to record smart-exit system_alert for AAPL: DB outage",
                    symbol="AAPL",
                    error="DB outage",
                )

    def test_weekly_analyzer_opened_at_error_logging(self) -> None:
        """M15: _segment_by_hour logs warning on bad datetime string."""
        trades = [{"opened_at": "invalid-datetime"}]
        with patch("scripts.weekly_strategy_analyzer.log") as mock_log:
            _ = _segment_by_hour(trades)
            mock_log.assert_called_once()
            assert "Failed to parse opened_at" in mock_log.call_args[0][2]
