"""Risk limit checks — zero I/O (P0-4, architecture rule C1).

Pure port of the limit math scattered across the legacy risk agents
(``agents/orchestrator/risk_manager.py``, ``agents/risk_management/dynamic_sizer.py``)
for the new core, consumed identically by trading-core and the backtester
(golden rule C2).

Concurrency semantics are verbatim (risk_manager.py:273): a NEW entry is
blocked when ``open_count >= limit``. The notional ceiling implements §4.4
verbatim: it can only shrink a position, never enlarge one (FIX-A4) — in the
new path it supersedes the legacy per-trade capital caps, which are never
read here (FIX-A3: the single concurrency constant is
``params.risk.position.max_concurrent`` = 4).

Documented deviations from the legacy functions (SESSION-P0-4 §2/§6):
1. Every threshold is a mandatory :class:`RiskLimits` argument read from
   ``params.yaml`` (``risk.position`` / ``risk.stops``) instead of legacy
   ``shared/risk_constants`` imports (R5).
2. Numbers are floats (params-native); the legacy used ``Decimal``.
3. The legacy functions were I/O-coupled (portfolio/trades queries); only
   their math is ported — data access belongs to the future pipeline
   adapters (P0-6/P0-14).
4. The legacy circuit breaker evaluated a single daily ratio; the new path
   evaluates the params halt ladder (§4.3: 5% daily / 10% weekly / 25% kill)
   with severity ordering kill > weekly > daily.

Contract (C1/C6): inputs are floats/ints, outputs are dataclasses; no
DB/HTTP/file/time access; identical inputs always yield identical outputs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.config.params import Params

__all__ = [
    "HaltLevel",
    "LimitDecision",
    "RiskLimits",
    "apply_notional_cap",
    "check_concurrent_positions",
    "evaluate_halts",
    "is_three_losing_days_pause",
]


class HaltLevel(StrEnum):
    """Severity ladder of the circuit breakers (§4.5 L1-L3)."""

    NONE = "none"
    DAILY = "daily"
    WEEKLY = "weekly"
    KILL = "kill"


@dataclass(frozen=True)
class RiskLimits:
    """Mandatory risk-limit thresholds (params ``risk.position``/``risk.stops``).

    Mirrors the validation of ``core/config/params.py`` so a directly
    constructed instance is fail-closed too:

    - ``max_concurrent >= 1``;
    - ``0 < max_notional_pct_of_equity <= 1`` and ``min_notional``-style
      positives enforced at the loader;
    - the halt ladder satisfies ``0 < daily < weekly < kill <= 1``.

    Raises:
        ValueError: on any violated invariant.
    """

    max_concurrent: int
    max_notional_pct_of_equity: float
    daily_halt_pct: float
    weekly_halt_pct: float
    kill_switch_pct: float
    three_losing_days_pause: bool

    def __post_init__(self) -> None:
        if self.max_concurrent < 1:
            raise ValueError(f"max_concurrent must be >= 1, got {self.max_concurrent}")
        if not 0 < self.max_notional_pct_of_equity <= 1.0:
            raise ValueError(
                "max_notional_pct_of_equity must be in (0, 1], "
                f"got {self.max_notional_pct_of_equity}"
            )
        if not (
            0 < self.daily_halt_pct < self.weekly_halt_pct < self.kill_switch_pct <= 1.0
        ):
            raise ValueError(
                "halt thresholds must satisfy 0 < daily_halt_pct < "
                "weekly_halt_pct < kill_switch_pct <= 1, got "
                f"{self.daily_halt_pct}/{self.weekly_halt_pct}/{self.kill_switch_pct}"
            )

    @classmethod
    def from_params(cls, params: Params) -> RiskLimits:
        """Build the limits from the validated params tree (R5 — one source)."""
        return cls(
            max_concurrent=params.risk.position.max_concurrent,
            max_notional_pct_of_equity=(
                params.risk.position.max_notional_pct_of_equity
            ),
            daily_halt_pct=params.risk.stops.daily_halt_pct,
            weekly_halt_pct=params.risk.stops.weekly_halt_pct,
            kill_switch_pct=params.risk.stops.kill_switch_pct,
            three_losing_days_pause=(params.risk.stops.three_losing_days == "pause"),
        )


@dataclass(frozen=True)
class LimitDecision:
    """Outcome of a limit check (allow/block with a classified reason)."""

    allowed: bool
    reason: str  # "" when allowed; classified reject reason otherwise


def check_concurrent_positions(open_count: int, limits: RiskLimits) -> LimitDecision:
    """Block a NEW entry when the open-position count reached the cap.

    Legacy semantics verbatim (risk_manager.py:273): ``open_count >= limit``
    blocks. FIX-A3: the only concurrency limit in the new path is
    ``params.risk.position.max_concurrent`` — per-asset-class caps are not
    ported (they never existed in the legacy code either, audit §15).

    Args:
        open_count: Currently open positions (DB/adapter responsibility).
        limits: Thresholds from ``params.yaml`` (mandatory).

    Returns:
        :class:`LimitDecision` — allowed/rejected with a classified reason.

    Raises:
        ValueError: if ``open_count`` is negative (fail-closed input).
    """
    if open_count < 0:
        raise ValueError(f"open_count must be >= 0, got {open_count}")
    if open_count >= limits.max_concurrent:
        return LimitDecision(
            allowed=False,
            reason=(
                "max_concurrent_positions reached "
                f"({open_count}/{limits.max_concurrent})"
            ),
        )
    return LimitDecision(allowed=True, reason="")


def apply_notional_cap(notional: float, equity: float, limits: RiskLimits) -> float:
    """Apply the secondary notional ceiling — shrink-only (FIX-A4, §4.4).

    ``notional = min(notional, equity * max_notional_pct_of_equity)``: the
    ceiling may only reduce an oversized position and is never allowed to
    enlarge one (the governing test of this module pins that property).
    The risk-budget derivation itself belongs to sizing (P0-5); this
    primitive is that chain's final shrink step.

    Args:
        notional: Proposed position notional (quantity x price).
        equity: Reference equity the percentage derives from.
        limits: Thresholds from ``params.yaml`` (mandatory).

    Returns:
        The capped notional (``>= 0``, ``<=`` both the input and the cap).

    Raises:
        ValueError: if ``notional < 0`` or ``equity <= 0`` (fail-closed).
    """
    if notional < 0:
        raise ValueError(f"notional must be >= 0, got {notional}")
    if equity <= 0:
        raise ValueError(f"equity must be > 0, got {equity}")
    return min(notional, equity * limits.max_notional_pct_of_equity)


def evaluate_halts(
    daily_pnl: float,
    weekly_pnl: float,
    equity: float,
    limits: RiskLimits,
) -> HaltLevel:
    """Most severe halt level triggered by the daily/weekly PnL (§4.5 L1-L3).

    Losses are negative PnL values; thresholds are fractions of equity (the
    params halt ladder 5% / 10% / 25%). Severity ordering: KILL wins as soon
    as either window breaches the kill threshold (§4.3: freeze everything
    and close all); otherwise WEEKLY, otherwise DAILY, otherwise NONE.
    Boundary semantics are ``>=`` on the loss fraction — a loss of exactly
    the threshold halts, mirroring the legacy circuit-breaker comparison
    (risk_manager.py:421-423).

    Args:
        daily_pnl: Realized+unrealized PnL of the current session.
        weekly_pnl: PnL of the rolling week (week-start duty of the caller).
        equity: Reference equity the percentages derive from.
        limits: Thresholds from ``params.yaml`` (mandatory).

    Returns:
        The most severe :class:`HaltLevel` triggered.

    Raises:
        ValueError: if ``equity <= 0`` (fail-closed).
    """
    if equity <= 0:
        raise ValueError(f"equity must be > 0, got {equity}")
    daily_loss_pct = -daily_pnl / equity
    weekly_loss_pct = -weekly_pnl / equity
    if (
        daily_loss_pct >= limits.kill_switch_pct
        or weekly_loss_pct >= limits.kill_switch_pct
    ):
        return HaltLevel.KILL
    if weekly_loss_pct >= limits.weekly_halt_pct:
        return HaltLevel.WEEKLY
    if daily_loss_pct >= limits.daily_halt_pct:
        return HaltLevel.DAILY
    return HaltLevel.NONE


def is_three_losing_days_pause(
    recent_daily_pnl: Sequence[float], limits: RiskLimits
) -> bool:
    """Pause rule §4.3: three consecutive losing days block new entries.

    ``recent_daily_pnl`` is the daily PnL series ordered oldest → newest;
    the rule examines the last three entries. A breakeven day (``0.0``)
    breaks the streak. When ``limits.three_losing_days_pause`` is disabled
    the rule never fires (params locks it to enabled today).

    Args:
        recent_daily_pnl: Daily PnL values, oldest first.
        limits: Thresholds from ``params.yaml`` (mandatory).

    Returns:
        ``True`` when the last three days are all strict losses.

    Raises:
        ValueError: if any PnL value is not finite (fail-closed input).
    """
    for value in recent_daily_pnl:
        if not math.isfinite(value):
            raise ValueError(f"daily PnL must be finite, got {value}")
    if not limits.three_losing_days_pause:
        return False
    if len(recent_daily_pnl) < 3:
        return False
    return all(pnl < 0 for pnl in recent_daily_pnl[-3:])
