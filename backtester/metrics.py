"""Performance metrics (§6.2, session P1-4).

The seven G1-v2 numbers, as pure functions (C1/C6): inputs are plain
sequences, outputs are numbers — no DB, HTTP, files, or clock. Every
threshold the gates compare against lives in the Master Plan (§6.5) or
``params.yaml`` (R5); this module owns no threshold, only the
definitions. Each definition carries its formula in its docstring (the
session spec criterion).

Conventions (fail-closed, R2):

- an empty input series carries no information: the function returns
  ``None`` (classified absence, never a misleading ``0.0``);
- a degenerate but well-formed input (zero variance, zero downside,
  an all-winning book) returns ``None`` or ``inf`` as documented per
  function — never a silent ``0.0`` that would read as "no edge";
- a malformed input (non-finite value, non-positive equity anchor,
  non-positive annualisation factor) is a caller bug and raises a
  classified ``ValueError``.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "cagr",
    "expectancy",
    "hit_rate",
    "max_drawdown",
    "profit_factor",
    "sharpe_ratio",
    "sortino_ratio",
]


def _checked(values: Sequence[float], name: str) -> list[float]:
    """Narrow a metric input to a list of finite floats (fail-closed).

    Raises:
        ValueError: on any non-finite entry (a NaN/inf inside a return
            or equity series is a caller bug, never a number to round
            away — R2).
    """
    checked = [float(v) for v in values]
    for i, v in enumerate(checked):
        if not math.isfinite(v):
            raise ValueError(f"{name}[{i}] must be finite, got {v!r}")
    return checked


def sharpe_ratio(returns: Sequence[float], periods_per_year: float) -> float | None:
    """Annualised Sharpe ratio, after costs.

    Formula: ``mean(r) / stdev(r, ddof=1) * sqrt(periods_per_year)``
    where ``r`` is the per-period return series *after* the §6.3 costs
    (the costs live in the fills layer, so every series arriving here
    is already net). G1-v2 condition 3 requires ``>= 1.0`` on OOS.

    Returns ``None`` when the ratio is undefined: fewer than two
    observations, or zero sample variance (a flat series has no unit
    of risk to scale by — ``None``, not ``0.0``).
    """
    if periods_per_year <= 0:
        raise ValueError(f"periods_per_year must be > 0, got {periods_per_year}")
    data = _checked(returns, "returns")
    n = len(data)
    if n < 2:
        return None
    mean = sum(data) / n
    var = sum((x - mean) ** 2 for x in data) / (n - 1)
    std = math.sqrt(var)
    if std == 0.0:
        return None
    return mean / std * math.sqrt(periods_per_year)


def sortino_ratio(
    returns: Sequence[float], periods_per_year: float, target: float = 0.0
) -> float | None:
    """Annualised Sortino ratio (downside-risk Sharpe).

    Formula: ``(mean(r) - target) / downside_dev * sqrt(periods)``
    with ``downside_dev = sqrt(mean(min(0, r - target)^2))`` — only
    the below-target deviations enter the denominator.

    Returns ``None`` on an empty series or when the downside
    deviation is zero (no below-target observation — there is no
    downside unit to scale by).
    """
    if periods_per_year <= 0:
        raise ValueError(f"periods_per_year must be > 0, got {periods_per_year}")
    if not math.isfinite(target):
        raise ValueError(f"target must be finite, got {target!r}")
    data = _checked(returns, "returns")
    n = len(data)
    if n == 0:
        return None
    downside = math.sqrt(sum(min(0.0, x - target) ** 2 for x in data) / n)
    if downside == 0.0:
        return None
    mean = sum(data) / n
    return (mean - target) / downside * math.sqrt(periods_per_year)


def profit_factor(pnls: Sequence[float]) -> float | None:
    """Profit Factor: ``gross_profit / gross_loss`` (losses as positive).

    ``gross_profit = sum(pnl > 0)``; ``gross_loss = sum(-pnl < 0)``.
    G1-v2 condition 2 requires ``>= 1.30`` on OOS.

    Returns ``None`` on an empty book or a book with no wins and no
    losses (all-flat carries no information); ``inf`` on a book with
    wins and zero losses (unbounded, classified — never a large
    literal); ``0.0`` on a book with losses and zero wins.
    """
    data = _checked(pnls, "pnls")
    if not data:
        return None
    gross_profit = sum(p for p in data if p > 0.0)
    gross_loss = sum(-p for p in data if p < 0.0)
    if gross_profit == 0.0 and gross_loss == 0.0:
        return None
    if gross_loss == 0.0:
        return math.inf
    return gross_profit / gross_loss


def max_drawdown(equity: Sequence[float]) -> float | None:
    """Maximum drawdown as a non-positive fraction of the running peak.

    Formula over the equity curve ``e``: with ``peak[i] = max(e[:i+1])``,
    ``drawdown[i] = e[i] / peak[i] - 1``; the metric is ``min(drawdown)``.
    G1-v2 condition 4 requires ``|maxdd| <= 0.15`` (the 15% bound is the
    §6.5 literal; this module only measures, the gate compares).

    Returns ``None`` on an empty curve, ``0.0`` on a curve that never
    falls below its running peak.
    """
    data = _checked(equity, "equity")
    if not data:
        return None
    for i, v in enumerate(data):
        if v <= 0.0:
            raise ValueError(f"equity[{i}] must be > 0, got {v!r}")
    peak = data[0]
    worst = 0.0
    for v in data:
        if v > peak:
            peak = v
        drawdown = v / peak - 1.0
        if drawdown < worst:
            worst = drawdown
    return worst


def cagr(equity: Sequence[float], years: float) -> float | None:
    """Compound annual growth rate over the equity curve.

    Formula: ``(end / start) ** (1 / years) - 1`` with ``start`` and
    ``end`` the first and last equity points.
    """
    if not math.isfinite(years):
        raise ValueError(f"years must be finite, got {years!r}")
    if years <= 0.0:
        return None
    data = _checked(equity, "equity")
    if not data:
        return None
    start = data[0]
    end = data[-1]
    if start <= 0.0:
        raise ValueError(f"equity start must be > 0, got {start!r}")
    if end <= 0.0:
        raise ValueError(f"equity end must be > 0, got {end!r}")
    return (end / start) ** (1.0 / years) - 1.0


def hit_rate(pnls: Sequence[float]) -> float | None:
    """Hit rate: fraction of trades with ``pnl > 0`` (flat is not a win)."""
    data = _checked(pnls, "pnls")
    if not data:
        return None
    wins = sum(1 for p in data if p > 0.0)
    return wins / len(data)


def expectancy(pnls: Sequence[float]) -> float | None:
    """Expectancy: mean PnL per trade (after the §6.3 costs).

    G1-v2 condition 5 requires expectancy above 1.5x the per-trade
    cost load; the cost load itself is measured from the fills layer,
    this module only averages.
    """
    data = _checked(pnls, "pnls")
    if not data:
        return None
    return sum(data) / len(data)
