"""Unit tests for the risk management agent internals."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from agents.risk_management.correlation_checker import (
    check_correlation_with_open_positions,
)
from agents.risk_management.dynamic_sizer import calculate_dynamic_position_size
from agents.risk_management.dynamic_sl_tp import calculate_dynamic_sl_tp
from agents.risk_management.main import AssessRequest
from agents.risk_management.portfolio_heat import (
    calculate_portfolio_heat,
    get_portfolio_balance,
)
from agents.risk_management.smart_exit import _score_smart_exit_signals
from pydantic import ValidationError

from shared.risk_constants import (
    MAX_TRADE_CAPITAL,
    MAX_TRADE_CAPITAL_PCT,
)


def test_correlation_without_price_data_fails_closed() -> None:
    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"symbol": "BTCUSDT", "asset_type": "crypto"}]
    )
    with (
        patch(
            "agents.risk_management.correlation_checker.get_supabase_client",
            return_value=client,
        ),
        patch(
            "agents.risk_management.correlation_checker.get_price_series",
            return_value=[],
        ),
    ):
        result = check_correlation_with_open_positions("ETHUSDT", "crypto")
    assert result["allowed"] is False
    assert result["size_multiplier"] == 0.0
    assert result["error"] is True


def _heat_db(trades):
    """Wire a MagicMock Supabase client for calculate_portfolio_heat.

    calculate_portfolio_heat chains two .eq() calls on the trades query
    (status + portfolio_id), so the mock must be chainable twice.
    """
    client = MagicMock()
    trades_query = (
        client.table.return_value.select.return_value.eq.return_value.eq.return_value
    )
    trades_query.execute.return_value = MagicMock(data=trades)
    return client


def _open_trade(direction, quantity, entry_price, stop_loss, remaining_quantity=None):
    """Build an open-trade row as returned by Supabase."""
    return {
        "direction": direction,
        "quantity": float(quantity),
        "remaining_quantity": (
            None if remaining_quantity is None else float(remaining_quantity)
        ),
        "entry_price": float(entry_price),
        "stop_loss": float(stop_loss),
    }


def test_dynamic_sizer_scales_up_high_confidence_low_volatility() -> None:
    with (
        patch(
            "agents.risk_management.dynamic_sizer.calculate_portfolio_heat",
            return_value={
                "heat_pct": Decimal("10"),
                "heat_level": "cool",
                "open_positions_count": 1,
            },
        ),
        patch(
            "agents.risk_management.dynamic_sizer._streak_multiplier",
            return_value=(Decimal("1.1"), Decimal("80")),
        ),
    ):
        result = calculate_dynamic_position_size(
            symbol="BTCUSDT",
            confidence_score=Decimal("90"),
            atr=Decimal("100"),
            current_price=Decimal("10000"),
            portfolio_balance=Decimal("100000"),
            open_positions_count=1,
        )

    assert result["volatility_class"] == "low"
    assert result["recommended_capital"] >= Decimal("2000")
    assert result["position_size_pct"] > Decimal("2.0")


def test_dynamic_sizer_scales_down_low_confidence_extreme_volatility() -> None:
    with (
        patch(
            "agents.risk_management.dynamic_sizer.calculate_portfolio_heat",
            return_value={
                "heat_pct": Decimal("45"),
                "heat_level": "hot",
                "open_positions_count": 4,
            },
        ),
        patch(
            "agents.risk_management.dynamic_sizer._streak_multiplier",
            return_value=(Decimal("0.8"), Decimal("20")),
        ),
    ):
        result = calculate_dynamic_position_size(
            symbol="BTCUSDT",
            confidence_score=Decimal("62"),
            atr=Decimal("600"),
            current_price=Decimal("10000"),
            portfolio_balance=Decimal("100000"),
            open_positions_count=4,
        )

    assert result["volatility_class"] == "extreme"
    assert result["recommended_capital"] <= Decimal("500")


def test_dynamic_sl_tp_uses_support_adjustment_when_support_is_close() -> None:
    result = calculate_dynamic_sl_tp(
        direction="buy",
        entry_price=Decimal("100"),
        atr=Decimal("4"),
        support_levels=[Decimal("95")],
        resistance_levels=[Decimal("120")],
        confidence_score=Decimal("80"),
        volatility_class="medium",
    )

    assert result["sl_method"] == "atr_support_adjusted"
    assert result["stop_loss"] < Decimal("100")
    assert result["risk_reward_ratio"] >= Decimal("1.5")


def test_smart_exit_signal_scoring_triggers_exit_now_combo() -> None:
    score, signals = _score_smart_exit_signals(
        {
            "direction": "buy",
            "entry_price": Decimal("100"),
            "current_price": Decimal("101"),
            "technical_report": {
                "pattern_score": Decimal("-0.4"),
                "rsi": Decimal("78"),
                "ema_9": Decimal("99"),
                "ema_21": Decimal("100"),
                "volume_trend": "decreasing",
                "resistance_levels": [Decimal("101")],
            },
            "sentiment_report": {"sentiment": "bearish"},
        }
    )

    assert score >= 60
    assert {item["signal"] for item in signals} >= {
        "bearish_pattern",
        "rsi_overbought",
        "ema_crossover",
        "negative_sentiment",
    }


# ---------------------------------------------------------------------------
# Portfolio heat — remaining_quantity + portfolio filter (PART 4)
# ---------------------------------------------------------------------------
def test_portfolio_heat_ignores_fully_closed_remaining_quantity() -> None:
    """remaining_quantity=0 → contributes nothing to risk metrics."""
    trades = [
        _open_trade(
            "buy", Decimal("1"), Decimal("10000"), Decimal("9000"), Decimal("0")
        )
    ]
    client = _heat_db(trades)

    with (
        patch(
            "agents.risk_management.portfolio_heat.get_supabase_client",
            return_value=client,
        ),
        patch(
            "agents.risk_management.portfolio_heat.get_active_portfolio",
            return_value={"id": "portfolio-1"},
        ),
    ):
        result = calculate_portfolio_heat(portfolio_balance=Decimal("10000"))

    assert result["total_risk_exposed"] == Decimal("0")
    assert result["max_potential_loss"] == Decimal("0")
    assert result["heat_pct"] == Decimal("0")
    assert result["heat_level"] == "cool"


def test_portfolio_heat_fails_when_no_active_portfolio() -> None:
    """Missing active portfolio → RuntimeError (fail closed)."""
    client = _heat_db([])

    with (
        patch(
            "agents.risk_management.portfolio_heat.get_supabase_client",
            return_value=client,
        ),
        patch(
            "agents.risk_management.portfolio_heat.get_active_portfolio",
            return_value=None,
        ),
        pytest.raises(RuntimeError, match="active portfolio not found"),
    ):
        calculate_portfolio_heat(portfolio_balance=Decimal("10000"))


def test_portfolio_heat_gross_exposure_backstop_critical() -> None:
    """Gross exposure ≥ critical threshold → heat=critical even if risk-at-stop is low.

    This ensures PART 4 changes never make the system more permissive than before.
    """
    # 1 BTC @ 50k entry, SL at 49.9k → only $100 risk-at-stop (0.1% of balance)
    # but gross notional = $50k = 50% of balance → below old 60% critical
    # BUT if we adjust test: 61k gross (>60%) → must still be critical
    trades = [
        _open_trade(
            "buy", Decimal("1.22"), Decimal("50000"), Decimal("49900"), Decimal("1.22")
        )
    ]
    client = _heat_db(trades)

    with (
        patch(
            "agents.risk_management.portfolio_heat.get_supabase_client",
            return_value=client,
        ),
        patch(
            "agents.risk_management.portfolio_heat.get_active_portfolio",
            return_value={"id": "portfolio-1"},
        ),
    ):
        result = calculate_portfolio_heat(portfolio_balance=Decimal("100000"))

    # Gross = 1.22 * 50000 = 61000 → 61% ≥ 60% → critical
    assert result["gross_exposure_pct"] >= Decimal("60")
    assert result["heat_level"] == "critical"


# ---------------------------------------------------------------------------
# Dynamic sizer — cap enforcement after regime multiplier (PART 4)
# ---------------------------------------------------------------------------
def test_dynamic_sizer_cap_wins_on_small_account() -> None:
    """Small account: max_allowed < MIN_TRADE_CAPITAL → cap wins, no overshoot.

    Balance $1000 → 4% cap = $40. Even after applying MIN_TRADE_CAPITAL floor,
    the final result must not exceed $40 (the fix ensures the cap is reapplied).
    """
    with (
        patch(
            "agents.risk_management.dynamic_sizer.calculate_portfolio_heat",
            return_value={
                "heat_pct": Decimal("10"),
                "heat_level": "cool",
                "open_positions_count": 0,
            },
        ),
        patch(
            "agents.risk_management.dynamic_sizer._streak_multiplier",
            return_value=(Decimal("1.0"), None),
        ),
    ):
        result = calculate_dynamic_position_size(
            symbol="BTCUSDT",
            confidence_score=Decimal("90"),
            atr=Decimal("100"),
            current_price=Decimal("50000"),
            portfolio_balance=Decimal("1000"),
            market_regime="TRENDING",
        )

    max_allowed = min(MAX_TRADE_CAPITAL, Decimal("1000") * MAX_TRADE_CAPITAL_PCT)
    assert max_allowed == Decimal("40")
    # The cap must win — recommended_capital cannot exceed $40.
    assert result["recommended_capital"] <= Decimal("40")


# ---------------------------------------------------------------------------
# Fail-closed on DB failure + strict direction validation (PART 5)
# ---------------------------------------------------------------------------
def test_get_portfolio_balance_propagates_db_failure() -> None:
    """A DB outage must raise, never degrade to balance=0 (fail-open)."""
    with (
        patch(
            "agents.risk_management.portfolio_heat.get_supabase_client",
            side_effect=Exception("connection refused"),
        ),
        pytest.raises(Exception, match="connection refused"),
    ):
        get_portfolio_balance()


def test_get_portfolio_balance_raises_when_no_active_portfolio() -> None:
    """Missing active portfolio → RuntimeError instead of Decimal("0")."""
    with (
        patch(
            "agents.risk_management.portfolio_heat.get_supabase_client",
            return_value=MagicMock(),
        ),
        patch(
            "agents.risk_management.portfolio_heat.get_active_portfolio",
            return_value=None,
        ),
        pytest.raises(RuntimeError, match="refusing to compute balance"),
    ):
        get_portfolio_balance()


def test_portfolio_heat_raises_on_non_positive_balance() -> None:
    """balance <= 0 → refuse to compute heat (0 balance made everything "cool")."""
    with pytest.raises(RuntimeError, match="refusing to compute heat"):
        calculate_portfolio_heat(portfolio_balance=Decimal("0"))


def test_assess_request_rejects_unknown_direction() -> None:
    """Anything other than buy/sell must be rejected, not treated as a sell."""
    with pytest.raises(ValidationError):
        AssessRequest(
            symbol="BTCUSDT",
            direction="long",
            confidence_score=Decimal("80"),
            technical_report={},
            sentiment_report={},
        )


def test_assess_request_normalizes_known_direction() -> None:
    """Known directions are accepted and normalized to lowercase."""
    request = AssessRequest(
        symbol="BTCUSDT",
        direction="SELL",
        confidence_score=Decimal("80"),
        technical_report={},
        sentiment_report={},
    )

    assert request.direction == "sell"


def test_dynamic_sl_tp_rejects_unknown_direction() -> None:
    """Unknown direction previously fell through to the sell branch."""
    with pytest.raises(ValueError, match="direction must be 'buy' or 'sell'"):
        calculate_dynamic_sl_tp(
            direction="hold",
            entry_price=Decimal("100"),
            atr=Decimal("4"),
            support_levels=[Decimal("95")],
            resistance_levels=[Decimal("120")],
            confidence_score=Decimal("80"),
            volatility_class="medium",
        )
