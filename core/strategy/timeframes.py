"""Single reader of the strategy timeframe matrix (P0-11, FIX-A7).

The legacy path scattered the matrix across sources: a hardcoded
timeframe list (three frames) in ``shared/risk_constants.py`` consumed
by the scan, an AI prompt hardcoding its own bullish-frame count plus a
``1d`` row that was always N/A, and docs claiming yet another mix.
FIX-A7 replaces all of that with one matrix defined in ``params.yaml``
(``strategy.execution_timeframes`` for signal generation,
``strategy.context_timeframes`` for regime/bias context only) and ONE
reader — this module. Every consumer (the analyzer prompt today, the
pipeline and the backtester later) builds the matrix here; no timeframe
literal may be hardcoded anywhere in the new path (success-criterion
grep gate).

C1 purity (P0-16-F1 — debt-ledger 154): this module reads NO parameters
file. The old version imported ``core.config.params.get_params`` and
read ``params.yaml`` on first call — a literal C1 violation ("لا قراءة
ملفات" inside ``strategy/``) that the text-based purity guards could not
see because it looked like an ordinary import. The matrix now arrives as
an ARGUMENT from the calling layer, which already holds the validated
params object (composition-root injection, C6); this package no longer
knows that a config layer exists, and
``core/strategy/tests/test_no_params_reads.py`` enforces that with an AST
scan over every production module here.

The disjointness of the two lists (the exact legacy defect class: a
context frame appearing as executable) is enforced at params load time by
the ``Strategy`` model validator AND re-checked here on whatever object
the caller injects — a hand-built or foreign source cannot smuggle an
overlap in (R2: fail closed, and raising is the closed direction).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["StrategyTimeframes", "TimeframeMatrix", "timeframe_matrix"]


class StrategyTimeframes(Protocol):
    """The two fields this package needs from the params object — no import.

    Structural (duck-typed) injection: the composition layer passes
    ``params.strategy`` and this module never names the config type. The
    members are read-only properties so an ordinary dataclass/model with
    ``list[str]`` fields satisfies the protocol (a mutable attribute would
    require an exact type match and reject it).
    """

    @property
    def execution_timeframes(self) -> Sequence[str]: ...

    @property
    def context_timeframes(self) -> Sequence[str]: ...


@dataclass(frozen=True)
class TimeframeMatrix:
    """The validated matrix: execution frames vs context-only frames."""

    execution: tuple[str, ...]
    context: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.execution:
            raise ValueError("execution timeframes must not be empty")
        overlap = set(self.execution) & set(self.context)
        if overlap:
            raise ValueError(
                "execution and context timeframes must be disjoint "
                f"(context frames are never executable): {sorted(overlap)}"
            )


def timeframe_matrix(strategy: StrategyTimeframes) -> TimeframeMatrix:
    """Build the matrix from the caller's params object (the only entry point).

    Args:
        strategy: the injected ``params.strategy``-shaped object — any
            object exposing the two frame lists (duck-typed, C6).

    Returns:
        An immutable :class:`TimeframeMatrix`; both lists as tuples.

    Raises:
        ValueError: empty execution list, or execution/context overlap.
    """
    return TimeframeMatrix(
        execution=tuple(strategy.execution_timeframes),
        context=tuple(strategy.context_timeframes),
    )
