"""SESSION 14 — Full-System Failure Injection + Regression Audit.

هذه ليست اختبارات Features: كل اختبار هنا يحقن عطلًا في مسار كود حقيقي ويتأكد
أن إصلاحات الجلسات 01-13 ما زالت تحمي النظام (fail-safe / exactly-once /
reconciliation-first). السيناريوهات مأخوذة حرفيًا من قائمة SESSION 14:

- Broker: POST timeout / 502 / HTTP 200+rejection / unknown reply prompt /
  401 session expiry / partial fill / full fill / cancelled / duplicate request
- Reconciliation: DB ahead / broker ahead / active order between snapshots /
  Supabase outage / broker outage / missing price
- Risk: agent timeout / agent 500 / negative & zero quantity / invalid price /
  invalid confidence / multiple active portfolios
- Scanner: lock contention / duplicate pending entry / expired pending entry
- News: bad RSS date / duplicate URL / duplicate symbol / yfinance timeout /
  Gemma timeout / concurrent analyze
- Monitoring: agent timeout / Telegram parse error / duplicate alert /
  alert ID missing / NULL PNL / weekly analyzer failure
- Security defaults: LIVE_TRADING_ENABLED=False / EXECUTION_MODE=paper

(السيناريوهات المغطاة بحزم مخصصة قائمة — gateway pagination، scanner cap،
shariah API — تُذكر في SESSION_FINDINGS.md وتُعاد تغطيتها بالحزمة الكاملة.)
"""

# ruff: noqa: RUF002, RUF003

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import pytest
from agents.broker_execution.execution_adapter import BrokerExecutionAdapter
from agents.broker_execution.ibkr_gateway_client import (
    BrokerOrderRejectedError,
    BrokerOrderUnknownOutcomeError,
    BrokerSessionExpiredError,
)
from agents.broker_execution.reconciliation import reconcile_positions
from agents.broker_execution.tests.fake_order_store import make_fake_order_store_client
from agents.monitoring.alert_manager import notify_orchestrator
from agents.monitoring.health_checker import check_agent_health
from agents.news_sentiment.analyzer import analyze_symbol
from agents.news_sentiment.collectors.rss_feeds import (
    _extract_symbols,
    _parse_published_date,
)
from agents.news_sentiment.collectors.yahoo_finance import collect_yahoo_news
from agents.news_sentiment.main import _news_upsert
from agents.orchestrator.entry_confirmation import (
    check_and_confirm_pending_entries,
    needs_confirmation,
    save_pending_entry,
)
from agents.orchestrator.risk_manager import RiskManager
from agents.orchestrator.scanner import _scan_lock, scan_watchlist
from agents.orchestrator.telegram_bot import TelegramNotifier
from agents.orchestrator.workflow import WorkflowEngine
from pydantic import ValidationError
from scripts.weekly_strategy_analyzer import (
    _total_pnl,
    _win_rate,
    analyze_weekly_performance,
)
from telegram.error import TelegramError

from shared import risk_constants
from shared.models import Trade
from shared.portfolio import get_active_portfolio


# ---------------------------------------------------------------------------
# Shared fixtures / helpers
# ---------------------------------------------------------------------------
@pytest.fixture
def live_enabled(monkeypatch):
    """Enable live trading for the duration of a single test (restored after)."""
    monkeypatch.setattr(risk_constants, "LIVE_TRADING_ENABLED", True)


def _make_gateway(positions: list[dict] | None = None) -> MagicMock:
    gw = MagicMock()
    gw.get_positions = AsyncMock(return_value=positions or [])
    gw.place_order = AsyncMock()
    gw.get_order_status = AsyncMock()
    return gw


def _make_adapter(gateway: MagicMock) -> BrokerExecutionAdapter:
    # In-memory order store: without it the fail-closed persistence gate
    # rejects every live order before it reaches the mocked gateway.
    return BrokerExecutionAdapter(
        gateway_client=gateway,
        account_id="U1234567",
        supabase_client=make_fake_order_store_client(),
    )


def _make_supabase(trades_data: list[dict]) -> MagicMock:
    """Supabase mock mirroring the real trades schema columns used in reconciliation."""
    sb = MagicMock()
    table_mock = MagicMock()
    select_query = MagicMock()
    eq_query = MagicMock()
    exec_res = MagicMock()
    exec_res.data = trades_data
    eq_query.execute.return_value = exec_res
    select_query.eq.return_value = eq_query
    table_mock.select.return_value = select_query
    table_mock.insert.return_value = MagicMock(execute=MagicMock())
    sb.table.return_value = table_mock
    return sb


# ---------------------------------------------------------------------------
# Broker failure injection (B1 / B2 / B7 / M1 / B9)
# ---------------------------------------------------------------------------
class TestBrokerFailureInjection:
    """حقن أعطال الوسيط عبر الـadapter الحقيقي مع gateway وهمي."""

    @pytest.mark.asyncio
    async def test_broker_post_timeout_is_unknown_not_rejected(self, live_enabled):
        """POST timeout: النتيجة unknown + مصالحة — ليست رفضًا ولا retry."""
        gw = _make_gateway()
        gw.place_order.side_effect = httpx.TimeoutException("read timed out")
        res = await _make_adapter(gw).place_order("AAPL", "BUY", notional=17.50)

        assert res["status"] == "unknown"
        assert res["requires_reconciliation"] is True
        assert gw.place_order.await_count == 1  # exactly-once: no retry on timeout

    @pytest.mark.asyncio
    @pytest.mark.parametrize("code", [502, 503])
    async def test_broker_post_gateway_5xx_sent_exactly_once(self, live_enabled, code):
        """POST 502/503: الأمر أُرسل مرة واحدة والنتيجة unknown (قد يكون وصل لـIBKR)."""
        gw = _make_gateway()
        gw.place_order.side_effect = BrokerOrderUnknownOutcomeError(
            f"transient gateway {code}"
        )
        res = await _make_adapter(gw).place_order("AAPL", "BUY", notional=17.50)

        assert res["status"] == "unknown"
        assert res["requires_reconciliation"] is True
        assert gw.place_order.await_count == 1

    @pytest.mark.asyncio
    async def test_broker_http_200_with_rejection_body_is_rejected(self, live_enabled):
        """HTTP 200 + رفض داخل body: الـgateway يرفع BrokerOrderRejectedError → rejected."""
        gw = _make_gateway()
        gw.place_order.side_effect = BrokerOrderRejectedError(
            "Broker rejected order: {'error': 'insufficient buying power'}"
        )
        res = await _make_adapter(gw).place_order("AAPL", "BUY", notional=17.50)

        assert res["status"] == "rejected"
        assert res["requires_reconciliation"] is False
        assert "rejected" in (res["reason"] or "").lower()

    @pytest.mark.asyncio
    async def test_broker_unknown_reply_prompt_is_rejected(self, live_enabled):
        """Reply prompt غير مصنّف: يُرفض بسياسة السلامة ولا يُرسل تأكيد أبدًا."""
        gw = _make_gateway()
        gw.place_order.side_effect = BrokerOrderRejectedError(
            "Broker prompt rejected by safety policy: unknown prompt"
        )
        res = await _make_adapter(gw).place_order("AAPL", "BUY", notional=17.50)

        assert res["status"] == "rejected"
        assert "safety policy" in (res["reason"] or "").lower()

    @pytest.mark.asyncio
    async def test_broker_401_session_expiry_is_unknown_not_rejected(
        self, live_enabled
    ):
        """401/expired session: قد يكون الأمر وصل — النتيجة unknown تتطلب مصالحة."""
        gw = _make_gateway()
        gw.place_order.side_effect = BrokerSessionExpiredError("IBKR session expired")
        res = await _make_adapter(gw).place_order("AAPL", "BUY", notional=17.50)

        assert res["status"] == "unknown"
        assert res["requires_reconciliation"] is True

    @pytest.mark.asyncio
    async def test_broker_duplicate_request_never_resent_and_coids_unique(
        self, live_enabled
    ):
        """طلب مكرر: كل أمر يأخذ client_order_id فريدًا ولا يُعاد إرسال POST."""
        gw = _make_gateway()
        gw.place_order.side_effect = BrokerOrderUnknownOutcomeError("gateway 502")
        adapter = _make_adapter(gw)

        res1 = await adapter.place_order("AAPL", "BUY", notional=17.50)
        res2 = await adapter.place_order("AAPL", "BUY", notional=17.50)

        assert res1["status"] == res2["status"] == "unknown"
        assert res1["client_order_id"] != res2["client_order_id"]
        # POST واحد لكل أمر بالضبط — لا retry (defect B1)
        assert gw.place_order.await_count == 2

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("raw", "expected_status", "filled", "remaining"),
        [
            (
                {
                    "order_status": "PartiallyFilled",
                    "filled_qty": 0.4,
                    "remaining_qty": 0.6,
                    "avg_fill_price": 101.5,
                },
                "partiallyfilled",
                0.4,
                0.6,
            ),
            (
                {
                    "order_status": "Filled",
                    "filled_qty": 1.0,
                    "remaining_qty": 0.0,
                    "avg_fill_price": 100.2,
                },
                "filled",
                1.0,
                0.0,
            ),
            (
                {"order_status": "Cancelled", "filled_qty": 0.0, "remaining_qty": 1.0},
                "cancelled",
                0.0,
                1.0,
            ),
        ],
    )
    async def test_broker_order_lifecycle_statuses(
        self, raw, expected_status, filled, remaining
    ):
        """partial fill / full fill / cancelled: دورة الحياة تُفكَّك بشكل صحيح."""
        gw = _make_gateway()
        gw.get_order_status.return_value = raw
        res = await _make_adapter(gw).get_order_status("o-123")

        assert res["status"] == "success"
        assert res["order_status"] == expected_status
        assert res["filled_qty"] == filled
        assert res["remaining_qty"] == remaining


# ---------------------------------------------------------------------------
# Reconciliation failure injection (B3 / N1 / N6 / B9 + kill switch)
# ---------------------------------------------------------------------------
class TestReconciliationFailureInjection:
    """حقن أعطال المصالحة — أي خلل لا يجوز أن يُفسَّر كـmismatch كاذب أو fail-open."""

    @pytest.mark.asyncio
    async def test_recon_db_ahead_of_broker_trips_kill_switch(self):
        """DB فيها مركز وIBKR لا يعرفه → mismatch يتجاوز الحد → kill switch."""
        db_trades = [
            {
                "id": "t1",
                "symbol": "AAPL",
                "direction": "buy",
                "quantity": 10.0,
                "remaining_quantity": 10.0,
                "entry_price": 200.0,
                "created_at": "2020-01-01T00:00:00+00:00",
            }
        ]
        adapter = MagicMock(spec=BrokerExecutionAdapter)
        adapter.get_open_positions = AsyncMock(return_value=[])
        sb = _make_supabase(db_trades)

        with (
            patch.object(risk_constants, "LIVE_TRADING_ENABLED", True),
            patch(
                "agents.broker_execution.reconciliation.persist_live_trading_enabled"
            ) as persist,
        ):
            res = await reconcile_positions(adapter=adapter, supabase_client=sb)

            assert res["status"] == "mismatch_detected"
            assert res["total_mismatch_usd"] == 2000.0
            # داخل الـwith: المصالحة كتبت False مباشرة فوق الـpatch.
            assert risk_constants.LIVE_TRADING_ENABLED is False
            assert res["live_trading_enabled"] is False
            persist.assert_called_once_with(False)

        # تنبيه حرج مكتوب بـschema صحيح (defect N1)
        insert_calls = sb.table.return_value.insert.call_args_list
        alert_payloads = [
            c[0][0]
            for c in insert_calls
            if isinstance(c[0][0], dict)
            and c[0][0].get("category") == "broker_mismatch"
        ]
        assert len(alert_payloads) == 1
        payload = alert_payloads[0]
        assert payload["severity"] == "critical"
        assert payload["title"]
        assert "details" not in payload

    @pytest.mark.asyncio
    async def test_recon_broker_ahead_of_db_trips_kill_switch(self):
        """IBKR يحمل مركزًا لا يوجد له صفقة في DB → mismatch → kill switch."""
        adapter = MagicMock(spec=BrokerExecutionAdapter)
        adapter.get_open_positions = AsyncMock(
            return_value=[
                {
                    "symbol": "TSLA",
                    "position": 5.0,
                    "market_price": 250.0,
                    "market_value": 1250.0,
                }
            ]
        )
        sb = _make_supabase([])

        with (
            patch.object(risk_constants, "LIVE_TRADING_ENABLED", True),
            patch(
                "agents.broker_execution.reconciliation.persist_live_trading_enabled"
            ),
        ):
            res = await reconcile_positions(adapter=adapter, supabase_client=sb)

            assert res["status"] == "mismatch_detected"
            assert res["total_mismatch_usd"] == 1250.0
            assert risk_constants.LIVE_TRADING_ENABLED is False
            assert res["live_trading_enabled"] is False

    @pytest.mark.asyncio
    async def test_recon_active_order_between_snapshots_within_grace(self):
        """أمر نشط بين اللقطتين (ضمن grace window) لا يُعتبر mismatch."""
        recent = (datetime.now(tz=UTC) - timedelta(seconds=5)).isoformat()
        db_trades = [
            {
                "id": "t2",
                "symbol": "MSFT",
                "direction": "buy",
                "quantity": 10.0,
                "remaining_quantity": 10.0,
                "entry_price": 300.0,
                "created_at": recent,
            }
        ]
        adapter = MagicMock(spec=BrokerExecutionAdapter)
        adapter.get_open_positions = AsyncMock(return_value=[])
        sb = _make_supabase(db_trades)

        with (
            patch.object(risk_constants, "LIVE_TRADING_ENABLED", True),
            patch(
                "agents.broker_execution.reconciliation.persist_live_trading_enabled"
            ) as persist,
        ):
            res = await reconcile_positions(adapter=adapter, supabase_client=sb)

            assert res["status"] == "ok"
            assert res["total_mismatch_usd"] == 0.0
            assert res["live_trading_enabled"] is True
            persist.assert_not_called()

    @pytest.mark.asyncio
    async def test_recon_supabase_outage_reports_error_without_kill_switch(self):
        """انقطاع Supabase ليس دليل mismatch — حالة error وkill switch لا يُلمس."""
        adapter = MagicMock(spec=BrokerExecutionAdapter)
        adapter.get_open_positions = AsyncMock(
            return_value=[{"symbol": "AAPL", "position": 1.0, "market_price": 150.0}]
        )
        sb = MagicMock()
        sb.table.return_value.select.return_value.eq.return_value.execute.side_effect = Exception(
            "supabase connection refused"
        )

        with (
            patch.object(risk_constants, "LIVE_TRADING_ENABLED", True),
            patch(
                "agents.broker_execution.reconciliation.persist_live_trading_enabled"
            ) as persist,
        ):
            res = await reconcile_positions(adapter=adapter, supabase_client=sb)

            assert res["status"] == "error"
            assert res["live_trading_enabled"] is True
            persist.assert_not_called()

    @pytest.mark.asyncio
    async def test_recon_broker_outage_reports_error_without_kill_switch(self):
        """انقطاع الوسيط (غير 401): حالة error بلا mismatch كاذب وبلا kill switch."""
        adapter = MagicMock(spec=BrokerExecutionAdapter)
        adapter.get_open_positions = AsyncMock(
            side_effect=RuntimeError("connection refused by gateway")
        )
        sb = _make_supabase([])

        with (
            patch.object(risk_constants, "LIVE_TRADING_ENABLED", True),
            patch(
                "agents.broker_execution.reconciliation.persist_live_trading_enabled"
            ) as persist,
        ):
            res = await reconcile_positions(adapter=adapter, supabase_client=sb)

            assert res["status"] == "error"
            assert res["live_trading_enabled"] is True
            persist.assert_not_called()

    @pytest.mark.asyncio
    async def test_recon_broker_session_expiry_is_session_expired(self):
        """401 أثناء المصالحة: session_expired صريح — لا kill switch كاذب (defect B9)."""
        adapter = MagicMock(spec=BrokerExecutionAdapter)
        adapter.get_open_positions = AsyncMock(
            side_effect=BrokerSessionExpiredError("401 unauthorized")
        )
        sb = _make_supabase([])

        with (
            patch.object(risk_constants, "LIVE_TRADING_ENABLED", True),
            patch(
                "agents.broker_execution.reconciliation.persist_live_trading_enabled"
            ) as persist,
        ):
            res = await reconcile_positions(adapter=adapter, supabase_client=sb)

            assert res["status"] == "session_expired"
            assert res["live_trading_enabled"] is True
            persist.assert_not_called()

    @pytest.mark.asyncio
    async def test_recon_missing_price_records_discrepancy_without_false_kill(self):
        """سعر مرجعي مفقود: الفجوة تُسجَّل بمبلغ 0 (لا سعر مصطنع $100 — defect N6)
        ولا يُفعَّل kill switch لمبلغ غير مثبت."""
        db_trades = [
            {
                "id": "t3",
                "symbol": "XYZ",
                "direction": "buy",
                "quantity": 5.0,
                "remaining_quantity": 5.0,
                "entry_price": 0.0,
                "created_at": "2020-01-01T00:00:00+00:00",
            }
        ]
        adapter = MagicMock(spec=BrokerExecutionAdapter)
        adapter.get_open_positions = AsyncMock(return_value=[])
        sb = _make_supabase(db_trades)

        with (
            patch.object(risk_constants, "LIVE_TRADING_ENABLED", True),
            patch(
                "agents.broker_execution.reconciliation.persist_live_trading_enabled"
            ) as persist,
        ):
            res = await reconcile_positions(adapter=adapter, supabase_client=sb)

            assert (
                res["status"] == "ok"
            )  # mismatch = 0 < MAX_RECONCILIATION_MISMATCH_USD
            assert res["total_mismatch_usd"] == 0.0
            assert len(res["discrepancies"]) == 1
            assert res["discrepancies"][0]["difference_quantity"] == 5.0
            assert res["discrepancies"][0]["estimated_mismatch_usd"] == 0.0
            assert res["live_trading_enabled"] is True
            persist.assert_not_called()


# ---------------------------------------------------------------------------
# Risk failure injection (N5 / N13 / S2 / S5)
# ---------------------------------------------------------------------------
class TestRiskFailureInjection:
    """حقن أعطال المخاطر — كل فشل يجب أن يغلق الباب (fail-closed)."""

    @pytest.mark.asyncio
    async def test_risk_agent_timeout_fail_closed(self):
        """risk agent timeout: الاعتماد fail-closed (approved=False) — defect N5."""
        engine = WorkflowEngine()
        with patch.object(
            engine, "_call_agent", side_effect=httpx.TimeoutException("Read timed out")
        ):
            res = await engine._request_risk_assessment(
                {"symbol": "BTCUSDT", "asset_type": "crypto"}
            )
        assert res is not None
        assert res.get("approved") is False
        assert "timeout" in str(res.get("rejection_reason", "")).lower()

    @pytest.mark.asyncio
    async def test_risk_agent_500_fail_closed(self):
        """risk agent HTTP 500: fail-closed ولا fallback لحجم محلي — defect N5."""
        engine = WorkflowEngine()
        req = httpx.Request("POST", "http://localhost:8005/assess")
        resp = httpx.Response(500, request=req)
        with patch.object(
            engine,
            "_call_agent",
            side_effect=httpx.HTTPStatusError(
                "500 Internal Server Error", request=req, response=resp
            ),
        ):
            res = await engine._request_risk_assessment(
                {"symbol": "BTCUSDT", "asset_type": "crypto"}
            )
        assert res is not None
        assert res.get("approved") is False
        assert "fail-closed" in str(res.get("rejection_reason", "")).lower()

    def _valid_trade_kwargs(self) -> dict:
        return {
            "portfolio_id": uuid4(),
            "asset_id": uuid4(),
            "symbol": "BTCUSDT",
            "direction": "buy",
            "status": "open",
            "entry_price": Decimal("100.00"),
            "quantity": Decimal("1.0"),
            "stop_loss": Decimal("95.00"),
        }

    @pytest.mark.parametrize("bad_qty", [Decimal("-1"), Decimal("0")])
    def test_risk_negative_or_zero_quantity_rejected(self, bad_qty):
        """كمية سالبة/صفرية: نموذج Trade يرفضها قبل أي مسار تنفيذ (defect S5)."""
        kwargs = self._valid_trade_kwargs()
        kwargs["quantity"] = bad_qty
        with pytest.raises(ValidationError):
            Trade(**kwargs)

    @pytest.mark.parametrize("bad_price", [Decimal("0"), Decimal("-100.00")])
    def test_risk_invalid_price_rejected(self, bad_price):
        """سعر غير صالح (صفر/سالب): نموذج Trade يرفضه (defect S5)."""
        kwargs = self._valid_trade_kwargs()
        kwargs["entry_price"] = bad_price
        with pytest.raises(ValidationError):
            Trade(**kwargs)

    @pytest.mark.asyncio
    async def test_risk_invalid_confidence_fail_safe(self):
        """ثقة AI خارج النطاق (150 / -5): لا تكسر قرار التأكيد — defect N13."""
        client = MagicMock()
        client.table.return_value.select.return_value.eq.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value.data = []
        with patch(
            "agents.orchestrator.entry_confirmation.get_supabase_client",
            return_value=client,
        ):
            for score in (150.0, -5.0):
                res = await needs_confirmation(
                    tech_report={
                        "symbol": "BTCUSDT",
                        "current_price": "50000",
                        "patterns_detected": [],
                    },
                    direction="BUY",
                    combined_score=score,
                    effective_threshold=60.0,
                )
                assert isinstance(res, dict)
                assert "needs_wait" in res

    def test_get_active_portfolio_zero_rows_returns_none(self):
        """0 محفظة نشطة → None (fail-closed للمُنادي) — defect S2."""
        client = MagicMock()
        client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
        assert get_active_portfolio(client) is None

    def test_get_active_portfolio_single_row_returned(self):
        """محفظة نشطة واحدة → dict."""
        client = MagicMock()
        client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
            {"id": "p1", "current_balance": 1000}
        ]
        assert get_active_portfolio(client)["id"] == "p1"

    def test_get_active_portfolio_multiple_active_rows_raises(self):
        """أكثر من محفظة نشطة → RuntimeError (انتهاك سلامة بيانات) — defect S2."""
        client = MagicMock()
        client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
            {"id": "p1", "current_balance": 1000},
            {"id": "p2", "current_balance": 1000},
        ]
        with pytest.raises(RuntimeError, match="active portfolios"):
            get_active_portfolio(client)

    @pytest.mark.asyncio
    async def test_risk_position_size_fail_closed_on_portfolio_integrity_error(self):
        """خطأ سلامة المحفظة أثناء فحص الحجم → رفض (False) لا قبول صامت."""
        with (
            patch("agents.orchestrator.risk_manager.get_supabase_client"),
            patch(
                "agents.orchestrator.risk_manager.get_active_portfolio",
                side_effect=RuntimeError(
                    "Data integrity violation: 2 active portfolios"
                ),
            ),
        ):
            ok, reason, size = await RiskManager().check_position_size(
                Decimal("100.00"), "crypto"
            )
        assert ok is False
        assert "error checking position size" in reason.lower()
        assert size == Decimal("0")


# ---------------------------------------------------------------------------
# Scanner failure injection (T033 / M7 / M8)
# ---------------------------------------------------------------------------
class TestScannerFailureInjection:
    """حقن أعطال الماسح — التزامن والـpending entries."""

    @pytest.mark.asyncio
    async def test_scanner_lock_contention_returns_none(self):
        """امتلاء القفل (دورة مسح متزامنة): المحاولة الثانية تنسحب بأمان → None."""
        await _scan_lock.acquire()
        try:
            res = await scan_watchlist()
            assert res is None
        finally:
            _scan_lock.release()

    @pytest.mark.asyncio
    async def test_scanner_duplicate_pending_entry_never_duplicated(self):
        """pending entry مكررة: كل حفظ ينظف السجل غير المؤكد السابق أولًا."""
        client = MagicMock()
        client.table.return_value.delete.return_value.eq.return_value.eq.return_value.execute.return_value.data = []
        client.table.return_value.insert.return_value.execute.return_value.data = [
            {"id": "pe-new"}
        ]
        with patch(
            "agents.orchestrator.entry_confirmation.get_supabase_client",
            return_value=client,
        ):
            first = await save_pending_entry(
                symbol="BTCUSDT",
                asset_type="crypto",
                direction="BUY",
                tech_report_id=None,
                sentiment_report_id=None,
                combined_score=68.0,
                effective_threshold=60.0,
                decision_rationale="Test",
                trigger_reason="Pattern",
            )
            second = await save_pending_entry(
                symbol="BTCUSDT",
                asset_type="crypto",
                direction="BUY",
                tech_report_id=None,
                sentiment_report_id=None,
                combined_score=68.0,
                effective_threshold=60.0,
                decision_rationale="Test",
                trigger_reason="Pattern",
            )

        assert first == "pe-new"
        assert second == "pe-new"
        # حذف القديم قبل كل إدراج ⇒ لا تكرار لسجلات unconfirmed
        assert client.table.return_value.delete.call_count == 2

    @pytest.mark.asyncio
    async def test_scanner_expired_pending_entry_is_deleted_with_alert(self):
        """pending entry منتهية الصلاحية: تُحذف مع تنبيه ولا تُؤكَّد أبدًا تلقائيًا."""
        expired = (datetime.now(tz=UTC) - timedelta(minutes=10)).isoformat()
        client = MagicMock()
        client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
            {
                "id": "pe-exp",
                "symbol": "BTCUSDT",
                "confirmed": False,
                "expires_at": expired,
                "direction": "BUY",
                "entry_price": "50000",
            }
        ]
        with patch(
            "agents.orchestrator.entry_confirmation.get_supabase_client",
            return_value=client,
        ):
            await check_and_confirm_pending_entries()

        # حذف السجل المنتهي + إدراج تنبيه — ولا update لـconfirmed=True
        client.table.return_value.delete.return_value.eq.return_value.execute.assert_called()
        client.table.return_value.insert.return_value.execute.assert_called()
        for call in client.table.return_value.update.call_args_list:
            assert call.args[0].get("confirmed") is not True


# ---------------------------------------------------------------------------
# News failure injection (NS1 / NS5 / collector timeouts / concurrency)
# ---------------------------------------------------------------------------
class TestNewsFailureInjection:
    """حقن أعطال الأخبار — لا انهيار ولا تكرار ولا cache مسموم."""

    def test_news_bad_rss_date_falls_back_deterministically(self):
        """تاريخ RSS تالف: fallback محدد (defect NS1) — 1970 أو الممرَّر."""
        fallback = datetime(2026, 8, 28, tzinfo=UTC)
        assert _parse_published_date({"published": "not-a-date!!!"}) == datetime(
            1970, 1, 1, tzinfo=UTC
        )
        assert (
            _parse_published_date({"published": "not-a-date!!!"}, fallback_dt=fallback)
            == fallback
        )

    def test_news_duplicate_url_not_reinserted(self):
        """رابط مكرر: لا يُعاد إدراجه (dedupe_key موجود مسبقًا)."""
        client = MagicMock()
        client.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [
            {"id": "n1"}
        ]
        res = _news_upsert(
            client,
            {
                "url": "https://ex.com/a",
                "title": "T",
                "source": "s",
                "published_at": "2026-01-01",
            },
        )
        assert res.data == [{"id": "n1"}]
        client.table.return_value.insert.assert_not_called()

    def test_news_duplicate_url_insert_race_resolved_as_duplicate(self):
        """سباق إدراج مكرر (unique 23505): يُعالج كتكرار ولا ينهار (defect NS5)."""
        client = MagicMock()
        client.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = []
        client.table.return_value.insert.return_value.execute.side_effect = Exception(
            'duplicate key value violates unique constraint "news_items_dedupe_key_key" (23505)'
        )
        res = _news_upsert(
            client,
            {
                "url": "https://ex.com/a",
                "title": "T",
                "source": "s",
                "published_at": "2026-01-01",
            },
        )
        assert res is None

    def test_news_duplicate_symbols_extracted_once(self):
        """رموز مكررة في النص: تُستخرج مرة واحدة فقط (sorted unique)."""
        syms = _extract_symbols("BTC BTC ETH BTCUSDT is up", "BTCUSDT")
        assert len(syms) == len(set(syms))
        assert "BTC" in syms and "BTCUSDT" in syms

    def test_news_yfinance_timeout_returns_empty_without_raise(self):
        """انقطاع yfinance: تجميع آمن (قائمة فارغة) بلا استثناء."""
        with patch(
            "agents.news_sentiment.collectors.yahoo_finance.yf.Ticker",
            side_effect=TimeoutError("simulated yfinance timeout"),
        ):
            items = collect_yahoo_news("BTCUSDT", "crypto")
        assert items == []

    @staticmethod
    def _news_item() -> object:
        from shared.models import NewsItem

        return NewsItem(
            source="RSS",
            source_tier=2,
            title="BTC surges on ETF inflows",
            url="https://example.com/btc-1",
            symbols_mentioned=["BTC", "BTCUSDT"],
            published_at=datetime.now(tz=UTC),
            collected_at=datetime.now(tz=UTC),
            relevance_score=Decimal("70.0"),
        )

    @pytest.mark.asyncio
    async def test_news_gemma_timeout_yields_neutral_fallback_and_no_poison_cache(self):
        """انقطاع Gemma: تقرير محايد بثقة 0، بلا كتابة cache، وبلا انهيار."""
        item = self._news_item()
        with (
            patch(
                "agents.news_sentiment.analyzer.collect_rss_news", return_value=[item]
            ),
            patch(
                "agents.news_sentiment.analyzer.collect_binance_news",
                new=AsyncMock(return_value=[]),
            ),
            patch("agents.news_sentiment.analyzer.collect_yahoo_news", return_value=[]),
            patch(
                "agents.news_sentiment.analyzer.get_cached_response",
                side_effect=Exception("cache down"),
            ),
            patch(
                "agents.news_sentiment.analyzer.generate",
                new=AsyncMock(side_effect=TimeoutError("Gemma timed out")),
            ),
            patch("agents.news_sentiment.analyzer.cache_response") as cache_write,
            patch("agents.news_sentiment.analyzer.get_supabase_client"),
        ):
            report, _meta = await analyze_symbol("BTCUSDT", "crypto")

        assert report.sentiment == "neutral"
        assert float(report.confidence) == 0.0
        cache_write.assert_not_called()  # الرد الاحتياطي لا يسمم الـcache

    @pytest.mark.asyncio
    async def test_news_concurrent_analyze_is_safe(self):
        """تحليل متزامن لرمزين: gather يكمل دون استثناء (لا يجمّد event loop)."""
        item = self._news_item()
        with (
            patch(
                "agents.news_sentiment.analyzer.collect_rss_news", return_value=[item]
            ),
            patch(
                "agents.news_sentiment.analyzer.collect_binance_news",
                new=AsyncMock(return_value=[]),
            ),
            patch("agents.news_sentiment.analyzer.collect_yahoo_news", return_value=[]),
            patch(
                "agents.news_sentiment.analyzer.get_cached_response",
                side_effect=Exception("cache down"),
            ),
            patch(
                "agents.news_sentiment.analyzer.generate",
                new=AsyncMock(side_effect=TimeoutError("Gemma timed out")),
            ),
            patch("agents.news_sentiment.analyzer.cache_response"),
            patch("agents.news_sentiment.analyzer.get_supabase_client"),
        ):
            results = await asyncio.gather(
                analyze_symbol("BTCUSDT", "crypto"),
                analyze_symbol("ETHUSDT", "crypto"),
                return_exceptions=True,
            )

        assert all(not isinstance(r, BaseException) for r in results)
        assert all(r[0].sentiment == "neutral" for r in results)


# ---------------------------------------------------------------------------
# Monitoring failure injection (MO6/MO8/MO9/MO11 + weekly analyzer)
# ---------------------------------------------------------------------------
class TestMonitoringFailureInjection:
    """حقن أعطال المراقبة — الفشل يُرصد ولا يُخفى ولا يُكرَّر."""

    @pytest.mark.asyncio
    async def test_monitoring_agent_timeout_classified_as_stopped(self):
        """انقطاع وكيل (timeout على /health): الحالة stopped مع رسالة الخطأ."""
        with patch("agents.monitoring.health_checker.httpx.AsyncClient") as mock_client:
            mock_instance = AsyncMock()
            mock_instance.get = AsyncMock(
                side_effect=httpx.TimeoutException("health check timed out")
            )
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=None)
            mock_client.return_value = mock_instance

            res = await check_agent_health(
                "shariah_compliance", "shariah-compliance", 8001
            )

        assert res["status"] == "stopped"
        assert res["error_message"] is not None
        assert "timed out" in res["error_message"]

    @pytest.mark.asyncio
    async def test_telegram_parse_error_returns_false_without_raise(self):
        """خطأ تحليل Telegram (parse entities): send_message تعيد False ولا ترمي."""
        notifier = TelegramNotifier()
        notifier._bot = AsyncMock()
        notifier._bot.send_message = AsyncMock(
            side_effect=TelegramError("Bad Request: can't parse entities")
        )
        notifier._chat_id = "12345"

        result = await notifier.send_message("*Trade Opened* _broken_")

        assert result is False  # فشل آمن — لا يُسقط التطبيق

    @pytest.mark.asyncio
    async def test_monitoring_duplicate_alert_suppressed_by_cooldown(self):
        """تنبيه مكرر (نفس category/title خلال cooldown): لا يُدرج مرة ثانية."""
        from shared.logger import _flush_log_queue, system_alert

        first_client, second_client = MagicMock(), MagicMock()
        # النداء الأول: لا تنبيه حديث → يُدرج
        first_client.table.return_value.select.return_value.eq.return_value.eq.return_value.gte.return_value.limit.return_value.execute.return_value.data = []
        # النداء الثاني: نفس التنبيه موجود حديثًا → يُكبت
        second_client.table.return_value.select.return_value.eq.return_value.eq.return_value.gte.return_value.limit.return_value.execute.return_value.data = [
            {"id": "existing"}
        ]

        with patch(
            "shared.logger.get_supabase_client",
            side_effect=[first_client, second_client],
        ):
            system_alert(
                "critical",
                "agent_down",
                "Agent Down: X",
                "duplicated",
                agent_name="monitoring",
            )
            _flush_log_queue(timeout=10)
            system_alert(
                "critical",
                "agent_down",
                "Agent Down: X",
                "duplicated",
                agent_name="monitoring",
            )
            _flush_log_queue(timeout=10)

        assert first_client.table("system_alerts").insert.called
        assert not second_client.table("system_alerts").insert.called

    @pytest.mark.asyncio
    async def test_monitoring_missing_alert_id_does_not_crash(self):
        """تنبيه بلا ID (None): إشعار الـorchestrator لا ينهار — defect MO9."""
        alert = {
            "severity": "error",
            "category": "agent_down",
            "title": "Agent Down: news_sentiment",
            "message": "News sentiment agent stopped",
        }
        with (
            patch("agents.monitoring.alert_manager.httpx.AsyncClient") as mock_client,
            patch("agents.monitoring.alert_manager.get_supabase_client") as mock_sb,
        ):
            post_resp = MagicMock()
            post_resp.status_code = 200
            mock_instance = AsyncMock()
            mock_instance.post = AsyncMock(return_value=post_resp)
            mock_instance.__aenter__ = AsyncMock(return_value=mock_instance)
            mock_instance.__aexit__ = AsyncMock(return_value=None)
            mock_client.return_value = mock_instance
            mock_sb.return_value.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()

            await notify_orchestrator(alert)  # لا exception

        assert mock_instance.post.called

    def test_monitoring_null_pnl_handled_in_weekly_stats(self):
        """PNL = NULL: الدوال الإحصائية تعاملها كصفر ولا تنهار — defect MO11."""
        trades = [{"pnl": None}, {"pnl": 150.0}, {"pnl": -50.0}]
        assert _win_rate(trades) == pytest.approx(100 / 3)
        assert _total_pnl(trades) == pytest.approx(100.0)

    @pytest.mark.asyncio
    async def test_monitoring_weekly_analyzer_failure_is_non_fatal(self):
        """فشل محلل الأسبوع (قاعدة بيانات): يُسجل خطأ ولا يرمي استثناء."""
        with patch(
            "scripts.weekly_strategy_analyzer.get_supabase_client",
            side_effect=Exception("DB outage during weekly analysis"),
        ):
            await analyze_weekly_performance()  # لا raise


# ---------------------------------------------------------------------------
# Security defaults (بوابة الخطة: بقاء Paper Trading حتى نهاية الجلسات)
# ---------------------------------------------------------------------------
def test_security_defaults_live_trading_disabled_and_paper_mode():
    """LIVE_TRADING_ENABLED=False وEXECUTION_MODE=paper — ثابتان عبر كل الجلسات."""
    from shared.config import EXECUTION_MODE

    assert risk_constants.LIVE_TRADING_ENABLED is False
    assert EXECUTION_MODE == "paper"
