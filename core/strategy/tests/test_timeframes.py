"""Timeframe-matrix tests (P0-11 FIX-A7 acceptance; re-shaped in P0-16-F1).

The reader must return exactly the matrix defined in ``params.yaml``
(``strategy.execution_timeframes`` / ``strategy.context_timeframes``) —
no literals of its own. Since the C1 fix (debt-ledger 154) the matrix is
INJECTED: these tests therefore exercise the real repository params object
(the calling layer's role) and a hand-built stand-in whose distinct matrix
must flow through unchanged.

The disjointness of the two lists — the legacy defect class where the
context frame ``1d`` appeared as executable — is asserted on the repo
matrix and, separately, on a hand-built overlapping source that must be
REFUSED (a test that fails if the re-check disappears).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from core.config.params import get_params
from core.strategy.timeframes import (
    StrategyTimeframes,
    TimeframeMatrix,
    timeframe_matrix,
)


def _stand_in(execution: list[str], context: list[str]) -> StrategyTimeframes:
    """A params.strategy-shaped object — what the calling layer injects."""
    return cast(
        "StrategyTimeframes",
        SimpleNamespace(execution_timeframes=execution, context_timeframes=context),
    )


class TestMatrixFromInjectedParams:
    def test_execution_timeframes_match_params(self) -> None:
        matrix = timeframe_matrix(get_params().strategy)
        assert matrix.execution == tuple(get_params().strategy.execution_timeframes)

    def test_context_timeframes_match_params(self) -> None:
        matrix = timeframe_matrix(get_params().strategy)
        assert matrix.context == tuple(get_params().strategy.context_timeframes)

    def test_lists_returned_as_immutable_tuples(self) -> None:
        matrix = timeframe_matrix(get_params().strategy)
        assert isinstance(matrix.execution, tuple)
        assert isinstance(matrix.context, tuple)

    def test_repo_matrix_is_disjoint(self) -> None:
        matrix = timeframe_matrix(get_params().strategy)
        assert set(matrix.execution) & set(matrix.context) == set()

    def test_reader_follows_the_injected_source_not_literals(self) -> None:
        """A matrix the repo does NOT contain must flow through unchanged."""
        matrix = timeframe_matrix(_stand_in(["2m", "3m"], ["1w"]))
        assert matrix.execution == ("2m", "3m")
        assert matrix.context == ("1w",)

    def test_matrix_is_frozen(self) -> None:
        import dataclasses

        matrix = timeframe_matrix(_stand_in(["5m"], ["1d"]))
        assert dataclasses.is_dataclass(matrix)
        try:
            matrix.execution = ("1m",)  # type: ignore[misc]
        except dataclasses.FrozenInstanceError:
            return
        raise AssertionError("TimeframeMatrix must be frozen")


class TestDisjointnessIsEnforcedOnInjection:
    def test_overlapping_matrix_is_refused(self) -> None:
        # Exactly the legacy defect: the context frame sneaks in as executable.
        try:
            timeframe_matrix(_stand_in(["5m", "1d"], ["1d"]))
        except ValueError as exc:
            assert "disjoint" in str(exc)
            return
        raise AssertionError("overlapping matrix must raise ValueError")

    def test_empty_execution_matrix_is_refused(self) -> None:
        try:
            timeframe_matrix(_stand_in([], ["1d"]))
        except ValueError as exc:
            assert "empty" in str(exc)
            return
        raise AssertionError("empty execution matrix must raise ValueError")


class TestConstruction:
    def test_direct_construction_validates_too(self) -> None:
        assert TimeframeMatrix(execution=("5m",), context=("1d",)).context == ("1d",)
