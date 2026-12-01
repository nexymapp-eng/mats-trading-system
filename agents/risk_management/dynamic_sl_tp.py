"""Dynamic stop-loss and take-profit calculations."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from shared.risk_constants import (
    ATR_TAKE_PROFIT_MULTIPLIER,
    CONFIDENCE_TIER_HIGH,
    CONFIDENCE_TIER_LOW,
    CONFIDENCE_TIER_MEDIUM,
    MIN_RISK_REWARD_RATIO,
    RR_RATIO_HIGH_CONFIDENCE,
    RR_RATIO_LOW_CONFIDENCE,
    RR_RATIO_MEDIUM_CONFIDENCE,
    RR_RATIO_MINIMUM,
    TP1_ATR_MULTIPLIER,
    TP1_RATIO,
    TP1_RR_LEVEL,
    TP2_RATIO,
    TP2_RR_LEVEL,
    TP3_ATR_MULTIPLIER,
    VOLATILITY_SL_MULTIPLIER_EXTREME,
    VOLATILITY_SL_MULTIPLIER_HIGH,
    VOLATILITY_SL_MULTIPLIER_LOW,
    VOLATILITY_SL_MULTIPLIER_NORMAL,
)
from shared.utils import safe_decimal

VOLATILITY_SL_MULTIPLIERS: dict[str, Decimal] = {
    "extreme": VOLATILITY_SL_MULTIPLIER_EXTREME,
    "high": VOLATILITY_SL_MULTIPLIER_HIGH,
    "medium": VOLATILITY_SL_MULTIPLIER_NORMAL,
    "low": VOLATILITY_SL_MULTIPLIER_LOW,
}


def _parse_levels(levels: list[Any] | None) -> list[Decimal]:
    parsed: list[Decimal] = []
    for level in levels or []:
        value = safe_decimal(level)
        if value > 0:
            parsed.append(value)
    return parsed


def _rr_ratio(confidence_score: Decimal) -> Decimal:
    if confidence_score >= CONFIDENCE_TIER_HIGH:
        return RR_RATIO_HIGH_CONFIDENCE
    if confidence_score >= CONFIDENCE_TIER_MEDIUM:
        return RR_RATIO_MEDIUM_CONFIDENCE
    if confidence_score >= CONFIDENCE_TIER_LOW:
        return RR_RATIO_LOW_CONFIDENCE
    return RR_RATIO_MINIMUM


def calculate_dynamic_sl_tp(
    direction: str,
    entry_price: Decimal | float | int,
    atr: Decimal | float | int,
    support_levels: list[Any] | None,
    resistance_levels: list[Any] | None,
    confidence_score: Decimal | float | int,
    volatility_class: str,
    original_quantity: Decimal | float | int | None = None,
) -> dict[str, Any]:
    """Return dynamic SL/TP levels and the methods used."""
    entry = safe_decimal(entry_price)
    atr_value = safe_decimal(atr)
    confidence = safe_decimal(confidence_score)
    quantity = safe_decimal(original_quantity)
    direction_normalized = direction.strip().lower()

    # Strict validation: any unknown direction previously fell through to the
    # sell branch, silently inverting SL/TP for e.g. "hold" or "long".
    if direction_normalized not in ("buy", "sell"):
        raise ValueError(f"direction must be 'buy' or 'sell', got {direction!r}")

    if entry <= 0 or atr_value <= 0:
        raise ValueError("entry_price and atr must be positive")

    sl_multiplier = VOLATILITY_SL_MULTIPLIERS.get(
        volatility_class.lower(),
        VOLATILITY_SL_MULTIPLIERS["medium"],
    )
    min_sl_distance = atr_value * Decimal("1.0")
    sl_distance = max(atr_value * sl_multiplier, min_sl_distance)

    supports = _parse_levels(support_levels)
    resistances = _parse_levels(resistance_levels)

    stop_loss: Decimal
    take_profit: Decimal
    sl_method = "atr_based"
    tp_method = "atr_based"

    if direction_normalized == "buy":
        stop_loss = entry - sl_distance
        closest_support = max(
            (level for level in supports if level < entry), default=None
        )
        if closest_support is not None and (entry - closest_support) < (
            sl_distance * Decimal("1.2")
        ):
            candidate = closest_support - (atr_value * Decimal("0.3"))
            if (entry - candidate) >= min_sl_distance:
                stop_loss = candidate
                sl_method = "atr_support_adjusted"

        risk_distance = max(entry - stop_loss, min_sl_distance)
        atr_based_tp = entry + (risk_distance * _rr_ratio(confidence))
        closest_resistance = min(
            (level for level in resistances if level > entry),
            default=None,
        )
        take_profit = atr_based_tp
        if closest_resistance is not None:
            candidate = closest_resistance - (atr_value * Decimal("0.2"))
            if candidate > entry and candidate < take_profit:
                take_profit = candidate
                tp_method = "resistance_adjusted"

        minimum_tp = entry + (risk_distance * Decimal(str(MIN_RISK_REWARD_RATIO)))
        if take_profit < minimum_tp:
            take_profit = minimum_tp
            tp_method = "min_rr_override"

        risk_reward_ratio = (take_profit - entry) / risk_distance

    else:
        stop_loss = entry + sl_distance
        closest_resistance = min(
            (level for level in resistances if level > entry),
            default=None,
        )
        if closest_resistance is not None and (closest_resistance - entry) < (
            sl_distance * Decimal("1.2")
        ):
            candidate = closest_resistance + (atr_value * Decimal("0.3"))
            if (candidate - entry) >= min_sl_distance:
                stop_loss = candidate
                sl_method = "atr_resistance_adjusted"

        risk_distance = max(stop_loss - entry, min_sl_distance)
        atr_based_tp = entry - (risk_distance * _rr_ratio(confidence))
        closest_support = max(
            (level for level in supports if level < entry), default=None
        )
        take_profit = atr_based_tp
        if closest_support is not None:
            candidate = closest_support + (atr_value * Decimal("0.2"))
            if candidate < entry and candidate > take_profit:
                take_profit = candidate
                tp_method = "support_adjusted"

        maximum_tp = entry - (risk_distance * Decimal(str(MIN_RISK_REWARD_RATIO)))
        if take_profit > maximum_tp:
            take_profit = maximum_tp
            tp_method = "min_rr_override"

        risk_reward_ratio = (entry - take_profit) / risk_distance

    # ── ATR-based TP1 / TP2 / TP3 levels ────────────────────────────────────
    if direction_normalized == "buy":
        tp1_atr = entry + (atr_value * TP1_ATR_MULTIPLIER)
        tp2_atr = entry + (atr_value * ATR_TAKE_PROFIT_MULTIPLIER)
        tp3_atr = entry + (atr_value * TP3_ATR_MULTIPLIER)
        # tp3: nearest resistance or ATR*5 (whichever is closer to entry)
        nearest_resistance: Decimal | None = None
        above_entry = [r for r in resistances if r > entry]
        if above_entry:
            nearest_resistance = min(above_entry)
        tp3_level = (
            min(nearest_resistance, tp3_atr)
            if nearest_resistance is not None
            else tp3_atr
        )
    else:
        tp1_atr = entry - (atr_value * TP1_ATR_MULTIPLIER)
        tp2_atr = entry - (atr_value * ATR_TAKE_PROFIT_MULTIPLIER)
        tp3_atr = entry - (atr_value * TP3_ATR_MULTIPLIER)
        nearest_support: Decimal | None = None
        below_entry = [s for s in supports if s < entry]
        if below_entry:
            nearest_support = max(below_entry)
        tp3_level = (
            max(nearest_support, tp3_atr) if nearest_support is not None else tp3_atr
        )

    return {
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "tp1": tp1_atr,
        "tp2": tp2_atr,
        "tp3": tp3_level,
        "tp1_price": (
            entry + (risk_distance * TP1_RR_LEVEL)
            if direction_normalized == "buy"
            else entry - (risk_distance * TP1_RR_LEVEL)
        ),
        "tp2_price": (
            entry + (risk_distance * TP2_RR_LEVEL)
            if direction_normalized == "buy"
            else entry - (risk_distance * TP2_RR_LEVEL)
        ),
        "tp1_close_qty": quantity * TP1_RATIO,
        "tp2_close_qty": quantity * TP2_RATIO,
        "sl_method": sl_method,
        "tp_method": tp_method,
        "risk_reward_ratio": risk_reward_ratio,
        "sl_distance": sl_distance,
    }
