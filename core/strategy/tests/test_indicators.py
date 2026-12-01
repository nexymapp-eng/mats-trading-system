"""Unit tests for core/strategy/indicators.py (P0-2 acceptance criteria).

Normal cases assert hand-computed values (exact-fraction worksheets pasted
in SESSION-P0-2 §4.2; first-pass sheets had three arithmetic slips caught
by double-verification — the module's outputs matched the corrected
sheets exactly). Edge cases cover insufficient data, degenerate inputs,
and invalid periods. The structural test enforces rule C1 (zero I/O) and
the pandas_ta tests pin the module to the library semantics the legacy
path consumed (differences are documented seed/offset conventions).
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest
from core.strategy import indicators as ind

# --- shared hand-computed fixtures (values derived by hand, see report) ---
EMA_PRICES = [10.0, 11.0, 12.0, 13.0, 14.0]
RSI_CLOSES = [10.0, 11.0, 12.0, 11.0, 10.0, 11.0]
ATR_H = [10.0, 11.0, 12.0, 13.0, 14.0]
ATR_L = [9.0, 10.0, 10.0, 11.0, 12.0]
ATR_C = [9.5, 10.5, 11.0, 12.0, 13.0]
ADX_H = [10.0, 12.0, 11.0, 13.0, 12.0, 10.5, 11.0]
ADX_L = [9.0, 10.0, 9.0, 11.0, 10.0, 8.5, 9.5]
ADX_C = [9.5, 11.0, 10.0, 12.0, 11.0, 9.5, 10.0]
MACD_CLOSES = [10.0, 11.0, 13.0, 12.0, 14.0, 16.0, 15.0, 17.0]
OBV_CLOSES = [10.0, 11.0, 11.0, 10.0, 12.0]
OBV_VOLUMES = [100.0, 200.0, 300.0, 400.0, 500.0]


def _pandas_ta():
    """Import pandas_ta lazily (heavy import; keeps collection fast)."""
    import pandas_ta

    return pandas_ta


def _valid_positions(series: pd.Series) -> list[float]:
    return [float(v) for v in series.dropna()]


class TestEma:
    def test_normal_hand_computed(self) -> None:
        # Seed idx2 = (10+11+12)/3 = 11; k = 0.5: idx3 = 12, idx4 = 13.
        result = ind.ema(EMA_PRICES, 3)
        assert result.iloc[:2].isna().all()
        assert result.iloc[2:].tolist() == pytest.approx([11.0, 12.0, 13.0])

    def test_insufficient_data_all_nan(self) -> None:
        result = ind.ema([10.0, 11.0], 3)
        assert result.isna().all()

    def test_invalid_period_rejected(self) -> None:
        with pytest.raises(ValueError, match="period must be >= 1"):
            ind.ema(EMA_PRICES, 0)

    def test_list_and_series_inputs_agree(self) -> None:
        assert ind.ema(EMA_PRICES, 3).equals(ind.ema(pd.Series(EMA_PRICES), 3))


class TestRsi:
    def test_normal_hand_computed(self) -> None:
        # Wilder(3): idx3 = 200/3, idx4 = 400/9, idx5 = 1700/27.
        result = ind.rsi(RSI_CLOSES, 3)
        assert result.iloc[:3].isna().all()
        assert result.iloc[3:].tolist() == pytest.approx(
            [66.666667, 44.444444, 62.962963], abs=1e-6
        )

    def test_monotonic_up_is_100(self) -> None:
        result = ind.rsi([10.0, 11.0, 12.0, 13.0, 14.0, 15.0], 3)
        assert result.iloc[3:].tolist() == pytest.approx([100.0, 100.0, 100.0])

    def test_flat_market_is_50(self) -> None:
        result = ind.rsi([10.0, 10.0, 10.0, 10.0, 10.0], 3)
        assert result.iloc[3:].tolist() == pytest.approx([50.0, 50.0])

    def test_insufficient_data_all_nan(self) -> None:
        assert ind.rsi([10.0, 11.0, 12.0], 3).isna().all()

    def test_invalid_period_rejected(self) -> None:
        with pytest.raises(ValueError, match="period must be >= 1"):
            ind.rsi(RSI_CLOSES, -1)


class TestAtr:
    def test_normal_hand_computed(self) -> None:
        # TRs = [1.5, 2, 2, 2]; seed = 5.5/3; next = (seed*2 + 2)/3.
        result = ind.atr(ATR_H, ATR_L, ATR_C, 3)
        assert result.iloc[:3].isna().all()
        assert result.iloc[3:].tolist() == pytest.approx([1.833333, 1.888889], abs=1e-6)

    def test_insufficient_data_all_nan(self) -> None:
        assert (
            ind.atr([10.0, 11.0, 12.0], [9.0, 9.5, 10.0], [9.5, 10.5, 11.0], 3)
            .isna()
            .all()
        )

    def test_length_mismatch_rejected(self) -> None:
        with pytest.raises(ValueError, match="share one length"):
            ind.atr([10.0, 11.0], [9.0, 9.5, 10.0], [9.5, 10.5], 1)


class TestAdx:
    def test_normal_hand_computed(self) -> None:
        # Exact fractions: +DM=[2,0,2,0,0,0.5], -DM=[0,1,0,1,1.5,0],
        # TR=[2.5,2,3,2,2.5,1.5]; DX=[60, 300/13, 1500/79, 300/185];
        # ADX = ((60 + 300/13 + 1500/79)/3)*2/3 + (300/185)/3 = 23.221488.
        assert ind.adx(ADX_H, ADX_L, ADX_C, 3) == pytest.approx(23.221488, abs=1e-6)

    def test_constant_range_zero_directional_movement(self) -> None:
        # An evenly rising channel is a PERFECT trend (+DM every bar,
        # ADX = 100 — covered by the hand case). Zero directional movement
        # needs an unchanged range: h_diff = 0 and l_diff = 0 every bar.
        highs = [10.0] * 7
        lows = [9.0] * 7
        closes = [9.5, 10.0, 9.5, 10.0, 9.5, 10.0, 9.5]
        assert ind.adx(highs, lows, closes, 3) == 0.0

    def test_rising_channel_is_perfect_trend(self) -> None:
        # +DM = 1 and -DM = 0 on every bar -> DI+ = 100 -> ADX = 100.
        highs = [10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0]
        lows = [9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
        closes = [9.5, 10.5, 11.5, 12.5, 13.5, 14.5, 15.5]
        assert ind.adx(highs, lows, closes, 3) == 100.0

    def test_insufficient_data_rejected(self) -> None:
        with pytest.raises(ValueError, match="adx needs >="):
            ind.adx(ADX_H[:6], ADX_L[:6], ADX_C[:6], 3)

    def test_degenerate_flat_input_rejected(self) -> None:
        # TR identically 0 -> no DI positions -> fail closed with ValueError.
        flat = [5.0] * 7
        with pytest.raises(ValueError, match="non-zero-TR"):
            ind.adx(flat, flat, flat, 3)

    def test_length_mismatch_rejected(self) -> None:
        with pytest.raises(ValueError, match="share one length"):
            ind.adx(ADX_H, ADX_L[:6], ADX_C, 3)


class TestMacd:
    def test_normal_hand_computed(self) -> None:
        # macd[4..7] = [5/6, 13/12, 59/72, 401/432]; signal(EMA-3) on the
        # defined tail = [197/216, (197/216 + 401/432)/2]; hist = macd-sig.
        macd, signal, hist = ind.macd(MACD_CLOSES, 3, 5, 3)
        assert macd.iloc[:4].isna().all()
        assert macd.iloc[4:].tolist() == pytest.approx(
            [0.833333, 1.083333, 0.819444, 0.928241], abs=1e-6
        )
        assert signal.iloc[:6].isna().all()
        assert signal.iloc[6:].tolist() == pytest.approx([0.912037, 0.920139], abs=1e-6)
        assert hist.iloc[:6].isna().all()
        assert hist.iloc[6:].tolist() == pytest.approx([-0.092593, 0.008102], abs=1e-6)

    def test_fast_not_below_slow_rejected(self) -> None:
        with pytest.raises(ValueError, match="fast_period"):
            ind.macd(MACD_CLOSES, 5, 5, 3)

    def test_invalid_period_rejected(self) -> None:
        with pytest.raises(ValueError, match="period must be >= 1"):
            ind.macd(MACD_CLOSES, 0, 5, 3)

    def test_histogram_identity(self) -> None:
        macd, signal, hist = ind.macd(MACD_CLOSES, 3, 5, 3)
        assert hist.equals(macd - signal)


class TestBollingerBands:
    def test_normal_hand_computed(self) -> None:
        # mid = [11.5, 12.5]; std(ddof=1) = sqrt(5/3) = 1.290994.
        upper, middle, lower = ind.bollinger_bands(EMA_PRICES, 4, 2.0)
        assert middle.iloc[:3].isna().all()
        assert middle.iloc[3:].tolist() == pytest.approx([11.5, 12.5], abs=1e-9)
        assert upper.iloc[3:].tolist() == pytest.approx(
            [14.081989, 15.081989], abs=1e-6
        )
        assert lower.iloc[3:].tolist() == pytest.approx([8.918011, 9.918011], abs=1e-6)

    def test_constant_window_collapses_to_basis(self) -> None:
        upper, middle, lower = ind.bollinger_bands([5.0, 5.0, 5.0, 5.0], 4, 2.0)
        assert upper.iloc[3] == pytest.approx(5.0)
        assert middle.iloc[3] == pytest.approx(5.0)
        assert lower.iloc[3] == pytest.approx(5.0)

    def test_invalid_window_rejected(self) -> None:
        with pytest.raises(ValueError, match="period must be >= 1"):
            ind.bollinger_bands(EMA_PRICES, 0, 2.0)

    def test_non_positive_num_std_rejected(self) -> None:
        with pytest.raises(ValueError, match="num_std must be > 0"):
            ind.bollinger_bands(EMA_PRICES, 4, 0.0)


class TestObv:
    def test_normal_hand_computed(self) -> None:
        # Up/flat/down/up closes: [0, +200, 0, -400, +500] cumulative.
        result = ind.obv(OBV_CLOSES, OBV_VOLUMES)
        assert result.tolist() == pytest.approx([0.0, 200.0, 200.0, -200.0, 300.0])

    def test_flat_closes_stay_at_zero(self) -> None:
        result = ind.obv([10.0, 10.0, 10.0], [100.0, 200.0, 300.0])
        assert result.tolist() == pytest.approx([0.0, 0.0, 0.0])

    def test_length_mismatch_rejected(self) -> None:
        with pytest.raises(ValueError, match="share one length"):
            ind.obv(OBV_CLOSES, OBV_VOLUMES[:4])


class TestClassifyVolumeTrend:
    def test_increasing(self) -> None:
        assert ind.classify_volume_trend(110.0, 100.0, 5.0) == "increasing"

    def test_decreasing(self) -> None:
        assert ind.classify_volume_trend(90.0, 100.0, 5.0) == "decreasing"

    def test_upper_boundary_is_flat(self) -> None:
        # Exactly +5% is NOT strictly above the band (legacy >= 5 semantics).
        assert ind.classify_volume_trend(105.0, 100.0, 5.0) == "flat"

    def test_lower_boundary_is_flat(self) -> None:
        assert ind.classify_volume_trend(95.0, 100.0, 5.0) == "flat"

    def test_zero_ma_is_flat(self) -> None:
        assert ind.classify_volume_trend(500.0, 0.0, 5.0) == "flat"

    def test_custom_band(self) -> None:
        assert ind.classify_volume_trend(103.0, 100.0, 2.5) == "increasing"
        assert ind.classify_volume_trend(101.0, 100.0, 2.5) == "flat"


class TestDeterminism:
    """C6: identical inputs must yield bit-identical outputs."""

    def test_repeat_calls_are_identical(self) -> None:
        rng = np.random.default_rng(7)
        n = 120
        close = pd.Series(100 + np.cumsum(rng.normal(0, 0.5, n)))
        high = close + pd.Series(abs(rng.normal(0, 0.3, n)))
        low = close - pd.Series(abs(rng.normal(0, 0.3, n)))
        volume = pd.Series(rng.uniform(1e5, 1e6, n))
        for period in (9, 14):
            assert ind.ema(close, period).equals(ind.ema(close, period))
            assert ind.rsi(close, period).equals(ind.rsi(close, period))
            assert ind.atr(high, low, close, period).equals(
                ind.atr(high, low, close, period)
            )
            assert ind.adx(high, low, close, period) == ind.adx(
                high, low, close, period
            )
        m1 = ind.macd(close, 12, 26, 9)
        m2 = ind.macd(close, 12, 26, 9)
        assert all(a.equals(b) for a, b in zip(m1, m2, strict=True))
        assert ind.obv(close, volume).equals(ind.obv(close, volume))


class TestStructuralPurity:
    """Rule C1: core/strategy must contain no I/O tokens at all.

    Forbidden substrings are assembled by concatenation so this file does
    not itself trip the raw grep evidence run in the session report.
    """

    def test_no_io_tokens_in_strategy_package(self) -> None:
        from pathlib import Path

        package_dir = Path(ind.__file__).resolve().parent  # core/strategy/
        forbidden = [
            "re" + "quests",
            "ht" + "tpx",
            "sup" + "abase",
            "op" + "en(",
            "dat" + "etime.now",
        ]
        offenders: list[str] = []
        for path in sorted(package_dir.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            for token in forbidden:
                if token in text:
                    offenders.append(f"{path.name}:{token}")
        assert offenders == []


class TestPandasTaEquivalence:
    """Pin the module to pandas_ta semantics (the library the legacy path
    consumed) on a long series where seed conventions have converged.

    Documented convention differences (SESSION-P0-2 §4.2): MACD uses the
    SMA-seeded project EMA vs pandas_ta's ewm seed (converges; histogram
    signs identical), OBV anchors at 0 vs pandas_ta's first volume
    (constant offset), and ADX follows classic Wilder mean-seeding which
    only differs from pandas_ta during short-series warm-up.
    """

    @staticmethod
    def _market() -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
        rng = np.random.default_rng(42)
        n = 300
        close = pd.Series(100 + np.cumsum(rng.normal(0, 0.5, n)))
        high = close + pd.Series(abs(rng.normal(0, 0.3, n)))
        low = close - pd.Series(abs(rng.normal(0, 0.3, n)))
        volume = pd.Series(rng.uniform(1e5, 1e6, n))
        return close, high, low, volume

    def test_rsi_matches(self) -> None:
        close, _, _, _ = self._market()
        ref = _pandas_ta().rsi(close, length=14)
        assert float((ind.rsi(close, 14) - ref).abs().max()) < 1e-10

    def test_atr_matches(self) -> None:
        close, high, low, _ = self._market()
        ref = _pandas_ta().atr(high, low, close, length=14)
        assert float((ind.atr(high, low, close, 14) - ref).abs().max()) < 1e-12

    def test_adx_matches(self) -> None:
        close, high, low, _ = self._market()
        ref = float(_pandas_ta().adx(high, low, close, length=14).iloc[-1, 0])
        assert abs(ind.adx(high, low, close, 14) - ref) < 1e-6

    def test_bollinger_middle_matches(self) -> None:
        close, _, _, _ = self._market()
        num_std = 2.0
        # pandas_ta annotates ``std`` as DictLike; pass via **kwargs to
        # bridge its loose annotation with pyright.
        args: dict[str, Any] = {"length": 20, "std": num_std, "ddof": 1}
        ref = _pandas_ta().bbands(close, **args)
        _, middle, _ = ind.bollinger_bands(close, 20, num_std)
        assert float((middle - ref.iloc[:, 1]).abs().max()) < 1e-10

    def test_macd_histogram_signs_and_tail_match(self) -> None:
        close, _, _, _ = self._market()
        ref = _pandas_ta().macd(close, 12, 26, 9)
        macd, _, hist = ind.macd(close, 12, 26, 9)
        signs = np.sign(hist.fillna(0))
        ref_signs = np.sign(ref.iloc[:, 1].fillna(0))
        assert int((signs != ref_signs).sum()) == 0
        tail_diff = (macd.iloc[-100:] - ref.iloc[-100:, 0]).abs().max()
        assert float(tail_diff) < 1e-9

    def test_obv_constant_offset_documented(self) -> None:
        close, _, _, volume = self._market()
        ref = _pandas_ta().obv(close, volume)
        offset = -float(volume.iloc[0])
        assert float((ind.obv(close, volume) - (ref + offset)).abs().max()) < 1e-6
