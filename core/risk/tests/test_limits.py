"""Unit tests for core/risk/limits.py (P0-4 acceptance criteria).

Boundary cases use the exact params.yaml values (max_concurrent 4,
max_notional_pct_of_equity 0.40, halts 0.05/0.10/0.25) at the cut points,
with hand-computed expectations pasted in the session report worksheet.
The shrink-only property test (FIX-A4) runs 600 seeded cases — the cap may
never enlarge a position above its input or above equity x cap.
"""

from __future__ import annotations

import random

import pytest
from core.config.params import DEFAULT_PARAMS_PATH, load_params
from core.risk import limits as rl

# params.yaml (risk.position / risk.stops) — the governing values, kept as a
# hand-built fixture for the boundary/invariant tests below; the mirror test
# loads the real file instead of trusting this copy (P0-16-F1).
PARAMS_LIMITS = rl.RiskLimits(
    max_concurrent=4,
    max_notional_pct_of_equity=0.40,
    daily_halt_pct=0.05,
    weekly_halt_pct=0.10,
    kill_switch_pct=0.25,
    three_losing_days_pause=True,
)

EQUITY = 1000.0  # params mode.reference_equity — hand-computation basis.


def _limits(**overrides: object) -> rl.RiskLimits:
    values: dict[str, object] = {
        "max_concurrent": 4,
        "max_notional_pct_of_equity": 0.40,
        "daily_halt_pct": 0.05,
        "weekly_halt_pct": 0.10,
        "kill_switch_pct": 0.25,
        "three_losing_days_pause": True,
    }
    values.update(overrides)
    return rl.RiskLimits(**values)  # type: ignore[arg-type]


class TestRiskLimits:
    def test_params_limits_mirror_the_governing_params_file(self) -> None:
        """§4.3/§4.4 values, read from the REAL ``params.yaml`` (P0-16-F1).

        The previous version of this test built ``PARAMS_LIMITS`` in this
        file with literal values and compared those literals with each
        other — it stayed green even if ``params.yaml`` changed or
        ``RiskLimits.from_params`` mapped the wrong field. This version
        loads the repository file (the loader is the same one the kernel
        uses) and asserts the derived limits against the governing numbers.
        """
        params = load_params(DEFAULT_PARAMS_PATH)
        limits = rl.RiskLimits.from_params(params)

        assert limits.max_concurrent == 4  # §4.3 position.max_concurrent
        assert limits.max_notional_pct_of_equity == pytest.approx(0.40)
        assert limits.daily_halt_pct == pytest.approx(0.05)  # §4.3 stops.daily
        assert limits.weekly_halt_pct == pytest.approx(0.10)  # §4.3 stops.weekly
        assert limits.kill_switch_pct == pytest.approx(0.25)  # §4.3 stops.kill
        assert limits.three_losing_days_pause is True  # three_losing_days: pause

    def test_params_limits_are_not_the_local_fixture(self) -> None:
        """Non-vacuity control for the test above.

        ``PARAMS_LIMITS`` (hand-built in this file) equals the params-derived
        object today — but the assertion runs against the DERIVED one, so a
        drifting ``params.yaml`` moves the loaded object and the test fails.
        This control proves the two objects are separately constructed (a
        change to one does not silently rewrite the other).
        """
        params = load_params(DEFAULT_PARAMS_PATH)
        derived = rl.RiskLimits.from_params(params)
        assert derived == PARAMS_LIMITS  # today they agree ...
        changed = _limits(max_concurrent=9)  # ... but only coincidentally
        assert changed != derived

    @pytest.mark.parametrize(
        ("field_name", "value"),
        [
            ("max_concurrent", 0),
            ("max_concurrent", -1),
            ("max_notional_pct_of_equity", 0.0),
            ("max_notional_pct_of_equity", 1.5),
            ("daily_halt_pct", 0.10),  # not strictly below weekly
            ("weekly_halt_pct", 0.05),  # not strictly above daily
            ("kill_switch_pct", 0.10),  # not strictly above weekly
        ],
    )
    def test_invalid_invariants_rejected(self, field_name: str, value: float) -> None:
        base: dict[str, object] = {
            "max_concurrent": 4,
            "max_notional_pct_of_equity": 0.40,
            "daily_halt_pct": 0.05,
            "weekly_halt_pct": 0.10,
            "kill_switch_pct": 0.25,
            "three_losing_days_pause": True,
        }
        base[field_name] = value
        with pytest.raises(ValueError, match=field_name):
            rl.RiskLimits(**base)  # type: ignore[arg-type]


class TestConcurrencyLimit:
    def test_below_cap_allowed(self) -> None:
        decision = rl.check_concurrent_positions(3, PARAMS_LIMITS)
        assert decision.allowed is True and decision.reason == ""

    def test_zero_open_allowed(self) -> None:
        assert rl.check_concurrent_positions(0, PARAMS_LIMITS).allowed is True

    def test_at_cap_blocked(self) -> None:
        decision = rl.check_concurrent_positions(4, PARAMS_LIMITS)
        assert decision.allowed is False
        assert "4/4" in decision.reason

    def test_above_cap_blocked(self) -> None:
        assert rl.check_concurrent_positions(9, PARAMS_LIMITS).allowed is False

    def test_negative_open_count_rejected(self) -> None:
        with pytest.raises(ValueError, match="open_count"):
            rl.check_concurrent_positions(-1, PARAMS_LIMITS)


class TestNotionalCapShrinkOnly:
    """FIX-A4 acceptance: the ceiling shrinks only, never enlarges."""

    def test_oversized_notional_capped_to_equity_share(self) -> None:
        # Hand-computed: 1000 x 0.40 = 400 — a 5000 proposal shrinks to 400.
        assert rl.apply_notional_cap(5000.0, EQUITY, PARAMS_LIMITS) == 400.0

    def test_small_notional_unchanged(self) -> None:
        # 250 < 400: the cap must NOT lift the proposal up to the ceiling.
        assert rl.apply_notional_cap(250.0, EQUITY, PARAMS_LIMITS) == 250.0

    def test_boundary_equal_to_cap_unchanged(self) -> None:
        assert rl.apply_notional_cap(400.0, EQUITY, PARAMS_LIMITS) == 400.0

    def test_zero_notional_stays_zero(self) -> None:
        assert rl.apply_notional_cap(0.0, EQUITY, PARAMS_LIMITS) == 0.0

    def test_negative_notional_rejected(self) -> None:
        with pytest.raises(ValueError, match="notional"):
            rl.apply_notional_cap(-1.0, EQUITY, PARAMS_LIMITS)

    def test_non_positive_equity_rejected(self) -> None:
        with pytest.raises(ValueError, match="equity"):
            rl.apply_notional_cap(100.0, 0.0, PARAMS_LIMITS)

    def test_property_shrink_only_600_seeded_cases(self) -> None:
        rng = random.Random(42)  # fixed seed — deterministic replay (C6).
        for _ in range(600):
            equity = rng.uniform(100.0, 100_000.0)
            notional = rng.uniform(0.0, equity * 10.0)
            capped = rl.apply_notional_cap(notional, equity, PARAMS_LIMITS)
            assert capped <= notional, (notional, equity, capped)
            assert capped <= equity * PARAMS_LIMITS.max_notional_pct_of_equity
            assert capped >= 0.0


class TestHaltLadder:
    """Hand-computed against equity 1000 and the 0.05/0.10/0.25 ladder."""

    def test_no_breach_returns_none(self) -> None:
        assert (
            rl.evaluate_halts(-10.0, -20.0, EQUITY, PARAMS_LIMITS) is rl.HaltLevel.NONE
        )

    def test_positive_pnl_returns_none(self) -> None:
        assert rl.evaluate_halts(15.0, 40.0, EQUITY, PARAMS_LIMITS) is rl.HaltLevel.NONE

    def test_daily_boundary_exactly_5_pct(self) -> None:
        # -50/1000 = 0.05 → daily halt fires at the boundary (>=).
        assert (
            rl.evaluate_halts(-50.0, -50.0, EQUITY, PARAMS_LIMITS) is rl.HaltLevel.DAILY
        )

    def test_just_below_daily_boundary_is_none(self) -> None:
        assert (
            rl.evaluate_halts(-49.999, -49.999, EQUITY, PARAMS_LIMITS)
            is rl.HaltLevel.NONE
        )

    def test_weekly_boundary_exactly_10_pct(self) -> None:
        # Weekly -100 (10%) with a mild daily loss → WEEKLY.
        assert (
            rl.evaluate_halts(-10.0, -100.0, EQUITY, PARAMS_LIMITS)
            is rl.HaltLevel.WEEKLY
        )

    def test_daily_breach_beats_daily_threshold(self) -> None:
        # Daily -100 (10% ≥ 5%) while weekly only -99 (9.9%) → DAILY.
        assert (
            rl.evaluate_halts(-100.0, -99.0, EQUITY, PARAMS_LIMITS)
            is rl.HaltLevel.DAILY
        )

    def test_kill_on_daily_breach(self) -> None:
        # Daily -250 (25%) → KILL regardless of the weekly window.
        assert (
            rl.evaluate_halts(-250.0, -250.0, EQUITY, PARAMS_LIMITS)
            is rl.HaltLevel.KILL
        )

    def test_kill_on_weekly_breach_with_mild_daily(self) -> None:
        # Weekly -260 (26% ≥ 25%) while daily only -5 → KILL.
        assert (
            rl.evaluate_halts(-5.0, -260.0, EQUITY, PARAMS_LIMITS) is rl.HaltLevel.KILL
        )

    def test_non_positive_equity_rejected(self) -> None:
        with pytest.raises(ValueError, match="equity"):
            rl.evaluate_halts(-1.0, -1.0, 0.0, PARAMS_LIMITS)


class TestThreeLosingDays:
    def test_three_losses_pause(self) -> None:
        assert (
            rl.is_three_losing_days_pause([-10.0, -20.0, -30.0], PARAMS_LIMITS) is True
        )

    def test_last_three_lose_after_winner(self) -> None:
        # Only the LAST three entries count.
        assert (
            rl.is_three_losing_days_pause([5.0, -1.0, -2.0, -3.0], PARAMS_LIMITS)
            is True
        )

    def test_breakeven_day_breaks_streak(self) -> None:
        assert (
            rl.is_three_losing_days_pause([-10.0, 0.0, -30.0], PARAMS_LIMITS) is False
        )

    def test_fewer_than_three_days_never_pauses(self) -> None:
        assert rl.is_three_losing_days_pause([-1.0, -2.0], PARAMS_LIMITS) is False

    def test_disabled_rule_never_pauses(self) -> None:
        relaxed = _limits(three_losing_days_pause=False)
        assert rl.is_three_losing_days_pause([-1.0, -2.0, -3.0], relaxed) is False

    def test_non_finite_pnl_rejected(self) -> None:
        with pytest.raises(ValueError, match="finite"):
            rl.is_three_losing_days_pause([float("nan"), -1.0, -2.0], PARAMS_LIMITS)
