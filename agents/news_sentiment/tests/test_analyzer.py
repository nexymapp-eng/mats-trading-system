from __future__ import annotations

import importlib
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from shared.models import NewsItem


@pytest.mark.asyncio
async def test_analyze_symbol_uses_neutral_fallback_for_invalid_ai_json() -> None:
    """Invalid AI JSON should not crash sentiment analysis."""
    news_item = NewsItem(
        source="CoinDesk",
        source_tier=2,
        title="DOGE sees mixed market chatter",
        url="https://example.com/doge",
        symbols_mentioned=["DOGEUSDT"],
    )

    mock_client = MagicMock()
    mock_client.table.return_value.insert.return_value.execute.return_value = MagicMock(
        data=[{"id": "sentiment-report-id"}]
    )

    with (
        patch(
            "agents.news_sentiment.analyzer.collect_rss_news",
            return_value=[news_item],
        ),
        patch(
            "agents.news_sentiment.analyzer.collect_binance_news",
            new=AsyncMock(return_value=[]),
        ),
        patch(
            "agents.news_sentiment.analyzer.collect_yahoo_news",
            return_value=[],
        ),
        patch(
            "agents.news_sentiment.analyzer.calculate_credibility_score",
            return_value=Decimal("82.5"),
        ),
        patch(
            "agents.news_sentiment.analyzer.get_cached_response",
            return_value=None,
        ),
        patch(
            "agents.news_sentiment.analyzer.cache_response",
        ),
        patch(
            "agents.news_sentiment.analyzer.generate",
            new=AsyncMock(return_value="not valid json"),
        ),
        patch(
            "agents.news_sentiment.analyzer.get_supabase_client",
            return_value=mock_client,
        ),
    ):
        analyzer = importlib.import_module("agents.news_sentiment.analyzer")
        report, enhanced = await analyzer.analyze_symbol("DOGEUSDT", "crypto")

    assert report.sentiment == "neutral"
    assert report.sentiment_score == Decimal("0.0")
    assert report.confidence == Decimal("0.0")
    assert (
        report.ai_summary
        == "AI sentiment response was invalid; using neutral fallback."
    )
    assert enhanced["total_articles_analyzed"] == 1


@pytest.mark.asyncio
async def test_analyze_symbol_cache_hit_skips_collectors_and_ai() -> None:
    """P3.3: when the headline fingerprint matches the cached fingerprint,
    the AI (Gemma) call is skipped. Collectors still run so the fingerprint
    can be computed from the current headlines."""
    news_item = NewsItem(
        source="CoinDesk",
        source_tier=2,
        title="ETH rallies on upgrade news",
        url="https://example.com/eth",
        symbols_mentioned=["ETHUSDT"],
    )

    with (
        patch("agents.news_sentiment.analyzer.get_cached_response") as mock_cache,
        patch(
            "agents.news_sentiment.analyzer.collect_rss_news", return_value=[news_item]
        ),
        patch(
            "agents.news_sentiment.analyzer.collect_binance_news",
            new=AsyncMock(return_value=[]),
        ),
        patch("agents.news_sentiment.analyzer.collect_yahoo_news", return_value=[]),
        patch(
            "agents.news_sentiment.analyzer.calculate_credibility_score",
            return_value=Decimal("80"),
        ),
        patch("agents.news_sentiment.analyzer.generate", new=AsyncMock()) as generate,
        patch("agents.news_sentiment.analyzer.cache_response"),
    ):
        analyzer = importlib.import_module("agents.news_sentiment.analyzer")
        fingerprint = analyzer._build_news_fingerprint([news_item])
        mock_cache.return_value = {
            "sentiment": "bullish",
            "sentiment_score": 65,
            "confidence": 80,
            "key_events": ["cached event"],
            "summary": "Cached sentiment",
            "news_count": 1,
            "avg_credibility": 75,
            "news_fingerprint": fingerprint,
        }
        report, enhanced = await analyzer.analyze_symbol("ETHUSDT", "crypto")

    assert report.sentiment == "bullish"
    assert report.confidence == Decimal("80")
    assert enhanced["is_cached"] is True
    generate.assert_not_called()


@pytest.mark.asyncio
async def test_analyze_symbol_cache_miss_when_fingerprint_changes() -> None:
    """P3.3: a changed headline fingerprint must invalidate the cache and
    trigger a fresh AI call even within the cache TTL."""
    news_item = NewsItem(
        source="CoinDesk",
        source_tier=2,
        title="ETH rallies on upgrade news",
        url="https://example.com/eth",
        symbols_mentioned=["ETHUSDT"],
    )

    with (
        patch(
            "agents.news_sentiment.analyzer.get_cached_response",
            return_value={
                "sentiment": "bullish",
                "sentiment_score": 65,
                "confidence": 80,
                "key_events": ["cached event"],
                "summary": "Cached sentiment",
                "news_count": 1,
                "avg_credibility": 75,
                "news_fingerprint": "stale-fingerprint-that-does-not-match",
            },
        ),
        patch(
            "agents.news_sentiment.analyzer.collect_rss_news", return_value=[news_item]
        ),
        patch(
            "agents.news_sentiment.analyzer.collect_binance_news",
            new=AsyncMock(return_value=[]),
        ),
        patch("agents.news_sentiment.analyzer.collect_yahoo_news", return_value=[]),
        patch(
            "agents.news_sentiment.analyzer.calculate_credibility_score",
            return_value=Decimal("80"),
        ),
        patch(
            "agents.news_sentiment.analyzer.generate",
            new=AsyncMock(
                return_value='{"sentiment":"bearish","sentiment_score":-40,"confidence":70,"summary":"Fresh","key_events":[]}'
            ),
        ) as generate,
        patch("agents.news_sentiment.analyzer.cache_response"),
        patch("agents.news_sentiment.analyzer.get_supabase_client") as supa,
    ):
        supa.return_value.table.return_value.insert.return_value.execute.return_value = MagicMock(
            data=[{"id": "sent-report-id"}]
        )
        analyzer = importlib.import_module("agents.news_sentiment.analyzer")
        report, enhanced = await analyzer.analyze_symbol("ETHUSDT", "crypto")

    generate.assert_called_once()
    assert report.sentiment == "bearish"
    assert enhanced.get("is_cached") is not True
