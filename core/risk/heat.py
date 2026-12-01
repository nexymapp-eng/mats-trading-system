"""Portfolio heat computation — zero I/O (P0-4, architecture rule C1).

Pure port of ``agents/risk_management/portfolio_heat.py`` for the new core,
consumed identically by trading-core and the backtester (golden rule C2):
the graduated classification (:18-26) and the exposure math (:72-107) are
verbatim; the Supabase queries (:29-40, :63-69) are NOT ported — open
positions arrive as pure inputs and the future pipeline adapter (P0-6)
owns the fail-closed data access.

Semantics preserved verbatim:
- primary metric = risk-at-stop (potential loss if every open position
  hits its stop), NOT gross notional exposure;
- ``remaining_quantity`` is preferred over ``quantity`` so partially-closed
  positions stop inflating risk — here the caller passes the remaining
  quantity in :class:`OpenPositionRisk.quantity` (legacy fallback :76-79
  stays with the data adapter);
- gross-exposure backstop: if gross notional reaches the critical
  threshold, heat is critical regardless of risk-at-stop (:102-107) —
  the port can never be more permissive than the legacy behaviour;
- graduated boundaries are inclusive (``>=``), critical checked first.

Documented deviations (SESSION-P0-4 §2/§6):
1. Thresholds are a mandatory :class:`HeatThresholds` argument read from
   ``params.yaml`` (``risk.heat``) instead of legacy ``shared/risk_constants``
   imports (R5). Units are FRACTIONS of equity (0.60 = 60%) to match the
   params convention; the legacy classification used 0-100 percentages.
   Boundary semantics are unchanged (inclusive ``>=`` on the same ratios).
2. Numbers are floats (params-native); the legacy used ``Decimal``.
3. A missing/unknown position direction raised nothing in the legacy code
   and silently defaulted to ``buy`` (:82); the port fails closed
   (:class:`PositionSide.from_raw` raises).
4. The legacy dict return becomes frozen dataclasses; ``balance <= 0``
   raises exactly like the legacy fail-closed branch (:55-56).

Contract (C1/C6): inputs are floats/dataclasses, outputs are dataclasses;
no DB/HTTP/file/time access; identical inputs always yield identical
outputs.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.config.params import Params

__all__ = [
    "HeatExposure",
    "HeatLevel",
    "HeatThresholds",
    "OpenPositionRisk",
    "PositionSide",
    "classify_heat",
    "compute_heat_exposure",
    "measure_portfolio_heat",
    "position_risk_at_stop",
]


class HeatLevel(StrEnum):
    """Graduated heat labels (legacy strings verbatim, portfolio_heat.py:21-26)."""

    COOL = "cool"
    WARM = "warm"
    HOT = "hot"
    CRITICAL = "critical"


class PositionSide(StrEnum):
    """Direction of an open position (legacy ``direction`` values verbatim)."""

    BUY = "buy"
    SELL = "sell"

    @classmethod
    def from_raw(cls, raw: str | None) -> PositionSide:
        """Parse a legacy ``direction`` value — unknown/missing fails closed.

        Deviation from the legacy silent ``or "buy"`` default (:82): an
        unreadable direction is incomprehensible input, and rule R2 treats
        incomprehensible input as no-trade.
        """
        if raw is None:
            raise ValueError("position direction is missing — fail-closed")
        normalized = raw.strip().lower()
        if normalized == "buy":
            return cls.BUY
        if normalized == "sell":
            return cls.SELL
        raise ValueError(f"unknown position direction {raw!r} — fail-closed")


@dataclass(frozen=True)
class HeatThresholds:
    """Graduated heat thresholds as fractions of equity (params ``risk.heat``).

    Mirrors the validation of ``core/config/params.py::Heat`` so a directly
    constructed instance is fail-closed too: every value in (0, 1] and
    ``warm < hot < critical``.

    Raises:
        ValueError: on any violated invariant.
    """

    warm: float
    hot: float
    critical: float

    def __post_init__(self) -> None:
        for field_name in ("warm", "hot", "critical"):
            value = getattr(self, field_name)
            if not 0 < value <= 1.0:
                raise ValueError(
                    f"risk.heat.{field_name} must be in (0, 1], got {value}"
                )
        if not self.warm < self.hot < self.critical:
            raise ValueError(
                "risk.heat thresholds must satisfy warm < hot < critical, got "
                f"{self.warm}/{self.hot}/{self.critical}"
            )

    @classmethod
    def from_params(cls, params: Params) -> HeatThresholds:
        """Build thresholds from the validated params tree (R5 — one source)."""
        return cls(
            warm=params.risk.heat.warm,
            hot=params.risk.heat.hot,
            critical=params.risk.heat.critical,
        )


@dataclass(frozen=True)
class OpenPositionRisk:
    """Pure image of one open position for the heat computation.

    ``quantity`` must already be the REMAINING quantity of a partially
    closed position (legacy rule :76-79); the remaining-quantity fallback
    belongs to the data adapter, not to this module.
    """

    symbol: str
    quantity: float  # remaining quantity (>= 0)
    entry_price: float  # > 0
    stop_price: float  # > 0
    side: PositionSide

    def __post_init__(self) -> None:
        if self.quantity < 0:
            raise ValueError(f"quantity must be >= 0, got {self.quantity}")
        if self.entry_price <= 0:
            raise ValueError(f"entry_price must be > 0, got {self.entry_price}")
        if self.stop_price <= 0:
            raise ValueError(f"stop_price must be > 0, got {self.stop_price}")


def position_risk_at_stop(position: OpenPositionRisk) -> float:
    """Potential loss of one position if it hits its stop (legacy :86-89).

    Buy (long):  ``max(0, quantity * (entry - stop))``
    Sell (short): ``max(0, quantity * (stop - entry))`` — a stop already
    beyond the entry contributes zero, never negative.
    """
    if position.side is PositionSide.BUY:
        return max(
            0.0, position.quantity * (position.entry_price - position.stop_price)
        )
    return max(0.0, position.quantity * (position.stop_price - position.entry_price))


@dataclass(frozen=True)
class HeatExposure:
    """Heat measurement of the open book (legacy return dict, :109-117)."""

    balance: float
    total_risk_exposed: float  # gross notional: sum of quantity x entry
    max_potential_loss: float  # sum of per-position risk-at-stop
    risk_at_stop_pct: float  # primary metric, fraction of equity
    gross_exposure_pct: float  # backstop metric, fraction of equity
    open_positions_count: int


def compute_heat_exposure(
    positions: Sequence[OpenPositionRisk], balance: float
) -> HeatExposure:
    """Aggregate the heat inputs over the open book (legacy math :72-107).

    Args:
        positions: Open positions as pure images (remaining quantities).
        balance: Portfolio balance; must be > 0 (legacy fail-closed :55-56).

    Returns:
        :class:`HeatExposure` with both metrics as fractions of equity.

    Raises:
        ValueError: if ``balance <= 0`` or any position input is invalid
            (fail-closed before any accumulation).
    """
    if balance <= 0:
        raise ValueError(f"balance must be > 0, got {balance}")
    total_risk_exposed = 0.0
    max_potential_loss = 0.0
    for position in positions:
        # Validate/convert first: an invalid position must not leave a
        # partially accumulated sum behind (fail-closed, R2).
        risk = position_risk_at_stop(position)
        total_risk_exposed += position.quantity * position.entry_price
        max_potential_loss += risk
    return HeatExposure(
        balance=balance,
        total_risk_exposed=total_risk_exposed,
        max_potential_loss=max_potential_loss,
        risk_at_stop_pct=max_potential_loss / balance,
        gross_exposure_pct=total_risk_exposed / balance,
        open_positions_count=len(positions),
    )


def classify_heat(
    risk_at_stop_pct: float,
    gross_exposure_pct: float,
    thresholds: HeatThresholds,
) -> HeatLevel:
    """Graduated heat classification with the gross-exposure backstop.

    Verbatim order (portfolio_heat.py:102-107): the backstop fires first —
    gross exposure reaching the critical threshold forces CRITICAL — then
    the primary metric (risk-at-stop) is classified with inclusive ``>=``
    boundaries critical → hot → warm → cool (:18-26).
    """
    if gross_exposure_pct >= thresholds.critical:
        return HeatLevel.CRITICAL
    if risk_at_stop_pct >= thresholds.critical:
        return HeatLevel.CRITICAL
    if risk_at_stop_pct >= thresholds.hot:
        return HeatLevel.HOT
    if risk_at_stop_pct >= thresholds.warm:
        return HeatLevel.WARM
    return HeatLevel.COOL


def measure_portfolio_heat(
    positions: Sequence[OpenPositionRisk],
    balance: float,
    thresholds: HeatThresholds,
) -> tuple[HeatExposure, HeatLevel]:
    """One-call heat measurement (legacy ``calculate_portfolio_heat`` :43-117).

    Returns ``(exposure, level)`` — the level combines the exposure metrics
    with the graduated classification exactly like the legacy dict's
    ``heat_level`` field.
    """
    exposure = compute_heat_exposure(positions, balance)
    level = classify_heat(
        exposure.risk_at_stop_pct, exposure.gross_exposure_pct, thresholds
    )
    return exposure, level
