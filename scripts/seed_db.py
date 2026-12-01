"""Seed database script for MATS.

Populates Supabase with initial reference data:
- 25 initial assets (10 crypto + 10 US stocks + 5 Gulf stocks,
  mixed halal/haram/unclassified)
- 1 default portfolio with $1,000 initial capital (is_active=True — SM1)
- 25 watchlist entries (one per asset)

Run: python scripts/seed_db.py

Idempotent: Uses UPSERT pattern — safe to run multiple times.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Add project root to path so shared modules are importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared.config import INITIAL_CAPITAL
from shared.supabase_client import get_supabase_client

# ---------------------------------------------------------------------------
# Seed data: 20 assets (10 crypto + 10 stocks)
# ---------------------------------------------------------------------------
CRYPTO_ASSETS = [
    {
        "symbol": "BTCUSDT",
        "name": "Bitcoin",
        "asset_type": "crypto",
        "exchange": "Binance",
        "shariah_status": "halal",
        "data_source": "binance",
    },
    {
        "symbol": "ETHUSDT",
        "name": "Ethereum",
        "asset_type": "crypto",
        "exchange": "Binance",
        "shariah_status": "halal",
        "data_source": "binance",
    },
    {
        "symbol": "BNBUSDT",
        "name": "Binance Coin",
        "asset_type": "crypto",
        "exchange": "Binance",
        "shariah_status": "unclassified",
        "data_source": "binance",
    },
    {
        "symbol": "SOLUSDT",
        "name": "Solana",
        "asset_type": "crypto",
        "exchange": "Binance",
        "shariah_status": "halal",
        "data_source": "binance",
    },
    {
        "symbol": "XRPUSDT",
        "name": "Ripple",
        "asset_type": "crypto",
        "exchange": "Binance",
        "shariah_status": "unclassified",
        "data_source": "binance",
    },
    {
        "symbol": "ADAUSDT",
        "name": "Cardano",
        "asset_type": "crypto",
        "exchange": "Binance",
        "shariah_status": "halal",
        "data_source": "binance",
    },
    {
        "symbol": "DOGEUSDT",
        "name": "Dogecoin",
        "asset_type": "crypto",
        "exchange": "Binance",
        "shariah_status": "unclassified",
        "data_source": "binance",
    },
    {
        "symbol": "DOTUSDT",
        "name": "Polkadot",
        "asset_type": "crypto",
        "exchange": "Binance",
        "shariah_status": "halal",
        "data_source": "binance",
    },
    {
        "symbol": "AVAXUSDT",
        "name": "Avalanche",
        "asset_type": "crypto",
        "exchange": "Binance",
        "shariah_status": "halal",
        "data_source": "binance",
    },
    {
        "symbol": "MATICUSDT",
        "name": "Polygon",
        "asset_type": "crypto",
        "exchange": "Binance",
        "shariah_status": "halal",
        "data_source": "binance",
    },
]

STOCK_ASSETS = [
    {
        "symbol": "AAPL",
        "name": "Apple Inc.",
        "asset_type": "us_stock",
        "exchange": "NASDAQ",
        "shariah_status": "halal",
        "data_source": "yfinance",
    },
    {
        "symbol": "MSFT",
        "name": "Microsoft",
        "asset_type": "us_stock",
        "exchange": "NASDAQ",
        "shariah_status": "halal",
        "data_source": "yfinance",
    },
    {
        "symbol": "GOOGL",
        "name": "Alphabet Inc.",
        "asset_type": "us_stock",
        "exchange": "NASDAQ",
        "shariah_status": "halal",
        "data_source": "yfinance",
    },
    {
        "symbol": "AMZN",
        "name": "Amazon",
        "asset_type": "us_stock",
        "exchange": "NASDAQ",
        "shariah_status": "halal",
        "data_source": "yfinance",
    },
    {
        "symbol": "TSLA",
        "name": "Tesla",
        "asset_type": "us_stock",
        "exchange": "NASDAQ",
        "shariah_status": "halal",
        "data_source": "yfinance",
    },
    {
        "symbol": "WYNN",
        "name": "Wynn Resorts",
        "asset_type": "us_stock",
        "exchange": "NASDAQ",
        "shariah_status": "haram",
        "data_source": "yfinance",
    },
    {
        "symbol": "BAC",
        "name": "Bank of America",
        "asset_type": "us_stock",
        "exchange": "NYSE",
        "shariah_status": "haram",
        "data_source": "yfinance",
    },
    {
        "symbol": "JPM",
        "name": "JPMorgan Chase",
        "asset_type": "us_stock",
        "exchange": "NYSE",
        "shariah_status": "haram",
        "data_source": "yfinance",
    },
    {
        "symbol": "NVDA",
        "name": "NVIDIA",
        "asset_type": "us_stock",
        "exchange": "NASDAQ",
        "shariah_status": "halal",
        "data_source": "yfinance",
    },
    {
        "symbol": "META",
        "name": "Meta Platforms",
        "asset_type": "us_stock",
        "exchange": "NASDAQ",
        "shariah_status": "halal",
        "data_source": "yfinance",
    },
]

GULF_STOCKS = [
    {
        "symbol": "2222",
        "name": "Saudi Aramco",
        "asset_type": "gulf_stock",
        "exchange": "TADAWUL",
        "shariah_status": "unclassified",
        "data_source": "marketaux",
    },
    {
        "symbol": "1120",
        "name": "Al Rajhi Bank",
        "asset_type": "gulf_stock",
        "exchange": "TADAWUL",
        "shariah_status": "unclassified",
        "data_source": "marketaux",
    },
    {
        "symbol": "7010",
        "name": "STC",
        "asset_type": "gulf_stock",
        "exchange": "TADAWUL",
        "shariah_status": "unclassified",
        "data_source": "marketaux",
    },
    {
        "symbol": "2010",
        "name": "SABIC",
        "asset_type": "gulf_stock",
        "exchange": "TADAWUL",
        "shariah_status": "unclassified",
        "data_source": "marketaux",
    },
    {
        "symbol": "1180",
        "name": "SNB Financial",
        "asset_type": "gulf_stock",
        "exchange": "TADAWUL",
        "shariah_status": "unclassified",
        "data_source": "marketaux",
    },
]
# All Gulf stocks start with shariah_status = 'unclassified'
# Shariah Compliance Agent will classify them in Phase 2.


def seed_assets(client: object) -> list[dict]:
    """Insert only missing seed assets and return matching asset rows."""
    all_assets = CRYPTO_ASSETS + STOCK_ASSETS + GULF_STOCKS
    target_symbols = {asset["symbol"] for asset in all_assets}

    existing_result = client.table("assets").select("symbol").execute()
    existing_symbols = {
        row["symbol"]
        for row in (existing_result.data or [])
        if isinstance(row, dict) and "symbol" in row
    }
    missing_assets = [
        asset for asset in all_assets if asset["symbol"] not in existing_symbols
    ]

    if missing_assets:
        try:
            client.table("assets").insert(missing_assets).execute()
        except Exception as exc:
            exc_text = str(exc)
            if (
                "data_source" not in exc_text
                and "assets_asset_type_check" not in exc_text
            ):
                raise
            legacy_assets = [
                {
                    key: (
                        "stock"
                        if key == "asset_type" and value in {"us_stock", "gulf_stock"}
                        else value
                    )
                    for key, value in asset.items()
                    if key != "data_source"
                }
                for asset in missing_assets
            ]
            client.table("assets").insert(legacy_assets).execute()

    print(
        f"Seed assets ready: {len(all_assets)} total "
        f"({len(missing_assets)} inserted, {len(all_assets) - len(missing_assets)} already present)"
    )

    assets = client.table("assets").select("id, symbol").execute()
    return [
        row
        for row in (assets.data or [])
        if isinstance(row, dict) and row.get("symbol") in target_symbols
    ]


def seed_portfolio(client: object) -> None:
    """Insert default portfolio with initial capital from config.

    Does not overwrite an existing live portfolio.
    """
    portfolio = {
        "name": "default",
        "initial_capital": INITIAL_CAPITAL,
        "current_balance": INITIAL_CAPITAL,
        "total_equity": INITIAL_CAPITAL,
        # SM1: is_active=True is REQUIRED — the unique partial index
        # (one_active_portfolio WHERE is_active=true) ensures exactly one active
        # portfolio exists.  Without this flag, get_active_portfolio() raises
        # PGRST116 on fresh deploys and the entire trading pipeline is dead.
        "is_active": True,
    }

    existing = (
        client.table("portfolio").select("id").eq("name", "default").limit(1).execute()
    )
    if existing.data:
        print("Default portfolio already exists")
        return

    client.table("portfolio").insert(portfolio).execute()

    print(f"✅ Seeded default portfolio with ${INITIAL_CAPITAL:,.2f} initial capital")


def seed_watchlist(client: object, assets: list[dict]) -> None:
    """Insert watchlist entries for all seeded assets.

    Inserts only missing rows to avoid overwriting a live watchlist.
    """
    existing = client.table("watchlist").select("asset_id").execute()
    existing_asset_ids = {
        row["asset_id"]
        for row in (existing.data or [])
        if isinstance(row, dict) and "asset_id" in row
    }

    watchlist_entries = []
    for i, asset in enumerate(assets):
        asset_id = asset["id"]
        if asset_id in existing_asset_ids:
            continue
        watchlist_entries.append(
            {
                "asset_id": asset_id,
                "symbol": asset["symbol"],
                "priority": i,
                "scan_interval_minutes": 15,
                "is_active": True,
            }
        )

    if watchlist_entries:
        client.table("watchlist").insert(watchlist_entries).execute()

    print(f"Watchlist seed complete: {len(watchlist_entries)} inserted")


def main() -> None:
    """Run all seed operations."""
    print("🌱 Seeding MATS database...")

    client = get_supabase_client()

    # Seed in dependency order
    assets = seed_assets(client)
    seed_portfolio(client)
    seed_watchlist(client, assets)

    print("\n🎉 Database seeding complete!")


if __name__ == "__main__":
    main()
