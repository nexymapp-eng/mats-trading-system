"""P1-5-R3 charter §6 — Deflated Sharpe Ratio machinery tests.

Goldens were computed once from the frozen formulas (independent hand-checks
for SR0(N=2)=0.51976) and are pinned as literals; invariant tests guard
monotonicity and the fail-closed edges the charter declares.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from backtester.dsr import (
    EULER_MASCHERONI,
    deflated_sharpe_ratio,
    expected_max_sharpe,
    sharpe_ratio,
    trade_unit_sharpe,
)

FIXED_RETURNS = [0.1, -0.2, 0.3, -0.15, 0.25, 0.05, -0.1, 0.2, -0.05, 0.4, -0.3, 0.15]
FIXED_TRIALS = [0.0, 0.5]
FIXED_SR = 0.24978175465067495
FIXED_DSR_N4 = 0.48272173899071974


class TestSharpeRatio:
    def test_basic_hand_computed_value(self) -> None:
        # mean 0.15, sample sd 0.1/sqrt(2) -> 1.5*sqrt(2)
        assert sharpe_ratio([0.1, 0.2]) == pytest.approx(1.5 * math.sqrt(2.0))

    def test_frozen_series_golden(self) -> None:
        assert sharpe_ratio(FIXED_RETURNS) == pytest.approx(FIXED_SR, abs=1e-12)

    def test_zero_variance_is_nan_not_zero(self) -> None:
        assert math.isnan(sharpe_ratio([0.05, 0.05, 0.05]))

    def test_fewer_than_two_observations_is_a_caller_bug(self) -> None:
        with pytest.raises(ValueError, match="two observations"):
            sharpe_ratio([0.1])


class TestExpectedMaxSharpe:
    def test_euler_mascheroni_literal(self) -> None:
        assert EULER_MASCHERONI == 0.5772156649015329

    def test_single_trial_has_no_selection_benchmark(self) -> None:
        assert expected_max_sharpe(1.0, 1) == 0.0

    def test_zero_dispersion_gives_zero_benchmark(self) -> None:
        assert expected_max_sharpe(0.0, 6) == 0.0

    def test_n2_unit_variance_hand_checked_golden(self) -> None:
        # sqrt(V)*gamma*Z^-1(1-1/(2e)) = 0.57721566...*0.90037... = 0.5197553...
        assert expected_max_sharpe(1.0, 2) == pytest.approx(0.5197553442805939)

    def test_increases_with_trials_and_dispersion(self) -> None:
        assert expected_max_sharpe(1.0, 10) > expected_max_sharpe(1.0, 2)
        assert expected_max_sharpe(4.0, 6) > expected_max_sharpe(1.0, 6)

    def test_invalid_inputs_raise(self) -> None:
        with pytest.raises(ValueError, match="n_trials"):
            expected_max_sharpe(1.0, 0)
        with pytest.raises(ValueError, match="var_trials"):
            expected_max_sharpe(-0.1, 4)


class TestTradeUnitSharpe:
    def test_exp002_reference_conversion(self) -> None:
        # EXP-003 annualized Sharpe -6.7896 over 3.4962 years / 4410 trades.
        assert trade_unit_sharpe(-6.7896, 3.4962, 4410) == pytest.approx(
            -0.1911714475622255, abs=1e-12
        )

    def test_invalid_inputs_raise(self) -> None:
        with pytest.raises(ValueError, match="years"):
            trade_unit_sharpe(1.0, 0.0, 100)
        with pytest.raises(ValueError, match="trades"):
            trade_unit_sharpe(1.0, 1.0, 1)


class TestDeflatedSharpeRatio:
    def test_frozen_series_golden_at_n4(self) -> None:
        assert deflated_sharpe_ratio(FIXED_RETURNS, FIXED_TRIALS, 4) == pytest.approx(
            FIXED_DSR_N4, abs=1e-12
        )

    def test_multiplicity_monotonically_penalizes(self) -> None:
        d2 = deflated_sharpe_ratio(FIXED_RETURNS, FIXED_TRIALS, 2)
        d4 = deflated_sharpe_ratio(FIXED_RETURNS, FIXED_TRIALS, 4)
        d8 = deflated_sharpe_ratio(FIXED_RETURNS, FIXED_TRIALS, 8)
        assert d2 > d4 > d8

    def test_strong_positive_sample_saturates(self) -> None:
        rng = np.random.default_rng(42)
        strong = rng.normal(0.05, 0.1, 240)
        assert deflated_sharpe_ratio(strong, [0.0, 0.3], 2) > 0.99

    def test_negative_mirror_collapses_to_zero(self) -> None:
        rng = np.random.default_rng(42)
        negative = rng.normal(0.05, 0.1, 240) - 0.10
        assert deflated_sharpe_ratio(negative, [0.0, 0.3], 2) < 1e-6

    def test_n_smaller_than_recorded_trials_is_refused(self) -> None:
        with pytest.raises(ValueError, match="n_trials"):
            deflated_sharpe_ratio(FIXED_RETURNS, [0.0, 0.1, 0.2], 2)

    def test_fewer_than_two_trials_is_nan_fail_closed(self) -> None:
        assert math.isnan(deflated_sharpe_ratio(FIXED_RETURNS, [0.1], 4))

    def test_zero_variance_returns_is_nan(self) -> None:
        assert math.isnan(deflated_sharpe_ratio([0.1, 0.1, 0.1], FIXED_TRIALS, 4))

    def test_non_finite_returns_raise(self) -> None:
        with pytest.raises(ValueError, match="non-finite"):
            deflated_sharpe_ratio([0.1, math.nan, 0.2], FIXED_TRIALS, 4)
