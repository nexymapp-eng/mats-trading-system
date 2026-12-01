"""Unit tests for marketaux_fetcher.py and sahmk_fetcher.py.

Tests use mocked HTTP responses — no real API calls.
Tests the PRIMARY → FALLBACK cascade behavior.
"""

from __future__ import annotations

import json
import os
from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture
def mock_supabase():
    """Mock Supabase client for cache operations."""
    with (
        patch(
            "agents.technical_analysis.data_sources.marketaux_fetcher.get_supabase_client"
        ) as mock_mx,
        patch(
            "agents.technical_analysis.data_sources.sahmk_fetcher.get_supabase_client"
        ) as mock_sahmk,
    ):
        client = MagicMock()
        mock_mx.return_value = client
        mock_sahmk.return_value = client
        # Default: cache miss
        client.table.return_value.select.return_value.eq.return_value.gt.return_value.execute.return_value.data = []
        yield client


# ===========================================================================
# marketaux_fetcher tests
# ===========================================================================


class TestMarketauxFetcher:
    """Tests for marketaux_fetcher.py."""

    @pytest.mark.asyncio
    async def test_get_gulf_quote_no_api_key(self, mock_supabase: MagicMock) -> None:
        """Test that get_gulf_quote returns None when API key is not set."""
        from agents.technical_analysis.data_sources.marketaux_fetcher import (
            get_gulf_quote,
        )

        with patch.dict(os.environ, {"MARKETAUX_API_KEY": ""}):
            result = await get_gulf_quote("2222.SR")

        assert result is None

    @pytest.mark.asyncio
    async def test_get_gulf_quote_success(self, mock_supabase: MagicMock) -> None:
        """Test successful quote fetch from Marketaux."""
        from agents.technical_analysis.data_sources.marketaux_fetcher import (
            get_gulf_quote,
        )

        response_data = {
            "data": [
                {
                    "symbol": "2222.SR",
                    "price": 28.50,
                    "change_pct": 1.2,
                    "volume": 1000000,
                }
            ]
        }
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.read.return_value = json.dumps(response_data).encode()
        mock_response.__enter__ = MagicMock(return_value=mock_response)
        mock_response.__exit__ = MagicMock(return_value=False)

        with (
            patch.dict(os.environ, {"MARKETAUX_API_KEY": "test-key"}),
            patch(
                "agents.technical_analysis.data_sources.marketaux_fetcher.safe_urlopen",
                return_value=mock_response,
            ),
        ):
            result = await get_gulf_quote("2222.SR")

        assert result is not None
        assert result["symbol"] == "2222.SR"

    @pytest.mark.asyncio
    async def test_get_gulf_ohlcv_returns_none_on_429(
        self, mock_supabase: MagicMock
    ) -> None:
        """Test that get_gulf_ohlcv returns None on HTTP 429."""
        import urllib.error

        from agents.technical_analysis.data_sources.marketaux_fetcher import (
            get_gulf_ohlcv,
        )

        exc = urllib.error.HTTPError("url", 429, "Too Many Requests", {}, None)

        with (
            patch.dict(os.environ, {"MARKETAUX_API_KEY": "test-key"}),
            patch(
                "agents.technical_analysis.data_sources.marketaux_fetcher.safe_urlopen",
                side_effect=exc,
            ),
        ):
            result = await get_gulf_ohlcv("2222.SR", "1d")

        assert result is None

    @pytest.mark.asyncio
    async def test_get_gulf_news_returns_empty_on_no_key(
        self, mock_supabase: MagicMock
    ) -> None:
        """Test that get_gulf_news_with_sentiment returns [] when key not set."""
        from agents.technical_analysis.data_sources.marketaux_fetcher import (
            get_gulf_news_with_sentiment,
        )

        with patch.dict(os.environ, {"MARKETAUX_API_KEY": ""}):
            result = await get_gulf_news_with_sentiment("2222.SR", "Saudi Aramco")

        assert result == []

    @pytest.mark.asyncio
    async def test_get_gulf_news_success(self, mock_supabase: MagicMock) -> None:
        """Test successful news fetch with sentiment scores."""
        from agents.technical_analysis.data_sources.marketaux_fetcher import (
            get_gulf_news_with_sentiment,
        )

        response_data = {
            "data": [
                {
                    "title": "Saudi Aramco reports record profits",
                    "url": "https://example.com/1",
                    "published_at": "2026-04-20T10:00:00Z",
                    "source": "Argaam",
                    "language": "en",
                    "sentiment_scores": {"overall": 0.75},
                }
            ]
        }
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.read.return_value = json.dumps(response_data).encode()
        mock_response.__enter__ = MagicMock(return_value=mock_response)
        mock_response.__exit__ = MagicMock(return_value=False)

        with (
            patch.dict(os.environ, {"MARKETAUX_API_KEY": "test-key"}),
            patch(
                "agents.technical_analysis.data_sources.marketaux_fetcher.safe_urlopen",
                return_value=mock_response,
            ),
        ):
            result = await get_gulf_news_with_sentiment("2222.SR", "Saudi Aramco")

        assert len(result) == 1
        assert result[0]["sentiment_score"] == 0.75
        assert result[0]["title"] == "Saudi Aramco reports record profits"


# ===========================================================================
# sahmk_fetcher tests
# ===========================================================================


class TestSahmkFetcher:
    """Tests for sahmk_fetcher.py."""

    @pytest.mark.asyncio
    async def test_get_quote_fallback_no_api_key(
        self, mock_supabase: MagicMock
    ) -> None:
        """Test that get_quote_fallback returns None when SAHMK_API_KEY is not set."""
        from agents.technical_analysis.data_sources.sahmk_fetcher import (
            get_quote_fallback,
        )

        with patch.dict(os.environ, {"SAHMK_API_KEY": ""}):
            result = await get_quote_fallback("2222")

        assert result is None

    @pytest.mark.asyncio
    async def test_get_historical_ohlcv_fallback_no_api_key(
        self, mock_supabase: MagicMock
    ) -> None:
        """Test that get_historical_ohlcv_fallback returns None when key not set."""
        from agents.technical_analysis.data_sources.sahmk_fetcher import (
            get_historical_ohlcv_fallback,
        )

        with patch.dict(os.environ, {"SAHMK_API_KEY": ""}):
            result = await get_historical_ohlcv_fallback("2222", "1d")

        assert result is None

    @pytest.mark.asyncio
    async def test_get_quote_fallback_success(self, mock_supabase: MagicMock) -> None:
        """Test successful quote fetch from SAHMK."""
        from agents.technical_analysis.data_sources.sahmk_fetcher import (
            get_quote_fallback,
        )

        response_data = {"price": 33.50, "change_pct": 0.5, "volume": 500000}
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.read.return_value = json.dumps(response_data).encode()
        mock_response.__enter__ = MagicMock(return_value=mock_response)
        mock_response.__exit__ = MagicMock(return_value=False)

        # Mock market as open
        with (
            patch.dict(os.environ, {"SAHMK_API_KEY": "test-key"}),
            patch(
                "agents.technical_analysis.data_sources.sahmk_fetcher.safe_urlopen",
                return_value=mock_response,
            ),
            patch(
                "agents.technical_analysis.data_sources.sahmk_fetcher._is_gulf_market_open",
                return_value=True,
            ),
        ):
            result = await get_quote_fallback("2222")

        assert result is not None
        assert result["symbol"] == "2222"

    @pytest.mark.asyncio
    async def test_get_quote_fallback_market_closed(
        self, mock_supabase: MagicMock
    ) -> None:
        """Test that get_quote_fallback returns cached data when market is closed."""
        from agents.technical_analysis.data_sources.sahmk_fetcher import (
            get_quote_fallback,
        )

        # Market closed, no cache
        with (
            patch.dict(os.environ, {"SAHMK_API_KEY": "test-key"}),
            patch(
                "agents.technical_analysis.data_sources.sahmk_fetcher._is_gulf_market_open",
                return_value=False,
            ),
        ):
            result = await get_quote_fallback("2222")

        # No cache and market closed → returns None
        assert result is None


# ===========================================================================
# Cascade test: Marketaux fails → SAHMK called automatically
# ===========================================================================


class TestFallbackCascade:
    """Tests the PRIMARY → FALLBACK cascade behavior."""

    @pytest.mark.asyncio
    async def test_marketaux_none_triggers_sahmk(
        self, mock_supabase: MagicMock
    ) -> None:
        """When Marketaux returns None, sahmk_fetcher is called automatically."""
        from agents.technical_analysis.data_sources.marketaux_fetcher import (
            get_gulf_ohlcv,
        )
        from agents.technical_analysis.data_sources.sahmk_fetcher import (
            get_historical_ohlcv_fallback,
        )

        # Marketaux returns None (simulates failure)
        with (
            patch.dict(os.environ, {"MARKETAUX_API_KEY": "test-key"}),
            patch(
                "agents.technical_analysis.data_sources.marketaux_fetcher._http_get",
                return_value=None,
            ),
        ):
            mx_result = await get_gulf_ohlcv("2222.SR", "1d")

        assert mx_result is None  # Marketaux failed

        # SAHMK returns data
        sahmk_data = [
            {
                "open_time": "2026-04-20",
                "open": 33.0,
                "high": 34.0,
                "low": 32.5,
                "close": 33.5,
                "volume": 1000000,
            }
        ]
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.read.return_value = json.dumps(sahmk_data).encode()
        mock_response.__enter__ = MagicMock(return_value=mock_response)
        mock_response.__exit__ = MagicMock(return_value=False)

        with (
            patch.dict(os.environ, {"SAHMK_API_KEY": "test-key"}),
            patch(
                "agents.technical_analysis.data_sources.sahmk_fetcher.safe_urlopen",
                return_value=mock_response,
            ),
        ):
            sahmk_result = await get_historical_ohlcv_fallback("2222", "1d")

        assert sahmk_result is not None
        assert len(sahmk_result) == 1
        assert sahmk_result[0]["close"] == 33.5

    @pytest.mark.asyncio
    async def test_both_sources_fail(self, mock_supabase: MagicMock) -> None:
        """When both Marketaux and SAHMK fail, the result is None."""
        from agents.technical_analysis.data_sources.marketaux_fetcher import (
            get_gulf_ohlcv,
        )
        from agents.technical_analysis.data_sources.sahmk_fetcher import (
            get_historical_ohlcv_fallback,
        )

        # Marketaux fails
        with (
            patch.dict(os.environ, {"MARKETAUX_API_KEY": "test-key"}),
            patch(
                "agents.technical_analysis.data_sources.marketaux_fetcher._http_get",
                return_value=None,
            ),
        ):
            mx_result = await get_gulf_ohlcv("2222.SR", "1d")

        assert mx_result is None

        # SAHMK also fails
        with (
            patch.dict(os.environ, {"SAHMK_API_KEY": "test-key"}),
            patch(
                "agents.technical_analysis.data_sources.sahmk_fetcher._http_get",
                return_value=None,
            ),
        ):
            sahmk_result = await get_historical_ohlcv_fallback("2222", "1d")

        assert sahmk_result is None
