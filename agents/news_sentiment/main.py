"""News & Sentiment Agent — Port 8003.

Collects news from RSS, Binance, Yahoo Finance, and community sentiment
(cryptocurrency.cv + senticrypt.com, no API keys required).
Performs sentiment analysis using the shared AI client.
Persists news_items and sentiment_reports to Supabase.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from shared.auth import verify_api_key
from shared.config import NEWS_PORT
from shared.logger import log
from shared.supabase_client import get_supabase_client

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
AGENT_NAME = "news_sentiment"
AGENT_PORT = NEWS_PORT  # 8003
AGENT_VERSION = "1.0.0"
_start_time: float = 0.0


# ---------------------------------------------------------------------------
# Pydantic Models
# ---------------------------------------------------------------------------
class CollectRequest(BaseModel):
    """Request body for POST /collect."""

    symbol: str = Field(
        ..., min_length=1, description="Trading symbol, e.g. BTCUSDT or BTC"
    )
    asset_type: str = Field(..., description="'crypto' or 'stock'")
    sources: list[str] = Field(
        default=["rss", "binance", "yahoo_finance", "community_sentiment"],
        description="News sources to collect from",
    )


class SentimentRequest(BaseModel):
    """Request body for POST /analyze."""

    symbol: str = Field(..., min_length=1)
    asset_type: str = Field(default="crypto")


class ErrorResponse(BaseModel):
    code: str
    message: str
    details: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _envelope(data: Any = None, error: ErrorResponse | None = None) -> dict[str, Any]:
    """Wraps response data in a standard JSON envelope.

    Args:
        data: The successful response payload.
        error: An optional ErrorResponse object if the request failed.

    Returns:
        A dictionary containing success status, data, error details, and metadata.
    """
    return {
        "success": error is None,
        "data": data,
        "error": error.model_dump() if error else None,
        "timestamp": datetime.now(tz=UTC).isoformat(),
        "agent": AGENT_NAME,
    }


def _news_upsert(client: Any, row: dict[str, Any]) -> Any:
    """Persist a news row idempotently using the configured dedupe keys."""
    url = str(row.get("url") or "").strip()
    normalized_url = _normalize_news_url(url) if url else None
    title = str(row.get("title") or "").strip().lower()
    source = str(row.get("source") or "").strip().lower()
    published = str(row.get("published_at") or "")
    row["normalized_url"] = normalized_url
    row["dedupe_key"] = normalized_url or f"{source}:{title}:{published}"
    existing = (
        client.table("news_items")
        .select("id")
        .eq("dedupe_key", row["dedupe_key"])
        .limit(1)
        .execute()
    )
    if existing.data:
        return existing
    try:
        return client.table("news_items").insert(row).execute()
    except Exception as exc:
        # NS5: news_items.dedupe_key is UNIQUE since Session 11. A concurrent
        # insert for the same story loses the race here — that is a duplicate,
        # not a failure. Anything else must propagate (no silent swallowing).
        message = str(exc)
        if "duplicate key" in message or "23505" in message or "409" in message:
            log(
                "info",
                AGENT_NAME,
                f"News row already exists (dedupe race resolved): {row['dedupe_key']}",
            )
            return None
        raise


def _normalize_news_url(url: str) -> str:
    """Normalize URL enough for stable news dedupe without losing identity."""
    cleaned = url.strip().lower()
    parts = urlsplit(cleaned)
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/")
    return urlunsplit((scheme, netloc, path, "", ""))


def _error(
    code: str, message: str, details: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Helper to create a standard error response envelope.

    Args:
        code: A short machine-readable error code.
        message: A human-readable error message.
        details: Optional dictionary with additional error context.

    Returns:
        A dictionary formatted as an error response.
    """
    return _envelope(error=ErrorResponse(code=code, message=message, details=details))


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    global _start_time
    _start_time = time.time()

    try:
        get_supabase_client()
        log("INFO", AGENT_NAME, "Supabase client initialized successfully")
    except Exception as exc:
        log(
            "ERROR", AGENT_NAME, "Supabase client initialization failed", error=str(exc)
        )

    log(
        "INFO",
        AGENT_NAME,
        "News & Sentiment Agent started",
        port=AGENT_PORT,
        version=AGENT_VERSION,
    )
    yield
    log("INFO", AGENT_NAME, "News & Sentiment Agent shutting down")


# ---------------------------------------------------------------------------
# FastAPI App
# ---------------------------------------------------------------------------
app = FastAPI(
    title="MATS News & Sentiment Agent",
    description="Multi-source news collection and AI-powered sentiment analysis.",
    version=AGENT_VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Health Endpoint
# ---------------------------------------------------------------------------
@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Standard non-blocking agent health check."""
    uptime = time.time() - _start_time if _start_time else 0.0
    return _envelope(
        data={
            "status": "healthy",
            "agent": AGENT_NAME,
            "port": AGENT_PORT,
            "uptime_seconds": round(uptime, 1),
            "version": AGENT_VERSION,
            "timestamp": datetime.now(tz=UTC).isoformat(),
        }
    )


# ---------------------------------------------------------------------------
# POST /collect — Collect raw news items for a symbol
# ---------------------------------------------------------------------------
@app.post("/collect")
async def collect_news(
    request: CollectRequest,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Collect news from configured sources and persist to Supabase.

    Returns list of collected news_item IDs.
    """
    from agents.news_sentiment.collectors import DEFAULT_RSS_FEEDS, SOURCE_TIER_MAP
    from agents.news_sentiment.collectors.rss_feeds import (
        _extract_symbols,
        _parse_published_date,
    )
    from agents.news_sentiment.credibility import calculate_credibility_score
    from shared.models import NewsItem

    collected_ids: list[str] = []
    errors: list[str] = []

    client = get_supabase_client()
    now_dt = datetime.now(tz=UTC)
    now = now_dt.isoformat()

    # --- RSS ---
    rss_attempted = 0
    if "rss" in request.sources:
        try:
            import feedparser  # type: ignore[import]

            for feed_cfg in DEFAULT_RSS_FEEDS:
                feed = await asyncio.to_thread(feedparser.parse, feed_cfg["url"])
                for entry in feed.entries[:10]:  # max 10 per feed
                    title = getattr(entry, "title", "") or ""
                    url = getattr(entry, "link", "") or ""
                    summary = (getattr(entry, "summary", "") or "")[:500]

                    # Basic relevance filter
                    text_lower = (title + " " + summary).lower()
                    sym_lower = (
                        request.symbol.lower().replace("usdt", "").replace("usd", "")
                    )
                    if (
                        sym_lower
                        and sym_lower not in text_lower
                        and "crypto" not in text_lower
                        and "bitcoin" not in text_lower
                    ):
                        continue

                    published_dt = _parse_published_date(entry, fallback_dt=now_dt)
                    published_iso = published_dt.isoformat()
                    symbols_mentioned = _extract_symbols(
                        title + " " + summary, request.symbol
                    )

                    temp_item = NewsItem(
                        source=feed_cfg["name"],
                        source_tier=int(feed_cfg["tier"]),
                        title=title[:500],
                        url=url,
                        content_summary=summary if summary else None,
                        symbols_mentioned=symbols_mentioned
                        if symbols_mentioned
                        else None,
                        published_at=published_dt,
                        collected_at=now_dt,
                    )
                    cred_score = float(
                        calculate_credibility_score(
                            temp_item, primary_symbol=request.symbol
                        )
                    )

                    row = {
                        "source": feed_cfg["name"],
                        "source_tier": int(feed_cfg["tier"]),
                        "title": title[:500],
                        "url": url,
                        "content_summary": summary,
                        "symbols_mentioned": symbols_mentioned
                        if symbols_mentioned
                        else [request.symbol],
                        "published_at": published_iso,
                        "collected_at": now,
                        "relevance_score": 70.0,
                        "credibility_score": cred_score,
                    }
                    rss_attempted += 1
                    try:
                        result = _news_upsert(client, row)
                        if result.data:
                            collected_ids.append(result.data[0]["id"])
                    except Exception as insert_exc:
                        log(
                            "WARNING",
                            AGENT_NAME,
                            "RSS news_item insert failed",
                            title=title[:80],
                            error=str(insert_exc),
                        )

        except Exception as exc:
            errors.append(f"RSS error: {exc}")
            log("WARNING", AGENT_NAME, f"RSS collection failed: {exc}")

        log(
            "INFO",
            AGENT_NAME,
            "RSS collection summary",
            symbol=request.symbol,
            attempted=rss_attempted,
            saved=len([i for i in collected_ids]),
        )

    # --- Yahoo Finance ---
    yahoo_attempted = 0
    if "yahoo_finance" in request.sources:
        try:
            import yfinance as yf

            from agents.news_sentiment.collectors.yahoo_finance import (
                _extract_symbols as _extract_yahoo_symbols,
            )

            ticker_sym = (
                request.symbol.replace("USDT", "-USD")
                if request.asset_type == "crypto"
                else request.symbol
            )
            ticker = yf.Ticker(ticker_sym)
            news = ticker.news or []
            for item in news[:5]:
                try:
                    title = item.get("title", "") or ""
                    url = item.get("link", "") or ""
                    publisher = item.get("publisher", "") or "Yahoo Finance"
                    published_ts = item.get("providerPublishTime", 0)
                    published_dt = (
                        datetime.fromtimestamp(published_ts, tz=UTC)
                        if published_ts
                        else now_dt
                    )
                    published = published_dt.isoformat()
                    symbols_mentioned = _extract_yahoo_symbols(title, request.symbol)

                    temp_item = NewsItem(
                        source=publisher,
                        source_tier=SOURCE_TIER_MAP.get(publisher, 2),
                        title=title[:500],
                        url=url,
                        content_summary=title[:500],
                        symbols_mentioned=symbols_mentioned
                        if symbols_mentioned
                        else None,
                        published_at=published_dt,
                        collected_at=now_dt,
                    )
                    cred_score = float(
                        calculate_credibility_score(
                            temp_item, primary_symbol=request.symbol
                        )
                    )

                    row = {
                        "source": publisher,
                        "source_tier": SOURCE_TIER_MAP.get(publisher, 2),
                        "title": title[:500],
                        "url": url,
                        "content_summary": title[:500],
                        "symbols_mentioned": symbols_mentioned
                        if symbols_mentioned
                        else [request.symbol],
                        "published_at": published,
                        "collected_at": now,
                        "relevance_score": 80.0,
                        "credibility_score": cred_score,
                    }
                    yahoo_attempted += 1
                    try:
                        result = _news_upsert(client, row)
                        if result.data:
                            collected_ids.append(result.data[0]["id"])
                    except Exception as insert_exc:
                        log(
                            "WARNING",
                            AGENT_NAME,
                            "Yahoo Finance news_item insert failed",
                            title=title[:80],
                            error=str(insert_exc),
                        )
                except Exception as item_err:
                    log(
                        "WARNING",
                        AGENT_NAME,
                        f"Skipping malformed Yahoo item: {item_err}",
                    )
                    continue

        except Exception as exc:
            errors.append(f"Yahoo Finance error: {exc}")
            log("WARNING", AGENT_NAME, f"Yahoo Finance collection failed: {exc}")

        log(
            "INFO",
            AGENT_NAME,
            "Yahoo Finance collection summary",
            symbol=request.symbol,
            attempted=yahoo_attempted,
        )

    total_attempted = rss_attempted + yahoo_attempted
    log(
        "INFO",
        AGENT_NAME,
        f"Collected {len(collected_ids)}/{total_attempted} news items for {request.symbol}",
        symbol=request.symbol,
        sources=request.sources,
        attempted=total_attempted,
        saved=len(collected_ids),
        errors=errors,
    )

    return _envelope(
        data={
            "symbol": request.symbol,
            "collected_count": len(collected_ids),
            "news_item_ids": collected_ids,
            "errors": errors,
        }
    )


_analyze_locks: dict[str, asyncio.Lock] = {}
_analyze_locks_guard = asyncio.Lock()


async def _get_analyze_lock(symbol: str) -> asyncio.Lock:
    async with _analyze_locks_guard:
        sym = symbol.upper()
        if sym not in _analyze_locks:
            _analyze_locks[sym] = asyncio.Lock()
        return _analyze_locks[sym]


# ---------------------------------------------------------------------------
# POST /analyze/{symbol} — Run sentiment analysis on collected news
# ---------------------------------------------------------------------------
@app.post("/analyze")
async def analyze_sentiment_request(
    request: SentimentRequest,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Compatibility endpoint that accepts the symbol in the request body."""
    return await analyze_sentiment(request.symbol, request.asset_type)


@app.post("/analyze/{symbol}")
async def analyze_sentiment(
    symbol: str,
    asset_type: str = "crypto",
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Collect news for symbol, run AI sentiment analysis, persist report.

    Args:
        symbol: Trading symbol (e.g. BTCUSDT).
        asset_type: 'crypto' or 'stock' (default: crypto).

    Returns:
        Standard envelope with SentimentReport data.
    """
    from agents.news_sentiment.analyzer import analyze_symbol

    lock = await _get_analyze_lock(symbol)
    async with lock:
        try:
            report, enhanced = await analyze_symbol(
                symbol=symbol, asset_type=asset_type
            )
        except Exception as exc:
            log("ERROR", AGENT_NAME, f"Sentiment analysis failed: {exc}", symbol=symbol)
            return _error(
                "ANALYSIS_ERROR",
                f"Failed to analyze sentiment for {symbol}",
                details={"error": str(exc)},
            )

        # Convert report to dict for envelope
        report_dict = {
            "id": str(report.id) if report.id else None,
            "symbol": report.symbol,
            "news_count": report.news_count,
            "news_item_ids": [str(uid) for uid in report.news_item_ids]
            if report.news_item_ids
            else [],
            "avg_credibility": float(report.avg_credibility)
            if report.avg_credibility
            else 0.0,
            "sentiment": report.sentiment,
            "sentiment_score": float(report.sentiment_score)
            if report.sentiment_score
            else 0.0,
            "key_events": report.key_events or [],
            "ai_summary": report.ai_summary or "",
            "confidence": float(report.confidence) if report.confidence else 0.0,
            "created_at": report.created_at.isoformat() if report.created_at else None,
        }

        report_dict.update(enhanced)
        return _envelope(data=report_dict)


# ---------------------------------------------------------------------------
# GET /news/{symbol} — Fetch recent news from Supabase
# ---------------------------------------------------------------------------
@app.get("/news/{symbol}")
async def get_news(
    symbol: str,
    limit: int = 20,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return recent news items for a symbol."""
    client = get_supabase_client()
    safe_limit = max(1, min(limit, 100))

    sym_upper = symbol.upper()
    sym_clean = sym_upper.replace("USDT", "").replace("USD", "").replace("-", "")

    result = (
        client.table("news_items")
        .select("*")
        .contains("symbols_mentioned", [sym_upper])
        .order("collected_at", desc=True)
        .limit(safe_limit)
        .execute()
    )
    items = result.data or []

    if len(items) < safe_limit and sym_clean and sym_clean != sym_upper:
        extra = (
            client.table("news_items")
            .select("*")
            .contains("symbols_mentioned", [sym_clean])
            .order("collected_at", desc=True)
            .limit(safe_limit)
            .execute()
        )
        seen_ids = {item["id"] for item in items if "id" in item}
        for item in extra.data or []:
            if item.get("id") not in seen_ids:
                items.append(item)
                seen_ids.add(item.get("id"))
                if len(items) >= safe_limit:
                    break

    return _envelope(
        data={
            "symbol": symbol,
            "items": items[:safe_limit],
            "count": len(items[:safe_limit]),
        }
    )


# ---------------------------------------------------------------------------
# GET /sentiment/{symbol} — Latest sentiment report
# ---------------------------------------------------------------------------
@app.get("/sentiment/{symbol}")
async def get_latest_sentiment(
    symbol: str,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return the most recent sentiment report for a symbol."""
    client = get_supabase_client()
    result = (
        client.table("sentiment_reports")
        .select("*")
        .eq("symbol", symbol.upper())
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    data = result.data[0] if result.data else None
    if not data:
        return _error("NOT_FOUND", f"No sentiment report found for {symbol}")
    return _envelope(data=data)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=NEWS_PORT, reload=False)
