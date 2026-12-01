"""Integration tests for seed_db.py — T040.

These tests require a live Supabase connection and are skipped
by default in CI. Run with: pytest shared/tests/ -v -m integration
"""

# pyright: reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false
# pyright: reportAttributeAccessIssue=false
from __future__ import annotations

import os

import pytest

# Mark all tests in this module as integration tests
pytestmark = pytest.mark.integration


EXPECTED_CRYPTO_SYMBOLS = [
    "BTCUSDT",
    "ETHUSDT",
    "BNBUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "ADAUSDT",
    "DOGEUSDT",
    "DOTUSDT",
    "AVAXUSDT",
    "MATICUSDT",
]

EXPECTED_US_STOCK_SYMBOLS = [
    "AAPL",
    "MSFT",
    "GOOGL",
    "AMZN",
    "TSLA",
    "WYNN",
    "BAC",
    "JPM",
    "NVDA",
    "META",
]

EXPECTED_GULF_SYMBOLS = [
    "2222",
    "1120",
    "7010",
    "2010",
    "1180",
]


@pytest.fixture()
def supabase_client() -> object:
    """Create a real Supabase client for integration tests."""
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_SERVICE_KEY")

    if not url or not key:
        pytest.skip(
            "SUPABASE_URL and SUPABASE_SERVICE_KEY required for integration tests"
        )

    from supabase import create_client

    return create_client(url, key)


def test_seed_creates_all_expected_assets(supabase_client: object) -> None:
    """Verify seed ensures all expected assets exist."""
    client = supabase_client

    # Run seed script
    from scripts.seed_db import seed_assets

    seed_assets(client)

    result = client.table("assets").select("symbol, asset_type").execute()
    assert len(result.data) >= (
        len(EXPECTED_CRYPTO_SYMBOLS)
        + len(EXPECTED_US_STOCK_SYMBOLS)
        + len(EXPECTED_GULF_SYMBOLS)
    )

    # Verify crypto assets
    crypto_symbols = [a["symbol"] for a in result.data if a["asset_type"] == "crypto"]
    for symbol in EXPECTED_CRYPTO_SYMBOLS:
        assert symbol in crypto_symbols, f"Missing crypto asset: {symbol}"

    if any(a["asset_type"] == "us_stock" for a in result.data):
        us_stock_symbols = [
            a["symbol"] for a in result.data if a["asset_type"] == "us_stock"
        ]
        for symbol in EXPECTED_US_STOCK_SYMBOLS:
            assert symbol in us_stock_symbols, f"Missing US stock asset: {symbol}"
    else:
        stock_symbols = [a["symbol"] for a in result.data if a["asset_type"] == "stock"]
        for symbol in EXPECTED_US_STOCK_SYMBOLS:
            assert symbol in stock_symbols, f"Missing stock asset: {symbol}"

    if any(a["asset_type"] == "gulf_stock" for a in result.data):
        gulf_stock_symbols = [
            a["symbol"] for a in result.data if a["asset_type"] == "gulf_stock"
        ]
        for symbol in EXPECTED_GULF_SYMBOLS:
            assert symbol in gulf_stock_symbols, f"Missing Gulf stock asset: {symbol}"
    else:
        stock_symbols = [a["symbol"] for a in result.data if a["asset_type"] == "stock"]
        for symbol in EXPECTED_GULF_SYMBOLS:
            assert symbol in stock_symbols, f"Missing legacy stock asset: {symbol}"


def test_seed_idempotent(supabase_client: object) -> None:
    """Verify seed script is idempotent."""
    client = supabase_client

    # Run seed twice
    from scripts.seed_db import seed_assets

    seed_assets(client)
    result1 = client.table("assets").select("id").execute()
    count1 = len(result1.data)

    seed_assets(client)
    result2 = client.table("assets").select("id").execute()
    count2 = len(result2.data)

    # Count should be the same (no duplicates)
    assert count1 == count2


def test_default_portfolio_exists(supabase_client: object) -> None:
    """Verify the seeded portfolio matches configured defaults."""
    client = supabase_client

    from scripts.seed_db import seed_portfolio

    from shared.config import INITIAL_CAPITAL

    seed_portfolio(client)

    result = (
        client.table("portfolio")
        .select("initial_capital, current_balance, total_equity, is_active")
        .eq("name", "default")
        .execute()
    )
    assert len(result.data) >= 1
    portfolio = result.data[0]
    assert portfolio["initial_capital"] == INITIAL_CAPITAL
    assert portfolio["current_balance"] == INITIAL_CAPITAL
    assert portfolio["total_equity"] == INITIAL_CAPITAL


def test_seed_watchlist_covers_seeded_assets(supabase_client: object) -> None:
    """Verify watchlist contains seeded assets after running the seed helpers."""
    client = supabase_client

    from scripts.seed_db import seed_assets, seed_watchlist

    assets = seed_assets(client)
    seed_watchlist(client, assets)

    seeded_symbols = {asset["symbol"] for asset in assets}
    watchlist = client.table("watchlist").select("symbol").execute()
    watchlist_symbols = {row["symbol"] for row in watchlist.data}

    for symbol in seeded_symbols:
        assert symbol in watchlist_symbols, f"Missing watchlist entry for {symbol}"
