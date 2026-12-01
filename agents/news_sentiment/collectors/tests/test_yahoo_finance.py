"""Unit tests for yahoo_finance.py symbol formatting.

Verifies the crypto symbol formatting fix (P0.3) that prevents the
BTCUSDT -> BTC-USD -> BTC--USD double-replacement bug.
"""

from __future__ import annotations

import pytest

from agents.news_sentiment.collectors.yahoo_finance import _format_yahoo_symbol


class TestFormatYahooSymbol:
    """Test yfinance symbol formatting for crypto and stocks."""

    @pytest.mark.parametrize(
        ("symbol", "expected"),
        [
            ("BTCUSDT", "BTC-USD"),
            ("BTCUSD", "BTC-USD"),
            ("BTC-USD", "BTC-USD"),
            ("ETHUSDT", "ETH-USD"),
            ("ETHUSD", "ETH-USD"),
            ("SOLUSDT", "SOL-USD"),
            ("BNBUSDT", "BNB-USD"),
        ],
    )
    def test_crypto_symbols(self, symbol: str, expected: str) -> None:
        assert _format_yahoo_symbol(symbol, "crypto") == expected

    def test_crypto_symbol_no_double_dash(self) -> None:
        """Regression: BTCUSDT must not become BTC--USD."""
        result = _format_yahoo_symbol("BTCUSDT", "crypto")
        assert "--" not in result
        assert result == "BTC-USD"

    def test_stock_symbol_unchanged(self) -> None:
        assert _format_yahoo_symbol("AAPL", "stock") == "AAPL"

    def test_stock_symbol_with_asset_type_us_stock(self) -> None:
        assert _format_yahoo_symbol("MSFT", "us_stock") == "MSFT"

    def test_lowercase_crypto_normalised(self) -> None:
        assert _format_yahoo_symbol("btcusdt", "crypto") == "BTC-USD"
