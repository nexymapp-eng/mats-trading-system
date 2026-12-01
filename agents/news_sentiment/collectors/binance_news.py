"""Binance official announcements collector.

Fetches Binance official announcements via their public REST API.
Useful for detecting new listings, delistings, and trading pair updates.

Endpoint: https://www.binance.com/bapi/composite/v1/public/cms/article/catalog/list/query
CatalogId 48 = Latest Announcements (Articles)
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import httpx

from shared.logger import log
from shared.models import NewsItem

AGENT_NAME = "news_sentiment"

BINANCE_ANNOUNCEMENTS_URL = (
    "https://www.binance.com/bapi/composite/v1/public/cms/article/catalog/list/query"
)

# Catalog IDs:
# 48 = Latest News (articles)
# Can be extended for other catalogs if needed
DEFAULT_CATALOG_ID = 48
DEFAULT_PAGE_SIZE = 20


def _parse_binance_timestamp(
    ts: int | None, fallback_dt: datetime | None = None
) -> datetime:
    """Convert Binance millisecond timestamp to datetime.

    Args:
        ts: Timestamp in milliseconds.
        fallback_dt: Optional deterministic fallback datetime.

    Returns:
        Timezone-aware datetime.
    """
    if ts:
        try:
            return datetime.fromtimestamp(ts / 1000, tz=UTC)
        except Exception:
            pass
    if fallback_dt is not None:
        return fallback_dt
    return datetime(1970, 1, 1, tzinfo=UTC)


def _extract_symbols_from_title(title: str, primary_symbol: str) -> list[str]:
    """Extract trading symbols from announcement title.

    Args:
        title: Announcement title.
        primary_symbol: The symbol being searched for.

    Returns:
        List of mentioned symbols.
    """
    import re

    text_upper = title.upper()
    symbols: set[str] = set()

    sym_clean = primary_symbol.upper().replace("USDT", "").replace("USD", "")
    if sym_clean:
        symbols.add(sym_clean)
        symbols.add(primary_symbol.upper())
        if not primary_symbol.upper().endswith(
            "USDT"
        ) and not primary_symbol.upper().endswith("USD"):
            symbols.add(f"{sym_clean}USDT")

    # Detect common pairs like BTCUSDT, ETHUSDT mentioned in titles.
    common_bases = ["BTC", "ETH", "BNB", "XRP", "SOL", "ADA", "DOGE", "DOT", "MATIC"]
    for base in common_bases:
        if re.search(rf"\b{base}\b", text_upper):
            symbols.add(base)
            symbols.add(f"{base}USDT")

    return sorted(symbols)


async def collect_binance_news(symbol: str, max_pages: int = 2) -> list[NewsItem]:
    """Collect Binance official announcements relevant to a symbol with pagination.

    Args:
        symbol: Trading symbol (e.g., "BTCUSDT", "BTC").
        max_pages: Maximum number of pages to fetch.

    Returns:
        List of NewsItem objects.
    """
    news_items: list[NewsItem] = []
    collected_at = datetime.now(tz=UTC)

    search_terms = [
        symbol.upper(),
        symbol.upper().replace("USDT", ""),
        symbol.upper().replace("USD", ""),
    ]

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            for page in range(1, max_pages + 1):
                params = {
                    "catalogId": DEFAULT_CATALOG_ID,
                    "pageNo": page,
                    "pageSize": DEFAULT_PAGE_SIZE,
                }
                response = await client.get(BINANCE_ANNOUNCEMENTS_URL, params=params)
                response.raise_for_status()
                data = response.json()

                articles = (
                    data.get("data", {}).get("articles", [])
                    if isinstance(data, dict)
                    else []
                )
                if not articles:
                    break

                for article in articles:
                    title = article.get("title", "") or ""
                    code = article.get("code", "") or ""
                    url = (
                        f"https://www.binance.com/en/support/announcement/{code}"
                        if code
                        else ""
                    )
                    publish_time = article.get("publishTime")
                    content = article.get("content", "") or ""

                    # Relevance filter
                    text_lower = (title + " " + content).lower()
                    if not any(
                        term.lower() in text_lower for term in search_terms if term
                    ):
                        continue

                    published_at = _parse_binance_timestamp(
                        publish_time, fallback_dt=collected_at
                    )
                    symbols_mentioned = _extract_symbols_from_title(title, symbol)

                    item = NewsItem(
                        source="Binance",
                        source_tier=2,
                        title=title[:500],
                        url=url,
                        content_summary=content[:1000] if content else None,
                        symbols_mentioned=symbols_mentioned
                        if symbols_mentioned
                        else None,
                        published_at=published_at,
                        collected_at=collected_at,
                        relevance_score=Decimal("85.0"),
                    )
                    news_items.append(item)

    except httpx.HTTPStatusError as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Binance API HTTP error",
            symbol=symbol,
            status=exc.response.status_code,
            error=str(exc),
        )
    except httpx.RequestError as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Binance API request failed",
            symbol=symbol,
            error=str(exc),
        )
    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Binance news collection failed",
            symbol=symbol,
            error=str(exc),
        )

    log(
        "INFO",
        AGENT_NAME,
        "Binance collection complete",
        symbol=symbol,
        count=len(news_items),
    )
    return news_items
