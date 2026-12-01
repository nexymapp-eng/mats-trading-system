"""P1-4 manual verification — the seven §6.2 metrics bit-exact (criterion 1).

Every expected value below is a LITERAL from the independent worksheet
``docs/agent-artifacts/P1-4/worksheet.txt`` (R4/H2, MEM-057: the
worksheet ran the live-free arithmetic first — statistics cross-check
mean=0.006 stdev=0.012942179105544785 — and the tests below assert the
module reproduces those literals; no expected value is computed by
calling the code under test, the audited §4.5 unfairness defect).

Series (fixed, synthetic):
- returns A = [0.01, -0.005, 0.02, -0.01, 0.015], ppy = 252
- pnls B = [100.0, -50.0, 200.0, -150.0, 50.0]
- equity C = [1000.0, 1100.0, 1050.0, 1200.0, 1150.0]
"""

from __future__ import annotations

import math

import pytest

from backtester.metrics import (
    cagr,
    expectancy,
    hit_rate,
    max_drawdown,
    profit_factor,
    sharpe_ratio,
    sortino_ratio,
)

_RETURNS_A = [0.01, -0.005, 0.02, -0.01, 0.015]
_PPY = 252
_PNLS_B = [100.0, -50.0, 200.0, -150.0, 50.0]
_EQUITY_C = [1000.0, 1100.0, 1050.0, 1200.0, 1150.0]


class TestSharpeManual:
    def test_sharpe_matches_worksheet_literal(self) -> None:
        assert sharpe_ratio(_RETURNS_A, _PPY) == pytest.approx(
            7.359428920089572, abs=1e-12
        )

    def test_sharpe_empty_returns_none(self) -> None:
        assert sharpe_ratio([], _PPY) is None

    def test_sharpe_single_observation_returns_none(self) -> None:
        assert sharpe_ratio([0.01], _PPY) is None

    def test_sharpe_flat_series_returns_none(self) -> None:
        assert sharpe_ratio([0.01, 0.01, 0.01], _PPY) is None

    def test_sharpe_rejects_non_positive_periods(self) -> None:
        with pytest.raises(ValueError, match="periods_per_year"):
            sharpe_ratio(_RETURNS_A, 0.0)


class TestSortinoManual:
    def test_sortino_matches_worksheet_literal(self) -> None:
        assert sortino_ratio(_RETURNS_A, _PPY) == pytest.approx(
            19.04940943966505, abs=1e-12
        )

    def test_sortino_empty_returns_none(self) -> None:
        assert sortino_ratio([], _PPY) is None

    def test_sortino_all_gains_returns_none(self) -> None:
        assert sortino_ratio([0.01, 0.02, 0.015], _PPY) is None


class TestProfitFactorManual:
    def test_profit_factor_matches_worksheet_literal(self) -> None:
        assert profit_factor(_PNLS_B) == pytest.approx(1.75, abs=1e-12)

    def test_profit_factor_empty_returns_none(self) -> None:
        assert profit_factor([]) is None

    def test_profit_factor_all_wins_is_inf(self) -> None:
        assert profit_factor([10.0, 20.0]) == math.inf

    def test_profit_factor_all_losses_is_zero(self) -> None:
        assert profit_factor([-10.0, -20.0]) == pytest.approx(0.0, abs=1e-12)

    def test_profit_factor_all_flat_returns_none(self) -> None:
        assert profit_factor([0.0, 0.0]) is None


class TestMaxDrawdownManual:
    def test_max_drawdown_matches_worksheet_literal(self) -> None:
        assert max_drawdown(_EQUITY_C) == pytest.approx(
            -0.045454545454545414, abs=1e-12
        )

    def test_max_drawdown_rising_curve_is_zero(self) -> None:
        assert max_drawdown([1000.0, 1100.0, 1200.0]) == pytest.approx(0.0, abs=1e-12)

    def test_max_drawdown_empty_returns_none(self) -> None:
        assert max_drawdown([]) is None

    def test_max_drawdown_rejects_non_positive_equity(self) -> None:
        with pytest.raises(ValueError, match="equity"):
            max_drawdown([1000.0, 0.0])


class TestCagrManual:
    def test_cagr_matches_worksheet_literal(self) -> None:
        assert cagr([1000.0, 1200.0], 2.0) == pytest.approx(
            0.09544511501033215, abs=1e-12
        )

    def test_cagr_empty_returns_none(self) -> None:
        assert cagr([], 2.0) is None

    def test_cagr_non_positive_years_returns_none(self) -> None:
        assert cagr([1000.0, 1200.0], 0.0) is None


class TestHitRateExpectancyManual:
    def test_hit_rate_matches_worksheet_literal(self) -> None:
        assert hit_rate(_PNLS_B) == pytest.approx(0.6, abs=1e-12)

    def test_hit_rate_empty_returns_none(self) -> None:
        assert hit_rate([]) is None

    def test_expectancy_matches_worksheet_literal(self) -> None:
        assert expectancy(_PNLS_B) == pytest.approx(30.0, abs=1e-12)

    def test_expectancy_empty_returns_none(self) -> None:
        assert expectancy([]) is None


class TestMetricsRejectNonFinite:
    def test_metrics_reject_non_finite_inputs(self) -> None:
        with pytest.raises(ValueError, match="finite"):
            sharpe_ratio([0.01, math.inf], _PPY)
        with pytest.raises(ValueError, match="finite"):
            profit_factor([10.0, math.nan])
        with pytest.raises(ValueError, match="finite"):
            max_drawdown([1000.0, math.nan])
        with pytest.raises(ValueError, match="finite"):
            expectancy([math.inf])
