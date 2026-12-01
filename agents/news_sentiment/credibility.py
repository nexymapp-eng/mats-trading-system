"""Source credibility scoring system.

Assigns composite credibility scores (0-100) to news items based on:
- Source tier (Tier 1 = highest, Tier 3 = lowest)
- Recency (newer articles score higher)
- Symbol mention in title (direct mentions boost score)

Tier map:
    Tier 1: Reuters, Financial Times
    Tier 2: CoinDesk, CoinTelegraph, Binance
    Tier 3: Yahoo Finance, general publishers
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from shared.models import NewsItem

# Tier base score ranges
TIER_BASE_SCORES: dict[int, tuple[Decimal, Decimal]] = {
    1: (Decimal("90"), Decimal("100")),  # Reuters, FT
    2: (Decimal("70"), Decimal("85")),  # CoinDesk, CoinTelegraph, Binance
    3: (Decimal("50"), Decimal("65")),  # Yahoo Finance, etc.
}

# Recency bonuses
RECENCY_BONUS_1H = Decimal("10")  # Within 1 hour
RECENCY_BONUS_6H = Decimal("5")  # Within 6 hours
RECENCY_BONUS_24H = Decimal("2")  # Within 24 hours

# Symbol mention bonus
SYMBOL_IN_TITLE_BONUS = Decimal("5")

# Cap
MAX_SCORE = Decimal("100")
MIN_SCORE = Decimal("0")


def calculate_credibility_score(
    news_item: NewsItem, primary_symbol: str = ""
) -> Decimal:
    """Calculate a composite credibility score for a news item.

    Args:
        news_item: The news item to score.
        primary_symbol: Primary symbol being analyzed (for title-mention bonus).

    Returns:
        Credibility score between 0 and 100 as Decimal.
    """
    tier = news_item.source_tier
    base_min, base_max = TIER_BASE_SCORES.get(tier, (Decimal("50"), Decimal("65")))

    # Base score: deterministic hash-like value from title length + source tier
    # to spread scores within the tier range deterministically
    title_hash = sum(ord(c) for c in (news_item.title or "")) % 100
    spread = base_max - base_min
    base_score = base_min + (spread * Decimal(title_hash) / Decimal("100"))

    # Recency bonus
    recency_bonus = Decimal("0")
    published_at = news_item.published_at
    if published_at:
        now = datetime.now(tz=UTC)
        age = now - published_at
        if age <= timedelta(hours=1):
            recency_bonus = RECENCY_BONUS_1H
        elif age <= timedelta(hours=6):
            recency_bonus = RECENCY_BONUS_6H
        elif age <= timedelta(hours=24):
            recency_bonus = RECENCY_BONUS_24H

    # Symbol mention in title bonus
    symbol_bonus = Decimal("0")
    if primary_symbol and news_item.title:
        search_term = primary_symbol.upper().replace("USDT", "")
        if search_term and search_term in news_item.title.upper():
            symbol_bonus = SYMBOL_IN_TITLE_BONUS

    composite = base_score + recency_bonus + symbol_bonus
    composite = max(MIN_SCORE, min(MAX_SCORE, composite))

    return composite.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
