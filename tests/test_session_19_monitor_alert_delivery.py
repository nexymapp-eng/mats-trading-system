"""SESSION 19 — Monitoring: F11-3 (critical alert delivery confirmation).

التحقق من أن التنبيهات الحرجة لا تُعلَّم ``is_read=True`` إلا بعد تأكيد
تسليم Telegram الفعلي — فشل التسليم يعني بقاء التنبيه غير مقروء
وإعادة المحاولة في الدورة التالية، لا فقدانه بصمت.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

# scripts.monitor builds its Supabase client singleton at import time; stub it
# so this module can be collected without live credentials.
with patch("shared.supabase_client.get_supabase_client", return_value=MagicMock()):
    from scripts.monitor import (
        _build_opening_state,
        run_checks,
        send_telegram,
    )


def _critical_alert(alert_id: str) -> dict:
    return {
        "id": alert_id,
        "severity": "critical",
        "title": "Broker Position Mismatch Detected",
        "message": "CRITICAL: Reconciliation mismatch of $12.00 exceeds max allowed limit ($1.00)!",
    }


def _monitor_patches(critical_alerts: list[dict]) -> dict:
    """Build a patch set so run_checks only exercises the alert path."""
    return {
        "scripts.monitor.check_agents": AsyncMock(return_value=[]),
        "scripts.monitor.check_portfolio": AsyncMock(return_value={}),
        "scripts.monitor.check_open_trades": AsyncMock(return_value=[]),
        "scripts.monitor.check_recent_closes": AsyncMock(return_value=[]),
        "scripts.monitor.check_critical_alerts": AsyncMock(
            return_value=critical_alerts
        ),
    }


class TestSendTelegramDeliveryResult:
    """send_telegram يجب أن تُرجع نتيجة تسليم صريحة (True/False) لا None صامتة."""

    @pytest.mark.asyncio
    async def test_returns_true_on_successful_delivery(self):
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_client = MagicMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with (
            patch("scripts.monitor.TELEGRAM_CHAT_ID", "123"),
            patch("scripts.monitor.TELEGRAM_BOT_TOKEN", "tok"),
            patch("scripts.monitor.httpx.AsyncClient", return_value=mock_client),
        ):
            assert await send_telegram("<b>test</b>") is True

    @pytest.mark.asyncio
    async def test_returns_false_on_connect_timeout(self):
        mock_client = MagicMock()
        mock_client.post = AsyncMock(side_effect=httpx.ConnectTimeout("timeout"))
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with (
            patch("scripts.monitor.TELEGRAM_CHAT_ID", "123"),
            patch("scripts.monitor.TELEGRAM_BOT_TOKEN", "tok"),
            patch("scripts.monitor.httpx.AsyncClient", return_value=mock_client),
            patch("scripts.monitor._log_failure") as log_failure,
        ):
            assert await send_telegram("test") is False
        log_failure.assert_called_once()

    @pytest.mark.asyncio
    async def test_returns_false_when_chat_not_configured(self):
        with patch("scripts.monitor.TELEGRAM_CHAT_ID", ""):
            assert await send_telegram("test") is False

    @pytest.mark.asyncio
    async def test_returns_false_on_http_error_status(self):
        req = httpx.Request("POST", "https://api.telegram.org")
        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
            "500 Server Error", request=req, response=httpx.Response(500, request=req)
        )
        mock_client = MagicMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with (
            patch("scripts.monitor.TELEGRAM_CHAT_ID", "123"),
            patch("scripts.monitor.TELEGRAM_BOT_TOKEN", "tok"),
            patch("scripts.monitor.httpx.AsyncClient", return_value=mock_client),
            patch("scripts.monitor._log_failure"),
        ):
            assert await send_telegram("test") is False


class TestCriticalAlertReadMarking:
    """F11-3: is_read=True فقط بعد تسليم ناجح — لا قبل."""

    @pytest.mark.asyncio
    async def test_alerts_marked_read_after_successful_delivery(self):
        alerts = [_critical_alert("a-1"), _critical_alert("a-2")]
        sb = MagicMock()
        patches = _monitor_patches(alerts)

        with (
            patch("scripts.monitor.SUPABASE", sb),
            patch("scripts.monitor.send_telegram", AsyncMock(return_value=True)),
        ):
            for target, mock in patches.items():
                patcher = patch(target, mock)
                patcher.start()
            try:
                await run_checks(_build_opening_state([], {}))
            finally:
                patch.stopall()

        update_mock = sb.table.return_value.update.return_value.eq.return_value
        assert update_mock.execute.call_count == 2

    @pytest.mark.asyncio
    async def test_alerts_stay_unread_when_delivery_fails(self):
        """فشل Telegram: التنبيهات الحرجة تبقى غير مقروءة (تُعاد المحاولة)."""
        alerts = [_critical_alert("a-1"), _critical_alert("a-2")]
        sb = MagicMock()
        patches = _monitor_patches(alerts)

        with (
            patch("scripts.monitor.SUPABASE", sb),
            patch("scripts.monitor.send_telegram", AsyncMock(return_value=False)),
        ):
            for target, mock in patches.items():
                patcher = patch(target, mock)
                patcher.start()
            try:
                await run_checks(_build_opening_state([], {}))
            finally:
                patch.stopall()

        sb.table.assert_not_called()

    @pytest.mark.asyncio
    async def test_alerts_stay_unread_when_no_alerts(self):
        """لا تنبيهات حرجة: لا يوجد update على system_alerts إطلاقًا."""
        sb = MagicMock()
        patches = _monitor_patches([])

        with (
            patch("scripts.monitor.SUPABASE", sb),
            patch("scripts.monitor.send_telegram", AsyncMock(return_value=True)),
        ):
            for target, mock in patches.items():
                patcher = patch(target, mock)
                patcher.start()
            try:
                await run_checks(_build_opening_state([], {}))
            finally:
                patch.stopall()

        sb.table.assert_not_called()

    def test_opening_state_is_self_consistent(self):
        state = _build_opening_state([], {})
        assert state["num_trades"] == 0
        assert state["seen_closed_trade_ids"] == set()
        assert state["last_checked_at"] <= datetime.now(tz=UTC)
