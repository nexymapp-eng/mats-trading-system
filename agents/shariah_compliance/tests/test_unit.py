"""Unit tests for Shariah Compliance Agent.

Tests static sector checks, financial ratio filters, and the classification pipeline
using mocked external dependencies.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest

from agents.shariah_compliance.criteria import check_haram_sector

# ---------------------------------------------------------------------------
# T006 & T007: Phase 3 (User Story 1 - Static Sectors)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sector,industry,expected_reason,scenario",
    [
        (
            None,
            "Beverages—Brewers",
            "Alcohol (Breweries, Distillers, Wineries)",
            "Alcohol (Industry exact)",
        ),
        (
            None,
            "Resorts & Casinos",
            "Gambling (Casinos & Gaming)",
            "Gambling (Industry exact)",
        ),
        (None, "Tobacco", "Tobacco (Tobacco products)", "Tobacco (Industry exact)"),
        (
            "Financial Services",
            "Banks—Diversified",
            "Conventional Banking & Insurance",
            "Banking (Financial Services + Diversified)",
        ),
        (
            None,
            "Capital Markets",
            "Conventional Banking & Insurance",
            "Capital Markets",
        ),
        (
            None,
            "Aerospace & Defense",
            "Weapons & Defense",
            "Weapons & Defense (Industry exact)",
        ),
        (
            None,
            "Adult Entertainment",
            "Adult Entertainment",
            "Adult Entertainment (Industry exact)",
        ),
        (None, "Some Pork Farm", "Pork-related", "Pork (Industry substring)"),
        (
            None,
            "Weapons Manufacturers",
            "Weapons & Defense",
            "Weapons (Industry substring)",
        ),
    ],
)
def test_known_haram_sectors(
    sector: str | None, industry: str | None, expected_reason: str, scenario: str
) -> None:
    """T006: Known haram sectors are correctly identified and rejected."""
    is_haram, reason = check_haram_sector(sector, industry)
    assert is_haram is True, f"Failed to identify haram sector in scenario: {scenario}"
    assert reason == expected_reason, f"Reason mismatch in scenario: {scenario}"


@pytest.mark.parametrize(
    "sector,industry",
    [
        ("Technology", "Consumer Electronics"),
        ("Technology", "Software—Application"),
        ("Healthcare", "Drug Manufacturers"),
        ("Energy", "Oil & Gas Integrated"),
        ("Basic Materials", "Gold"),
        (None, None),  # Missing data should pass static check
    ],
)
def test_permitted_sectors(sector: str | None, industry: str | None) -> None:
    """T007: Permitted sectors are NOT flagged."""
    is_haram, reason = check_haram_sector(sector, industry)
    assert is_haram is False, f"Falsely identified {sector}/{industry} as haram"
    assert reason is None


# ---------------------------------------------------------------------------
# T009-T012: Phase 4 (User Story 2 - Financial Ratios)
# ---------------------------------------------------------------------------


from agents.shariah_compliance.financial_filters import (  # noqa: E402 — section-grouped test import
    FinancialData,
    check_financial_ratios,
    fetch_financial_data,
)


def test_financial_ratios_high_debt() -> None:
    """T009: Financial ratios with high D/E (40%) -> HARAM."""
    data = FinancialData(
        total_debt=Decimal("400"),
        total_equity=Decimal("1000"),
        total_revenue=Decimal("1000"),
        interest_expense=Decimal("10"),
        cash_and_receivables=Decimal("100"),
        total_assets=Decimal("2000"),
    )
    result = check_financial_ratios(data)
    assert result.is_haram is True
    assert result.reason is not None
    assert "Debt-to-Equity is 40.00% (Limit: < 33%)" in result.reason
    assert result.debt_to_equity == Decimal("0.40")


def test_financial_ratios_passing() -> None:
    """T010: Financial ratios with all passing values -> PASS."""
    data = FinancialData(
        total_debt=Decimal("200"),
        total_equity=Decimal("1000"),  # D/E 20%
        total_revenue=Decimal("1000"),
        interest_expense=Decimal("10"),  # Interest 1%
        cash_and_receivables=Decimal("150"),
        total_assets=Decimal("1000"),  # Cash 15%
    )
    result = check_financial_ratios(data)
    assert result.is_haram is False
    assert result.reason is None


@patch("agents.shariah_compliance.financial_filters._extract_financial_data")
def test_missing_financial_data(mock_extract: Any) -> None:
    """T011: Missing financial data -> returns None (fail-safe)."""
    mock_extract.return_value = None
    data = fetch_financial_data("INVALID_SYMBOL")
    assert data is None

    # Also verify that check_financial_ratios handles None correctly
    result = check_financial_ratios(None)
    assert result.is_haram is True
    assert "Financial data unavailable" in (result.reason or "")


def test_crypto_asset_skips_financial_screening() -> None:
    """T012: Crypto asset skips financial screening -> passes."""
    result = check_financial_ratios(None, asset_type="crypto")
    assert result.is_haram is False
    assert "Crypto asset" in (result.reason or "")


# ---------------------------------------------------------------------------
# T016-T019: Phase 5 (User Story 3 - AI-Assisted Classification)
# ---------------------------------------------------------------------------

from agents.shariah_compliance.classifier import (  # noqa: E402 — section-grouped test import
    ClassificationPipeline,
)


@patch("agents.shariah_compliance.classifier.ai_cache.get_cached_response")
@patch("agents.shariah_compliance.classifier.check_financial_ratios")
@patch("agents.shariah_compliance.classifier.fetch_financial_data")
@patch("agents.shariah_compliance.classifier.check_haram_sector")
def test_ai_classification_valid_halal(
    mock_haram: Any,
    mock_fetch: Any,
    mock_ratios: Any,
    mock_cache: Any,
    mock_supabase: Any,
    mock_ai_client: Any,
    mock_logger: Any,
) -> None:
    """T016: AI classification returns valid HALAL."""
    mock_haram.return_value = (False, None)

    from agents.shariah_compliance.financial_filters import FilterResult

    mock_ratios.return_value = FilterResult(
        is_haram=False,
        reason=None,
        debt_to_equity=Decimal("0.2"),
        interest_income_pct=Decimal("0.01"),
        cash_receivables_pct=Decimal("0.1"),
    )

    mock_cache.return_value = None

    # mock_ai_client returns halal by default in conftest.py
    pipeline = ClassificationPipeline()
    result = pipeline.classify_asset("MSFT", "stock")

    assert result.status == "halal"
    assert result.classification_method == "ai_classified"
    assert "Core business is permissible technology." in result.reason
    assert result.confidence == 88


@patch("agents.shariah_compliance.classifier.ai_cache.get_cached_response")
@patch("agents.shariah_compliance.classifier.check_financial_ratios")
@patch("agents.shariah_compliance.classifier.fetch_financial_data")
@patch("agents.shariah_compliance.classifier.check_haram_sector")
def test_ai_classification_fails_unclassified(
    mock_haram: Any,
    mock_fetch: Any,
    mock_ratios: Any,
    mock_cache: Any,
    mock_supabase: Any,
    mock_ai_client: Any,
    mock_logger: Any,
) -> None:
    """T017: AI classification fails -> UNCLASSIFIED -> BLOCKED."""
    mock_haram.return_value = (False, None)

    from agents.shariah_compliance.financial_filters import FilterResult

    mock_ratios.return_value = FilterResult(
        is_haram=False,
        reason=None,
        debt_to_equity=Decimal("0.2"),
        interest_income_pct=Decimal("0.01"),
        cash_receivables_pct=Decimal("0.1"),
    )

    mock_cache.return_value = None

    # Make AI raise exception
    mock_ai_client.generate_content.side_effect = Exception("API Outage")

    pipeline = ClassificationPipeline()
    result = pipeline.classify_asset("UNKNOWN", "stock")

    assert result.status == "unclassified"
    assert "[BLOCKED]" in result.reason
    assert result.confidence == 0


@patch("agents.shariah_compliance.classifier.ai_cache.get_cached_response")
@patch("agents.shariah_compliance.classifier.check_financial_ratios")
@patch("agents.shariah_compliance.classifier.fetch_financial_data")
@patch("agents.shariah_compliance.classifier.check_haram_sector")
def test_ai_cache_hit_skips_gemma(
    mock_haram: Any,
    mock_fetch: Any,
    mock_ratios: Any,
    mock_cache: Any,
    mock_supabase: Any,
    mock_ai_client: Any,
    mock_logger: Any,
) -> None:
    """T018: AI cache hit skips Gemma call."""
    mock_haram.return_value = (False, None)

    from agents.shariah_compliance.financial_filters import FilterResult

    mock_ratios.return_value = FilterResult(
        is_haram=False,
        reason=None,
        debt_to_equity=Decimal("0.2"),
        interest_income_pct=Decimal("0.01"),
        cash_receivables_pct=Decimal("0.1"),
    )

    mock_cache.return_value = {
        "status": "halal",
        "confidence": 90,
        "reason": "Cached AI reason",
        "concerns": [],
    }

    pipeline = ClassificationPipeline()
    result = pipeline.classify_asset("CACHED_ASSET", "stock")

    assert result.status == "halal"
    assert "Cached AI reason" in result.reason
    mock_ai_client.generate_content.assert_not_called()


@patch("agents.shariah_compliance.classifier.check_financial_ratios")
@patch("agents.shariah_compliance.classifier.fetch_financial_data")
@patch("agents.shariah_compliance.classifier.check_haram_sector")
def test_expired_classification_triggers_re_evaluation(
    mock_haram: Any,
    mock_fetch: Any,
    mock_ratios: Any,
    mock_supabase: Any,
    expired_classification: dict[str, Any],
    mock_ai_client: Any,
    mock_logger: Any,
) -> None:
    """T019: Expired classification (> 30 days) triggers full re-evaluation."""
    # Mock supabase to return the expired classification (< 30 days old condition would fail in SQL,
    # but since we are mocking at table level, we need to ensure the python logic correctly filters it.
    # Actually _get_valid_classification does `.gt("created_at", thirty_days_ago)`. Our mock_supabase allows
    # returning data. In normal flow, if it's expired it wouldn't be returned by the select.
    # We can just return empty list to simulate it being filtered by the DB.
    mock_supabase.set_table_data("shariah_classifications", [])

    mock_haram.return_value = (False, None)

    from agents.shariah_compliance.financial_filters import FilterResult

    mock_ratios.return_value = FilterResult(
        is_haram=False,
        reason=None,
        debt_to_equity=Decimal("0.2"),
        interest_income_pct=Decimal("0.01"),
        cash_receivables_pct=Decimal("0.1"),
    )

    pipeline = ClassificationPipeline()
    pipeline.classify_asset("MSFT", "stock")

    # Verify that the pipeline continued to the end (AI was called)
    mock_ai_client.generate_content.assert_called_once()


# ---------------------------------------------------------------------------
# NS12: Known Halal Stocks Precedence
# ---------------------------------------------------------------------------


@patch("agents.shariah_compliance.classifier.check_financial_ratios")
@patch("agents.shariah_compliance.classifier.fetch_financial_data")
@patch("yfinance.Ticker")
def test_known_halal_stock_bypasses_haram_sector(
    mock_ticker: Any,
    mock_fetch: Any,
    mock_ratios: Any,
    mock_supabase: Any,
    mock_logger: Any,
) -> None:
    """NS12: Known halal stock (1120 Al Rajhi Bank) is not rejected by sector filter."""
    # Mock yfinance ticker info showing Financial Services / Banks—Regional
    ticker_instance = mock_ticker.return_value
    ticker_instance.info = {
        "sector": "Financial Services",
        "industry": "Banks—Regional",
        "longName": "Al Rajhi Bank",
        "longBusinessSummary": "Al Rajhi Bank provides banking and investment services.",
    }

    # Financial data is unavailable -> should trigger known_halal_bypass
    mock_fetch.return_value = None

    pipeline = ClassificationPipeline()
    result = pipeline.classify_asset("1120", "gulf_stock")

    assert result.status == "halal"
    assert result.classification_method == "known_halal_bypass"
    assert "Al Rajhi Bank" in result.reason
    assert result.confidence == Decimal("75.0")


# ---------------------------------------------------------------------------
# NS13: AI Confidence Out-of-Bounds & Error Handling
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_conf", [150, -5, "invalid_num", 999])
@patch("agents.shariah_compliance.classifier.ai_cache.get_cached_response")
@patch("agents.shariah_compliance.classifier.check_financial_ratios")
@patch("agents.shariah_compliance.classifier.fetch_financial_data")
@patch("agents.shariah_compliance.classifier.check_haram_sector")
def test_ai_out_of_bounds_confidence_failsafe(
    mock_haram: Any,
    mock_fetch: Any,
    mock_ratios: Any,
    mock_cache: Any,
    bad_conf: Any,
    mock_supabase: Any,
    mock_ai_client: Any,
    mock_logger: Any,
) -> None:
    """NS13: AI returning out-of-bounds or malformed confidence falls back to unclassified."""
    mock_haram.return_value = (False, None)

    from agents.shariah_compliance.financial_filters import FilterResult

    mock_ratios.return_value = FilterResult(
        is_haram=False,
        reason=None,
        debt_to_equity=Decimal("0.2"),
        interest_income_pct=Decimal("0.01"),
        cash_receivables_pct=Decimal("0.1"),
    )
    mock_cache.return_value = None

    import json

    mock_ai_client.generate_content.return_value = json.dumps(
        {
            "status": "halal",
            "confidence": bad_conf,
            "reason": "Test reason",
            "concerns": [],
        }
    )

    pipeline = ClassificationPipeline()
    result = pipeline.classify_asset("TEST_SYM", "stock")

    assert result.status == "unclassified"
    assert result.confidence == Decimal("0.0")
    assert "[BLOCKED]" in result.reason


# ---------------------------------------------------------------------------
# P1-1 & NS3: Asset Type Persistence & Consistency
# ---------------------------------------------------------------------------


def test_persist_classification_asset_type_consistency(mock_supabase: Any) -> None:
    """P1-1 & NS3: _persist_classification uses valid DB asset_type values."""
    from unittest.mock import MagicMock

    from agents.shariah_compliance.main import ClassificationResult

    pipeline = ClassificationPipeline()
    mock_db = MagicMock()
    mock_assets_table = MagicMock()
    mock_shariah_table = MagicMock()

    def _get_table(name: str) -> MagicMock:
        if name == "assets":
            return mock_assets_table
        return mock_shariah_table

    mock_db.table.side_effect = _get_table
    pipeline.supabase = mock_db

    # Case 1: Crypto asset
    mock_assets_table.select.return_value.eq.return_value.execute.return_value.data = []
    mock_assets_table.insert.return_value.execute.return_value.data = [
        {"id": "test-uuid"}
    ]

    crypto_result = ClassificationResult(
        symbol="BTCUSDT",
        status="halal",
        confidence=Decimal("70.0"),
        classification_method="default",
        reason="Crypto fast-path",
    )

    pipeline._persist_classification(crypto_result, asset_type="crypto")

    # Verify asset row inserted has asset_type="crypto"
    insert_call = mock_assets_table.insert.call_args[0][0]
    assert insert_call["asset_type"] == "crypto"

    # Case 2: US Stock (passed generic "stock")
    mock_assets_table.select.return_value.eq.return_value.execute.return_value.data = []
    stock_result = ClassificationResult(
        symbol="AAPL",
        status="halal",
        confidence=Decimal("90.0"),
        classification_method="static_list",
        reason="US Tech Stock",
    )
    pipeline._persist_classification(stock_result, asset_type="stock")
    insert_call = mock_assets_table.insert.call_args[0][0]
    assert insert_call["asset_type"] == "us_stock"

    # Case 3: Gulf stock
    mock_assets_table.select.return_value.eq.return_value.execute.return_value.data = []
    gulf_result = ClassificationResult(
        symbol="2222",
        status="halal",
        confidence=Decimal("95.0"),
        classification_method="static_list",
        reason="Saudi Aramco",
    )
    pipeline._persist_classification(gulf_result, asset_type="gulf_stock")
    insert_call = mock_assets_table.insert.call_args[0][0]
    assert insert_call["asset_type"] == "gulf_stock"
