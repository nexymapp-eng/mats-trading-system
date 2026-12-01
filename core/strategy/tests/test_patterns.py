"""Unit tests for core/strategy/patterns.py (P0-3 acceptance criteria).

Scoring cases are hand-computed from the classification dictionaries
(worksheet in SESSION-P0-3 §4.1). Detection cases use synthetic OHLC
frames verified live against pandas_ta 0.4.71b0 during the session
(TA-Lib requires >10 preceding bars for the candle-average patterns
HAMMER/SHOOTINGSTAR — the tests use 12-bar trend contexts). The S/R cases
use constructed extrema where the argrelextrema outcome is provable by
inspection.
"""

from __future__ import annotations

import pandas as pd
import pytest
from core.strategy import patterns as pat


def _frame(rows: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    """OHLC frame from (open, high, low, close) tuples."""
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"])


# Verified live this session (TA-Lib 0.4.71b0): the exact frames that fired.
# HAMMER/SHOOTINGSTAR use candle averages over the 10 preceding bars, so the
# trend context must be at least 11 bars + the pattern bar.
ENGULFING_ROWS: list[tuple[float, float, float, float]] = [
    (10.0, 10.5, 9.9, 10.1),
    (9.9, 10.0, 9.7, 9.8),  # bearish body
    (9.7, 10.1, 9.65, 10.05),  # bullish body engulfs the previous one
]

HAMMER_ROWS: list[tuple[float, float, float, float]] = [
    (30.0, 30.1, 29.3, 29.4),
    (29.4, 29.5, 28.7, 28.8),
    (28.8, 28.9, 28.1, 28.2),
    (28.2, 28.3, 27.5, 27.6),
    (27.6, 27.7, 26.9, 27.0),
    (27.0, 27.1, 26.3, 26.4),
    (26.4, 26.5, 25.7, 25.8),
    (25.8, 25.9, 25.1, 25.2),
    (25.2, 25.3, 24.5, 24.6),
    (24.6, 24.7, 23.9, 24.0),
    (24.0, 24.1, 23.3, 23.4),
    (22.0, 22.05, 19.8, 21.95),  # long lower wick, small body at top
]

SHOOTING_STAR_ROWS: list[tuple[float, float, float, float]] = [
    (20.0, 20.7, 19.9, 20.6),
    (20.6, 21.3, 20.5, 21.2),
    (21.2, 21.9, 21.1, 21.8),
    (21.8, 22.5, 21.7, 22.4),
    (22.4, 23.1, 22.3, 23.0),
    (23.0, 23.7, 22.9, 23.6),
    (23.6, 24.3, 23.5, 24.2),
    (24.2, 24.9, 24.1, 24.8),
    (24.8, 25.5, 24.7, 25.4),
    (25.4, 26.1, 25.3, 26.0),
    (26.0, 26.7, 25.9, 26.6),
    (28.0, 30.2, 27.95, 28.05),  # long upper wick, small body at bottom
]

# Two bullish engulfings (rows 1-2 and rows 3-4) + a quiet last row.
DOUBLE_ENGULFING_ROWS: list[tuple[float, float, float, float]] = [
    (10.0, 10.1, 9.9, 10.0),
    (9.9, 10.0, 9.7, 9.8),
    (9.7, 10.1, 9.65, 10.05),  # engulfing #1 (index 2)
    (10.0, 10.1, 9.8, 9.9),
    (9.8, 10.2, 9.75, 10.1),  # engulfing #2 (index 4)
    (10.05, 10.15, 9.95, 10.05),
]

FLAT_ROWS: list[tuple[float, float, float, float]] = [
    (10.0, 10.1, 9.9, 10.0),
] * 6


def _p(name: str, confidence: int) -> pat.PatternResult:
    return pat.PatternResult(
        name=name, timeframe="15m", confidence=confidence, location="recent"
    )


class TestDetectPatterns:
    def test_bullish_engulfing_detected(self) -> None:
        results = pat.detect_patterns(_frame(ENGULFING_ROWS), "15m", 5)
        engulfing = [r for r in results if r.name == "CDL_ENGULFING"]
        assert len(engulfing) == 1
        assert engulfing[0].confidence == 100
        assert engulfing[0].location == "recent"
        assert engulfing[0].timeframe == "15m"

    def test_hammer_detected_on_downtrend(self) -> None:
        results = pat.detect_patterns(_frame(HAMMER_ROWS), "15m", 5)
        hammers = [r for r in results if r.name == "CDL_HAMMER"]
        assert len(hammers) == 1
        assert hammers[0].confidence == 100

    def test_shooting_star_detected_on_uptrend(self) -> None:
        """Derived from the candles (P0-16-F1), not copied from TA-Lib.

        The previous version asserted ``confidence == -100`` — a number read
        off a TA-Lib run, unreproducible from the fixture, so it verified
        the library's constant rather than the detection. This version first
        re-derives the pattern's GEOMETRY from the last fixture row (long
        upper shadow, tiny body at the low — a shooting star by definition),
        then requires the detector to report exactly that bar, bearish.
        """
        open_, high, low, close = SHOOTING_STAR_ROWS[-1]
        body = abs(close - open_)
        full_range = high - low
        upper_shadow = high - max(open_, close)
        body_at_low = (max(open_, close) - low) / full_range

        # The fixture IS a shooting star, by construction of its candles:
        assert upper_shadow >= 2 * body  # the long upper shadow dominates
        assert body <= 0.10 * full_range  # a tiny real body ...
        assert body_at_low <= 0.10  # ... sitting at the session low

        results = pat.detect_patterns(_frame(SHOOTING_STAR_ROWS), "15m", 5)
        stars = [r for r in results if r.name == "CDL_SHOOTINGSTAR"]
        assert len(stars) == 1
        assert stars[0].confidence < 0  # bearish pattern score (direction)
        assert stars[0].location == "recent"  # it is the most recent bar
        assert stars[0].timeframe == "15m"

    def test_flat_market_no_patterns(self) -> None:
        assert pat.detect_patterns(_frame(FLAT_ROWS), "15m", 5) == []

    def test_dedup_keeps_most_recent_occurrence(self) -> None:
        results = pat.detect_patterns(_frame(DOUBLE_ENGULFING_ROWS), "15m", 5)
        engulfing = [r for r in results if r.name == "CDL_ENGULFING"]
        assert len(engulfing) == 1  # two hits, one survivor
        assert engulfing[0].location == "recent"  # the later one (index 4)

    def test_lookback_window_limits_scan(self) -> None:
        # recent_bars=2 scans only the last two rows: engulfing #1 (index 2)
        # falls outside the window; engulfing #2 (index 4) still matches.
        results = pat.detect_patterns(_frame(DOUBLE_ENGULFING_ROWS), "15m", 2)
        engulfing = [r for r in results if r.name == "CDL_ENGULFING"]
        assert len(engulfing) == 1

    def test_invalid_recent_bars_rejected(self) -> None:
        with pytest.raises(ValueError, match="recent_bars must be >= 1"):
            pat.detect_patterns(_frame(ENGULFING_ROWS), "15m", 0)

    def test_determinism(self) -> None:
        first = pat.detect_patterns(_frame(HAMMER_ROWS), "15m", 5)
        second = pat.detect_patterns(_frame(HAMMER_ROWS), "15m", 5)
        assert first == second


class TestNormalisePatternName:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("CDL_HAMMER", "CDL_HAMMER"),
            ("CDL_HAMMER_100", "CDL_HAMMER"),
            ("CDL_DOJI_-100", "CDL_DOJI"),
            ("cdl_hammer", "CDL_HAMMER"),
        ],
    )
    def test_suffixes_and_case(self, raw: str, expected: str) -> None:
        assert pat.normalise_pattern_name(raw) == expected


class TestScorePatterns:
    """Hand-computed worksheet (SESSION-P0-3 §4.1): points come straight
    from the classification dictionaries — 15/12/8/7/6/10/0/±5."""

    def test_all_bullish_score_one(self) -> None:
        # 15 + 8 = 23; (23-0)/23 = +1.0
        result = pat.score_patterns([_p("CDL_MORNINGSTAR", 100), _p("CDL_HAMMER", 100)])
        assert result.bullish_points == 23
        assert result.bearish_points == 0
        assert result.total_points == 23
        assert result.pattern_score == 1.0
        assert [s["name"] for s in result.pattern_summary] == [
            "CDL_MORNINGSTAR",
            "CDL_HAMMER",
        ]

    def test_balanced_opposites_score_zero(self) -> None:
        # 8 bullish vs 8 bearish → 0.0
        result = pat.score_patterns(
            [_p("CDL_HAMMER", 100), _p("CDL_SHOOTINGSTAR", -100)]
        )
        assert result.pattern_score == 0.0
        assert result.total_points == 16

    def test_bearish_dominance(self) -> None:
        # (8-12)/20 = -0.2
        result = pat.score_patterns(
            [_p("CDL_HAMMER", 100), _p("CDL_BEARENGULFING", -100)]
        )
        assert result.pattern_score == pytest.approx(-0.2)

    def test_unclassified_bullish_gets_default_five(self) -> None:
        result = pat.score_patterns([_p("CDL_UNKNOWN_X", 100)])
        assert result.bullish_points == 5
        assert result.pattern_score == 1.0
        assert result.pattern_summary[0]["strength"] == "unknown"

    def test_unclassified_bearish_gets_default_five(self) -> None:
        result = pat.score_patterns([_p("CDL_UNKNOWN_X", -100)])
        assert result.bearish_points == 5
        assert result.pattern_score == -1.0

    def test_neutral_only_scores_zero(self) -> None:
        result = pat.score_patterns([_p("CDL_DOJI", 100)])
        assert result.total_points == 0
        assert result.pattern_score == 0.0
        assert result.pattern_summary[0]["signal"] == "neutral"

    def test_empty_list_scores_zero(self) -> None:
        result = pat.score_patterns([])
        assert result.pattern_score == 0.0
        assert result.total_points == 0
        assert result.pattern_summary == []


class TestFindSupportResistance:
    @staticmethod
    def _sr_frame() -> pd.DataFrame:
        """40 rows: highs peak at 10 (110.0) and 25 (120.0); lows trough at
        17 (80.0) and 32 (85.0). len=40 → order = max(3, min(5, 10)) = 5,
        so both extrema provably dominate their ±5 neighbourhoods."""
        highs = (
            [100.0 + i for i in range(11)]  # 100..110 (peak @10)
            + [110.0 - (i - 10) * 0.5 for i in range(11, 21)]  # →105 @20
            + [105.0 + (i - 20) * 3.0 for i in range(21, 26)]  # →120 @25
            + [120.0 - (i - 25) * 1.0 for i in range(26, 40)]  # →106 @39
        )
        lows = (
            [100.0 - i * (20.0 / 17) for i in range(18)]  # →80 @17
            + [80.0 + (i - 17) * 2.0 for i in range(18, 28)]  # →100 @27
            + [100.0 - (i - 27) * 3.0 for i in range(28, 33)]  # →85 @32
            + [85.0 + (i - 32) * 2.0 for i in range(33, 40)]  # →99 @39
        )
        return pd.DataFrame(
            {
                "high": highs,
                "low": lows,
                "close": [100.0] * len(highs),
                "open": [100.0] * len(highs),
            }
        )

    def test_levels_found_and_ordered(self) -> None:
        support, resistance = pat.find_support_resistance(
            self._sr_frame(),
            n_levels=3,
            min_data_points=20,
            extrema_order_min=3,
            extrema_order_max=5,
            dedup_pct=0.005,
        )
        # Support descending, resistance ascending (legacy conventions).
        assert support == [85.0, 80.0]
        assert resistance == [110.0, 120.0]

    def test_short_frame_returns_empty(self) -> None:
        frame = self._sr_frame().iloc[:19]
        assert pat.find_support_resistance(frame, 3, 20, 3, 5, 0.005) == ([], [])

    def test_nearby_levels_deduplicated(self) -> None:
        """Peaks 100.0 (idx 10) and 100.4 (idx 25): relative gap 0.4/100.4
        ≈ 0.00398 < 0.005 → only the higher peak survives."""
        highs = (
            [99.0 + i * 0.1 for i in range(11)]  # 100.0 @10
            + [100.0 - (i - 10) * 0.1 for i in range(11, 21)]  # →99.0 @20
            + [99.0 + (i - 20) * 0.28 for i in range(21, 26)]  # →100.4 @25
            + [100.4 - (i - 25) * 0.1 for i in range(26, 40)]  # →99.0 @39
        )
        lows = [90.0 + i * 0.05 for i in range(40)]  # monotonic → no minima
        frame = pd.DataFrame(
            {
                "high": highs,
                "low": lows,
                "close": [95.0] * 40,
                "open": [95.0] * 40,
            }
        )
        support, resistance = pat.find_support_resistance(frame, 3, 20, 3, 5, 0.005)
        assert support == []
        assert resistance == [pytest.approx(100.4)]

    def test_boundary_gap_exactly_at_threshold_is_dropped(self) -> None:
        # Legacy rule keeps strictly-greater gaps only: 0.5/100 = 0.005 is
        # not > 0.005 → the close level is dropped.
        assert pat._deduplicate_levels([100.5, 100.0], 0.005) == [100.5]
        # 0.6/100.6 ≈ 0.00596 > 0.005 → both survive.
        assert pat._deduplicate_levels([100.6, 100.0], 0.005) == [
            100.6,
            100.0,
        ]

    def test_invalid_arguments_rejected(self) -> None:
        frame = self._sr_frame()
        with pytest.raises(ValueError, match="n_levels"):
            pat.find_support_resistance(frame, 0, 20, 3, 5, 0.005)
        with pytest.raises(ValueError, match="extrema_order_max"):
            pat.find_support_resistance(frame, 3, 20, 5, 3, 0.005)
        with pytest.raises(ValueError, match="dedup_pct"):
            pat.find_support_resistance(frame, 3, 20, 3, 5, -0.1)


class TestDeduplicateLevelsUnit:
    def test_chain_compares_to_last_kept(self) -> None:
        # 10.04 vs last-kept 10.1 → 0.06/10.1 ≈ 0.00594 > 0.005 → kept;
        # 10.0 vs last-kept 10.04 → 0.04/10.04 ≈ 0.00398 < 0.005 → dropped.
        assert pat._deduplicate_levels([10.1, 10.04, 10.0], 0.005) == [
            10.1,
            10.04,
        ]

    def test_empty_and_single(self) -> None:
        assert pat._deduplicate_levels([], 0.005) == []
        assert pat._deduplicate_levels([42.0], 0.005) == [42.0]
