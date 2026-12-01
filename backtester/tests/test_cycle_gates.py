"""P1-5-R3 charter §5-§12 — frozen gate numbers, selection, bootstrap, manifest.

Every literal asserted here quotes the owner-signed charter
(docs/agent-reports/CHARTER-P1-5-R3-repair-cycle.md). Changing a number here
without a new signed charter is a freeze violation.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from core.config.params import load_params, params_fingerprint

from backtester.cycle_gates import (
    ATTEMPTS_AT_FREEZE,
    IS_DSR_MIN,
    IS_MIN_TRADES,
    IS_MONTHLY_TRADES_MIN,
    IS_PF_MIN,
    IS_WINDOW_MONTHS,
    MAX_HYPOTHESES,
    OOS_BOOTSTRAP_CONFIDENCE,
    OOS_BOOTSTRAP_RESAMPLES,
    OOS_BOOTSTRAP_SEED,
    OOS_INFINITE_RESAMPLE_MAX_FRACTION,
    OOS_MIN_TRADES,
    OOS_PF_MIN,
    OOS_STRESS_MULTIPLIER,
    OOS_STRESS_PF_MIN,
    SUBMISSIONS_CLOSE_DAY,
    TIMELINE_DAYS,
    BootstrapPF,
    Candidate,
    bootstrap_pf_lower_bound,
    freeze_manifest,
    is_gate,
    oos_gate,
    scale_costs_for_stress,
    select_single_candidate,
    sha256_file,
)

REPO_PARAMS = Path(__file__).resolve().parents[2] / "params.yaml"


class TestFrozenNumbers:
    def test_attempt_and_timeline_caps(self) -> None:
        assert MAX_HYPOTHESES == 6
        assert ATTEMPTS_AT_FREEZE == 4
        assert TIMELINE_DAYS == 14
        assert SUBMISSIONS_CLOSE_DAY == 12

    def test_is_gate_numbers(self) -> None:
        assert IS_PF_MIN == 1.3
        assert IS_DSR_MIN == 0.95
        assert IS_MONTHLY_TRADES_MIN == 4.3
        assert IS_WINDOW_MONTHS == 42
        assert IS_MIN_TRADES == math.ceil(4.3 * 42) == 181

    def test_oos_gate_numbers(self) -> None:
        assert OOS_PF_MIN == 1.3
        assert OOS_MIN_TRADES == 30
        assert OOS_BOOTSTRAP_CONFIDENCE == 0.90
        assert OOS_BOOTSTRAP_RESAMPLES == 10_000
        assert OOS_BOOTSTRAP_SEED == 20250701
        assert OOS_INFINITE_RESAMPLE_MAX_FRACTION == 0.05
        assert OOS_STRESS_MULTIPLIER == 1.5
        assert OOS_STRESS_PF_MIN == 1.0


class TestIsGate:
    def test_full_pass(self) -> None:
        report = is_gate(pf=1.4, dsr=0.96, trades=200)
        assert report.stage == "is"
        assert report.passed
        assert len(report.checks) == 3

    def test_boundaries_are_inclusive(self) -> None:
        assert is_gate(pf=1.3, dsr=0.95, trades=181).passed

    def test_each_rule_fails_in_isolation(self) -> None:
        assert not is_gate(pf=1.29, dsr=0.96, trades=200).passed
        assert not is_gate(pf=1.4, dsr=0.94, trades=200).passed
        assert not is_gate(pf=1.4, dsr=0.96, trades=180).passed

    def test_undefined_pf_fails_closed(self) -> None:
        assert not is_gate(pf=None, dsr=0.96, trades=200).passed

    def test_infinite_pf_passes(self) -> None:
        assert is_gate(pf=math.inf, dsr=0.96, trades=200).passed

    def test_nan_dsr_fails_closed(self) -> None:
        assert not is_gate(pf=1.5, dsr=math.nan, trades=200).passed


class TestSingleCandidateSelection:
    def test_empty_gives_none(self) -> None:
        assert select_single_candidate([]) is None

    def test_picks_highest_dsr(self) -> None:
        low = Candidate("EXP-A", 0.96, 200, -0.3)
        high = Candidate("EXP-B", 0.99, 400, -0.2)
        assert select_single_candidate([low, high]) is high

    def test_dsr_tie_goes_to_fewer_trades(self) -> None:
        many = Candidate("EXP-A", 0.97, 400, -0.2)
        few = Candidate("EXP-B", 0.97, 200, -0.3)
        assert select_single_candidate([many, few]) is few

    def test_full_tie_goes_to_smaller_drawdown(self) -> None:
        deep = Candidate("EXP-A", 0.97, 200, -0.44)
        shallow = Candidate("EXP-B", 0.97, 200, -0.30)
        assert select_single_candidate([deep, shallow]) is shallow

    def test_non_finite_dsr_is_ineligible(self) -> None:
        bad = Candidate("EXP-A", math.nan, 200, -0.1)
        good = Candidate("EXP-B", 0.96, 300, -0.4)
        assert select_single_candidate([bad, good]) is good
        assert select_single_candidate([bad]) is None


class TestBootstrap:
    def test_deterministic_for_fixed_seed(self) -> None:
        pnls = [1.5] * 70 + [-1.0] * 30
        first = bootstrap_pf_lower_bound(pnls)
        second = bootstrap_pf_lower_bound(pnls)
        assert first == second
        assert first.resamples == OOS_BOOTSTRAP_RESAMPLES

    def test_strong_sample_lower_bound_above_one(self) -> None:
        result = bootstrap_pf_lower_bound([1.5] * 70 + [-1.0] * 30)
        assert result.lower_bound == pytest.approx(2.6666666666666665)
        assert result.infinite_resample_fraction == 0.0

    def test_losing_sample_lower_bound_below_one(self) -> None:
        result = bootstrap_pf_lower_bound([1.0] * 30 + [-1.5] * 70)
        assert result.lower_bound == pytest.approx(0.21052631578947367)
        assert result.lower_bound < 1.0

    def test_thin_losing_side_fails_closed(self) -> None:
        result = bootstrap_pf_lower_bound([1.0] * 100 + [-1e-9])
        assert math.isnan(result.lower_bound)
        assert result.infinite_resample_fraction > OOS_INFINITE_RESAMPLE_MAX_FRACTION

    def test_all_negative_series_gives_zero_bound(self) -> None:
        result = bootstrap_pf_lower_bound([-1.0, -2.0, -0.5, -1.5])
        assert result.lower_bound == 0.0

    def test_non_finite_pnl_raises(self) -> None:
        with pytest.raises(ValueError, match="non-finite"):
            bootstrap_pf_lower_bound([1.0, math.inf])

    def test_degenerate_size_is_nan(self) -> None:
        result = bootstrap_pf_lower_bound([1.0])
        assert math.isnan(result.lower_bound)
        assert result.infinite_resample_fraction == 1.0


class TestCostStressScaling:
    def test_scales_the_five_rate_constants_only(self) -> None:
        params = load_params(REPO_PARAMS)
        stressed = scale_costs_for_stress(params)
        assert stressed.costs.sell_fees.sec_fee_per_million == pytest.approx(41.70)
        assert stressed.costs.sell_fees.taf_per_share == pytest.approx(0.015)
        assert stressed.costs.sell_fees.taf_max_per_order == pytest.approx(8.925)
        assert stressed.costs.slippage.base_spread_bps == pytest.approx(4.5)
        assert stressed.costs.slippage.k_size_impact == pytest.approx(0.15)
        assert stressed.costs.slippage.adv_min_shares == 10_000_000

    def test_multiplier_one_reproduces_the_fingerprint(self) -> None:
        params = load_params(REPO_PARAMS)
        same = scale_costs_for_stress(params, 1.0)
        assert params_fingerprint(same) == params_fingerprint(params)

    def test_all_other_blocks_are_untouched(self) -> None:
        params = load_params(REPO_PARAMS)
        stressed = scale_costs_for_stress(params)
        assert stressed.risk == params.risk
        assert stressed.strategy == params.strategy
        assert stressed.meta == params.meta

    def test_downscaling_is_banned(self) -> None:
        params = load_params(REPO_PARAMS)
        with pytest.raises(ValueError, match=r">= 1\.0"):
            scale_costs_for_stress(params, 0.9)


class TestOosGate:
    PASSING_BOOTSTRAP = BootstrapPF(1.2, 0.0, 10_000)

    def test_full_pass(self) -> None:
        report = oos_gate(
            pf=1.5, trades=60, bootstrap=self.PASSING_BOOTSTRAP, stress_pf=1.05
        )
        assert report.stage == "oos"
        assert report.passed
        assert len(report.checks) == 4

    def test_each_rule_fails_in_isolation(self) -> None:
        assert not oos_gate(
            pf=1.29, trades=60, bootstrap=self.PASSING_BOOTSTRAP, stress_pf=1.05
        ).passed
        assert not oos_gate(
            pf=1.5, trades=29, bootstrap=self.PASSING_BOOTSTRAP, stress_pf=1.05
        ).passed
        assert not oos_gate(
            pf=1.5, trades=60, bootstrap=self.PASSING_BOOTSTRAP, stress_pf=0.99
        ).passed

    def test_bootstrap_bound_must_be_strictly_above_one(self) -> None:
        exactly_one = BootstrapPF(1.0, 0.0, 10_000)
        assert not oos_gate(
            pf=1.5, trades=60, bootstrap=exactly_one, stress_pf=1.05
        ).passed

    def test_nan_bootstrap_bound_fails_with_fail_closed_detail(self) -> None:
        thin = BootstrapPF(math.nan, 0.9, 10_000)
        report = oos_gate(pf=1.5, trades=60, bootstrap=thin, stress_pf=1.05)
        assert not report.passed
        bootstrap_check = report.checks[2]
        assert "fail-closed" in bootstrap_check.detail

    def test_stress_floor_is_inclusive(self) -> None:
        assert oos_gate(
            pf=1.5, trades=60, bootstrap=self.PASSING_BOOTSTRAP, stress_pf=1.0
        ).passed


class TestFreezeManifest:
    def test_sha256_file_reference_hash(self, tmp_path: Path) -> None:
        path = tmp_path / "abc.bin"
        path.write_bytes(b"abc")
        assert sha256_file(path) == (
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        )

    def test_manifest_hashes_sorted_oos_partitions(self, tmp_path: Path) -> None:
        for symbol in ("KO", "AAPL"):
            for year in (2025, 2026):
                part = (
                    tmp_path
                    / "data"
                    / "cache"
                    / "bars"
                    / "5m"
                    / symbol
                    / f"{year}.parquet"
                )
                part.parent.mkdir(parents=True, exist_ok=True)
                part.write_bytes(f"{symbol}{year}".encode())
        record = freeze_manifest(
            tmp_path, symbols=["KO", "AAPL"], params_fingerprint_value="f" * 64
        )
        assert record["params_fingerprint"] == "f" * 64
        assert record["code_commit_sha"] is None
        data_files = record["data_files"]
        assert list(data_files) == [  # type: ignore[arg-type]
            "5m/AAPL/2025.parquet",
            "5m/AAPL/2026.parquet",
            "5m/KO/2025.parquet",
            "5m/KO/2026.parquet",
        ]

    def test_missing_partition_is_refused(self, tmp_path: Path) -> None:
        part = tmp_path / "data" / "cache" / "bars" / "5m" / "AAPL" / "2025.parquet"
        part.parent.mkdir(parents=True)
        part.write_bytes(b"x")
        with pytest.raises(FileNotFoundError, match="incomplete"):
            freeze_manifest(
                tmp_path, symbols=["AAPL"], params_fingerprint_value="f" * 64
            )
