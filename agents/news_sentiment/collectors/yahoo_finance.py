"""Yahoo Finance news collector.

Fetches stock and crypto news using the yfinance library (already in project).
Provides general market news and symbol-specific headlines.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import yfinance as yf

from shared.logger import log
from shared.models import NewsItem

AGENT_NAME = "news_sentiment"


def _format_yahoo_symbol(symbol: str, asset_type: str = "crypto") -> str:
    """Format symbol for yfinance lookup.

    Args:
        symbol: Trading symbol (e.g., "BTCUSDT", "AAPL").
        asset_type: "crypto" or "stock".

    Returns:
        yfinance-compatible ticker string.
    """
    if asset_type != "crypto":
        return symbol

    upper = symbol.upper()

    # Already in yfinance format (e.g. "BTC-USD") — leave unchanged.
    if "-" in upper:
        return upper

    # Single suffix branch: BTCUSDT or BTCUSD -> BTC-USD.
    # Avoids the double-replacement bug (BTCUSDT -> BTC-USD -> BTC--USD).
    for suffix in ("USDT", "USD"):
        if upper.endswith(suffix):
            base = upper[: -len(suffix)]
            return f"{base}-USD"

    # No recognized fiat suffix — return uppercased symbol as-is.
    return upper


def _extract_symbols(text: str, primary_symbol: str) -> list[str]:
    """Extract mentioned symbols from text.

    Args:
        text: Text to scan.
        primary_symbol: Primary symbol being searched.

    Returns:
        List of unique mentioned symbols.
    """
    text_upper = text.upper()
    symbols: set[str] = set()

    sym_clean = (
        primary_symbol.upper()
        .replace("USDT", "")
        .replace("-USD", "")
        .replace("USD", "")
    )
    if sym_clean:
        symbols.add(sym_clean)
        symbols.add(primary_symbol.upper())
        if not primary_symbol.upper().endswith(
            "USDT"
        ) and not primary_symbol.upper().endswith("USD"):
            symbols.add(f"{sym_clean}USDT")

    common = ["BTC", "ETH", "BNB", "XRP", "SOL", "ADA", "DOGE", "DOT", "MATIC", "LTC"]
    for sym in common:
        if sym in text_upper:
            symbols.add(sym)
            symbols.add(f"{sym}USDT")

    return sorted(symbols)


def collect_yahoo_news(symbol: str, asset_type: str = "crypto") -> list[NewsItem]:
    """Collect news from Yahoo Finance for a symbol.

    Args:
        symbol: Trading symbol (e.g., "BTCUSDT", "AAPL").
        asset_type: "crypto" or "stock".

    Returns:
        List of NewsItem objects.
    """
    news_items: list[NewsItem] = []
    collected_at = datetime.now(tz=UTC)

    yahoo_symbol = _format_yahoo_symbol(symbol, asset_type)

    try:
        ticker = yf.Ticker(yahoo_symbol)
        raw_news: list[dict[str, Any]] = ticker.news or []

        if not raw_news:
            log("INFO", AGENT_NAME, "No Yahoo Finance news found", symbol=symbol)
            return news_items

        for item in raw_news[:10]:  # Max 10 items
            try:
                title = item.get("title", "") or ""
                url = item.get("link", "") or ""
                publisher = item.get("publisher", "") or ""
                publish_ts = item.get("providerPublishTime")
                summary = item.get("summary", "") or ""

                published_at = collected_at
                if publish_ts:
                    try:
                        published_at = datetime.fromtimestamp(int(publish_ts), tz=UTC)
                    except (ValueError, TypeError, OSError):
                        published_at = collected_at

                symbols_mentioned = _extract_symbols(title + " " + summary, symbol)

                item_obj = NewsItem(
                    source=publisher if publisher else "Yahoo Finance",
                    source_tier=3,
                    title=title[:500],
                    url=url,
                    content_summary=summary[:1000] if summary else None,
                    symbols_mentioned=symbols_mentioned if symbols_mentioned else None,
                    published_at=published_at,
                    collected_at=collected_at,
                    relevance_score=Decimal("60.0"),
                )
                news_items.append(item_obj)
            except Exception as item_err:
                log(
                    "WARNING",
                    AGENT_NAME,
                    f"Skipping malformed Yahoo news item for {symbol}: {item_err}",
                )
                continue

    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Yahoo Finance news collection failed",
            symbol=symbol,
            error=str(exc),
        )

    log(
        "INFO",
        AGENT_NAME,
        "Yahoo Finance collection complete",
        symbol=symbol,
        count=len(news_items),
    )
    return news_items
