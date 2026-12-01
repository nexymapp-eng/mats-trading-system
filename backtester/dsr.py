"""Deflated Sharpe Ratio — the multiplicity correction frozen by the P1-5-R3 charter.

Bailey & López de Prado (2014), "The Deflated Sharpe Ratio: Correcting for
Selection Bias, Backtest Overfitting, and Non-Normality" (Journal of Portfolio
Management, 40(5)). The charter (docs/agent-reports/CHARTER-P1-5-R3-repair-cycle.md)
freezes this module as the IS-gate selection statistic: a candidate hypothesis
passes only when ``deflated_sharpe_ratio(...) >= DSR_MIN`` (0.95), where the
benchmark SR0 is deflated by the number of documented attempts and the
dispersion of the recorded trial Sharpes.

Frozen conventions (quote the charter — do not tune):

- All Sharpe values in this module are PER-TRADE, not annualized; convert a
  backtester annualized Sharpe with :func:`trade_unit_sharpe`.
- ``n_trials`` is the mechanically-read attempt count N (every documented IS
  run: successful, aborted-but-documented, re-runs, within-hypothesis tweaks);
  ``trial_sharpes`` are the per-trade Sharpes of the recorded completed trials
  (at least 2 — fewer means dispersion is unestimable and every DSR is NaN,
  fail-closed).
- Skewness and kurtosis are the population (biased) estimators on the
  candidate's per-trade return series; kurtosis is Pearson (normal = 3).
- This module is mathematics (pure functions, no I/O, no params reads). The
  governing acceptance numbers (DSR_MIN and friends) live in
  ``backtester/cycle_gates.py`` quoting the charter.

Equations (charter §6, verbatim from the cited paper):

    SR        = mean(r) / std(r)                     (sample std, ddof=1)
    SR0       = sqrt(Var(SR_trials)) *
                ((1 - g) * Z^-1(1 - 1/N) + g * Z^-1(1 - 1/(N*e)))
                with g = Euler-Mascheroni, Z^-1 = standard normal inverse CDF
    DSR       = Z( (SR - SR0) * sqrt(T - 1) /
                   sqrt(1 - skew*SR + ((kurt - 1)/4) * SR^2) )
                with T = candidate trade count

Degenerate inputs return ``nan`` (never fabricated numbers): zero-variance
return series, unestimable trial dispersion, a non-positive variance term, or
fewer than two trades. A NaN DSR fails the IS gate (fail-closed, R2).
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
from scipy import stats

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "EULER_MASCHERONI",
    "deflated_sharpe_ratio",
    "expected_max_sharpe",
    "sharpe_ratio",
    "trade_unit_sharpe",
]

#: Euler-Mascheroni constant, quoted to double precision (paper uses gamma).
EULER_MASCHERONI: float = 0.5772156649015329


def _sharpe_from_array(arr: np.ndarray) -> float:
    """Internal: per-trade Sharpe on a validated float array (sample std)."""
    if arr.size < 2:
        raise ValueError("sharpe_ratio needs at least two observations")
    if float(arr.max()) == float(arr.min()):
        return math.nan
    sd = float(arr.std(ddof=1))
    if sd == 0.0:
        return math.nan
    return float(arr.mean()) / sd


def sharpe_ratio(returns: Sequence[float] | np.ndarray) -> float:
    """Per-trade Sharpe estimate on the raw return series (sample std, ddof=1).

    Returns ``nan`` when the series has zero variance (undefined, not zero).
    Raises ``ValueError`` for fewer than two observations (caller bug).
    """
    return _sharpe_from_array(np.asarray(returns, dtype=float))


def expected_max_sharpe(var_trials: float, n_trials: int) -> float:
    """SR0 — E[max SR] under the null, from the trials' dispersion.

    ``var_trials`` is the population variance (ddof=0) of the per-trade trial
    Sharpes; ``n_trials`` is the mechanical attempt count N. N = 1 means no
    selection happened: SR0 = 0 (the ordinary Sharpe test).
    """
    if n_trials < 1:
        raise ValueError("n_trials must be >= 1")
    if var_trials < 0:
        raise ValueError("var_trials must be >= 0")
    if n_trials == 1 or var_trials == 0.0:
        return 0.0
    z1 = stats.norm.ppf(1.0 - 1.0 / n_trials)
    z2 = stats.norm.ppf(1.0 - 1.0 / (n_trials * math.e))
    return math.sqrt(var_trials) * (
        (1.0 - EULER_MASCHERONI) * float(z1) + EULER_MASCHERONI * float(z2)
    )


def trade_unit_sharpe(annual_sharpe: float, years: float, trades: int) -> float:
    """Convert an annualized Sharpe to per-trade units (SR / sqrt(trades/years))."""
    if years <= 0:
        raise ValueError("years must be > 0")
    if trades < 2:
        raise ValueError("trades must be >= 2")
    periods_per_year = trades / years
    return float(annual_sharpe) / math.sqrt(periods_per_year)


def deflated_sharpe_ratio(
    returns: Sequence[float] | np.ndarray,
    trial_sharpes: Sequence[float],
    n_trials: int,
) -> float:
    """DSR of the candidate series against the recorded trial Sharpes.

    ``trial_sharpes`` (>= 2, else NaN) estimate Var(SR_trials); ``n_trials``
    must be at least ``len(trial_sharpes)`` — the mechanical count can never
    be smaller than the recorded trials (fail-closed).
    """
    if n_trials < len(trial_sharpes):
        raise ValueError(
            "n_trials cannot be smaller than the number of recorded trial sharpes"
        )
    if len(trial_sharpes) < 2:
        return math.nan

    arr = np.asarray(returns, dtype=float)
    # Defense in depth: NaN returns must surface, never corrupt silently.
    if not bool(np.isfinite(arr).all()):
        raise ValueError("return series contains non-finite values")
    sr = _sharpe_from_array(arr)
    if not math.isfinite(sr):
        return math.nan

    var_trials = float(np.var(np.asarray(trial_sharpes, dtype=float), ddof=0))
    sr0 = expected_max_sharpe(var_trials, n_trials)

    skew = float(stats.skew(arr, bias=True))
    kurt = float(stats.kurtosis(arr, fisher=False, bias=True))
    variance_term = 1.0 - skew * sr + ((kurt - 1.0) / 4.0) * sr * sr
    if variance_term <= 0.0:
        return math.nan

    t = float(arr.size)
    z = (sr - sr0) * math.sqrt(t - 1.0) / math.sqrt(variance_term)
    return float(stats.norm.cdf(z))
