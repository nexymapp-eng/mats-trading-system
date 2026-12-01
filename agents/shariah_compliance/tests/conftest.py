"""Shared test fixtures for Shariah Compliance Agent tests.

Provides mock Supabase client, mock AI client, mock AI cache,
mock logger, and sample asset data for unit and integration tests.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

# ---------------------------------------------------------------------------
# Sample Asset Data
# ---------------------------------------------------------------------------

SAMPLE_ASSETS: list[dict[str, Any]] = [
    {
        "id": "a1000000-0000-0000-0000-000000000001",
        "symbol": "AAPL",
        "name": "Apple Inc.",
        "asset_type": "stock",
        "exchange": "NASDAQ",
        "shariah_status": "unclassified",
        "shariah_last_checked": None,
        "is_active": True,
    },
    {
        "id": "a1000000-0000-0000-0000-000000000002",
        "symbol": "WYNN",
        "name": "Wynn Resorts",
        "asset_type": "stock",
        "exchange": "NASDAQ",
        "shariah_status": "unclassified",
        "shariah_last_checked": None,
        "is_active": True,
    },
    {
        "id": "a1000000-0000-0000-0000-000000000003",
        "symbol": "BTCUSDT",
        "name": "Bitcoin / USDT",
        "asset_type": "crypto",
        "exchange": "Binance",
        "shariah_status": "unclassified",
        "shariah_last_checked": None,
        "is_active": True,
    },
    {
        "id": "a1000000-0000-0000-0000-000000000004",
        "symbol": "MSFT",
        "name": "Microsoft Corporation",
        "asset_type": "stock",
        "exchange": "NASDAQ",
        "shariah_status": "unclassified",
        "shariah_last_checked": None,
        "is_active": True,
    },
    {
        "id": "a1000000-0000-0000-0000-000000000005",
        "symbol": "MO",
        "name": "Altria Group (Tobacco)",
        "asset_type": "stock",
        "exchange": "NYSE",
        "shariah_status": "unclassified",
        "shariah_last_checked": None,
        "is_active": True,
    },
]

# yfinance-style info dicts for mocking Ticker.info
YFINANCE_AAPL_INFO: dict[str, Any] = {
    "symbol": "AAPL",
    "sector": "Technology",
    "industry": "Consumer Electronics",
    "longBusinessSummary": "Apple Inc. designs, manufactures, and markets smartphones, personal computers, tablets, wearables, and accessories worldwide.",
    "totalDebt": 111_110_000_000,
    "totalStockholderEquity": 62_146_000_000,
    "totalRevenue": 383_285_000_000,
    "interestExpense": 3_933_000_000,
    "cashAndShortTermInvestments": 29_965_000_000,
    "totalAssets": 352_583_000_000,
}

YFINANCE_WYNN_INFO: dict[str, Any] = {
    "symbol": "WYNN",
    "sector": "Consumer Cyclical",
    "industry": "Resorts & Casinos",
    "longBusinessSummary": "Wynn Resorts, Limited designs, develops, and operates integrated resorts.",
    "totalDebt": 12_000_000_000,
    "totalStockholderEquity": -2_000_000_000,
    "totalRevenue": 6_530_000_000,
    "interestExpense": 600_000_000,
    "cashAndShortTermInvestments": 2_500_000_000,
    "totalAssets": 14_000_000_000,
}

# High-debt company (for financial ratio failure testing)
YFINANCE_HIGH_DEBT_INFO: dict[str, Any] = {
    "symbol": "HIGHDEBT",
    "sector": "Industrials",
    "industry": "Industrial Conglomerates",
    "longBusinessSummary": "A fictional company with high debt for testing.",
    "totalDebt": 500_000_000,
    "totalStockholderEquity": 1_000_000_000,
    "totalRevenue": 2_000_000_000,
    "interestExpense": 120_000_000,  # 6% of revenue → exceeds 5%
    "cashAndShortTermInvestments": 400_000_000,  # 40% of total → exceeds 33%
    "totalAssets": 1_000_000_000,
}

# Clean company (all ratios passing)
YFINANCE_CLEAN_INFO: dict[str, Any] = {
    "symbol": "CLEAN",
    "sector": "Technology",
    "industry": "Software—Application",
    "longBusinessSummary": "A fictional company with clean financials for testing.",
    "totalDebt": 200_000_000,
    "totalStockholderEquity": 1_000_000_000,  # D/E = 0.20 < 0.33
    "totalRevenue": 5_000_000_000,
    "interestExpense": 10_000_000,  # 0.2% of revenue < 5%
    "cashAndShortTermInvestments": 300_000_000,  # 15% of total < 33%
    "totalAssets": 2_000_000_000,
}


# ---------------------------------------------------------------------------
# Sample Classification Records
# ---------------------------------------------------------------------------


def make_classification_record(
    symbol: str,
    status: str = "halal",
    method: str = "financial_filter",
    confidence: float = 92.5,
    days_ago: int = 0,
) -> dict[str, Any]:
    """Build a mock shariah_classifications row.

    Args:
        symbol: Asset symbol.
        status: halal, haram, or unclassified.
        method: Classification method used.
        confidence: Confidence score 0-100.
        days_ago: How many days ago the classification was made
                  (for testing 30-day expiry logic).
    """
    created = datetime.now(tz=UTC) - timedelta(days=days_ago)
    return {
        "id": f"c1000000-0000-0000-0000-{symbol.lower()[:12]:>012}",
        "asset_id": f"a1000000-0000-0000-0000-{symbol.lower()[:12]:>012}",
        "symbol": symbol,
        "status": status,
        "classification_method": method,
        "confidence": confidence,
        "reason": f"Test classification for {symbol}",
        "shariah_source": "AAOIFI Standard 21",
        "financial_ratios": {
            "debt_to_equity": 0.25,
            "interest_income_pct": 1.2,
            "cash_receivables_pct": 15.0,
        },
        "classified_by": "system",
        "created_at": created.isoformat(),
    }


SAMPLE_HALAL_CLASSIFICATION = make_classification_record(
    "AAPL", "halal", "financial_filter", 92.5
)
SAMPLE_HARAM_CLASSIFICATION = make_classification_record(
    "WYNN", "haram", "static_list", 99.0
)
SAMPLE_EXPIRED_CLASSIFICATION = make_classification_record(
    "MSFT", "halal", "ai_classified", 88.0, days_ago=31
)


# ---------------------------------------------------------------------------
# Mock Supabase Client Fixture
# ---------------------------------------------------------------------------


class MockSupabaseTable:
    """Fluent mock for Supabase table operations (select/insert/upsert/update)."""

    def __init__(self, data: list[dict[str, Any]] | None = None) -> None:
        self._data = data or []
        self._chain = self

    def select(self, *_args: str) -> MockSupabaseTable:
        return self

    def insert(self, _row: dict[str, Any]) -> MockSupabaseTable:
        return self

    def upsert(self, _row: dict[str, Any], **_kw: Any) -> MockSupabaseTable:
        return self

    def update(self, _row: dict[str, Any]) -> MockSupabaseTable:
        return self

    def eq(self, _col: str, _val: Any) -> MockSupabaseTable:
        return self

    def gt(self, _col: str, _val: Any) -> MockSupabaseTable:
        return self

    def lt(self, _col: str, _val: Any) -> MockSupabaseTable:
        return self

    def order(self, _col: str, **_kw: Any) -> MockSupabaseTable:
        return self

    def limit(self, _n: int) -> MockSupabaseTable:
        return self

    def execute(self) -> MagicMock:
        result = MagicMock()
        result.data = self._data
        return result


class MockSupabaseClient:
    """Lightweight mock for supabase.Client used in tests.

    Call `set_table_data(table_name, rows)` to control what
    queries return for each table.
    """

    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {}

    def set_table_data(self, table_name: str, data: list[dict[str, Any]]) -> None:
        """Pre-load data for a table so queries return it."""
        self._tables[table_name] = data

    def table(self, name: str) -> MockSupabaseTable:
        return MockSupabaseTable(self._tables.get(name, []))


@pytest.fixture()
def mock_supabase() -> Iterator[MockSupabaseClient]:
    """Provide a MockSupabaseClient and patch get_supabase_client."""
    client = MockSupabaseClient()
    with patch("shared.supabase_client.get_supabase_client", return_value=client):
        yield client


# ---------------------------------------------------------------------------
# Mock AI Client Fixture
# ---------------------------------------------------------------------------


@pytest.fixture()
def mock_ai_client() -> Iterator[MagicMock]:
    """Provide a mocked GeminiClient.

    Default behaviour: returns a valid JSON halal classification.
    Override `.generate_content.return_value` in individual tests.
    """
    client = MagicMock()
    client.generate_content.return_value = (
        '{"status": "halal", "confidence": 88, '
        '"reason": "Core business is permissible technology.", '
        '"concerns": []}'
    )
    with patch("shared.ai_client.GeminiClient", return_value=client):
        yield client


# ---------------------------------------------------------------------------
# Mock AI Cache Fixture
# ---------------------------------------------------------------------------


@pytest.fixture()
def mock_ai_cache() -> Iterator[tuple[MagicMock, MagicMock]]:
    """Patch shared.ai_cache functions.

    Returns (mock_get, mock_set) so tests can control cache behaviour.
    Default: cache miss (get returns None).
    """
    with (
        patch("shared.ai_cache.get_cached_response", return_value=None) as mock_get,
        patch("shared.ai_cache.cache_response") as mock_set,
    ):
        yield mock_get, mock_set


# ---------------------------------------------------------------------------
# Mock Logger Fixture
# ---------------------------------------------------------------------------


@pytest.fixture()
def mock_logger() -> Iterator[MagicMock]:
    """Patch shared.logger.log to prevent DB writes during tests."""
    with patch("shared.logger.log") as mock_log:
        yield mock_log


# ---------------------------------------------------------------------------
# Sample Data Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def sample_assets() -> list[dict[str, Any]]:
    """Return a copy of the sample assets list."""
    return [dict(a) for a in SAMPLE_ASSETS]


@pytest.fixture()
def halal_classification() -> dict[str, Any]:
    """Return a sample HALAL classification record."""
    return dict(SAMPLE_HALAL_CLASSIFICATION)


@pytest.fixture()
def haram_classification() -> dict[str, Any]:
    """Return a sample HARAM classification record."""
    return dict(SAMPLE_HARAM_CLASSIFICATION)


@pytest.fixture()
def expired_classification() -> dict[str, Any]:
    """Return a classification that is > 30 days old (expired)."""
    return dict(SAMPLE_EXPIRED_CLASSIFICATION)
