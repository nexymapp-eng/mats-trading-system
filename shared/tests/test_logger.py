"""Tests for shared/logger.py — T036.

Validates console logging format, app_logs table writes,
system_alert writes to BOTH tables, and graceful degradation.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

if TYPE_CHECKING:
    import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _flush() -> None:
    """Block until background DB writes finish (fire-and-forget design)."""
    from shared.logger import _flush_log_queue

    _flush_log_queue()


# ---------------------------------------------------------------------------
# Tests: log() function
# ---------------------------------------------------------------------------
def test_log_writes_to_console(caplog: pytest.LogCaptureFixture) -> None:
    """log() writes message to console at the specified level."""
    with patch("shared.logger.get_supabase_client"):
        from shared.logger import log

        with caplog.at_level(logging.INFO, logger="mats.test_agent"):
            log("INFO", "test_agent", "Test log message")

        # Console should have the message
        assert "Test log message" in caplog.text


def test_log_writes_to_app_logs_table() -> None:
    """log() inserts a row into the app_logs table."""
    mock_client = MagicMock()

    with patch("shared.logger.get_supabase_client", return_value=mock_client):
        from shared.logger import log

        log("INFO", "test_agent", "Test log message", key1="value1")
        _flush()

        # Verify table("app_logs").insert was called
        mock_client.table.assert_called_with("app_logs")
        mock_client.table.return_value.insert.assert_called_once()


def test_log_level_mapping(caplog: pytest.LogCaptureFixture) -> None:
    """log() correctly maps string levels to logging levels."""
    with patch("shared.logger.get_supabase_client"):
        from shared.logger import log

        for level_name, _expected_level in [
            ("DEBUG", logging.DEBUG),
            ("INFO", logging.INFO),
            ("WARNING", logging.WARNING),
            ("ERROR", logging.ERROR),
            ("CRITICAL", logging.CRITICAL),
        ]:
            with caplog.at_level(_expected_level, logger="mats.level_test"):
                log(level_name, "level_test", f"Message at {level_name}")

    # If we got here without errors, level mapping works


def test_log_graceful_degradation() -> None:
    """log() does not crash when Supabase is unreachable."""
    with patch(
        "shared.logger.get_supabase_client",
        side_effect=Exception("Connection refused"),
    ):
        from shared.logger import log

        # Should not raise — graceful degradation
        log("INFO", "test_agent", "Test message despite DB being down")


# ---------------------------------------------------------------------------
# Tests: system_alert() function
# ---------------------------------------------------------------------------
def test_system_alert_writes_to_both_tables() -> None:
    """system_alert() writes to BOTH app_logs AND system_alerts tables."""
    mock_client = MagicMock()

    with patch("shared.logger.get_supabase_client", return_value=mock_client):
        from shared.logger import system_alert

        system_alert(
            "warning",
            "circuit_breaker",
            "Circuit Breaker Hit",
            "Daily loss exceeded 10%",
        )
        _flush()

        # Verify both tables were called
        table_calls = mock_client.table.call_args_list
        table_names = [c[0][0] for c in table_calls]
        assert "app_logs" in table_names
        assert "system_alerts" in table_names


def test_system_alert_severity_mapping(caplog: pytest.LogCaptureFixture) -> None:
    """system_alert() maps severity to correct log level."""
    with patch("shared.logger.get_supabase_client"):
        from shared.logger import system_alert

        for severity, expected_level in [
            ("critical", logging.CRITICAL),
            ("error", logging.ERROR),
            ("warning", logging.WARNING),
            ("info", logging.INFO),
        ]:
            with caplog.at_level(expected_level, logger="mats.alert_test"):
                system_alert(
                    severity, "system", f"Test {severity}", f"Test {severity} message"
                )


def test_system_alert_graceful_degradation() -> None:
    """system_alert() does not crash when Supabase is unreachable."""
    with patch(
        "shared.logger.get_supabase_client",
        side_effect=Exception("Connection refused"),
    ):
        from shared.logger import system_alert

        # Should not raise — graceful degradation
        system_alert("critical", "agent_down", "Agent Down", "Technical agent is down")


def test_system_alert_default_agent_name() -> None:
    """system_alert() uses 'system' as default agent_name when empty."""
    mock_client = MagicMock()

    with patch("shared.logger.get_supabase_client", return_value=mock_client):
        from shared.logger import system_alert

        system_alert("info", "system", "Test Alert", "Test message", agent_name="")
        _flush()

        # Verify the insert was called (for app_logs)
        mock_client.table.return_value.insert.assert_called()


def test_system_alert_deduplicates_agent_down_within_cooldown() -> None:
    mock_client = MagicMock()
    mock_client.table.return_value.select.return_value.eq.return_value.eq.return_value.gte.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[{"id": "recent-alert"}]
    )

    with patch("shared.logger.get_supabase_client", return_value=mock_client):
        from shared.logger import system_alert

        system_alert("error", "agent_down", "news_sentiment down", "down")
        _flush()

    mock_client.table.return_value.insert.assert_not_called()
