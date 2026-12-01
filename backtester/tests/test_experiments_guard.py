"""P1-5 guard tests — no experiment starts without a pre-declared hypothesis.

Unit tests run against a recording fake connection (no database, no
network); the integration test (marker ``integration``, deselected by
default per pyproject) proves the same module flow against the live server
under the real ACLs and leaves the append-only registry exactly as it found
it: every statement runs inside one transaction whose commit is withheld,
so the final rollback erases the drill.

MEM-030 habit: no name here carries textual-I/O vocabulary even though the
metrics purity guard only reads metrics.py/report.py.
"""

from __future__ import annotations

import os
import uuid
from datetime import date
from typing import TYPE_CHECKING, Any

import pytest
from core.data.db import connect as db_connect

if TYPE_CHECKING:
    from collections.abc import Sequence

from backtester.experiments import (
    _INSERT_DECLARATION_SQL,
    _INSERT_IS_RESULT_SQL,
    _INSERT_OOS_RESULT_SQL,
    _SELECT_DECLARATION_SQL,
    ExperimentDeclaration,
    ExperimentNotDeclaredError,
    ExperimentResult,
    declare_experiment,
    main,
    require_declaration,
    run_guarded,
)

_DECLARATION_ROW = (
    "uuid-1",
    "EXP-TEST-001",
    "as-is strategy shows PF >= 1.3 in-sample",
    "params.strategy.min_score",
    "65",
    "65",
    "baseline IS run — params unchanged",
    "sha256:test",
    date(2026, 9, 18),
)


def _declaration() -> ExperimentDeclaration:
    return ExperimentDeclaration(
        experiment_id="EXP-TEST-001",
        hypothesis="as-is strategy shows PF >= 1.3 in-sample",
        changed_param="params.strategy.min_score",
        old_value="65",
        new_value="65",
        reason="baseline IS run — params unchanged",
        params_fingerprint="sha256:test",
        experiment_date=date(2026, 9, 18),
    )


def _result(kind: str = "is_result", verdict: str = "adopted") -> ExperimentResult:
    return ExperimentResult(
        verdict=verdict,
        result_payload={"profit_factor": 1.41, "run_end": "2025-06-30"},
        result_kind=kind,
        report_path="docs/agent-artifacts/P1-5/EXP-TEST-001.md",
    )


class _FakeCursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None


class _RecordingConn:
    """The narrow _Db surface — records every statement (unit tests)."""

    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self.statements: list[tuple[str, Sequence[object] | None]] = []
        self._rows = rows or []
        self.commits = 0

    def execute(
        self, query: str, params: Sequence[object] | None = None
    ) -> _FakeCursor:
        self.statements.append((query, params))
        return _FakeCursor(self._rows)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


_LIFTER = [  # every literal statement the module may execute
    _INSERT_DECLARATION_SQL,
    _SELECT_DECLARATION_SQL,
    _INSERT_IS_RESULT_SQL,
    _INSERT_OOS_RESULT_SQL,
]


class TestGuardRefusal:
    def test_run_without_declaration_refuses_and_never_runs(self) -> None:
        """Criterion 1 — the FIX-C8 refusal, the runner is never invoked."""
        conn = _RecordingConn(rows=[])
        called: list[object] = []

        def runner(declaration: ExperimentDeclaration) -> ExperimentResult:
            called.append(declaration)
            return _result()

        with pytest.raises(ExperimentNotDeclaredError):
            run_guarded(conn, "EXP-TEST-404", runner)
        assert called == [], "the runner must never run behind a gap"

    def test_cli_refusal_exit_code_2(self) -> None:
        exit_code = main(
            ["run", "--experiment-id", "EXP-TEST-404", "--dsn", "dsn"],
            open_connection=lambda _dsn: _RecordingConn(rows=[]),
        )
        assert exit_code == 2

    def test_refusal_precedes_runner_wiring_check(self) -> None:
        """Exit 2 (no declaration) even when no runner is wired (exit 3)."""
        exit_code = main(
            ["run", "--experiment-id", "EXP-TEST-404", "--dsn", "dsn"],
            open_connection=lambda _dsn: _RecordingConn(rows=[]),
            runner=None,
        )
        assert exit_code == 2


class TestGuardedFlow:
    def test_declared_run_appends_result_row(self) -> None:
        conn = _RecordingConn(rows=[_DECLARATION_ROW])
        seen: list[ExperimentDeclaration] = []

        def runner(declaration: ExperimentDeclaration) -> ExperimentResult:
            seen.append(declaration)
            return _result()

        result = run_guarded(conn, "EXP-TEST-001", runner)
        assert result.verdict == "adopted"
        assert len(seen) == 1 and seen[0].experiment_id == "EXP-TEST-001"
        insert_sql, insert_params = conn.statements[-1]
        assert insert_sql == _INSERT_IS_RESULT_SQL
        assert insert_params is not None
        # columns: ...params_fingerprint, declaration_id, payload, verdict,
        # report_path (completed_at is the server's clock_timestamp()).
        assert insert_params[8] == "uuid-1"
        assert insert_params[9] == {"profit_factor": 1.41, "run_end": "2025-06-30"}
        assert insert_params[10] == "adopted"
        assert insert_params[11] == "docs/agent-artifacts/P1-5/EXP-TEST-001.md"
        assert conn.commits == 1
        assert "clock_timestamp()" in insert_sql

    def test_oos_result_targets_oos_column(self) -> None:
        conn = _RecordingConn(rows=[_DECLARATION_ROW])
        run_guarded(conn, "EXP-TEST-001", lambda _d: _result(kind="oos_result"))
        insert_sql, _ = conn.statements[-1]
        assert insert_sql == _INSERT_OOS_RESULT_SQL
        assert "oos_result" in insert_sql
        assert "is_result" not in insert_sql

    def test_invalid_verdict_fail_closed_before_any_insert(self) -> None:
        conn = _RecordingConn(rows=[_DECLARATION_ROW])
        with pytest.raises(ValueError):
            run_guarded(conn, "EXP-TEST-001", lambda _d: _result(verdict="maybe"))
        assert len(conn.statements) == 1, "only the SELECT, no result insert"
        assert conn.commits == 0

    def test_every_statement_is_a_literal_module_constant(self) -> None:
        """MEM-050 structural: the SQL never leaves the literal constants."""
        conn = _RecordingConn(rows=[_DECLARATION_ROW])
        declare_experiment(conn, _declaration())
        run_guarded(conn, "EXP-TEST-001", lambda _d: _result())
        for sql, _params in conn.statements:
            assert sql in _LIFTER, f"non-constant statement: {sql[:60]}"

    def test_declare_writes_the_nine_column_insert(self) -> None:
        conn = _RecordingConn()
        declare_experiment(conn, _declaration())
        sql, params = conn.statements[0]
        assert sql == _INSERT_DECLARATION_SQL
        assert params is not None and len(params) == 8
        assert conn.commits == 1


class TestCli:
    def test_declare_then_run_with_wired_runner_exits_zero(self) -> None:
        conn = _RecordingConn(rows=[_DECLARATION_ROW])
        exit_code = main(
            ["run", "--experiment-id", "EXP-TEST-001", "--dsn", "dsn"],
            open_connection=lambda _dsn: conn,
            runner=lambda _d: _result(),
        )
        assert exit_code == 0

    def test_declared_but_unwired_runner_exits_three(self) -> None:
        conn = _RecordingConn(rows=[_DECLARATION_ROW])
        exit_code = main(
            ["run", "--experiment-id", "EXP-TEST-001", "--dsn", "dsn"],
            open_connection=lambda _dsn: conn,
            runner=None,
        )
        assert exit_code == 3


class _NoCommitOn:
    """Wrap a live connection, withholding commit (drill stays clean)."""

    def __init__(self, raw: Any) -> None:
        self._raw = raw

    def execute(self, query: str, params: Sequence[object] | None = None) -> Any:
        return self._raw.execute(query, params)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        self._raw.rollback()

    def close(self) -> None:
        self._raw.close()


@pytest.mark.integration
class TestLiveRegistry:
    """Marker ``integration`` — the module flow against the real server.

    The connection wrapper withholds commit: the whole flow (declaration +
    result + verification SELECTs) happens inside one transaction that the
    teardown rolls back, so the append-only registry keeps zero drill rows
    while every SQL statement, the ACLs, and the FIX-C8 trigger fire for
    real (MEM-048: the JSONB write runs live once before being claimed).
    """

    def test_declaration_then_result_roundtrip_leaves_no_rows(self) -> None:
        dsn = os.environ.get("MATS_TEST_APP_DSN", "") or os.environ.get(
            "DATABASE_URL", ""
        )
        if not dsn:
            raise RuntimeError(
                "no app DSN: set MATS_TEST_APP_DSN (or DATABASE_URL) — a "
                "missing DSN is a hard failure, not a skip"
            )
        experiment_id = f"DRILL-PY-{uuid.uuid4().hex[:12]}"
        live = db_connect(dsn)
        try:
            guarded = _NoCommitOn(live)
            declare_experiment(
                guarded,
                ExperimentDeclaration(
                    experiment_id=experiment_id,
                    hypothesis=_declaration().hypothesis,
                    changed_param=_declaration().changed_param,
                    old_value=_declaration().old_value,
                    new_value=_declaration().new_value,
                    reason=_declaration().reason,
                    params_fingerprint=_declaration().params_fingerprint,
                    experiment_date=_declaration().experiment_date,
                ),
            )
            run_guarded(guarded, experiment_id, lambda _d: _result())
            found = require_declaration(guarded, experiment_id)
            assert found.db_id, "the live declaration row must be visible in-tx"
        finally:
            live.rollback()
            live.close()
        check = db_connect(dsn)
        try:
            with pytest.raises(ExperimentNotDeclaredError):
                require_declaration(_NoCommitOn(check), experiment_id)
        finally:
            check.close()
