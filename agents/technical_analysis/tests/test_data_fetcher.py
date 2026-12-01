"""Regression tests for the OHLCV data fetcher.

Covers the yfinance 4h resampling fix (CODE_REVIEW_FINDINGS 3.7): yfinance
has no native 4h interval, so the fetcher maps "4h" -> "1h" and must resample
the 1h bars into genuine 4h candles BEFORE caching — otherwise "4h"
indicators are computed from 1h data stored under the "4h" cache key.
"""

from __future__ import annotations

import sys
from datetime import UTC
from unittest.mock import patch

import pandas as pd
import pytest

from agents.technical_analysis.data_fetcher import _fetch_yfinance_ohlcv


class _FakeHistory:
    """Fake yfinance history returning 8 regular 1h UTC bars."""

    def history(self, period: str, interval: str) -> pd.DataFrame:
        idx = pd.date_range("2026-01-01", periods=8, freq="1h", tz=UTC)
        return pd.DataFrame(
            {
                "Open": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0],
                "High": [1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5, 8.5],
                "Low": [0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5],
                "Close": [1.2, 2.2, 3.2, 4.2, 5.2, 6.2, 7.2, 8.2],
                "Volume": [10, 20, 30, 40, 50, 60, 70, 80],
            },
            index=idx,
        )


class _FakeYFinance:
    # Deliberately mirrors the yfinance public API surface (Ticker.history).
    def Ticker(self, symbol: str) -> _FakeHistory:  # noqa: N802 — mimics yfinance API
        return _FakeHistory()


@pytest.fixture
def fake_yfinance():
    with patch.dict(sys.modules, {"yfinance": _FakeYFinance()}):
        yield


def test_fetch_4h_resamples_1h_bars_into_genuine_4h_candles(fake_yfinance):
    """'4h' must aggregate OHLCV from 1h bars, not pass 1h data through."""
    df = _fetch_yfinance_ohlcv("FAKE", "4h")

    # 8 one-hour bars -> 2 four-hour candles
    assert len(df) == 2
    assert df.index.freq == "4h"

    # First bucket: open = first open, high = max, low = min, close = last
    assert df["open"].iloc[0] == 1.0
    assert df["high"].iloc[0] == 4.5
    assert df["low"].iloc[0] == 0.5
    assert df["close"].iloc[0] == 4.2
    assert df["volume"].iloc[0] == 100

    # Second bucket
    assert df["open"].iloc[1] == 5.0
    assert df["close"].iloc[1] == 8.2
    assert df["volume"].iloc[1] == 260


def test_fetch_1h_passes_through_unaggregated(fake_yfinance):
    """A native 1h request must not be resampled."""
    df = _fetch_yfinance_ohlcv("FAKE", "1h")

    assert len(df) == 8
    assert df.index.freq == "1h"
    assert df["open"].iloc[0] == 1.0
    assert df["close"].iloc[-1] == 8.2
