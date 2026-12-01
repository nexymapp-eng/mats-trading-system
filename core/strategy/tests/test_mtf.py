"""P1-5 MTF consensus tests — the legacy mapping pinned branch by branch.

Every expected value is read off the legacy source
(``agents/technical_analysis/indicators.py:301-349``), never computed by
a reimplemented copy here (test-fairness rule, §4.5).
"""

from __future__ import annotations

import pytest
from core.strategy.mtf import TfAlignmentInput, mtf_consensus

BULL = TfAlignmentInput(close=101.0, ema21=100.0, macd_hist=0.5)
BEAR = TfAlignmentInput(close=99.0, ema21=100.0, macd_hist=-0.5)
FLAT = TfAlignmentInput(close=100.0, ema21=100.0, macd_hist=0.0)

TFS = ("5m", "15m", "1h")


class TestLegacyMapping:
    def test_all_available_bullish_is_strong_bullish(self) -> None:
        assert mtf_consensus({"5m": BULL, "15m": BULL, "1h": BULL}, TFS) == (
            "strong_bullish"
        )

    def test_two_bullish_one_flat_is_bullish(self) -> None:
        assert mtf_consensus({"5m": BULL, "15m": BULL, "1h": FLAT}, TFS) == "bullish"

    def test_all_available_bearish_is_bearish(self) -> None:
        assert mtf_consensus({"5m": BEAR, "15m": BEAR, "1h": BEAR}, TFS) == "bearish"

    def test_two_bearish_one_bullish_is_bearish(self) -> None:
        assert mtf_consensus({"5m": BEAR, "15m": BEAR, "1h": BULL}, TFS) == "bearish"

    def test_one_bullish_rest_flat_is_mixed(self) -> None:
        assert mtf_consensus({"5m": BULL, "15m": FLAT, "1h": FLAT}, TFS) == "mixed"

    def test_all_flat_is_neutral(self) -> None:
        assert mtf_consensus({"5m": FLAT, "15m": FLAT, "1h": FLAT}, TFS) == "neutral"

    def test_all_unavailable(self) -> None:
        assert mtf_consensus({}, TFS) == "unavailable"

    def test_one_available_flat_rest_unavailable_is_neutral(self) -> None:
        assert mtf_consensus({"5m": FLAT}, TFS) == "neutral"

    def test_sole_available_bullish_tf_is_strong_bullish(self) -> None:
        # Legacy branch order: `bullish_count == available` fires BEFORE the
        # `>= 2` check — a single available bullish timeframe is already
        # "every available timeframe is bullish" (indicators.py:332-334).
        assert mtf_consensus({"5m": BULL}, TFS) == "strong_bullish"

    def test_strong_bullish_does_not_match_the_plain_bullish_branch(
        self,
    ) -> None:
        # The legacy comparisons were `== "bullish"` — a strong_bullish
        # consensus must survive as its own string, never collapse.
        consensus = mtf_consensus({"5m": BULL, "15m": BULL, "1h": BULL}, TFS)
        assert consensus == "strong_bullish"
        assert consensus != "bullish"

    @pytest.mark.parametrize(
        ("tf_data", "expected"),
        [
            ({"5m": BULL, "15m": BULL, "1h": BULL}, "strong_bullish"),
            ({"5m": BEAR, "15m": BEAR, "1h": BEAR}, "bearish"),
            ({}, "unavailable"),
        ],
    )
    def test_determinism_c6(
        self, tf_data: dict[str, TfAlignmentInput], expected: str
    ) -> None:
        first = mtf_consensus(tf_data, TFS)
        assert first == expected
        for _ in range(3):
            assert mtf_consensus(tf_data, TFS) == first
