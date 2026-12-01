"""News collector base interface and registry.

Defines the BaseCollector ABC that all news collectors must implement,
and a registry for mapping source names to collector instances.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BaseCollector(ABC):
    """Abstract base class for news collectors.

    Each collector must implement the collect() method which returns
    a list of raw news item dicts. Collectors should handle their
    own errors gracefully — returning an empty list on failure.
    """

    @abstractmethod
    async def collect(self, symbol: str, asset_type: str) -> list[dict[str, Any]]:
        """Collect news items for the given symbol and asset type.

        Args:
            symbol: Trading symbol (e.g., "BTC", "AAPL").
            asset_type: Asset category — "crypto" or "stock".

        Returns:
            List of raw news item dicts with keys:
            source, source_tier, title, url, content_summary,
            symbols_mentioned, published_at, collected_at
        """
        ...

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique identifier for this collector (e.g., 'rss', 'binance')."""
        ...

    @property
    @abstractmethod
    def source_tier(self) -> int:
        """Source credibility tier: 1 (highest), 2, or 3 (lowest)."""
        ...


# Source tier mappings for credibility scoring
SOURCE_TIER_MAP: dict[str, int] = {
    # Tier 1 — Highest credibility (major financial news)
    "Reuters": 1,
    "Financial Times": 1,
    # Tier 2 — Good credibility (crypto-native, exchanges, finance)
    "CoinDesk": 2,
    "CoinTelegraph": 2,
    "Binance": 2,
    "Yahoo Finance": 2,
    # Tier 3 — Community/social (lowest credibility)
    "cryptocurrency.cv": 3,
    "senticrypt.com": 3,
}

# Default RSS feed URLs (can be overridden via NEWS_RSS_FEEDS env var)
DEFAULT_RSS_FEEDS: list[dict[str, str]] = [
    {
        "url": "https://www.coindesk.com/arc/outboundfeeds/rss/",
        "name": "CoinDesk",
        "tier": 2,
    },
    {"url": "https://cointelegraph.com/rss", "name": "CoinTelegraph", "tier": 2},
    {
        "url": "https://www.reuters.com/rssFeed/businessNews",
        "name": "Reuters",
        "tier": 1,
    },
    {"url": "https://www.ft.com/rss/home", "name": "Financial Times", "tier": 1},
]

# Valid source names for the /collect endpoint
VALID_SOURCES: list[str] = ["rss", "binance", "yahoo_finance", "community_sentiment"]
