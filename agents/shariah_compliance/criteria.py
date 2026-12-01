"""Static haram sector and industry lists for rapid rejection.

Provides O(1) dictionary lookups to instantly classify assets
belonging to universally restricted sectors under Islamic finance principles.
"""

from __future__ import annotations

# Well-known halal stocks — require periodic financial review but are
# pre-approved based on publicly known business models.
KNOWN_HALAL_STOCKS: dict[str, str] = {
    # US Tech
    "AAPL": "Apple Inc — technology hardware, no prohibited activities",
    "MSFT": "Microsoft — technology software, no prohibited activities",
    "GOOGL": "Alphabet — technology, no prohibited activities",
    "GOOG": "Alphabet — technology, no prohibited activities",
    "AMZN": "Amazon — e-commerce/cloud, review debt ratios",
    "TSLA": "Tesla — electric vehicles, review for compliance",
    "NVDA": "NVIDIA — semiconductors, generally compliant",
    "META": "Meta — social media, review for content concerns",
    # Saudi / Gulf (Tadawul)
    "2222": "Saudi Aramco — energy, widely considered Shariah-compliant",
    "2010": "SABIC — petrochemicals, Shariah-compliant per Saudi CMA",
    "7010": "STC — telecommunications, Shariah-compliant per Saudi CMA",
    "1120": "Al Rajhi Bank — Islamic banking (no conventional interest)",
    "1180": "SNB Financial — banking, review for compliance",
    "2350": "Saudi Kayan — petrochemicals, Shariah-compliant",
    "4200": "Mouwasat Medical — healthcare, Shariah-compliant",
}

# Exact GICS or standard sector/industry names returned by yfinance
HARAM_SECTORS: dict[str, str] = {
    # Typically, banking and insurance might be separate sectors or industries.
    # If returned as a sector:
    "Financial Services": "Conventional Banking & Insurance",
}

HARAM_INDUSTRIES: dict[str, str] = {
    # Alcohol
    "Beverages—Brewers": "Alcohol (Breweries, Distillers, Wineries)",
    "Beverages—Wineries & Distilleries": "Alcohol (Breweries, Distillers, Wineries)",
    # Gambling
    "Resorts & Casinos": "Gambling (Casinos & Gaming)",
    "Gambling": "Gambling (Casinos & Gaming)",
    # Tobacco
    "Tobacco": "Tobacco (Tobacco products)",
    # Conventional Banking & Finance
    "Banks—Diversified": "Conventional Banking & Insurance",
    "Banks—Regional": "Conventional Banking & Insurance",
    "Capital Markets": "Conventional Banking & Insurance",
    "Insurance—Life": "Conventional Banking & Insurance",
    "Insurance—Property & Casualty": "Conventional Banking & Insurance",
    "Insurance—Reinsurance": "Conventional Banking & Insurance",
    "Insurance—Specialty": "Conventional Banking & Insurance",
    "Insurance—Diversified": "Conventional Banking & Insurance",
    "Insurance Brokers": "Conventional Banking & Insurance",
    "Credit Services": "Conventional Banking & Insurance",
    # Adult Entertainment
    "Adult Entertainment": "Adult Entertainment",
    # Weapons & Defense
    "Aerospace & Defense": "Weapons & Defense",
}

# Substring matches for cases where exact industry strings might vary slightly
HARAM_SUBSTRINGS_INDUSTRY: list[tuple[str, str]] = [
    ("brew", "Alcohol"),
    ("distill", "Alcohol"),
    ("wine", "Alcohol"),
    ("casino", "Gambling"),
    ("gambling", "Gambling"),
    ("tobacco", "Tobacco"),
    ("bank", "Conventional Banking"),
    ("insurance", "Conventional Insurance"),
    ("defense", "Weapons & Defense"),
    ("weapon", "Weapons & Defense"),
    ("pork", "Pork-related"),  # Pork
    ("adult", "Adult Entertainment"),
]


def check_halal_list(symbol: str) -> tuple[bool, str | None]:
    """Check if the symbol is on the static known-halal list.

    Args:
        symbol: The stock ticker symbol.

    Returns:
        A tuple (is_halal, reason). If is_halal is False, reason is None.
    """
    upper = symbol.upper()
    if upper in KNOWN_HALAL_STOCKS:
        return True, KNOWN_HALAL_STOCKS[upper]
    return False, None


def check_haram_sector(
    sector: str | None, industry: str | None
) -> tuple[bool, str | None]:
    """Check if the given sector or industry is on the static haram list.

    Args:
        sector: The sector string (e.g., from yfinance info).
        industry: The industry string (e.g., from yfinance info).

    Returns:
        A tuple (is_haram, reason). If is_haram is False, reason is None.
    """
    if not sector and not industry:
        return False, None

    sector_lower = sector.lower().strip() if sector else ""
    industry_lower = industry.lower().strip() if industry else ""

    # Check exact sector matches
    if sector:
        for k, reason in HARAM_SECTORS.items():
            if k.lower() == sector_lower:
                return True, reason

    # Check exact industry matches
    if industry:
        for k, reason in HARAM_INDUSTRIES.items():
            if k.lower() == industry_lower:
                return True, reason

    # Fallback to substring matching for industry
    if industry_lower:
        for substr, cat_reason in HARAM_SUBSTRINGS_INDUSTRY:
            if substr in industry_lower:
                return True, cat_reason

    if sector_lower:
        for substr, cat_reason in HARAM_SUBSTRINGS_INDUSTRY:
            if substr in sector_lower:
                return True, cat_reason

    return False, None
