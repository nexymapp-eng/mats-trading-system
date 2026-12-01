"""Unit tests for core/strategy/regime.py (P0-3 acceptance criteria).

Boundary cases use the exact params.yaml values (adx_trending 25,
adx_weak [20, 25], adx_ranging_max 20, atr_spike 1.5) at the cut points:
20.0, 24.999/25.0, 1.4999/1.5, and the strict BW-expansion comparison.
BB/ATR helpers use constructed frames whose means are hand-derived.
"""

from __future__ import annotations

import math

import pandas as pd
import pytest
from core.strategy import regime as rg

# params.yaml (strategy.regime) — the governing values.
PARAMS_THRESHOLDS = rg.RegimeThresholds(
    adx_trending=25.0,
    weak_low=20.0,
    weak_high=25.0,
    ranging_max=20.0,
    atr_spike=1.5,
)


def _classification(
    atr: float, atr_avg: float, adx: float, bw: float, bw_avg: float
) -> rg.RegimeClassification:
    return rg.classify_regime(
        atr=atr,
        atr_avg=atr_avg,
        adx=adx,
        bollinger_width=bw,
        bollinger_width_avg=bw_avg,
        thresholds=PARAMS_THRESHOLDS,
    )


class TestRegimeThresholds:
    def test_params_values_construct(self) -> None:
        t = rg.RegimeThresholds(
            adx_trending=25.0,
            weak_low=20.0,
            weak_high=25.0,
            ranging_max=20.0,
            atr_spike=1.5,
        )
        assert t.adx_trending == 25.0 and t.weak_low == 20.0
        assert t.weak_high == 25.0 and t.ranging_max == 20.0
        assert t.atr_spike == 1.5

    @pytest.mark.parametrize(
        ("field_name", "value"),
        [
            ("adx_trending", 0.0),
            ("weak_low", 0.0),
            ("ranging_max", -1.0),
            ("atr_spike", 0.0),
        ],
    )
    def test_non_positive_values_rejected(self, field_name: str, value: float) -> None:
        kwargs: dict[str, float] = {
            "adx_trending": 25.0,
            "weak_low": 20.0,
            "weak_high": 25.0,
            "ranging_max": 20.0,
            "atr_spike": 1.5,
            field_name: value,
        }
        with pytest.raises(ValueError, match=field_name):
            rg.RegimeThresholds(**kwargs)

    def test_band_ordering_enforced(self) -> None:
        with pytest.raises(ValueError, match="boundaries"):
            rg.RegimeThresholds(
                adx_trending=25.0,
                weak_low=25.0,
                weak_high=25.0,
                ranging_max=20.0,
                atr_spike=1.5,
            )
        with pytest.raises(ValueError, match="boundaries"):
            rg.RegimeThresholds(
                adx_trending=25.0,
                weak_low=20.0,
                weak_high=25.0,
                ranging_max=21.0,
                atr_spike=1.5,
            )


class TestClassifyRegimeBoundaries:
    """Every boundary is exercised at the exact cut value."""

    def test_atr_spike_boundary_is_inclusive(self) -> None:
        # atr_ratio exactly 1.5 → HIGH_VOLATILITY (legacy >= 1.5).
        result = _classification(3.0, 2.0, 30.0, 0.05, 0.04)
        assert result.market_regime == "HIGH_VOLATILITY"
        assert result.atr_ratio == pytest.approx(1.5)
        assert "high volatility" in result.details

    def test_below_spike_with_expanding_bands_trending(self) -> None:
        result = _classification(3.0, 2.5, 25.0, 0.05, 0.04)  # ratio 1.2
        assert result.market_regime == "TRENDING"
        assert "BB width expanding" in result.details

    def test_trending_needs_strictly_expanding_bands(self) -> None:
        # adx 25 (>= trending) but bw == avg → falls through every branch
        # to the moderate-trend default (25 is outside the weak band).
        result = _classification(3.0, 2.5, 25.0, 0.04, 0.04)
        assert result.market_regime == "TRENDING"
        assert "moderate trend" in result.details

    def test_weak_band_inclusive_low_boundary(self) -> None:
        # adx exactly 20 → WEAK_TREND even with expanding bands (TRENDING
        # requires adx >= 25).
        result = _classification(3.0, 2.5, 20.0, 0.05, 0.04)
        assert result.market_regime == "WEAK_TREND"
        assert "weak trend" in result.details

    def test_weak_band_excludes_upper_boundary(self) -> None:
        # 24.999 is inside, 25.0 is NOT (handled above as trending/moderate).
        result = _classification(3.0, 2.5, 24.999, 0.05, 0.04)
        assert result.market_regime == "WEAK_TREND"

    def test_ranging_below_weak_low(self) -> None:
        result = _classification(3.0, 2.5, 19.999, 0.05, 0.04)
        assert result.market_regime == "RANGING"
        result = _classification(3.0, 2.5, 10.0, 0.05, 0.04)
        assert result.market_regime == "RANGING"

    def test_high_volatility_outranks_trending(self) -> None:
        # Order matters: ratio at the spike wins over the trending branch.
        result = _classification(3.0, 2.0, 40.0, 0.09, 0.04)
        assert result.market_regime == "HIGH_VOLATILITY"

    def test_diagnostics_rounded_like_legacy(self) -> None:
        result = _classification(3.0, 2.5, 25.0, 0.123456789, 0.04)
        assert result.bollinger_width == 0.12345679  # round(x, 8)
        assert result.atr_avg == 2.5

    def test_invalid_inputs_rejected(self) -> None:
        with pytest.raises(ValueError, match="atr must be > 0"):
            _classification(0.0, 2.5, 25.0, 0.05, 0.04)
        with pytest.raises(ValueError, match="adx must be >= 0"):
            _classification(3.0, 2.5, -1.0, 0.05, 0.04)

    def test_determinism(self) -> None:
        a = _classification(3.0, 2.0, 26.0, 0.05, 0.04)
        b = _classification(3.0, 2.0, 26.0, 0.05, 0.04)
        assert a == b


class TestBollingerWidthsFromDf:
    @staticmethod
    def _bb_frame(rows: int) -> pd.DataFrame:
        # middle constant 100; w grows 1.0 + 0.1*i → width = 0.02+0.002*i.
        return pd.DataFrame(
            {
                "BBM_20_2.0": [100.0] * rows,
                "BBU_20_2.0": [100.0 + (1.0 + 0.1 * i) for i in range(rows)],
                "BBL_20_2.0": [100.0 - (1.0 + 0.1 * i) for i in range(rows)],
            }
        )

    def test_width_and_window_mean(self) -> None:
        # 25 rows: last width = 0.02 + 0.002*24 = 0.068;
        # mean over i=5..24 = 0.02 + 0.002*14.5 = 0.049.
        width, width_avg = rg.bollinger_widths_from_df(self._bb_frame(25), 20)
        assert width == pytest.approx(0.068)
        assert width_avg == pytest.approx(0.049)

    def test_frame_shorter_than_window_uses_last_width(self) -> None:
        # Legacy quirk: without a full window the average equals the width.
        width, width_avg = rg.bollinger_widths_from_df(self._bb_frame(10), 20)
        assert width == width_avg

    def test_missing_columns_fallback_to_zero(self) -> None:
        df = pd.DataFrame({"close": [1.0, 2.0, 3.0]})
        assert rg.bollinger_widths_from_df(df, 20) == (0.0, 0.0)

    def test_zero_middle_yields_nan_average(self) -> None:
        # Legacy verbatim: a zero middle makes every width NaN, the last
        # width collapses to 0.0, and the mean of NaNs stays NaN.
        df = pd.DataFrame(
            {
                "BBM_20": [0.0] * 25,
                "BBU_20": [101.0] * 25,
                "BBL_20": [99.0] * 25,
            }
        )
        width, width_avg = rg.bollinger_widths_from_df(df, 20)
        assert width == 0.0
        assert math.isnan(width_avg)

    def test_invalid_window_rejected(self) -> None:
        with pytest.raises(ValueError, match="avg_window"):
            rg.bollinger_widths_from_df(self._bb_frame(25), 0)


class TestAtrAverageFromDf:
    def test_relative_atrr_column_preferred(self) -> None:
        # CODE_REVIEW 7.6: ATRr_ must win over ATR_ (first-match hazard).
        df = pd.DataFrame(
            {
                "ATRr_14": [float(i + 1) for i in range(25)],
                "ATR_14": [999.0] * 25,
            }
        )
        atr_avg, atr_ratio = rg.atr_average_from_df(df, 25.0, 14)
        assert atr_avg == pytest.approx(18.5)  # mean of 12..25
        assert atr_ratio == pytest.approx(25.0 / 18.5)

    def test_plain_atr_column_used_when_no_relative(self) -> None:
        df = pd.DataFrame({"ATR_14": [2.0, 4.0]})
        atr_avg, atr_ratio = rg.atr_average_from_df(df, 4.0, 14)
        # Legacy: series shorter than the window → avg = the passed atr.
        assert atr_avg == 4.0
        assert atr_ratio == pytest.approx(1.0)

    def test_no_columns_fallback(self) -> None:
        df = pd.DataFrame({"close": [1.0, 2.0]})
        atr_avg, atr_ratio = rg.atr_average_from_df(df, 5.0, 14)
        assert (atr_avg, atr_ratio) == (5.0, pytest.approx(1.0))

    def test_non_positive_atr_uses_unit_denominator(self) -> None:
        # Legacy: atr_avg = 1.0 when atr <= 0 → ratio 0/1 = 0.0.
        df = pd.DataFrame({"close": [1.0]})
        atr_avg, atr_ratio = rg.atr_average_from_df(df, 0.0, 14)
        assert (atr_avg, atr_ratio) == (1.0, 0.0)

    def test_window_mean(self) -> None:
        df = pd.DataFrame({"ATRr_14": [float(i + 1) for i in range(25)]})
        atr_avg, atr_ratio = rg.atr_average_from_df(df, 25.0, 14)
        assert atr_avg == pytest.approx(18.5)
        assert atr_ratio == pytest.approx(1.351351, abs=1e-6)

    def test_invalid_window_rejected(self) -> None:
        with pytest.raises(ValueError, match="avg_window"):
            rg.atr_average_from_df(pd.DataFrame({"ATRr_14": [1.0]}), 1.0, 0)


class TestDfDrivenIntegration:
    def test_helpers_feed_classifier(self) -> None:
        """The full df → helpers → classify pipeline reproduces the legacy
        classification on a constructed expanding-band frame."""
        rows = 25
        df = pd.DataFrame(
            {
                "BBM_20": [100.0] * rows,
                "BBU_20": [100.0 + (1.0 + 0.1 * i) for i in range(rows)],
                "BBL_20": [100.0 - (1.0 + 0.1 * i) for i in range(rows)],
                "ATRr_14": [2.0] * rows,  # flat ATR → ratio 1.0
            }
        )
        bw, bw_avg = rg.bollinger_widths_from_df(df, 20)
        atr_avg, atr_ratio = rg.atr_average_from_df(df, 2.0, 14)
        result = rg.classify_regime(
            atr=2.0,
            atr_avg=atr_avg,
            adx=28.0,
            bollinger_width=bw,
            bollinger_width_avg=bw_avg,
            thresholds=PARAMS_THRESHOLDS,
        )
        assert atr_ratio == pytest.approx(1.0)
        assert bw > bw_avg  # expanding
        assert result.market_regime == "TRENDING"
        assert "BB width expanding" in result.details
