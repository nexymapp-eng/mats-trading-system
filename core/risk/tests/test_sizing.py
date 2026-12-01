"""Unit tests for core/risk/sizing.py (P0-5 acceptance criteria).

The hand-computation worksheet (13 cases) uses the exact params.yaml values
(fraction 0.02, buffer 50 bps, k 3.0, ATR multiplier 1.2, price floor 0.4%,
notional cap 0.40, min notional 50) with hand-verified decimal math pasted
in SESSION-P0-5 §5; the parametrized test pins the function output bit-exact
against those cases (including the binary-exact quality-floor boundary case
4b and the exact-equality worst-case-loss case 11).

The FIX-C2 property test (worst-case stop loss <= risk_cash) runs 600
seeded cases — the §4.4 chain may never size a position whose worst-case
loss exceeds the risk budget, and the notional ceiling may never enlarge a
position (shrink-only, FIX-A4). The asserted absolute tolerance of 1e-9 is
pure float-representation headroom (the 0.001 quantity grid dwarfs it); the
pre-verified run never approaches it (max overage was negative).
"""

from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING, Any

import pytest
import yaml
from core.config.params import DEFAULT_PARAMS_PATH, ParamsError, load_params
from core.risk import sizing as sz

if TYPE_CHECKING:
    from pathlib import Path

REPO_PARAMS = DEFAULT_PARAMS_PATH

# params.yaml (risk.risk_per_trade / risk.sizing / risk.position) — governing values.
PARAMS_CONFIG = sz.SizingConfig(
    fraction=0.02,
    worst_case_buffer_bps=50,
    min_stop_to_spread_k=3.0,
    atr_stop_multiplier=1.2,
    min_stop_pct_of_price=0.004,
    max_notional_pct_of_equity=0.40,
    min_notional=50.0,
)


def _write_params(tmp_path: Path, overrides: dict[str, Any]) -> Path:
    """Write a mutated copy of the repo params.yaml into tmp_path."""
    raw: dict[str, Any] = yaml.safe_load(REPO_PARAMS.read_text(encoding="utf-8"))
    for dotted, value in overrides.items():
        target: dict[str, Any] = raw
        parts = dotted.split(".")
        for part in parts[:-1]:
            target = target[part]
        target[parts[-1]] = value
    path = tmp_path / "params.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return path


class TestHandComputedWorksheet:
    """13 hand-verified cases — function output must match bit-exact.

    Decimal math for every row is pasted in SESSION-P0-5 §5. Cases 1/3/9/10
    are cap-bound (realistic at the $1,000 reference equity), 2/7/8 are
    risk-budget-bound, 11 pins worst-case loss EXACTLY equal to risk_cash,
    12 pins notional EXACTLY equal to min_notional.
    """

    @pytest.mark.parametrize(
        ("equity", "price", "atr14", "spread", "expected"),
        [
            # case 1: cap-bound — 20/1.7=11.76 but 400/100=4.0 wins; 4x1.70=6.80
            (
                1000.0,
                100.0,
                1.0,
                0.02,
                {
                    "risk_cash": 20.0,
                    "stop_dist": 1.2,
                    "worst_case_dist": 1.7,
                    "qty_final": 4.0,
                    "notional": 400.0,
                    "worst_case_loss": 6.8,
                },
            ),
            # case 2: risk-budget-bound — 20/6.5=3.0769 floor->3.076; x6.5=19.994
            (
                1000.0,
                100.0,
                5.0,
                0.05,
                {
                    "risk_cash": 20.0,
                    "stop_dist": 6.0,
                    "worst_case_dist": 6.5,
                    "qty_final": 3.076,
                    "notional": 307.6,
                    "worst_case_loss": 19.994,
                },
            ),
            # case 3: price-floor stop with zero ATR — 8.0 cap; 8x0.45=3.60
            (
                1000.0,
                50.0,
                0.0,
                0.01,
                {
                    "risk_cash": 20.0,
                    "stop_dist": 0.2,
                    "worst_case_dist": 0.45,
                    "qty_final": 8.0,
                    "notional": 400.0,
                    "worst_case_loss": 3.6,
                },
            ),
            # case 4: MATHematically exact tie (stop 1.2 == 3x0.40) REJECTED:
            # float gives 3.0*0.4 = 1.2000000000000002 > 1.2 — the fail-closed
            # side of a one-ulp tie (documented SESSION-P0-5 §6).
            (
                1000.0,
                200.0,
                1.0,
                0.4,
                {
                    "accepted": False,
                    "reason": sz.REJECT_STOP_DIST_BELOW_QUALITY_FLOOR,
                    "risk_cash": 20.0,
                    "stop_dist": 1.2,
                    "worst_case_dist": 2.2,
                    "qty_risk_budget": 16.666666666666668,
                },
            ),
            # case 4b: binary-exact equality (0.375 == 3x0.125) ACCEPTED —
            # proves the floor passes true equality; 4.266x0.84375=3.5994375
            (
                1000.0,
                93.75,
                0.0,
                0.125,
                {
                    "risk_cash": 20.0,
                    "stop_dist": 0.375,
                    "worst_case_dist": 0.84375,
                    "qty_final": 4.266,
                    "notional": 399.9375,
                    "worst_case_loss": 3.5994375,
                },
            ),
            # case 5: clean quality-floor reject — 0.40 < 3x0.20=0.60
            (
                1000.0,
                100.0,
                0.0,
                0.2,
                {
                    "accepted": False,
                    "reason": sz.REJECT_STOP_DIST_BELOW_QUALITY_FLOOR,
                    "risk_cash": 20.0,
                    "stop_dist": 0.4,
                    "worst_case_dist": 0.9,
                    "qty_risk_budget": 50.0,
                },
            ),
            # case 6: min-notional reject — capped 0.4 share x $100 = $40 < $50
            (
                100.0,
                100.0,
                0.0,
                0.01,
                {
                    "accepted": False,
                    "reason": sz.REJECT_NOTIONAL_BELOW_MIN,
                    "risk_cash": 2.0,
                    "stop_dist": 0.4,
                    "worst_case_dist": 0.9,
                    "qty_worst_case": 2.2222222222222223,
                    "qty_capped": 0.4,
                },
            ),
            # case 7: risk-budget-bound — 12.307x3.25=39.99775 <= 40
            (
                2000.0,
                50.0,
                2.5,
                0.02,
                {
                    "risk_cash": 40.0,
                    "stop_dist": 3.0,
                    "worst_case_dist": 3.25,
                    "qty_final": 12.307,
                    "notional": 615.35,
                    "worst_case_loss": 39.99775,
                },
            ),
            # case 8: floor rounding — 20/7.805=2.56246 floored to 2.562
            (
                1000.0,
                97.0,
                6.1,
                0.02,
                {
                    "risk_cash": 20.0,
                    "stop_dist": 7.319999999999999,
                    "worst_case_dist": 7.805,
                    "qty_final": 2.562,
                    "notional": 248.51399999999998,
                    "worst_case_loss": 19.996409999999997,
                },
            ),
            # case 9: zero spread — quality floor trivially passes; 2.0x5.80=11.60
            (
                1000.0,
                200.0,
                4.0,
                0.0,
                {
                    "risk_cash": 20.0,
                    "stop_dist": 4.8,
                    "worst_case_dist": 5.8,
                    "qty_final": 2.0,
                    "notional": 400.0,
                    "worst_case_loss": 11.6,
                },
            ),
            # case 10: larger equity — 800/100=8.0 cap; 8x1.70=13.60
            (
                2000.0,
                100.0,
                1.0,
                0.02,
                {
                    "risk_cash": 40.0,
                    "stop_dist": 1.2,
                    "worst_case_dist": 1.7,
                    "qty_final": 8.0,
                    "notional": 800.0,
                    "worst_case_loss": 13.6,
                },
            ),
            # case 11: EXACT equality — 20/2.5=8.0; 8x2.50=20.00 == risk_cash
            (
                1000.0,
                20.0,
                2.0,
                0.01,
                {
                    "risk_cash": 20.0,
                    "stop_dist": 2.4,
                    "worst_case_dist": 2.5,
                    "qty_final": 8.0,
                    "notional": 160.0,
                    "worst_case_loss": 20.0,
                },
            ),
            # case 12: notional EXACTLY min_notional (0.5x100=50.00) ACCEPTED
            (
                125.0,
                100.0,
                0.0,
                0.01,
                {
                    "risk_cash": 2.5,
                    "stop_dist": 0.4,
                    "worst_case_dist": 0.9,
                    "qty_final": 0.5,
                    "notional": 50.0,
                    "worst_case_loss": 0.45,
                },
            ),
        ],
    )
    def test_worksheet_case(
        self,
        equity: float,
        price: float,
        atr14: float,
        spread: float,
        expected: dict[str, Any],
    ) -> None:
        decision = sz.compute_position_size(equity, price, atr14, spread, PARAMS_CONFIG)
        if expected.get("accepted") is False:
            assert decision.accepted is False
            assert decision.reason == expected["reason"]
            assert decision.qty_final == 0.0
            assert decision.notional == 0.0
            assert decision.worst_case_loss == 0.0
        else:
            assert decision.accepted is True
            assert decision.reason == ""
        for field in (
            "risk_cash",
            "stop_dist",
            "worst_case_dist",
            "qty_risk_budget",
            "qty_worst_case",
            "qty_capped",
            "qty_final",
            "notional",
            "worst_case_loss",
        ):
            if field in expected:
                assert getattr(decision, field) == expected[field], field

    def test_accepted_intermediates_are_traced(self) -> None:
        """§4.4 chain traced by HAND-DERIVED intermediates (P0-16-F1).

        The previous version asserted two float literals copied from a run
        of this very function (``16.666666666666668``, ``11.764705882352942``)
        — a moved decimal would have been "verified" against itself. Here
        every intermediate is derived from the §4.4 worksheet and the
        config's own multipliers, so a wrong chain cannot satisfy it:

            risk_cash        = 1000 x 0.02                    = 20.0
            stop_dist        = max(1.0 x 1.2, 100 x 0.004)    = 1.2
            worst_case_dist  = 1.2 + 100 x (50 / 10_000)      = 1.7
            qty_risk_budget  = 20 / 1.2                       = 16.666…
            qty_worst_case   = 20 / 1.7                       = 11.7647…
            qty_capped       = (1000 x 0.40) / 100            = 4.0
            qty_final        = floor(min(worst_case, capped)) = 4.0
        """
        equity, price, atr14, spread = 1000.0, 100.0, 1.0, 0.02
        risk_cash = equity * PARAMS_CONFIG.fraction
        stop_dist = max(
            atr14 * PARAMS_CONFIG.atr_stop_multiplier,
            price * PARAMS_CONFIG.min_stop_pct_of_price,
        )
        worst_case_dist = stop_dist + price * (
            PARAMS_CONFIG.worst_case_buffer_bps / 10_000
        )

        decision = sz.compute_position_size(equity, price, atr14, spread, PARAMS_CONFIG)

        assert decision.risk_cash == pytest.approx(risk_cash)  # 20.0
        assert decision.stop_dist == pytest.approx(stop_dist)  # 1.2
        assert decision.worst_case_dist == pytest.approx(worst_case_dist)  # 1.7
        assert decision.qty_risk_budget == pytest.approx(risk_cash / stop_dist)
        assert decision.qty_worst_case == pytest.approx(risk_cash / worst_case_dist)
        assert decision.qty_capped == pytest.approx(
            (equity * PARAMS_CONFIG.max_notional_pct_of_equity) / price
        )
        assert decision.qty_final == pytest.approx(4.0)

        # The §4.4 numbers themselves, pinned by the worksheet above: these
        # two lines fail if the ATR multiplier, the price floor or the buffer
        # bps drift — the float copies could not.
        assert decision.stop_dist == pytest.approx(1.2)
        assert decision.worst_case_dist == pytest.approx(1.7)

    def test_rejected_decision_zeroes_tradable_outputs(self) -> None:
        decision = sz.compute_position_size(1000.0, 100.0, 0.0, 0.2, PARAMS_CONFIG)
        assert decision.accepted is False
        assert decision.qty_final == 0.0
        assert decision.notional == 0.0
        assert decision.worst_case_loss == 0.0


class TestWorstCaseProperty:
    """FIX-C2 governing property: worst-case stop loss <= risk_cash, always."""

    def test_property_600_seeded_cases(self) -> None:
        rng = random.Random(42)  # fixed seed — deterministic replay (C6).
        accepted = 0
        rejected = 0
        for _ in range(600):
            equity = rng.uniform(100.0, 100_000.0)
            price = rng.uniform(1.0, 1000.0)
            atr14 = rng.uniform(0.0, price * 0.15)
            spread = rng.uniform(0.0, price * 0.01)
            decision = sz.compute_position_size(
                equity, price, atr14, spread, PARAMS_CONFIG
            )
            # 1e-9 is float-representation headroom only — the pre-verified
            # run's max overage was NEGATIVE (the grid floor dominates).
            if decision.accepted:
                accepted += 1
                assert decision.worst_case_loss <= decision.risk_cash + 1e-9
                assert decision.stop_dist * decision.qty_final <= (
                    decision.risk_cash + 1e-9
                )
                # The notional ceiling may never enlarge (FIX-A4).
                assert decision.notional <= equity * 0.40 + 1e-9
                # Size is derived from risk, never from the ceilings.
                assert decision.qty_final <= decision.qty_risk_budget + 1e-9
                # Alpaca fractional grid (3 decimals) — representation-tolerant.
                assert (
                    abs(decision.qty_final * 1000 - round(decision.qty_final * 1000))
                    < 1e-6
                )
                assert decision.notional >= PARAMS_CONFIG.min_notional - 1e-9
                assert decision.qty_final > 0.0
                assert decision.reason == ""
            else:
                rejected += 1
                assert decision.reason in (
                    sz.REJECT_STOP_DIST_BELOW_QUALITY_FLOOR,
                    sz.REJECT_NOTIONAL_BELOW_MIN,
                )
                assert decision.qty_final == 0.0
                assert decision.notional == 0.0
        # Both branches must be exercised by the seeded ranges (549/51).
        assert accepted > 0
        assert rejected > 0


class TestNotionalCapShrinkOnly:
    """The 40% ceiling shrinks only — never a size source (FIX-C2 direction)."""

    def test_oversized_derivation_is_capped(self) -> None:
        # 20/1.2 = 16.67 shares of $100 = $1,667 notional — capped to $400.
        decision = sz.compute_position_size(1000.0, 100.0, 1.0, 0.02, PARAMS_CONFIG)
        assert decision.qty_risk_budget == 16.666666666666668
        assert decision.qty_capped == 4.0
        assert decision.notional == 400.0

    def test_capped_position_loses_less_than_budget(self) -> None:
        # When the cap binds, the worst-case loss sits far below the budget.
        decision = sz.compute_position_size(1000.0, 100.0, 1.0, 0.02, PARAMS_CONFIG)
        assert decision.worst_case_loss == 6.8
        assert decision.worst_case_loss < decision.risk_cash


class TestQualityFloor:
    """§4.4 step 9a: stop_dist < k x spread rejects; true equality passes."""

    def test_wide_spread_is_rejected_with_classified_reason(self) -> None:
        decision = sz.compute_position_size(1000.0, 100.0, 0.0, 0.2, PARAMS_CONFIG)
        assert decision.accepted is False
        assert decision.reason == sz.REJECT_STOP_DIST_BELOW_QUALITY_FLOOR

    def test_binary_exact_boundary_equality_is_accepted(self) -> None:
        # 93.75 x 0.004 == 3.0 x 0.125 == 0.375 exactly in binary floats.
        decision = sz.compute_position_size(1000.0, 93.75, 0.0, 0.125, PARAMS_CONFIG)
        assert decision.accepted is True
        assert decision.stop_dist == 0.375
        assert decision.notional == 399.9375

    def test_one_ulp_mathematical_tie_fails_closed(self) -> None:
        # Mathematical tie 1.2 == 3x0.4 — float gives 1.2000000000000002 on
        # the floor side, so the near-boundary case rejects (safer side, H5).
        assert 3.0 * 0.4 > 1.0 * 1.2  # the exact float fact behind case 4
        decision = sz.compute_position_size(1000.0, 200.0, 1.0, 0.4, PARAMS_CONFIG)
        assert decision.accepted is False
        assert decision.reason == sz.REJECT_STOP_DIST_BELOW_QUALITY_FLOOR


class TestMinNotionalFloor:
    """§4.4 step 9b: notional < $50 rejects; exact equality passes."""

    def test_tiny_account_is_rejected_with_classified_reason(self) -> None:
        decision = sz.compute_position_size(100.0, 100.0, 0.0, 0.01, PARAMS_CONFIG)
        assert decision.accepted is False
        assert decision.reason == sz.REJECT_NOTIONAL_BELOW_MIN
        assert decision.qty_capped == 0.4  # capped qty would be worth $40 < $50

    def test_notional_exactly_minimum_is_accepted(self) -> None:
        decision = sz.compute_position_size(125.0, 100.0, 0.0, 0.01, PARAMS_CONFIG)
        assert decision.accepted is True
        assert decision.notional == 50.0


class TestFloorRoundingNeverRaisesRisk:
    """Interpretation 1: rounding floors — the invariant survives rounding."""

    def test_fractional_quantity_floors_down(self) -> None:
        # 20/7.805 = 2.56245996... must floor to 2.562 (never 2.563).
        decision = sz.compute_position_size(1000.0, 97.0, 6.1, 0.02, PARAMS_CONFIG)
        assert decision.qty_capped == 2.5624599615631007
        assert decision.qty_final == 2.562
        assert decision.qty_final < decision.qty_capped

    def test_exact_grid_quantity_is_unchanged(self) -> None:
        # 20/2.5 = 8.0 is already on the grid — floor must be a no-op.
        decision = sz.compute_position_size(1000.0, 20.0, 2.0, 0.01, PARAMS_CONFIG)
        assert decision.qty_final == 8.0
        assert decision.worst_case_loss == 20.0  # exactly the risk budget


class TestInputValidationFailClosed:
    """A rejected INPUT is a bug — ValueError, never a sizing decision."""

    @pytest.mark.parametrize(
        ("kwargs", "match"),
        [
            ({"equity": 0.0}, "equity"),
            ({"equity": -1000.0}, "equity"),
            ({"equity": math.inf}, "equity"),
            ({"equity": math.nan}, "equity"),
            ({"price": 0.0}, "price"),
            ({"price": -1.0}, "price"),
            ({"price": math.nan}, "price"),
            ({"atr14": -0.1}, "atr14"),
            ({"atr14": math.inf}, "atr14"),
            ({"atr14": math.nan}, "atr14"),
            ({"spread": -0.01}, "spread"),
            ({"spread": math.inf}, "spread"),
            ({"spread": math.nan}, "spread"),
        ],
    )
    def test_invalid_inputs_raise(self, kwargs: dict[str, float], match: str) -> None:
        base: dict[str, float] = {
            "equity": 1000.0,
            "price": 100.0,
            "atr14": 1.0,
            "spread": 0.02,
        }
        base.update(kwargs)
        with pytest.raises(ValueError, match=match):
            sz.compute_position_size(**base, config=PARAMS_CONFIG)


class TestSizingConfigValidation:
    """Directly constructed configs are fail-closed too (P0-4 pattern)."""

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("fraction", 0.0),
            ("fraction", -0.01),
            ("fraction", 0.06),
            ("worst_case_buffer_bps", 0),
            ("worst_case_buffer_bps", -5),
            ("min_stop_to_spread_k", 0.0),
            ("min_stop_to_spread_k", -1.0),
            ("atr_stop_multiplier", 0.0),
            ("atr_stop_multiplier", -1.0),
            ("min_stop_pct_of_price", 0.0),
            ("min_stop_pct_of_price", 1.5),
            ("max_notional_pct_of_equity", 0.0),
            ("max_notional_pct_of_equity", 1.5),
            ("min_notional", 0.0),
            ("min_notional", -1.0),
        ],
    )
    def test_invalid_field_raises(self, field: str, value: Any) -> None:
        valid: dict[str, Any] = {
            "fraction": 0.02,
            "worst_case_buffer_bps": 50,
            "min_stop_to_spread_k": 3.0,
            "atr_stop_multiplier": 1.2,
            "min_stop_pct_of_price": 0.004,
            "max_notional_pct_of_equity": 0.40,
            "min_notional": 50.0,
        }
        valid[field] = value
        with pytest.raises(ValueError, match=field):
            sz.SizingConfig(**valid)


class TestStopExecutionAnomaly:
    """§4.4: actual loss STRICTLY above the budget is an anomaly (§14.7)."""

    def test_loss_above_budget_is_anomaly_with_overage(self) -> None:
        verdict = sz.detect_stop_anomaly(25.0, 20.0)
        assert verdict.is_anomaly is True
        assert verdict.event == sz.STOP_EXECUTION_ANOMALY
        assert verdict.overage == 5.0
        assert verdict.actual_loss == 25.0
        assert verdict.risk_cash == 20.0

    def test_loss_exactly_budget_is_not_anomaly(self) -> None:
        # §4.4 wording: "خسارة أكبر من risk_cash" — equality is not an anomaly.
        verdict = sz.detect_stop_anomaly(20.0, 20.0)
        assert verdict.is_anomaly is False
        assert verdict.event == ""
        assert verdict.overage == 0.0

    def test_loss_below_budget_is_not_anomaly(self) -> None:
        verdict = sz.detect_stop_anomaly(19.994, 20.0)
        assert verdict.is_anomaly is False
        assert verdict.event == ""

    def test_zero_loss_is_not_anomaly(self) -> None:
        verdict = sz.detect_stop_anomaly(0.0, 20.0)
        assert verdict.is_anomaly is False

    @pytest.mark.parametrize(
        ("actual_loss", "risk_cash"),
        [(-1.0, 20.0), (math.inf, 20.0), (math.nan, 20.0), (5.0, 0.0), (5.0, -1.0)],
    )
    def test_invalid_inputs_raise(self, actual_loss: float, risk_cash: float) -> None:
        with pytest.raises(ValueError):
            sz.detect_stop_anomaly(actual_loss, risk_cash)

    def test_sized_worst_case_never_flags_anomaly(self) -> None:
        # Bridge: every accepted worksheet sizing, audited at its own
        # worst-case loss, must come back clean.
        for equity, price, atr14, spread in (
            (1000.0, 100.0, 1.0, 0.02),
            (1000.0, 100.0, 5.0, 0.05),
            (2000.0, 50.0, 2.5, 0.02),
            (1000.0, 20.0, 2.0, 0.01),
        ):
            decision = sz.compute_position_size(
                equity, price, atr14, spread, PARAMS_CONFIG
            )
            verdict = sz.detect_stop_anomaly(
                decision.worst_case_loss, decision.risk_cash
            )
            assert verdict.is_anomaly is False


class TestParamsReflection:
    """params.yaml -> behaviour, with ZERO code changes (P0-4 pattern)."""

    def test_from_params_reads_repo_values(self) -> None:
        params = load_params(REPO_PARAMS)
        config = sz.SizingConfig.from_params(params)
        assert config.fraction == params.risk.risk_per_trade.fraction
        assert config.worst_case_buffer_bps == params.risk.sizing.worst_case_buffer_bps
        assert config.min_stop_to_spread_k == params.risk.sizing.min_stop_to_spread_k
        assert config.atr_stop_multiplier == params.risk.sizing.atr_stop_multiplier
        assert config.min_stop_pct_of_price == params.risk.sizing.min_stop_pct_of_price
        assert (
            config.max_notional_pct_of_equity
            == params.risk.position.max_notional_pct_of_equity
        )
        assert config.min_notional == params.risk.position.min_notional

    def test_spread_multiple_change_flips_quality_floor(self, tmp_path: Path) -> None:
        # stop 0.40 vs spread 0.05: passes at k=3 (0.15), rejected at k=10 (0.50).
        repo = sz.SizingConfig.from_params(load_params(REPO_PARAMS))
        mutated = sz.SizingConfig.from_params(
            load_params(
                _write_params(tmp_path, {"risk.sizing.min_stop_to_spread_k": 10.0})
            )
        )
        assert sz.compute_position_size(1000.0, 100.0, 0.0, 0.05, repo).accepted
        flipped = sz.compute_position_size(1000.0, 100.0, 0.0, 0.05, mutated)
        assert flipped.accepted is False
        assert flipped.reason == sz.REJECT_STOP_DIST_BELOW_QUALITY_FLOOR

    def test_fraction_change_doubles_risk_budget(self, tmp_path: Path) -> None:
        repo = sz.SizingConfig.from_params(load_params(REPO_PARAMS))
        mutated = sz.SizingConfig.from_params(
            load_params(_write_params(tmp_path, {"risk.risk_per_trade.fraction": 0.04}))
        )
        repo_decision = sz.compute_position_size(1000.0, 100.0, 0.0, 0.05, repo)
        mutated_decision = sz.compute_position_size(1000.0, 100.0, 0.0, 0.05, mutated)
        assert repo_decision.risk_cash == 20.0
        assert mutated_decision.risk_cash == 40.0

    def test_buffer_change_grows_worst_case_distance(self, tmp_path: Path) -> None:
        repo = sz.SizingConfig.from_params(load_params(REPO_PARAMS))
        mutated = sz.SizingConfig.from_params(
            load_params(
                _write_params(tmp_path, {"risk.sizing.worst_case_buffer_bps": 100})
            )
        )
        repo_decision = sz.compute_position_size(1000.0, 100.0, 1.0, 0.02, repo)
        mutated_decision = sz.compute_position_size(1000.0, 100.0, 1.0, 0.02, mutated)
        assert repo_decision.worst_case_dist == 1.7  # 1.2 + 100x0.005
        assert mutated_decision.worst_case_dist == 2.2  # 1.2 + 100x0.010

    def test_min_notional_change_flips_boundary_accept(self, tmp_path: Path) -> None:
        # $50 order: accepted at min_notional=50, rejected at 200.
        repo = sz.SizingConfig.from_params(load_params(REPO_PARAMS))
        mutated = sz.SizingConfig.from_params(
            load_params(_write_params(tmp_path, {"risk.position.min_notional": 200.0}))
        )
        assert sz.compute_position_size(125.0, 100.0, 0.0, 0.01, repo).accepted
        flipped = sz.compute_position_size(125.0, 100.0, 0.0, 0.01, mutated)
        assert flipped.accepted is False
        assert flipped.reason == sz.REJECT_NOTIONAL_BELOW_MIN

    def test_loader_rejects_non_positive_atr_multiplier(self, tmp_path: Path) -> None:
        with pytest.raises(ParamsError, match="atr_stop_multiplier"):
            load_params(_write_params(tmp_path, {"risk.sizing.atr_stop_multiplier": 0}))

    def test_loader_rejects_out_of_range_min_stop_pct(self, tmp_path: Path) -> None:
        with pytest.raises(ParamsError, match="min_stop_pct_of_price"):
            load_params(
                _write_params(tmp_path, {"risk.sizing.min_stop_pct_of_price": 1.5})
            )
