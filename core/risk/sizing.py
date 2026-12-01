"""Risk-budget position sizing — zero I/O (P0-5, architecture rule C1).

Implements the Master Plan §4.4 derivation chain verbatim (FIX-C2): size is
derived from the risk budget — never the reverse. This replaces the legacy
``agents/risk_management/dynamic_sizer.py`` chain, which composed the size
from the ceilings themselves (``MAX_POSITION_SIZE_PCT`` x confidence x
volatility x heat x streak) — the inverted direction FIX-C2 abolishes. The
legacy chain is NOT ported; only the §4.4 chain exists here (zero Kelly
logic anywhere in the new path — the governing grep of this session).

The §4.4 chain, step by step (no step added, none removed):

1. ``risk_cash  = equity x fraction``                                (2% default)
2. ``stop_dist  = max(atr14 x atr_stop_multiplier,
                      price x min_stop_pct_of_price)``                (stop floor)
3. ``qty        = risk_cash / stop_dist``                (the only base derivation)
4. ``worst_case = stop_dist + price x worst_case_buffer_bps / 10000``
5. ``qty        = min(qty, risk_cash / worst_case)``     (re-anchor on worst case)
6. ``notional   = qty x price``
7. ``notional   = min(notional, equity x max_notional_pct_of_equity)`` (shrink-only)
8. ``qty_final  = floor to the 3-decimal Alpaca fractional grid``
9. reject when ``notional < min_notional`` (9b) or
   ``stop_dist < min_stop_to_spread_k x spread`` (9a)

Documented interpretations (SESSION-P0-5 §3, rule H5):
1. Step 8 floors instead of rounding to nearest: after step 5 the quantity
   sits exactly on the ``risk_cash`` boundary, so any upward rounding would
   violate the governing FIX-C2 acceptance property "rounding never raises
   the worst-case stop loss above ``risk_cash``".
2. The §4.4 constants ``x 1.2`` (``atr_stop_multiplier``) and ``0.4%`` of
   price (``min_stop_pct_of_price``) live in ``params.yaml`` (``risk.sizing``,
   v0.3.0) — R5 forbids magic numbers in code; the equation is unchanged.
3. The reject conditions are independent; each is evaluated fail-fast as
   soon as its inputs exist (9a before the divisions, 9b after rounding).
4. :func:`detect_stop_anomaly` is a pure classifier — it returns the
   verdict and the overage; writing the ``STOP_EXECUTION_ANOMALY`` event
   log is caller duty (C1 forbids I/O here; pipeline does it from P0-6).
5. The step-7 ceiling is applied as the equivalent quantity bound
   ``equity x max_notional_pct_of_equity / price`` so every step stays in
   share units until the final rounding — mathematically identical to
   §4.4's ``min`` on notional (and it can only shrink, FIX-A4).

Contract (C1/C6): inputs are floats/ints, outputs are frozen dataclasses;
no DB/HTTP/file/time access; identical inputs always yield identical
outputs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.config.params import Params

__all__ = [
    "ALPACA_FRACTIONAL_DECIMALS",
    "REJECT_NOTIONAL_BELOW_MIN",
    "REJECT_STOP_DIST_BELOW_QUALITY_FLOOR",
    "STOP_EXECUTION_ANOMALY",
    "SizingConfig",
    "SizingDecision",
    "StopAnomalyVerdict",
    "compute_position_size",
    "detect_stop_anomaly",
]

#: Alpaca fractional-share precision (§4.4: "3 خانات عشرية") — a platform
#: constraint, not a tunable risk threshold, hence a named constant here.
ALPACA_FRACTIONAL_DECIMALS: int = 3

#: Event name the caller logs when an actual post-fill stop loss exceeds the
#: risk budget (§4.4: reviewed manually, never corrected silently).
STOP_EXECUTION_ANOMALY: str = "STOP_EXECUTION_ANOMALY"

#: Classified reject reason: the stop distance fails the quality floor
#: (§4.4 step 9a: ``stop_dist < min_stop_to_spread_k x spread``).
REJECT_STOP_DIST_BELOW_QUALITY_FLOOR = "stop_dist_below_quality_floor"

#: Classified reject reason: the final order is below the minimum fractional
#: notional (§4.4 step 9b: ``notional < min_notional``).
REJECT_NOTIONAL_BELOW_MIN = "notional_below_min_notional"


@dataclass(frozen=True)
class SizingConfig:
    """Mandatory sizing thresholds (params ``risk.sizing``/``risk.position``/
    ``risk.risk_per_trade``).

    Mirrors the validation of ``core/config/params.py`` so a directly
    constructed instance is fail-closed too: fraction in ``(0, 0.05]``; the
    buffer, spread multiple and ATR multiplier positive; the price-floor
    percentage and notional ceiling in ``(0, 1]``; ``min_notional`` positive.

    Raises:
        ValueError: on any violated invariant.
    """

    fraction: float
    worst_case_buffer_bps: int
    min_stop_to_spread_k: float
    atr_stop_multiplier: float
    min_stop_pct_of_price: float
    max_notional_pct_of_equity: float
    min_notional: float

    def __post_init__(self) -> None:
        if not 0 < self.fraction <= 0.05:
            raise ValueError(f"fraction must be in (0, 0.05], got {self.fraction}")
        if self.worst_case_buffer_bps <= 0:
            raise ValueError(
                f"worst_case_buffer_bps must be > 0, got {self.worst_case_buffer_bps}"
            )
        if self.min_stop_to_spread_k <= 0:
            raise ValueError(
                f"min_stop_to_spread_k must be > 0, got {self.min_stop_to_spread_k}"
            )
        if self.atr_stop_multiplier <= 0:
            raise ValueError(
                f"atr_stop_multiplier must be > 0, got {self.atr_stop_multiplier}"
            )
        if not 0 < self.min_stop_pct_of_price <= 1.0:
            raise ValueError(
                "min_stop_pct_of_price must be in (0, 1], "
                f"got {self.min_stop_pct_of_price}"
            )
        if not 0 < self.max_notional_pct_of_equity <= 1.0:
            raise ValueError(
                "max_notional_pct_of_equity must be in (0, 1], "
                f"got {self.max_notional_pct_of_equity}"
            )
        if self.min_notional <= 0:
            raise ValueError(f"min_notional must be > 0, got {self.min_notional}")

    @classmethod
    def from_params(cls, params: Params) -> SizingConfig:
        """Build the config from the validated params tree (R5 — one source)."""
        return cls(
            fraction=params.risk.risk_per_trade.fraction,
            worst_case_buffer_bps=params.risk.sizing.worst_case_buffer_bps,
            min_stop_to_spread_k=params.risk.sizing.min_stop_to_spread_k,
            atr_stop_multiplier=params.risk.sizing.atr_stop_multiplier,
            min_stop_pct_of_price=params.risk.sizing.min_stop_pct_of_price,
            max_notional_pct_of_equity=(
                params.risk.position.max_notional_pct_of_equity
            ),
            min_notional=params.risk.position.min_notional,
        )


@dataclass(frozen=True)
class SizingDecision:
    """Outcome of the §4.4 chain with every intermediate value for tracing.

    Reject reasons are the classified module constants
    (``REJECT_STOP_DIST_BELOW_QUALITY_FLOOR`` / ``REJECT_NOTIONAL_BELOW_MIN``).
    When ``accepted=False`` the tradable outputs (``qty_final``,
    ``notional``, ``worst_case_loss``) are ``0.0`` while the intermediates
    computed up to the failing check stay populated for the decision trace
    and the session worksheet.
    """

    accepted: bool
    reason: str  # "" when accepted; classified reject reason otherwise
    risk_cash: float  # step 1
    stop_dist: float  # step 2
    worst_case_dist: float  # step 4
    qty_risk_budget: float  # step 3: risk_cash / stop_dist
    qty_worst_case: float  # step 5 bound: risk_cash / worst_case_dist
    qty_capped: float  # after the shrink-only notional ceiling (step 7)
    qty_final: float  # floor-rounded to the Alpaca grid (step 8); 0.0 if rejected
    notional: float  # qty_final x price (step 6 on the final quantity)
    worst_case_loss: float  # qty_final x worst_case_dist — the FIX-C2 invariant


def compute_position_size(
    equity: float,
    price: float,
    atr14: float,
    spread: float,
    config: SizingConfig,
) -> SizingDecision:
    """Derive the position size from the risk budget (§4.4 verbatim, FIX-C2).

    Args:
        equity: Reference equity the percentages derive from (> 0).
        price: Current entry price (> 0).
        atr14: ATR(14) of the execution timeframe (>= 0; a zero ATR falls
            through to the price-percentage stop-distance floor).
        spread: Current bid-ask spread (>= 0).
        config: Thresholds from ``params.yaml`` (mandatory).

    Returns:
        :class:`SizingDecision` — accepted with the tradable quantity, or a
        classified rejection (never an exception for an unwelcome number).

    Raises:
        ValueError: on non-finite or out-of-domain inputs (fail-closed input
            validation — a rejected TRADE is a decision, a rejected INPUT
            is a bug).
    """
    for name, value in (("equity", equity), ("price", price)):
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be a finite value > 0, got {value}")
    if not math.isfinite(atr14) or atr14 < 0:
        raise ValueError(f"atr14 must be a finite value >= 0, got {atr14}")
    if not math.isfinite(spread) or spread < 0:
        raise ValueError(f"spread must be a finite value >= 0, got {spread}")

    # Step 1 (risk budget) and step 2 (stop distance with its price floor).
    risk_cash = equity * config.fraction
    stop_dist = max(
        atr14 * config.atr_stop_multiplier,
        price * config.min_stop_pct_of_price,
    )

    # Step 9a — quality floor: the stop must clear k x spread (interpretation 3).
    if stop_dist < config.min_stop_to_spread_k * spread:
        return SizingDecision(
            accepted=False,
            reason=REJECT_STOP_DIST_BELOW_QUALITY_FLOOR,
            risk_cash=risk_cash,
            stop_dist=stop_dist,
            worst_case_dist=stop_dist + price * (config.worst_case_buffer_bps / 10000),
            qty_risk_budget=risk_cash / stop_dist,
            qty_worst_case=0.0,
            qty_capped=0.0,
            qty_final=0.0,
            notional=0.0,
            worst_case_loss=0.0,
        )

    # Steps 3-5: the only base derivation, then re-anchor on the worst case.
    qty_risk_budget = risk_cash / stop_dist
    worst_case_dist = stop_dist + price * (config.worst_case_buffer_bps / 10000)
    qty_worst_case = risk_cash / worst_case_dist
    qty = min(qty_risk_budget, qty_worst_case)

    # Steps 6-7: the notional ceiling can only shrink (FIX-A4) — applied as
    # the equivalent quantity bound (interpretation 5).
    qty_capped = min(qty, (equity * config.max_notional_pct_of_equity) / price)

    # Step 8: floor to the Alpaca fractional grid (interpretation 1).
    qty_final = _floor_to_grid(qty_capped)

    # Step 9b — minimum fractional notional on the final order.
    notional = qty_final * price
    if notional < config.min_notional:
        return SizingDecision(
            accepted=False,
            reason=REJECT_NOTIONAL_BELOW_MIN,
            risk_cash=risk_cash,
            stop_dist=stop_dist,
            worst_case_dist=worst_case_dist,
            qty_risk_budget=qty_risk_budget,
            qty_worst_case=qty_worst_case,
            qty_capped=qty_capped,
            qty_final=0.0,
            notional=0.0,
            worst_case_loss=0.0,
        )

    return SizingDecision(
        accepted=True,
        reason="",
        risk_cash=risk_cash,
        stop_dist=stop_dist,
        worst_case_dist=worst_case_dist,
        qty_risk_budget=qty_risk_budget,
        qty_worst_case=qty_worst_case,
        qty_capped=qty_capped,
        qty_final=qty_final,
        notional=notional,
        worst_case_loss=qty_final * worst_case_dist,
    )


def _floor_to_grid(qty: float) -> float:
    """Floor a quantity onto the Alpaca fractional grid — never upward."""
    grid = 10**ALPACA_FRACTIONAL_DECIMALS
    return math.floor(qty * grid) / grid


@dataclass(frozen=True)
class StopAnomalyVerdict:
    """Outcome of the post-fill stop-loss audit (§4.4 STOP_EXECUTION_ANOMALY).

    ``is_anomaly`` is true only when the actual loss strictly exceeds the
    risk budget (§4.4: "خسارة أكبر من risk_cash"). The caller logs
    ``event`` (the verbatim event name) and routes the case to manual
    review — there is no silent correction. Writing the log is caller duty
    (interpretation 4).
    """

    event: str  # STOP_EXECUTION_ANOMALY when anomalous, "" otherwise
    is_anomaly: bool
    actual_loss: float  # loss magnitude (money lost, >= 0)
    risk_cash: float
    overage: float  # actual_loss - risk_cash; 0.0 when not anomalous


def detect_stop_anomaly(actual_loss: float, risk_cash: float) -> StopAnomalyVerdict:
    """Classify a post-fill actual stop loss against the risk budget (§4.4).

    Args:
        actual_loss: Realized loss magnitude at the stop fill (money lost,
            ``>= 0`` — the caller converts a signed PnL before calling).
        risk_cash: The risk budget the position was sized against (``> 0``).

    Returns:
        :class:`StopAnomalyVerdict` — the verdict plus the exact overage.

    Raises:
        ValueError: if ``actual_loss < 0`` or ``risk_cash <= 0`` or either
            value is not finite (fail-closed).
    """
    if not math.isfinite(actual_loss) or actual_loss < 0:
        raise ValueError(f"actual_loss must be a finite value >= 0, got {actual_loss}")
    if not math.isfinite(risk_cash) or risk_cash <= 0:
        raise ValueError(f"risk_cash must be a finite value > 0, got {risk_cash}")
    if actual_loss > risk_cash:
        return StopAnomalyVerdict(
            event=STOP_EXECUTION_ANOMALY,
            is_anomaly=True,
            actual_loss=actual_loss,
            risk_cash=risk_cash,
            overage=actual_loss - risk_cash,
        )
    return StopAnomalyVerdict(
        event="",
        is_anomaly=False,
        actual_loss=actual_loss,
        risk_cash=risk_cash,
        overage=0.0,
    )
