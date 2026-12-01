"""Unit tests for core/risk/heat.py (P0-4 acceptance criteria).

Every end-to-end case is hand-computed and pasted in the session report
worksheet (balance/threshold values from params.yaml: warm 0.20, hot 0.40,
critical 0.60). Boundary cases use exactly representable floats so the
inclusive ``>=`` semantics are provable without tolerance games.
"""

from __future__ import annotations

import pytest
from core.risk import heat as ht

# params.yaml (risk.heat) — the governing values.
PARAMS_THRESHOLDS = ht.HeatThresholds(warm=0.20, hot=0.40, critical=0.60)


def _pos(
    symbol: str,
    quantity: float,
    entry: float,
    stop: float,
    side: ht.PositionSide = ht.PositionSide.BUY,
) -> ht.OpenPositionRisk:
    return ht.OpenPositionRisk(
        symbol=symbol,
        quantity=quantity,
        entry_price=entry,
        stop_price=stop,
        side=side,
    )


class TestHeatThresholds:
    def test_params_values_construct(self) -> None:
        t = ht.HeatThresholds(warm=0.20, hot=0.40, critical=0.60)
        assert t.warm == 0.20 and t.hot == 0.40 and t.critical == 0.60

    @pytest.mark.parametrize(
        ("field_name", "value"),
        [("warm", 0.0), ("hot", -0.1), ("critical", 1.5)],
    )
    def test_out_of_range_rejected(self, field_name: str, value: float) -> None:
        kwargs: dict[str, float] = {"warm": 0.20, "hot": 0.40, "critical": 0.60}
        kwargs[field_name] = value
        with pytest.raises(ValueError, match=field_name):
            ht.HeatThresholds(**kwargs)

    @pytest.mark.parametrize(
        ("warm", "hot", "critical"),
        [(0.40, 0.20, 0.60), (0.20, 0.40, 0.40), (0.60, 0.40, 0.20)],
    )
    def test_ordering_violations_rejected(
        self, warm: float, hot: float, critical: float
    ) -> None:
        with pytest.raises(ValueError, match="warm < hot < critical"):
            ht.HeatThresholds(warm=warm, hot=hot, critical=critical)


class TestPositionSide:
    def test_legacy_values_parse(self) -> None:
        assert ht.PositionSide.from_raw("buy") is ht.PositionSide.BUY
        assert ht.PositionSide.from_raw("SELL") is ht.PositionSide.SELL
        assert ht.PositionSide.from_raw(" Sell ") is ht.PositionSide.SELL

    def test_missing_direction_fails_closed(self) -> None:
        # Legacy silently defaulted to buy (:82) — the port refuses.
        with pytest.raises(ValueError, match="missing"):
            ht.PositionSide.from_raw(None)

    def test_unknown_direction_fails_closed(self) -> None:
        with pytest.raises(ValueError, match="unknown position direction"):
            ht.PositionSide.from_raw("long")


class TestOpenPositionRisk:
    def test_valid_position_constructs(self) -> None:
        p = _pos("AAPL", 10.0, 10.0, 9.0)
        assert p.quantity == 10.0 and p.side is ht.PositionSide.BUY

    @pytest.mark.parametrize(
        ("field_name", "kwargs"),
        [
            ("quantity", {"quantity": -1.0}),
            ("entry_price", {"entry_price": 0.0}),
            ("stop_price", {"stop_price": 0.0}),
        ],
    )
    def test_invalid_inputs_rejected(
        self, field_name: str, kwargs: dict[str, float]
    ) -> None:
        base: dict[str, object] = {
            "symbol": "AAPL",
            "quantity": 10.0,
            "entry_price": 10.0,
            "stop_price": 9.0,
            "side": ht.PositionSide.BUY,
        }
        base.update(kwargs)
        with pytest.raises(ValueError, match=field_name):
            ht.OpenPositionRisk(**base)  # type: ignore[arg-type]


class TestPositionRiskAtStop:
    def test_long_loss(self) -> None:
        # Hand-computed: 10 x (10.00 - 9.00) = 10.0
        assert ht.position_risk_at_stop(_pos("A", 10.0, 10.0, 9.0)) == 10.0

    def test_short_loss(self) -> None:
        # Hand-computed: 5 x (21.00 - 20.00) = 5.0
        assert (
            ht.position_risk_at_stop(_pos("B", 5.0, 20.0, 21.0, ht.PositionSide.SELL))
            == 5.0
        )

    def test_long_stop_beyond_entry_is_zero(self) -> None:
        # 20 x (5.00 - 5.50) = -10 → clamped to 0 (legacy max(0, .), :87).
        assert ht.position_risk_at_stop(_pos("C", 20.0, 5.0, 5.5)) == 0.0

    def test_short_stop_below_entry_is_zero(self) -> None:
        assert (
            ht.position_risk_at_stop(_pos("D", 4.0, 10.0, 9.5, ht.PositionSide.SELL))
            == 0.0
        )


class TestComputeHeatExposure:
    def test_hand_computed_three_positions(self) -> None:
        # Worksheet case COOL (report §5): balance 1000.
        positions = [
            _pos("AAA", 10.0, 10.0, 9.0),  # risk 10.0, gross 100
            _pos("BBB", 5.0, 20.0, 21.0, ht.PositionSide.SELL),  # 5.0 / 100
            _pos("CCC", 20.0, 5.0, 5.5),  # 0.0 / 100
        ]
        exposure = ht.compute_heat_exposure(positions, 1000.0)
        assert exposure.total_risk_exposed == 300.0
        assert exposure.max_potential_loss == 15.0
        assert exposure.risk_at_stop_pct == 0.015  # 15 / 1000
        assert exposure.gross_exposure_pct == 0.30  # 300 / 1000
        assert exposure.open_positions_count == 3

    def test_empty_book_is_zero_exposure(self) -> None:
        exposure = ht.compute_heat_exposure([], 1000.0)
        assert exposure.max_potential_loss == 0.0
        assert exposure.total_risk_exposed == 0.0
        assert exposure.open_positions_count == 0

    def test_non_positive_balance_rejected(self) -> None:
        with pytest.raises(ValueError, match="balance"):
            ht.compute_heat_exposure([], 0.0)

    def test_invalid_position_never_reaches_computation(self) -> None:
        # The frozen input dataclass rejects invalid fields at construction
        # time, so an invalid position can never enter the accumulation
        # loop at all (fail-closed earlier than the legacy query layer, R2).
        with pytest.raises(ValueError, match="quantity"):
            _pos("BAD", -5.0, 10.0, 9.0)
        # A book of valid positions still computes normally.
        exposure = ht.compute_heat_exposure([_pos("OK", 10.0, 10.0, 9.0)], 1000.0)
        assert exposure.max_potential_loss == 10.0


class TestClassifyHeat:
    """Inclusive boundaries on the primary metric + gross backstop first."""

    def test_cool_below_warm(self) -> None:
        assert ht.classify_heat(0.015, 0.30, PARAMS_THRESHOLDS) is ht.HeatLevel.COOL

    def test_warm_boundary_inclusive(self) -> None:
        assert ht.classify_heat(0.20, 0.30, PARAMS_THRESHOLDS) is ht.HeatLevel.WARM

    def test_just_below_warm_is_cool(self) -> None:
        assert ht.classify_heat(0.19999, 0.30, PARAMS_THRESHOLDS) is ht.HeatLevel.COOL

    def test_hot_boundary_inclusive(self) -> None:
        assert ht.classify_heat(0.40, 0.30, PARAMS_THRESHOLDS) is ht.HeatLevel.HOT

    def test_critical_on_primary_metric(self) -> None:
        assert ht.classify_heat(0.60, 0.30, PARAMS_THRESHOLDS) is ht.HeatLevel.CRITICAL

    def test_gross_backstop_forces_critical(self) -> None:
        # Primary metric alone would be HOT, but gross >= critical wins.
        assert ht.classify_heat(0.50, 0.60, PARAMS_THRESHOLDS) is ht.HeatLevel.CRITICAL

    def test_just_below_backstop_keeps_primary_verdict(self) -> None:
        assert ht.classify_heat(0.50, 0.59999, PARAMS_THRESHOLDS) is ht.HeatLevel.HOT

    def test_negative_metrics_are_cool(self) -> None:
        assert ht.classify_heat(-0.5, -1.0, PARAMS_THRESHOLDS) is ht.HeatLevel.COOL


class TestMeasurePortfolioHeat:
    """End-to-end legacy-equivalence cases — hand-computed worksheet."""

    def test_worksheet_cool(self) -> None:
        positions = [
            _pos("AAA", 10.0, 10.0, 9.0),
            _pos("BBB", 5.0, 20.0, 21.0, ht.PositionSide.SELL),
            _pos("CCC", 20.0, 5.0, 5.5),
        ]
        exposure, level = ht.measure_portfolio_heat(
            positions, 1000.0, PARAMS_THRESHOLDS
        )
        assert level is ht.HeatLevel.COOL  # risk 0.015 / gross 0.30
        assert exposure.max_potential_loss == 15.0

    def test_worksheet_warm(self) -> None:
        # 55 x (10.00 - 6.00) = 220 → 0.22 risk; gross 550/1000 = 0.55.
        exposure, level = ht.measure_portfolio_heat(
            [_pos("WWW", 55.0, 10.0, 6.0)], 1000.0, PARAMS_THRESHOLDS
        )
        assert level is ht.HeatLevel.WARM
        assert exposure.risk_at_stop_pct == 0.22

    def test_worksheet_hot(self) -> None:
        # 58 x (10.00 - 3.00) = 406 → 0.406 risk; gross 0.58 < backstop.
        exposure, level = ht.measure_portfolio_heat(
            [_pos("HHH", 58.0, 10.0, 3.0)], 1000.0, PARAMS_THRESHOLDS
        )
        assert level is ht.HeatLevel.HOT
        assert exposure.risk_at_stop_pct == 0.406

    def test_worksheet_critical_by_gross_backstop(self) -> None:
        # balance 100: gross 100/100 = 1.0 >= 0.60 → CRITICAL although the
        # primary metric is only 10/100 = 0.10 (would be COOL alone) —
        # legacy :104-105 verbatim. All values exactly representable.
        exposure, level = ht.measure_portfolio_heat(
            [_pos("KKK", 10.0, 10.0, 9.0)], 100.0, PARAMS_THRESHOLDS
        )
        assert level is ht.HeatLevel.CRITICAL
        assert exposure.risk_at_stop_pct == 0.1
        assert exposure.gross_exposure_pct == 1.0

    def test_deterministic_replay(self) -> None:
        # C6: identical inputs yield identical outputs, bit for bit.
        positions = [
            _pos("AAA", 10.0, 10.0, 9.0),
            _pos("BBB", 5.0, 20.0, 21.0, ht.PositionSide.SELL),
        ]
        first = ht.measure_portfolio_heat(positions, 1000.0, PARAMS_THRESHOLDS)
        second = ht.measure_portfolio_heat(positions, 1000.0, PARAMS_THRESHOLDS)
        assert first == second
