"""Unit tests for community_sentiment.py.

Tests use mocked HTTP responses — no real API calls.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture
def mock_supabase():
    """Mock Supabase client for cache operations.

    Patches at shared.ai_cache level since community_sentiment.py
    delegates caching to that module.
    """
    with patch("shared.ai_cache.get_supabase_client") as mock:
        client = MagicMock()
        mock.return_value = client
        # Default: cache miss
        client.table.return_value.select.return_value.eq.return_value.gt.return_value.execute.return_value.data = []
        yield client


class TestHttpGet:
    """Tests for the _http_get helper."""

    def test_successful_json_response(self, mock_supabase: MagicMock) -> None:
        """Test that _http_get returns parsed JSON on success."""
        from agents.news_sentiment.collectors.community_sentiment import _http_get

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"label": "bullish", "score": 0.8}

        with patch("httpx.get", return_value=mock_response):
            result = _http_get("https://example.com/api")

        assert result == {"label": "bullish", "score": 0.8}

    def test_network_error_returns_none(self, mock_supabase: MagicMock) -> None:
        """Test that _http_get returns None on network error."""
        from agents.news_sentiment.collectors.community_sentiment import _http_get

        with patch("httpx.get", side_effect=Exception("Connection refused")):
            result = _http_get("https://example.com/api")

        assert result is None

    def test_timeout_returns_none(self, mock_supabase: MagicMock) -> None:
        """Test that _http_get returns None on timeout."""
        from agents.news_sentiment.collectors.community_sentiment import _http_get

        with patch("httpx.get", side_effect=TimeoutError("Timed out")):
            result = _http_get("https://example.com/api")

        assert result is None


class TestFetchCryptoCvSentiment:
    """Tests for cryptocurrency.cv sentiment fetching."""

    def test_returns_sentiment_data(self, mock_supabase: MagicMock) -> None:
        """Test successful sentiment fetch from cryptocurrency.cv."""
        from agents.news_sentiment.collectors.community_sentiment import (
            _fetch_crypto_cv_sentiment,
        )

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"label": "bullish", "score": 0.75}

        with patch("httpx.get", return_value=mock_response):
            result = _fetch_crypto_cv_sentiment("BTCUSDT")

        assert result is not None
        assert result["label"] == "bullish"

    def test_returns_none_on_failure(self, mock_supabase: MagicMock) -> None:
        """Test returns None when cryptocurrency.cv is unreachable."""
        from agents.news_sentiment.collectors.community_sentiment import (
            _fetch_crypto_cv_sentiment,
        )

        with patch("httpx.get", side_effect=Exception("Unreachable")):
            result = _fetch_crypto_cv_sentiment("BTCUSDT")

        assert result is None


class TestFetchSenticryptBtc:
    """Tests for senticrypt.com BTC sentiment."""

    def test_returns_latest_entry(self, mock_supabase: MagicMock) -> None:
        """Test that senticrypt returns the last item in the array."""
        from agents.news_sentiment.collectors.community_sentiment import (
            _fetch_senticrypt_btc,
        )

        data = [
            {"date": "2026-04-19", "mean": -0.3, "count": 100},
            {"date": "2026-04-20", "mean": 0.5, "count": 150},
        ]
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = data

        with patch("httpx.get", return_value=mock_response):
            result = _fetch_senticrypt_btc()

        assert result is not None
        assert result["mean"] == 0.5
        assert result["date"] == "2026-04-20"

    def test_returns_none_on_empty_array(self, mock_supabase: MagicMock) -> None:
        """Test returns None when senticrypt returns empty array."""
        from agents.news_sentiment.collectors.community_sentiment import (
            _fetch_senticrypt_btc,
        )

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = []

        with patch("httpx.get", return_value=mock_response):
            result = _fetch_senticrypt_btc()

        assert result is None


class TestGetCommunitySentiment:
    """Tests for the public get_community_sentiment function."""

    @pytest.mark.asyncio
    async def test_non_crypto_returns_none(self, mock_supabase: MagicMock) -> None:
        """Test that non-crypto asset types return None."""
        from agents.news_sentiment.collectors.community_sentiment import (
            get_community_sentiment,
        )

        result = await get_community_sentiment("AAPL", "us_stock")
        assert result is None

    @pytest.mark.asyncio
    async def test_crypto_returns_sentiment(self, mock_supabase: MagicMock) -> None:
        """Test that crypto assets return sentiment dict."""
        from agents.news_sentiment.collectors.community_sentiment import (
            get_community_sentiment,
        )

        cv_sentiment = MagicMock()
        cv_sentiment.status_code = 200
        cv_sentiment.json.return_value = {"label": "bullish", "score": 0.8}

        fg_data = {"value": 65, "classification": "Greed"}
        fg_response = MagicMock()
        fg_response.status_code = 200
        fg_response.json.return_value = fg_data

        call_count = [0]

        def mock_get(url: str, **kwargs: object) -> MagicMock:
            call_count[0] += 1
            if call_count[0] == 1:
                return cv_sentiment
            return fg_response

        with patch(
            "httpx.get",
            side_effect=mock_get,
        ):
            result = await get_community_sentiment("ETHUSDT", "crypto")

        assert result is not None
        assert result["sentiment_label"] == "bullish"
        assert result["fear_greed_value"] == 65
        assert "cryptocurrency.cv" in result["source"]

    @pytest.mark.asyncio
    async def test_all_sources_fail_returns_none(
        self, mock_supabase: MagicMock
    ) -> None:
        """Test returns None when all sources fail."""
        from agents.news_sentiment.collectors.community_sentiment import (
            get_community_sentiment,
        )

        with patch(
            "agents.news_sentiment.collectors.community_sentiment._http_get",
            return_value=None,
        ):
            result = await get_community_sentiment("ETHUSDT", "crypto")

        assert result is None

    @pytest.mark.asyncio
    async def test_btc_includes_senticrypt(self, mock_supabase: MagicMock) -> None:
        """Test that BTC symbols also query senticrypt."""
        from agents.news_sentiment.collectors.community_sentiment import (
            get_community_sentiment,
        )

        # Mock _http_get to return different data based on URL
        call_idx = [0]

        def mock_http_get(url: str) -> dict | list | None:
            call_idx[0] += 1
            if "senticrypt" in url:
                return [{"date": "2026-04-20", "mean": 0.6, "count": 200}]
            if "sentiment" in url:
                return {"label": "bullish", "score": 0.7}
            if "fear-greed" in url:
                return {"value": 70, "classification": "Greed"}
            return None

        with patch(
            "agents.news_sentiment.collectors.community_sentiment._http_get",
            side_effect=mock_http_get,
        ):
            result = await get_community_sentiment("BTCUSDT", "crypto")

        assert result is not None
        assert "senticrypt.com" in result["source"]
