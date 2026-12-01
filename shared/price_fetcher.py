# pyright: reportMissingTypeStubs=false
# pyright: reportUnknownMemberType=false
# pyright: reportUnknownArgumentType=false
# pyright: reportUnknownVariableType=false
"""Price fetcher module for MATS.

Provides get_current_price(symbol, asset_type) for all agents.
Supports crypto via Binance and stocks via yfinance.
Returns PriceResult dataclass with staleness metadata (Constitution Principle IV).
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from shared.risk_constants import (
    US_MARKET_CLOSE_HOUR_EST,
    US_MARKET_CLOSE_MINUTE_EST,
    US_MARKET_OPEN_HOUR_EST,
    US_MARKET_OPEN_MINUTE_EST,
)
from shared.url_guard import safe_urlopen, validate_market_symbol

logger = logging.getLogger(__name__)

_BINANCE_API_HOSTS = frozenset({"api.binance.com"})

# Shared executor reused across all price fetches. The old code spun up a
# fresh ThreadPoolExecutor on every call (5 sites), which churned threads
# and added overhead — especially when agents fetch prices for many symbols
# in one cycle.
_PRICE_EXECUTOR = ThreadPoolExecutor(
    max_workers=8,
    thread_name_prefix="mats-price",
)


class PriceFreshness(StrEnum):
    """Classification of a price result's freshness (S3 / F13-1).

    LIVE           — real-time quote usable for execution decisions.
    DELAYED        — quote that lags the live market (e.g. fallback feeds).
    PREVIOUS_CLOSE — last session's close — must NEVER be treated as live.
    STALE          — historical/aggregated value of unknown recency.
    UNAVAILABLE    — no price could be produced.
    """

    LIVE = "live"
    DELAYED = "delayed"
    PREVIOUS_CLOSE = "previous_close"
    STALE = "stale"
    UNAVAILABLE = "unavailable"


@dataclass
class PriceResult:
    """Result from price fetcher with metadata.

    Attributes:
        price: Current or last-known price.
        is_stale: True if the price must NOT be treated as a live market price
            (market closed, previous_close fallback, historical/delayed source).
        source: Where the price came from ("binance", "yfinance_realtime",
            "yfinance_previous_close", "yfinance_close").
        fetched_at: UTC timestamp of when price was fetched.
        freshness: Fine-grained freshness classification (S3/F13-1). When
            omitted it is derived from ``is_stale`` for backward compatibility.
    """

    price: Decimal
    is_stale: bool
    source: str
    fetched_at: datetime
    freshness: PriceFreshness | None = None

    def __post_init__(self) -> None:
        if self.freshness is None:
            self.freshness = (
                PriceFreshness.STALE if self.is_stale else PriceFreshness.LIVE
            )
        elif not isinstance(self.freshness, PriceFreshness):
            self.freshness = PriceFreshness(str(self.freshness))

    @property
    def is_live(self) -> bool:
        """True only when the price is a genuine live market quote."""
        return (not self.is_stale) and self.freshness is PriceFreshness.LIVE


# NOTE: get_btc_trend() was removed — dead code. Use
# agents.orchestrator.btc_proxy.get_btc_market_bias() instead.
# That function returns {"bias": ..., "confidence": ..., ...}
# while this removed function returned {"direction": ..., ...} —
# callers were already migrated to btc_proxy.

# Quote-currency suffixes stripped from trading symbols before yfinance
# lookups (N21). Stripping must remove the suffix ONLY when it terminates
# the symbol — the old `symbol.replace("USD", "")` removed "USD" from any
# position (e.g. a hypothetical "USDCAD"-style ticker lost its head).
_QUOTE_SUFFIXES = ("USDT", "USD")


def _strip_quote_suffix(symbol: str) -> str:
    """Remove a trailing quote-currency suffix (USDT/USD) from a symbol."""
    result = symbol
    for suffix in _QUOTE_SUFFIXES:
        if result.upper().endswith(suffix) and len(result) > len(suffix):
            return result[: -len(suffix)]
    return result


def is_market_open(asset_type: str) -> bool:
    """Check if the market for a given asset type is currently open.

    Args:
        asset_type: "crypto", "us_stock", "gulf_stock", or legacy "stock".

    Returns:
        True if market is open, False otherwise.
        - crypto: Always True (24/7 market)
        - us_stock/stock: True during US market hours (9:30 AM - 4:00 PM EST, weekdays)
        - gulf_stock: True during Gulf market hours (Sun-Thu 10:00-15:00 AST)
    """
    if asset_type == "crypto":
        return True

    if asset_type in ("us_stock", "stock"):
        import zoneinfo

        est = zoneinfo.ZoneInfo("US/Eastern")
        now_est = datetime.now(tz=est)

        # Check weekday (0=Monday, 6=Sunday)
        if now_est.weekday() >= 5:  # Saturday or Sunday
            return False

        # Check market hours: 9:30 AM - 4:00 PM EST
        current_minutes = now_est.hour * 60 + now_est.minute
        open_minutes = US_MARKET_OPEN_HOUR_EST * 60 + US_MARKET_OPEN_MINUTE_EST
        close_minutes = US_MARKET_CLOSE_HOUR_EST * 60 + US_MARKET_CLOSE_MINUTE_EST

        return open_minutes <= current_minutes < close_minutes

    if asset_type == "gulf_stock":
        from datetime import timedelta, timezone

        gulf_tz = timezone(timedelta(hours=3))  # AST (UTC+3)
        now_ast = datetime.now(tz=gulf_tz)

        # Gulf market: Sunday (6) through Thursday (3)
        gulf_market_days = {6, 0, 1, 2, 3}
        if now_ast.weekday() not in gulf_market_days:
            return False

        # Market hours: 10:00 AM - 3:00 PM AST
        return 10 <= now_ast.hour < 15

    # Unknown asset type — assume closed
    return False


def get_current_price(symbol: str, asset_type: str) -> PriceResult:
    """Fetch current price for a given asset.

    Args:
        symbol: Trading symbol (e.g., "BTCUSDT", "AAPL").
        asset_type: "crypto" or "stock".

    Returns:
        PriceResult with price, staleness flag, source, and timestamp.

    Raises:
        TimeoutError: If API call exceeds 30 seconds.
        ValueError: If asset_type is not "crypto" or "stock".
    """
    now = datetime.now(tz=UTC)

    if asset_type == "crypto":
        return _fetch_crypto_price(symbol, now)
    elif asset_type in ("us_stock", "stock"):
        return _fetch_stock_price(symbol, now)
    elif asset_type == "gulf_stock":
        return _fetch_gulf_stock_price(symbol, now)
    else:
        msg = f"Unknown asset_type: {asset_type}. Must be 'crypto', 'us_stock', or 'gulf_stock'."
        raise ValueError(msg)


def _fetch_crypto_price(symbol: str, fetched_at: datetime) -> PriceResult:
    """Fetch crypto price from Binance REST API.

    No API key needed for public ticker endpoint.

    S3/F13-1 (Fail-Closed): when the primary source fails there is no trusted
    fallback and no cache-as-live path — the fetch raises so callers see the
    price as ``unavailable`` instead of receiving an invented or stale price
    marked as live.
    """
    url = f"https://api.binance.com/api/v3/ticker/price?symbol={symbol}"

    def _call_binance() -> Decimal:
        validate_market_symbol(symbol)
        with safe_urlopen(url, _BINANCE_API_HOSTS) as resp:
            import json

            data = json.loads(resp.read().decode())
            price = Decimal(str(data["price"]))
            # S3/F13-1: invalid/zero/negative prices must be rejected here —
            # they must never reach SL/TP/PnL paths as a "market price".
            if not price.is_finite() or price <= 0:
                raise ValueError(
                    f"Binance returned an invalid price for {symbol}: {data['price']!r}"
                )
            return price

    try:
        future = _PRICE_EXECUTOR.submit(_call_binance)
        price = future.result(timeout=30)
    except TimeoutError:
        future.cancel()
        msg = f"Binance API request timed out for {symbol} — price unavailable"
        raise TimeoutError(msg) from None
    except Exception as exc:
        msg = f"Failed to fetch crypto price for {symbol} — price unavailable: {exc}"
        raise TimeoutError(msg) from exc

    return PriceResult(
        price=price,
        is_stale=False,
        source="binance",
        fetched_at=fetched_at,
        freshness=PriceFreshness.LIVE,
    )


def _fetch_stock_price(symbol: str, fetched_at: datetime) -> PriceResult:
    """Fetch stock price from yfinance.

    Returns real-time price during market hours, last known close otherwise.
    """

    def _get_stock_price() -> tuple[Decimal, str]:
        """Get current or last known price for a US stock."""
        import yfinance as yf

        clean_symbol = _strip_quote_suffix(symbol)

        try:
            ticker = yf.Ticker(clean_symbol)

            try:
                fast_info = ticker.fast_info
                last_price = None
                prev_close = None
                if hasattr(fast_info, "get"):
                    last_price = fast_info.get("last_price")
                    prev_close = fast_info.get("previous_close")
                else:
                    last_price = getattr(fast_info, "last_price", None)
                    prev_close = getattr(fast_info, "previous_close", None)
                if last_price and float(last_price) > 0:
                    logger.info(
                        "Stock price via fast_info last_price: %s = $%s",
                        clean_symbol,
                        last_price,
                    )
                    return Decimal(str(last_price)), "yfinance_fast_info"
                # S3/F13-1: previous_close is NOT a live price. It used to be
                # collapsed into source "yfinance_fast_info" (absent from
                # stale_sources), letting yesterday's close reach SL/TP/PnL
                # paths labelled as a live quote. Tag it with its own source.
                if prev_close and float(prev_close) > 0:
                    logger.info(
                        "Stock price via fast_info previous_close (stale): %s = $%s",
                        clean_symbol,
                        prev_close,
                    )
                    return (
                        Decimal(str(prev_close)),
                        "yfinance_previous_close",
                    )
            except Exception:
                pass

            try:
                hist = ticker.history(period="5d")
                if not hist.empty:
                    price = float(hist["Close"].iloc[-1])
                    if price > 0:
                        logger.info(
                            "Stock price via history: %s = $%s",
                            clean_symbol,
                            price,
                        )
                        return Decimal(str(price)), "yfinance_history"
            except Exception:
                pass

            try:
                info = ticker.info
                price = (
                    info.get("currentPrice")
                    or info.get("regularMarketPrice")
                    or info.get("previousClose")
                    or info.get("open")
                )
                if price and float(price) > 0:
                    logger.info(
                        "Stock price via info: %s = $%s",
                        clean_symbol,
                        price,
                    )
                    return Decimal(str(price)), "yfinance_info"
            except Exception:
                pass

            logger.error("All price methods failed for %s", clean_symbol)
            raise RuntimeError(f"All yfinance price methods failed for {clean_symbol}")

        except Exception as exc:
            logger.error("Stock price error for %s: %s", clean_symbol, exc)
            raise RuntimeError(f"Stock price error for {clean_symbol}: {exc}") from exc

    try:
        future = _PRICE_EXECUTOR.submit(_get_stock_price)
        price, source = future.result(timeout=30)
    except TimeoutError:
        future.cancel()
        msg = f"yfinance request timed out for {symbol}"
        raise TimeoutError(msg) from None

    stale_sources = {
        "yfinance_history",
        "yfinance_info",
        "yfinance_previous_close",
    }
    market_open = is_market_open("stock")
    return PriceResult(
        price=price,
        is_stale=(not market_open) or source in stale_sources,
        source=source,
        fetched_at=fetched_at,
        freshness=_stock_freshness(source, market_open),
    )


def _stock_freshness(source: str, market_open: bool) -> PriceFreshness:
    """Map a yfinance source to its freshness classification (S3/F13-1)."""
    if source == "yfinance_fast_info":
        # last_price is a live quote only while the session is open; outside
        # market hours it is simply the last session's close.
        return PriceFreshness.LIVE if market_open else PriceFreshness.PREVIOUS_CLOSE
    if source == "yfinance_previous_close":
        return PriceFreshness.PREVIOUS_CLOSE
    if source == "yfinance_history":
        return PriceFreshness.STALE
    if source == "yfinance_info":
        # The info block mixes currentPrice/regularMarketPrice with
        # previousClose/open — the whole source is already treated as
        # non-live (existing policy), so classify it as delayed at best.
        return PriceFreshness.DELAYED if market_open else PriceFreshness.PREVIOUS_CLOSE
    return PriceFreshness.STALE


def _fetch_gulf_stock_price(symbol: str, fetched_at: datetime) -> PriceResult:
    """Fetch Gulf stock price using Marketaux (primary) with SAHMK fallback.

    Falls back to cached data if market is closed.
    """
    if not is_market_open("gulf_stock"):
        # Market closed — return last known close with staleness flag
        try:
            from agents.technical_analysis.data_sources.marketaux_fetcher import (
                get_gulf_quote,
            )

            def _get_gulf_last() -> Decimal:
                import asyncio

                result = asyncio.run(get_gulf_quote(symbol))
                if result and result.get("price") is not None:
                    return Decimal(str(result["price"]))
                msg = f"No Gulf price data available for {symbol}"
                raise TimeoutError(msg)

            future = _PRICE_EXECUTOR.submit(_get_gulf_last)
            price = future.result(timeout=30)

            return PriceResult(
                price=price,
                is_stale=True,
                source="marketaux_close",
                fetched_at=fetched_at,
                freshness=PriceFreshness.PREVIOUS_CLOSE,
            )
        except Exception as exc:
            msg = f"Failed to fetch Gulf last close for {symbol}: {exc}"
            raise TimeoutError(msg) from exc

    # Market open — try Marketaux first
    try:
        from agents.technical_analysis.data_sources.marketaux_fetcher import (
            get_gulf_quote,
        )

        def _get_gulf_realtime() -> Decimal:
            import asyncio

            result = asyncio.run(get_gulf_quote(symbol))
            if result and result.get("price") is not None:
                return Decimal(str(result["price"]))
            msg = f"No real-time Gulf price available for {symbol}"
            raise TimeoutError(msg)

        future = _PRICE_EXECUTOR.submit(_get_gulf_realtime)
        price = future.result(timeout=30)

        return PriceResult(
            price=price,
            is_stale=False,
            source="marketaux_realtime",
            fetched_at=fetched_at,
            freshness=PriceFreshness.LIVE,
        )
    except Exception:
        # Fallback to SAHMK
        try:
            from agents.technical_analysis.data_sources.sahmk_fetcher import (
                get_quote_fallback,
            )

            sahmk_symbol = symbol.replace(".SR", "")

            def _get_sahmk_fallback() -> Decimal:
                import asyncio

                result = asyncio.run(get_quote_fallback(sahmk_symbol))
                if result and result.get("price") is not None:
                    return Decimal(str(result["price"]))
                msg = f"SAHMK fallback failed for {sahmk_symbol}"
                raise TimeoutError(msg)

            future = _PRICE_EXECUTOR.submit(_get_sahmk_fallback)
            price = future.result(timeout=30)

            # N21: SAHMK is a fallback source whose quotes can lag the live
            # market. Data from it must be flagged stale — the old code
            # marked it is_stale=False, presenting delayed prices as live.
            return PriceResult(
                price=price,
                is_stale=True,
                source="sahmk_fallback",
                fetched_at=fetched_at,
                freshness=PriceFreshness.DELAYED,
            )
        except Exception as exc:
            msg = f"All Gulf price sources failed for {symbol}: {exc}"
            raise TimeoutError(msg) from exc
