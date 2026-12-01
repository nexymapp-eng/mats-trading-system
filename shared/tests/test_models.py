"""Tests for shared/models.py — T038.

Validates all 15 Pydantic models instantiate with valid data,
enum fields reject invalid values, and numeric constraints are enforced.
"""

# pyright: reportArgumentType=false
# pyright: reportCallIssue=false
# pyright: reportUnusedFunction=false
from __future__ import annotations

from datetime import UTC
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from shared.models import (
    AgentStatus,
    AIResponseCache,
    AppLog,
    Asset,
    NewsItem,
    OHLCVCache,
    PerformanceMetrics,
    Portfolio,
    SentimentReport,
    ShariahClassification,
    SystemAlert,
    TechnicalReport,
    Trade,
    Watchlist,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _uuid() -> str:
    return str(uuid4())


# ---------------------------------------------------------------------------
# Asset
# ---------------------------------------------------------------------------
class TestAsset:
    def test_valid_asset(self) -> None:
        asset = Asset(symbol="BTCUSDT", name="Bitcoin", asset_type="crypto")
        assert asset.symbol == "BTCUSDT"
        assert asset.asset_type == "crypto"
        assert asset.shariah_status == "unclassified"

    def test_invalid_asset_type(self) -> None:
        with pytest.raises(ValidationError):
            Asset(symbol="BTCUSDT", name="Bitcoin", asset_type="etf")

    def test_invalid_shariah_status(self) -> None:
        with pytest.raises(ValidationError):
            Asset(
                symbol="BTCUSDT",
                name="Bitcoin",
                asset_type="crypto",
                shariah_status="maybe",
            )

    def test_default_is_active(self) -> None:
        asset = Asset(symbol="BTCUSDT", name="Bitcoin", asset_type="crypto")
        assert asset.is_active is True


# ---------------------------------------------------------------------------
# Portfolio
# ---------------------------------------------------------------------------
class TestPortfolio:
    def test_valid_portfolio(self) -> None:
        portfolio = Portfolio(
            initial_capital=Decimal("100000"),
            current_balance=Decimal("100000"),
            total_equity=Decimal("100000"),
        )
        assert portfolio.initial_capital == Decimal("100000")

    def test_initial_capital_must_be_positive(self) -> None:
        with pytest.raises(ValidationError):
            Portfolio(
                initial_capital=Decimal("0"),
                current_balance=Decimal("100000"),
                total_equity=Decimal("100000"),
            )

    def test_negative_initial_capital_rejected(self) -> None:
        with pytest.raises(ValidationError):
            Portfolio(
                initial_capital=Decimal("-1000"),
                current_balance=Decimal("100000"),
                total_equity=Decimal("100000"),
            )

    def test_current_balance_can_be_zero(self) -> None:
        portfolio = Portfolio(
            initial_capital=Decimal("100000"),
            current_balance=Decimal("0"),
            total_equity=Decimal("0"),
        )
        assert portfolio.current_balance == Decimal("0")

    def test_default_name(self) -> None:
        portfolio = Portfolio(
            initial_capital=Decimal("100000"),
            current_balance=Decimal("100000"),
            total_equity=Decimal("100000"),
        )
        assert portfolio.name == "default"


# ---------------------------------------------------------------------------
# Trade
# ---------------------------------------------------------------------------
class TestTrade:
    def test_valid_trade(self) -> None:
        trade = Trade(
            portfolio_id=uuid4(),
            asset_id=uuid4(),
            symbol="BTCUSDT",
            direction="buy",
            status="open",
            entry_price=Decimal("50000"),
            quantity=Decimal("0.1"),
            stop_loss=Decimal("49000"),
        )
        assert trade.direction == "buy"
        assert trade.stop_loss is not None  # Mandatory

    def test_invalid_direction(self) -> None:
        with pytest.raises(ValidationError):
            Trade(
                portfolio_id=uuid4(),
                asset_id=uuid4(),
                symbol="BTCUSDT",
                direction="hold",
                status="open",
                entry_price=Decimal("50000"),
                quantity=Decimal("0.1"),
                stop_loss=Decimal("49000"),
            )

    def test_invalid_status(self) -> None:
        with pytest.raises(ValidationError):
            Trade(
                portfolio_id=uuid4(),
                asset_id=uuid4(),
                symbol="BTCUSDT",
                direction="buy",
                status="pending",
                entry_price=Decimal("50000"),
                quantity=Decimal("0.1"),
                stop_loss=Decimal("49000"),
            )

    def test_stop_loss_mandatory(self) -> None:
        """stop_loss is a required field (not Optional)."""
        with pytest.raises(ValidationError):
            Trade(
                portfolio_id=uuid4(),
                asset_id=uuid4(),
                symbol="BTCUSDT",
                direction="buy",
                status="open",
                entry_price=Decimal("50000"),
                quantity=Decimal("0.1"),
                # stop_loss omitted — should fail
            )


# ---------------------------------------------------------------------------
# TechnicalReport
# ---------------------------------------------------------------------------
class TestTechnicalReport:
    def test_valid_report(self) -> None:
        report = TechnicalReport(
            symbol="BTCUSDT",
            asset_type="crypto",
            timeframes=["4h"],
        )
        assert report.symbol == "BTCUSDT"

    def test_invalid_direction(self) -> None:
        with pytest.raises(ValidationError):
            TechnicalReport(
                symbol="BTCUSDT",
                asset_type="crypto",
                timeframes=["4h"],
                direction="unknown",
            )


# ---------------------------------------------------------------------------
# NewsItem
# ---------------------------------------------------------------------------
class TestNewsItem:
    def test_valid_news_item(self) -> None:
        item = NewsItem(source="reuters", source_tier=1, title="Bitcoin surges")
        assert item.source_tier == 1

    def test_source_tier_must_be_1_to_3(self) -> None:
        with pytest.raises(ValidationError):
            NewsItem(source="reuters", source_tier=4, title="Bitcoin surges")

    def test_source_tier_zero_rejected(self) -> None:
        with pytest.raises(ValidationError):
            NewsItem(source="reuters", source_tier=0, title="Bitcoin surges")


# ---------------------------------------------------------------------------
# SentimentReport
# ---------------------------------------------------------------------------
class TestSentimentReport:
    def test_valid_sentiment(self) -> None:
        report = SentimentReport(
            symbol="BTCUSDT",
            sentiment="bullish",
        )
        assert report.sentiment == "bullish"

    def test_invalid_sentiment(self) -> None:
        with pytest.raises(ValidationError):
            SentimentReport(
                symbol="BTCUSDT",
                sentiment="extremely_bullish",
            )


# ---------------------------------------------------------------------------
# ShariahClassification
# ---------------------------------------------------------------------------
class TestShariahClassification:
    def test_valid_classification(self) -> None:
        classification = ShariahClassification(
            asset_id=uuid4(),
            symbol="BTCUSDT",
            status="halal",
            reason="No haram business activity",
        )
        assert classification.status == "halal"

    def test_invalid_status(self) -> None:
        with pytest.raises(ValidationError):
            ShariahClassification(
                asset_id=uuid4(),
                symbol="BTCUSDT",
                status="maybe",
                reason="Uncertain",
            )

    def test_classification_method(self) -> None:
        classification = ShariahClassification(
            asset_id=uuid4(),
            symbol="BTCUSDT",
            status="halal",
            reason="No haram business",
            classification_method="static_list",
        )
        assert classification.classification_method == "static_list"

    def test_classification_method_data_unavailable(self) -> None:
        classification = ShariahClassification(
            asset_id=uuid4(),
            symbol="AAPL",
            status="unclassified",
            reason="Financial data unavailable",
            classification_method="data_unavailable",
        )
        assert classification.classification_method == "data_unavailable"


# ---------------------------------------------------------------------------
# AgentStatus
# ---------------------------------------------------------------------------
class TestAgentStatus:
    def test_valid_status(self) -> None:
        status = AgentStatus(
            agent_name="technical",
            agent_port=8002,
            status="running",
        )
        assert status.agent_name == "technical"
        assert status.status == "running"

    def test_invalid_status(self) -> None:
        with pytest.raises(ValidationError):
            AgentStatus(
                agent_name="technical",
                agent_port=8002,
                status="unknown",
            )

    def test_default_consecutive_failures(self) -> None:
        status = AgentStatus(
            agent_name="technical",
            agent_port=8002,
            status="running",
        )
        assert status.consecutive_failures == 0


# ---------------------------------------------------------------------------
# SystemAlert
# ---------------------------------------------------------------------------
class TestSystemAlert:
    def test_valid_alert(self) -> None:
        alert = SystemAlert(
            severity="critical",
            category="agent_down",
            title="Technical Agent Down",
            message="Agent failed health check",
        )
        assert alert.severity == "critical"

    def test_invalid_severity(self) -> None:
        with pytest.raises(ValidationError):
            SystemAlert(
                severity="panic",
                category="system",
                title="Test",
                message="Test",
            )

    def test_invalid_category(self) -> None:
        with pytest.raises(ValidationError):
            SystemAlert(
                severity="info",
                category="unknown",
                title="Test",
                message="Test",
            )


# ---------------------------------------------------------------------------
# Watchlist
# ---------------------------------------------------------------------------
class TestWatchlist:
    def test_valid_watchlist(self) -> None:
        entry = Watchlist(asset_id=uuid4(), symbol="BTCUSDT")
        assert entry.symbol == "BTCUSDT"
        assert entry.scan_interval_minutes == 15  # Default

    def test_default_priority(self) -> None:
        entry = Watchlist(asset_id=uuid4(), symbol="BTCUSDT")
        assert entry.priority == 0


# ---------------------------------------------------------------------------
# OHLCVCache
# ---------------------------------------------------------------------------
class TestOHLCVCache:
    def test_valid_ohlcv(self) -> None:
        from datetime import datetime

        ohlcv = OHLCVCache(
            symbol="BTCUSDT",
            timeframe="4h",
            open_time=datetime.now(tz=UTC),
            open=Decimal("50000"),
            high=Decimal("51000"),
            low=Decimal("49000"),
            close=Decimal("50500"),
            volume=Decimal("1000"),
        )
        assert ohlcv.symbol == "BTCUSDT"


# ---------------------------------------------------------------------------
# PerformanceMetrics
# ---------------------------------------------------------------------------
class TestPerformanceMetrics:
    def test_valid_metrics(self) -> None:
        from datetime import datetime

        metrics = PerformanceMetrics(
            portfolio_id=uuid4(),
            period="daily",
            period_start=datetime.now(tz=UTC),
        )
        assert metrics.period == "daily"

    def test_invalid_period(self) -> None:
        from datetime import datetime

        with pytest.raises(ValidationError):
            PerformanceMetrics(
                portfolio_id=uuid4(),
                period="yearly",
                period_start=datetime.now(tz=UTC),
            )


# ---------------------------------------------------------------------------
# AIResponseCache
# ---------------------------------------------------------------------------
class TestAIResponseCache:
    def test_valid_cache_entry(self) -> None:
        from datetime import datetime, timedelta

        entry = AIResponseCache(
            cache_key="tech:BTCUSDT:4h",
            response_json={"answer": "bullish"},
            expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
        )
        assert entry.cache_key == "tech:BTCUSDT:4h"


# ---------------------------------------------------------------------------
# AppLog
# ---------------------------------------------------------------------------
class TestAppLog:
    def test_valid_log_entry(self) -> None:
        log = AppLog(
            agent_name="technical",
            level="INFO",
            message="Analysis complete",
        )
        assert log.agent_name == "technical"
        assert log.level == "INFO"

    def test_invalid_level(self) -> None:
        with pytest.raises(ValidationError):
            AppLog(
                agent_name="technical",
                level="VERBOSE",
                message="Analysis complete",
            )

    def test_default_context(self) -> None:
        log = AppLog(
            agent_name="technical",
            level="INFO",
            message="Test",
        )
        assert log.context == {}
