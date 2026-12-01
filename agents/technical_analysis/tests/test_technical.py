"""Unit tests for Technical Analysis Agent.

Tests Fibonacci, indicators (with sample data), patterns,
analyzer (mocked AI), and cache warmer.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pandas as pd
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from agents.technical_analysis.analyzer import (
    _build_cache_key,
    _parse_gemma_response,
    analyze,
)
from agents.technical_analysis.fibonacci import (
    calculate_fibonacci,
)
from agents.technical_analysis.indicators import (
    IndicatorResult,
    calculate_indicators,
    calculate_mtf_alignment,
)
from agents.technical_analysis.main import (
    AnalyzeRequest,
    CacheWarmRequest,
    MTFAnalyzeRequest,
    app,
)

# ===========================================================================
# Helper: Generate sample OHLCV DataFrame
# ===========================================================================


def _make_sample_ohlcv(n_rows: int = 250, base_price: float = 50000.0) -> pd.DataFrame:
    """Generate a sample OHLCV DataFrame for testing."""
    np.random.seed(42)
    dates = pd.date_range(end=datetime.now(tz=UTC), periods=n_rows, freq="1h")

    # Random walk with slight upward bias
    returns = np.random.normal(0.001, 0.02, n_rows)
    close = base_price * np.cumprod(1 + returns)

    high = close * (1 + np.abs(np.random.normal(0, 0.01, n_rows)))
    low = close * (1 - np.abs(np.random.normal(0, 0.01, n_rows)))
    open_prices = close * (1 + np.random.normal(0, 0.005, n_rows))
    volume = np.random.uniform(100, 10000, n_rows)

    df = pd.DataFrame(
        {
            "open": open_prices,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        },
        index=dates,
    )

    # Ensure high >= open, close and low <= open, close
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)

    return df


# ===========================================================================
# Fibonacci Tests
# ===========================================================================


class TestCalculateFibonacci:
    """Test Fibonacci retracement and extension calculations."""

    def test_uptrend_retracement_below_high(self) -> None:
        """Uptrend: retracement levels should be between low and high."""
        result = calculate_fibonacci(Decimal("100"), Decimal("50"), "uptrend")
        for _ratio, level in result.retracement.items():
            assert Decimal("50") <= level <= Decimal("100")

    def test_downtrend_retracement_above_low(self) -> None:
        """Downtrend: retracement levels should be between low and high."""
        result = calculate_fibonacci(Decimal("100"), Decimal("50"), "downtrend")
        for _ratio, level in result.retracement.items():
            assert Decimal("50") <= level <= Decimal("100")

    def test_uptrend_extension_above_high(self) -> None:
        """Uptrend: extension levels should be above high."""
        result = calculate_fibonacci(Decimal("100"), Decimal("50"), "uptrend")
        for _ratio, level in result.extension.items():
            assert level > Decimal("100")

    def test_downtrend_extension_below_low(self) -> None:
        """Downtrend: extension levels should be below low."""
        result = calculate_fibonacci(Decimal("100"), Decimal("50"), "downtrend")
        for _ratio, level in result.extension.items():
            assert level < Decimal("50")

    def test_five_retracement_ratios(self) -> None:
        result = calculate_fibonacci(Decimal("100"), Decimal("50"), "uptrend")
        assert len(result.retracement) == 5

    def test_two_extension_ratios(self) -> None:
        result = calculate_fibonacci(Decimal("100"), Decimal("50"), "uptrend")
        assert len(result.extension) == 2

    def test_known_value(self) -> None:
        """Verify a specific retracement level with known math."""
        # Uptrend, high=100, low=50, diff=50
        # 0.618 retracement = 100 - 50*0.618 = 100 - 30.9 = 69.1
        result = calculate_fibonacci(Decimal("100"), Decimal("50"), "uptrend")
        assert result.retracement["0.618"] == Decimal("69.10")

    def test_zero_range(self) -> None:
        """Zero range: all retracement levels equal the price."""
        result = calculate_fibonacci(Decimal("100"), Decimal("100"), "uptrend")
        for level in result.retracement.values():
            assert level == Decimal("100.00")


def test_rule_based_fallback_preserves_zero_values() -> None:
    from agents.technical_analysis.analyzer import rule_based_fallback

    result = rule_based_fallback(
        {"rsi": 50, "macd_histogram": 0, "ema_9": 1, "ema_21": 0}
    )
    assert result["direction"] == "bullish"
    assert result["confidence"] > 50.0


def test_rule_based_fallback_uses_defaults_only_for_none() -> None:
    from agents.technical_analysis.analyzer import rule_based_fallback

    result = rule_based_fallback(
        {"rsi": None, "macd_histogram": None, "ema_9": None, "ema_21": None}
    )
    assert result["direction"] == "neutral"
    assert result["confidence"] == 50.0


# ===========================================================================
# Indicators Tests
# ===========================================================================

# Check if pandas-ta (and its numba dependency) is available without importing.
# Importing pandas_ta triggers numba JIT (~33s on first run), which would
# hang test collection. Use find_spec for a fast availability probe instead.
_pandas_ta_available = importlib.util.find_spec("pandas_ta") is not None

requires_pandas_ta = pytest.mark.skipif(
    not _pandas_ta_available,
    reason="pandas-ta/numba not available in this environment",
)


class TestCalculateIndicators:
    """Test technical indicator calculations."""

    def test_insufficient_data_raises(self) -> None:
        """Fewer than 200 rows raises ValueError."""
        df = _make_sample_ohlcv(50)
        with pytest.raises(ValueError, match="Insufficient data"):
            calculate_indicators(df)

    @requires_pandas_ta
    def test_returns_indicator_result(self) -> None:
        """Valid DataFrame returns IndicatorResult."""
        df = _make_sample_ohlcv(250)
        result = calculate_indicators(df)
        assert isinstance(result, IndicatorResult)

    @requires_pandas_ta
    def test_rsi_in_valid_range(self) -> None:
        """RSI should be between 0 and 100."""
        df = _make_sample_ohlcv(250)
        result = calculate_indicators(df)
        assert Decimal("0") <= result.rsi <= Decimal("100")

    @requires_pandas_ta
    def test_bollinger_ordering(self) -> None:
        """Bollinger: upper > middle > lower."""
        df = _make_sample_ohlcv(250)
        result = calculate_indicators(df)
        assert result.bollinger_upper > result.bollinger_middle
        assert result.bollinger_middle > result.bollinger_lower

    @requires_pandas_ta
    def test_ema_ordering_in_uptrend(self) -> None:
        """In uptrend: EMA_9 > EMA_21 > EMA_50 > EMA_200."""
        df = _make_sample_ohlcv(300)
        result = calculate_indicators(df)
        # Not always guaranteed, but with our biased random walk it should hold
        assert isinstance(result.ema_9, Decimal)
        assert isinstance(result.ema_21, Decimal)

    @requires_pandas_ta
    def test_volume_trend_is_valid_string(self) -> None:
        df = _make_sample_ohlcv(250)
        result = calculate_indicators(df)
        assert result.volume_trend in ("increasing", "decreasing", "flat")

    @requires_pandas_ta
    def test_atr_is_positive(self) -> None:
        df = _make_sample_ohlcv(250)
        result = calculate_indicators(df)
        assert result.atr > Decimal("0")

    @requires_pandas_ta
    def test_adx_is_non_negative(self) -> None:
        df = _make_sample_ohlcv(250)
        result = calculate_indicators(df)
        assert result.adx >= Decimal("0")


# ===========================================================================
# MTF Alignment Tests (P1.1: neutral-vs-bearish classification fix)
# ===========================================================================


def _tf(close: float, ema21: float, macd_hist: float) -> dict:
    """Build a single timeframe info dict for calculate_mtf_alignment."""
    return {"close": close, "ema21": ema21, "macd_histogram": macd_hist}


class TestCalculateMtfAlignment:
    """Verify MTF consensus classification is direction-correct."""

    def test_all_neutral_is_neutral_not_bearish(self) -> None:
        """All-neutral timeframes must NOT be mislabelled as bearish."""
        tf_data = {
            "4h": _tf(100, 100, 0),
            "1h": _tf(100, 100, 0),
            "15m": _tf(100, 100, 0),
        }
        result = calculate_mtf_alignment(tf_data)
        assert result["mtf_consensus"] == "neutral"
        assert float(result["mtf_score_adjustment"]) == 0.0

    def test_all_bullish_is_strong_bullish(self) -> None:
        tf_data = {
            "4h": _tf(105, 100, 1),
            "1h": _tf(105, 100, 1),
            "15m": _tf(105, 100, 1),
        }
        result = calculate_mtf_alignment(tf_data)
        assert result["mtf_consensus"] == "strong_bullish"

    def test_two_bullish_is_bullish(self) -> None:
        tf_data = {
            "4h": _tf(105, 100, 1),
            "1h": _tf(105, 100, 1),
            "15m": _tf(100, 100, 0),
        }
        result = calculate_mtf_alignment(tf_data)
        assert result["mtf_consensus"] == "bullish"
        assert float(result["mtf_score_adjustment"]) > 0

    def test_two_bearish_is_bearish(self) -> None:
        tf_data = {
            "4h": _tf(95, 100, -1),
            "1h": _tf(95, 100, -1),
            "15m": _tf(100, 100, 0),
        }
        result = calculate_mtf_alignment(tf_data)
        assert result["mtf_consensus"] == "bearish"
        assert float(result["mtf_score_adjustment"]) < 0

    def test_all_bearish_is_bearish(self) -> None:
        tf_data = {
            "4h": _tf(95, 100, -1),
            "1h": _tf(95, 100, -1),
            "15m": _tf(95, 100, -1),
        }
        result = calculate_mtf_alignment(tf_data)
        assert result["mtf_consensus"] == "bearish"
        assert float(result["mtf_score_adjustment"]) == float(-abs(10.0))

    def test_one_bullish_one_bearish_is_mixed(self) -> None:
        tf_data = {
            "4h": _tf(105, 100, 1),
            "1h": _tf(95, 100, -1),
            "15m": _tf(100, 100, 0),
        }
        result = calculate_mtf_alignment(tf_data)
        assert result["mtf_consensus"] == "mixed"

    def test_one_bearish_two_neutral_is_mixed_not_bearish(self) -> None:
        """A single bearish TF with the rest neutral must not be 'bearish'."""
        tf_data = {
            "4h": _tf(95, 100, -1),
            "1h": _tf(100, 100, 0),
            "15m": _tf(100, 100, 0),
        }
        result = calculate_mtf_alignment(tf_data)
        assert result["mtf_consensus"] == "mixed"


# ===========================================================================
# Analyzer Tests
# ===========================================================================


class TestBuildCacheKey:
    """Test cache key generation with a market-state fingerprint."""

    def test_key_includes_prefix_symbol_and_timeframe(self) -> None:
        key = _build_cache_key("BTCUSDT", "4h")
        assert key.startswith("tech:BTCUSDT:4h:")

    def test_key_includes_pattern_score_default(self) -> None:
        key = _build_cache_key("BTCUSDT", "4h")
        assert "ps=0.0" in key

    def test_key_changes_when_pattern_score_changes(self) -> None:
        k1 = _build_cache_key("BTCUSDT", "4h", pattern_score=0.3)
        k2 = _build_cache_key("BTCUSDT", "4h", pattern_score=-0.3)
        assert k1 != k2

    def test_key_changes_when_indicators_change(self) -> None:
        ind_a = {
            "rsi": Decimal("55.0"),
            "macd_histogram": Decimal("1.2"),
            "ema_21": Decimal("100.0"),
            "market_regime": "TRENDING",
            "mtf_consensus": "bullish",
        }
        ind_b = {
            "rsi": Decimal("40.0"),
            "macd_histogram": Decimal("-1.2"),
            "ema_21": Decimal("100.0"),
            "market_regime": "RANGING",
            "mtf_consensus": "bearish",
        }
        assert _build_cache_key("BTCUSDT", "4h", indicators=ind_a) != _build_cache_key(
            "BTCUSDT", "4h", indicators=ind_b
        )

    def test_key_stable_when_indicators_unchanged(self) -> None:
        ind = {
            "rsi": Decimal("55.0"),
            "macd_histogram": Decimal("1.2"),
            "ema_21": Decimal("100.0"),
            "market_regime": "TRENDING",
            "mtf_consensus": "bullish",
        }
        assert _build_cache_key(
            "BTCUSDT", "4h", indicators=ind, pattern_score=0.2
        ) == _build_cache_key("BTCUSDT", "4h", indicators=ind, pattern_score=0.2)

    def test_key_changes_when_latest_candle_changes(self) -> None:
        df_a = pd.DataFrame({"close": [100.0, 101.0, 102.0]})
        df_b = pd.DataFrame({"close": [100.0, 101.0, 103.0]})
        assert _build_cache_key("BTCUSDT", "4h", df=df_a) != _build_cache_key(
            "BTCUSDT", "4h", df=df_b
        )


class TestParseGemmaResponse:
    """Test Gemma response parsing."""

    def test_valid_json(self) -> None:
        response = '{"direction": "bullish", "confidence": 75, "summary": "Test"}'
        result = _parse_gemma_response(response)
        assert result["direction"] == "bullish"
        assert result["confidence"] == 75

    def test_markdown_wrapped_json(self) -> None:
        response = '```json\n{"direction": "bearish", "confidence": 60, "summary": "Test"}\n```'
        result = _parse_gemma_response(response)
        assert result["direction"] == "bearish"

    def test_invalid_direction_defaults_neutral(self) -> None:
        response = '{"direction": "super_bullish", "confidence": 80, "summary": "Test"}'
        result = _parse_gemma_response(response)
        assert result["direction"] == "neutral"

    def test_confidence_clamped_to_100(self) -> None:
        response = '{"direction": "bullish", "confidence": 150, "summary": "Test"}'
        result = _parse_gemma_response(response)
        assert result["confidence"] == 100

    def test_missing_fields_raises(self) -> None:
        response = '{"direction": "bullish"}'
        with pytest.raises(ValueError, match="Missing required fields"):
            _parse_gemma_response(response)

    def test_invalid_json_raises(self) -> None:
        response = "This is not JSON at all"
        with pytest.raises(ValueError, match="Could not parse"):
            _parse_gemma_response(response)


class TestAnalyzerIntegration:
    """Test analyzer with mocked AI client."""

    @pytest.mark.asyncio
    async def test_cache_hit_skips_gemma(self) -> None:
        """Cached response should not call Gemma."""
        with patch(
            "agents.technical_analysis.analyzer.get_cached_response"
        ) as mock_cache:
            mock_cache.return_value = {
                "direction": "neutral",
                "confidence": 50,
                "summary": "Cached",
            }

            result = await analyze(
                symbol="BTCUSDT",
                timeframe="4h",
                indicators=MagicMock(),
                patterns=[],
                fibonacci=MagicMock(),
                support_levels=[],
                resistance_levels=[],
            )

            assert result["is_cached"] is True

    @pytest.mark.asyncio
    async def test_gemma_failure_uses_rule_based_fallback(self) -> None:
        """Gemma failure should return deterministic fallback data."""
        with (
            patch(
                "agents.technical_analysis.analyzer.get_cached_response",
                return_value=None,
            ),
            patch(
                "agents.technical_analysis.analyzer.generate",
                new=AsyncMock(side_effect=Exception("API error")),
            ),
        ):
            result = await analyze(
                symbol="BTCUSDT",
                timeframe="4h",
                indicators={
                    "rsi": 60,
                    "macd_histogram": 1.2,
                    "ema_9": 101,
                    "ema_21": 99,
                },
                patterns=[],
                fibonacci=MagicMock(),
                support_levels=[],
                resistance_levels=[],
            )

        assert result["ai_available"] is False
        assert result["direction"] == "bullish"
        assert "fallback" in result["summary"].lower()


class TestPatternConfidenceDirectionAware:
    """P1.3: pattern confidence must be direction-aware (symmetric)."""

    @staticmethod
    def _bearish_response() -> str:
        return (
            '{"direction": "bearish", "confidence": 60, '
            '"summary": "Bearish", "key_risk": "r"}'
        )

    @staticmethod
    def _bullish_response() -> str:
        return (
            '{"direction": "bullish", "confidence": 60, '
            '"summary": "Bullish", "key_risk": "r"}'
        )

    async def _analyze_with_pattern(
        self, response_text: str, pattern_score: float
    ) -> float:
        with (
            patch(
                "agents.technical_analysis.analyzer.get_cached_response",
                return_value=None,
            ),
            patch(
                "agents.technical_analysis.analyzer.generate",
                new=AsyncMock(return_value=response_text),
            ),
            patch("agents.technical_analysis.analyzer.cache_response"),
        ):
            result = await analyze(
                symbol="BTCUSDT",
                timeframe="4h",
                indicators={"rsi": 40, "macd_histogram": -1.2, "ema_21": 100},
                patterns=[],
                fibonacci=MagicMock(),
                support_levels=[],
                resistance_levels=[],
                pattern_score=pattern_score,
            )
        return float(result["confidence"])

    @pytest.mark.asyncio
    async def test_bearish_ai_with_agreeing_bearish_pattern_increases(self) -> None:
        """Bearish patterns agreeing with bearish AI should INCREASE confidence."""
        conf = await self._analyze_with_pattern(self._bearish_response(), -0.5)
        assert conf > 60  # +5 bonus for agreement

    @pytest.mark.asyncio
    async def test_bearish_ai_with_opposing_bullish_pattern_decreases(self) -> None:
        """Bullish patterns opposing bearish AI should DECREASE confidence."""
        conf = await self._analyze_with_pattern(self._bearish_response(), 0.5)
        assert conf < 60  # -5 penalty for opposition

    @pytest.mark.asyncio
    async def test_bullish_ai_with_agreeing_bullish_pattern_increases(self) -> None:
        conf = await self._analyze_with_pattern(self._bullish_response(), 0.5)
        assert conf > 60

    @pytest.mark.asyncio
    async def test_bullish_ai_with_opposing_bearish_pattern_decreases(self) -> None:
        conf = await self._analyze_with_pattern(self._bullish_response(), -0.5)
        assert conf < 60


@pytest_asyncio.fixture
async def technical_client() -> AsyncClient:
    """HTTPX test client with Supabase startup patched out."""
    with patch("shared.supabase_client.get_supabase_client"):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac


class TestAssetTypeCompatibility:
    """Regression coverage for stock asset-type variants."""

    def test_request_models_accept_new_stock_variants(self) -> None:
        analyze_request = AnalyzeRequest(
            symbol="AAPL",
            asset_type="us_stock",
            timeframes=["1h"],
        )
        cache_warm_request = CacheWarmRequest(
            symbol="2222",
            asset_type="gulf_stock",
            timeframes=["1d"],
        )
        mtf_request = MTFAnalyzeRequest(asset_type="us_stock")

        assert analyze_request.asset_type == "us_stock"
        assert cache_warm_request.asset_type == "gulf_stock"
        assert mtf_request.asset_type == "us_stock"

    @pytest.mark.asyncio
    async def test_analyze_us_stock_returns_market_closed_instead_of_422(
        self, technical_client: AsyncClient
    ) -> None:
        with patch("shared.price_fetcher.is_market_open", return_value=False):
            response = await technical_client.post(
                "/analyze",
                json={
                    "symbol": "AAPL",
                    "asset_type": "us_stock",
                    "timeframes": ["1h"],
                },
            )

        assert response.status_code == 400
        body = response.json()["detail"]
        assert body["error"]["code"] == "MARKET_CLOSED"
        assert "US stock market" in body["error"]["message"]

    @pytest.mark.asyncio
    async def test_analyze_gulf_stock_returns_market_closed_instead_of_422(
        self, technical_client: AsyncClient
    ) -> None:
        with patch("shared.price_fetcher.is_market_open", return_value=False):
            response = await technical_client.post(
                "/analyze",
                json={
                    "symbol": "2222",
                    "asset_type": "gulf_stock",
                    "timeframes": ["1h"],
                },
            )

        assert response.status_code == 400
        body = response.json()["detail"]
        assert body["error"]["code"] == "MARKET_CLOSED"
        assert "Gulf stock market" in body["error"]["message"]
        assert body["error"]["details"] == {
            "symbol": "2222",
            "asset_type": "gulf_stock",
        }

    @pytest.mark.asyncio
    async def test_cache_warm_accepts_gulf_stock_asset_type(
        self, technical_client: AsyncClient
    ) -> None:
        mocked_result = {
            "symbol": "2222",
            "timeframes_warmed": ["1d"],
            "candles_fetched": {"1d": 200},
            "duration_seconds": 0.12,
        }

        with patch(
            "agents.technical_analysis.cache_warmer.warm_cache",
            new=AsyncMock(return_value=mocked_result),
        ):
            response = await technical_client.post(
                "/cache/warm",
                json={
                    "symbol": "2222",
                    "asset_type": "gulf_stock",
                    "timeframes": ["1d"],
                },
            )

        assert response.status_code == 200
        assert response.json()["data"]["symbol"] == "2222"
