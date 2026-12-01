"""RSS news collector for major crypto and financial news sources.

Collects news from CoinDesk, CoinTelegraph, Reuters, and Financial Times.
Returns structured NewsItem objects with title, source, URL, publish time,
and mentioned symbols.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from typing import Any

try:
    import feedparser  # type: ignore[import]
except ImportError:
    feedparser = None  # type: ignore[assignment]

from shared.logger import log
from shared.models import NewsItem

AGENT_NAME = "news_sentiment"

# Maximum entries scanned per feed per collection cycle.
RSS_MAX_ENTRIES_PER_FEED = 15

# Common crypto base symbols (used for symbol extraction and for deciding
# whether generic crypto news is relevant — P3-7).
COMMON_CRYPTO_SYMBOLS: list[str] = [
    "BTC",
    "ETH",
    "BNB",
    "XRP",
    "SOL",
    "ADA",
    "DOGE",
    "DOT",
    "MATIC",
    "LTC",
    "AVAX",
    "LINK",
    "UNI",
    "ATOM",
    "ETC",
]

# Generic keyword filter (P3-7): general crypto news is only relevant when
# the requested symbol is itself a major crypto. Applying it to stock or
# Gulf symbols diluted symbol-specific sentiment with unrelated crypto news.
GENERIC_CRYPTO_KEYWORDS: tuple[str, ...] = ("crypto", "bitcoin", "blockchain")

# Default RSS feeds configuration
DEFAULT_RSS_FEEDS: list[dict[str, Any]] = [
    {
        "url": "https://www.coindesk.com/arc/outboundfeeds/rss/",
        "name": "CoinDesk",
        "tier": 2,
    },
    {
        "url": "https://cointelegraph.com/rss",
        "name": "CoinTelegraph",
        "tier": 2,
    },
    {
        "url": "https://www.reuters.com/rssFeed/businessNews",
        "name": "Reuters",
        "tier": 1,
    },
    {
        "url": "https://www.ft.com/rss/home",
        "name": "Financial Times",
        "tier": 1,
    },
]


def _parse_published_date(entry: Any, fallback_dt: datetime | None = None) -> datetime:
    """Extract published datetime from RSS entry.

    Args:
        entry: feedparser entry object or dict.
        fallback_dt: Optional deterministic fallback datetime if unparseable.

    Returns:
        Timezone-aware datetime.
    """
    for attr in ("published_parsed", "updated_parsed"):
        parsed = (
            getattr(entry, attr, None)
            if not isinstance(entry, dict)
            else entry.get(attr)
        )
        if parsed:
            try:
                return datetime(*parsed[:6], tzinfo=UTC)
            except Exception:
                pass

    for attr in ("published", "updated"):
        val = (
            getattr(entry, attr, None)
            if not isinstance(entry, dict)
            else entry.get(attr)
        )
        if val and isinstance(val, str):
            try:
                dt = parsedate_to_datetime(val)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=UTC)
                return dt
            except Exception:
                pass
            try:
                dt = datetime.fromisoformat(val)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=UTC)
                return dt
            except Exception:
                pass
            if feedparser is not None:
                # feedparser ships no type stubs and `_parse_date` is private,
                # so resolve it defensively via getattr instead of a bare
                # attribute access (keeps pyright clean without ignores).
                # If the private helper ever disappears, the TypeError from
                # calling None is swallowed here — same as any parse failure.
                parse_date: Any = getattr(feedparser, "_parse_date", None)
                try:
                    parsed = parse_date(val)
                    if parsed:
                        return datetime(*parsed[:6], tzinfo=UTC)
                except Exception:
                    pass

    if fallback_dt is not None:
        return fallback_dt
    return datetime(1970, 1, 1, tzinfo=UTC)


def _extract_symbols(text: str, primary_symbol: str) -> list[str]:
    """Extract crypto/stock symbols mentioned in text.

    Simple heuristic: looks for common crypto tickers and the primary symbol.

    Args:
        text: Text to scan.
        primary_symbol: The main symbol being searched for.

    Returns:
        List of unique mentioned symbols.
    """
    text_upper = text.upper()
    symbols: set[str] = set()

    # Always include primary symbol and its base/pair variants
    primary_clean = (
        primary_symbol.upper().replace("USDT", "").replace("USD", "").replace("-", "")
    )
    if primary_clean:
        symbols.add(primary_clean)
        symbols.add(primary_symbol.upper())
        if not primary_symbol.upper().endswith(
            "USDT"
        ) and not primary_symbol.upper().endswith("USD"):
            symbols.add(f"{primary_clean}USDT")

    # Common crypto symbols to detect (shared module constant — P3-7)
    for sym in COMMON_CRYPTO_SYMBOLS:
        if sym in text_upper:
            symbols.add(sym)
            symbols.add(f"{sym}USDT")

    return sorted(symbols)


def collect_rss_news(symbol: str) -> list[NewsItem]:
    """Collect news from configured RSS feeds for a given symbol.

    Args:
        symbol: Trading symbol to search for (e.g., "BTCUSDT", "BTC").

    Returns:
        List of NewsItem objects filtered for relevance.
    """
    news_items: list[NewsItem] = []
    collected_at = datetime.now(tz=UTC)

    search_terms = [
        symbol.upper(),
        symbol.upper().replace("USDT", ""),
        symbol.upper().replace("USD", ""),
    ]

    # P3-7: generic crypto news is only relevant when the requested symbol
    # is itself a major crypto. Stripping quote suffixes must only remove
    # trailing quote parts (e.g. "BTCUSDT" → "BTC").
    base_symbol = symbol.upper()
    for quote_suffix in ("USDT", "USD"):
        if base_symbol.endswith(quote_suffix) and len(base_symbol) > len(quote_suffix):
            base_symbol = base_symbol[: -len(quote_suffix)]
            break
    is_major_crypto = base_symbol in COMMON_CRYPTO_SYMBOLS

    if feedparser is None:
        log("WARNING", AGENT_NAME, "feedparser not installed, skipping RSS collection")
        return news_items

    for feed_cfg in DEFAULT_RSS_FEEDS:
        try:
            feed = feedparser.parse(feed_cfg["url"])
            if feed.bozo and hasattr(feed, "bozo_exception"):
                log(
                    "WARNING",
                    AGENT_NAME,
                    f"RSS feed parse warning: {feed_cfg['name']}",
                    error=str(feed.bozo_exception),
                )

            for entry in feed.entries[:RSS_MAX_ENTRIES_PER_FEED]:
                title = getattr(entry, "title", "") or ""
                url = getattr(entry, "link", "") or ""
                summary = getattr(entry, "summary", "") or ""

                # Relevance filter (P3-7): the entry must mention the symbol
                # or one of its related terms. Generic crypto keywords are
                # accepted only when the symbol itself is a major crypto —
                # otherwise stock/Gulf symbols were flooded with unrelated
                # general crypto news, diluting symbol-specific sentiment.
                text_lower = (title + " " + summary).lower()
                matches_symbol = any(
                    term and term.lower() in text_lower for term in search_terms
                )
                matches_generic_crypto = is_major_crypto and any(
                    kw in text_lower for kw in GENERIC_CRYPTO_KEYWORDS
                )
                if not matches_symbol and not matches_generic_crypto:
                    continue

                published_at = _parse_published_date(entry)
                symbols_mentioned = _extract_symbols(title + " " + summary, symbol)

                item = NewsItem(
                    source=feed_cfg["name"],
                    source_tier=int(feed_cfg["tier"]),
                    title=title[:500],
                    url=url,
                    content_summary=summary[:1000] if summary else None,
                    symbols_mentioned=symbols_mentioned if symbols_mentioned else None,
                    published_at=published_at,
                    collected_at=collected_at,
                    relevance_score=Decimal("70.0"),
                )
                news_items.append(item)

        except Exception as exc:
            log(
                "WARNING",
                AGENT_NAME,
                f"RSS feed collection failed: {feed_cfg['name']}",
                error=str(exc),
            )

    log(
        "INFO",
        AGENT_NAME,
        "RSS collection complete",
        symbol=symbol,
        count=len(news_items),
    )
    return news_items
