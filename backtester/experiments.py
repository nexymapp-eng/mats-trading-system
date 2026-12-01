"""Experiment-discipline command layer — FIX-C8 / R10 (session P1-5).

Every experiment is registered BEFORE it runs: ``experiments_log`` holds an
immutable ``declaration`` row (the pre-declared hypothesis) and, after the
run, one ``result`` row referencing it (session report §2 — the two-row
append-only design; the DB trigger refuses any result whose declaration was
not registered strictly earlier). :func:`run_guarded` REFUSES to start
without that declaration — result-hunting (running combinations until one
looks good) cannot even begin (session success-criterion 1).

Layering: this is a COMMAND layer, not strategy logic — it owns no
thresholds, computes no metrics, and decides nothing financial; the runner
it invokes is the engine + metrics + report stack wired by the session that
implements the actual run. SQL lives in literal module constants with bound
parameters (MEM-050 — no dynamic SQL); connections come from
``core.data.db.connect`` so dict→jsonb adaptation is always on (MEM-048);
``completed_at`` is written by the SERVER's ``clock_timestamp()`` — never an
app clock (C6, and the strict pre-registration comparison needs the
database's monotonic transaction clock; ``now()`` is frozen per transaction
and would defeat the strict comparison — proven live in the session drill).

CLI (the "one command" of session P1-5 step 2)::

    python -m backtester.experiments declare --experiment-id EXP-001 ...
    python -m backtester.experiments run --experiment-id EXP-001 ...

Exit codes: ``0`` success · ``2`` refused — no registered declaration
(the FIX-C8 gate) · ``3`` runner not wired yet · ``4`` invalid argument.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol

from core.data.db import connect as db_connect

__all__ = [
    "ExperimentDeclaration",
    "ExperimentNotDeclaredError",
    "ExperimentResult",
    "RunnerNotWiredError",
    "declare_experiment",
    "main",
    "require_declaration",
    "run_guarded",
    "wire_runner",
]

# ─────────────────────────────────────────────────────────────────────────
# Literal SQL (MEM-050: statements are constants, values travel as bound
# parameters — the security relay rejects anything built dynamically).
# ─────────────────────────────────────────────────────────────────────────

_INSERT_DECLARATION_SQL = (
    "INSERT INTO experiments_log "
    "(row_kind, experiment_id, experiment_date, changed_param, old_value, "
    "new_value, reason, hypothesis, params_fingerprint) "
    "VALUES ('declaration', %s, %s, %s, %s, %s, %s, %s, %s)"
)

_SELECT_DECLARATION_SQL = (
    "SELECT id, experiment_id, hypothesis, changed_param, old_value, "
    "new_value, reason, params_fingerprint, experiment_date "
    "FROM experiments_log "
    "WHERE experiment_id = %s AND row_kind = 'declaration' "
    "ORDER BY declared_at DESC LIMIT 1"
)

# One constant per result payload column — the is_result/oos_result choice
# is a Python-level branch between two literals, never string interpolation
# into one statement (MEM-050). ``completed_at`` is the server's
# ``clock_timestamp()`` (see module docstring).
_INSERT_IS_RESULT_SQL = (
    "INSERT INTO experiments_log "
    "(row_kind, experiment_id, experiment_date, changed_param, old_value, "
    "new_value, reason, hypothesis, params_fingerprint, declaration_id, "
    "is_result, verdict, completed_at, report_path) "
    "VALUES ('result', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
    "clock_timestamp(), %s)"
)

_INSERT_OOS_RESULT_SQL = (
    "INSERT INTO experiments_log "
    "(row_kind, experiment_id, experiment_date, changed_param, old_value, "
    "new_value, reason, hypothesis, params_fingerprint, declaration_id, "
    "oos_result, verdict, completed_at, report_path) "
    "VALUES ('result', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
    "clock_timestamp(), %s)"
)

_VERDICTS: tuple[str, ...] = ("adopted", "rejected")
_RESULT_KINDS: tuple[str, ...] = ("is_result", "oos_result")

# Fail-closed CLI input validation (R2): every value travels to the registry
# as a bound parameter, and the identifier is additionally constrained to a
# safe charset so no code path can ever treat it as executable SQL text.
_EXPERIMENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_MAX_TEXT_LENGTH = 2000


def _validate_declaration(declaration: ExperimentDeclaration) -> None:
    """Reject malformed identifiers or oversized free text (fail-closed)."""
    if not _EXPERIMENT_ID_PATTERN.match(declaration.experiment_id):
        raise ValueError(
            "experiment_id must match [A-Za-z0-9][A-Za-z0-9._:-]{0,63}, "
            f"got {declaration.experiment_id!r}"
        )
    for field in ("hypothesis", "changed_param", "new_value", "reason"):
        value = getattr(declaration, field)
        if not value or len(value) > _MAX_TEXT_LENGTH:
            raise ValueError(f"{field} must be 1..{_MAX_TEXT_LENGTH} characters")
    if (
        declaration.old_value is not None
        and len(declaration.old_value) > _MAX_TEXT_LENGTH
    ):
        raise ValueError(f"old_value must be at most {_MAX_TEXT_LENGTH} characters")


class ExperimentNotDeclaredError(RuntimeError):
    """The FIX-C8 refusal: no ``declaration`` row for this experiment_id."""


class RunnerNotWiredError(RuntimeError):
    """The CLI's runner slot is empty — the run implementation is pending."""


class _Db(Protocol):
    """The narrow connection surface this module needs (test-seamable)."""

    def execute(self, query: str, params: Sequence[object] | None = None) -> Any: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class ExperimentDeclaration:
    """One pre-registered hypothesis — the row FIX-C8 demands before a run."""

    experiment_id: str
    hypothesis: str
    changed_param: str
    old_value: str | None
    new_value: str
    reason: str
    params_fingerprint: str
    experiment_date: date
    # The declaration row's UUID (result rows reference it); empty while a
    # row is still being declared — it is populated only by the fetcher.
    db_id: str = ""


@dataclass(frozen=True)
class ExperimentResult:
    """One run's outcome, appended after the fact (never an update)."""

    verdict: str  # "adopted" | "rejected" — the DB CHECK holds this too
    result_payload: dict[str, object]  # the metrics JSON (is or oos)
    result_kind: str  # "is_result" | "oos_result" — the payload's column
    report_path: str | None = None  # archived report.py artifact


Runner = Callable[[ExperimentDeclaration], ExperimentResult]

_RUNNER: Runner | None = None


def wire_runner(runner: Runner) -> None:
    """Install the run implementation (the session that owns the run)."""
    global _RUNNER
    _RUNNER = runner


def declare_experiment(conn: _Db, declaration: ExperimentDeclaration) -> None:
    """Append the immutable declaration row (the pre-declared hypothesis)."""
    _validate_declaration(declaration)
    conn.execute(
        _INSERT_DECLARATION_SQL,
        (
            declaration.experiment_id,
            declaration.experiment_date,
            declaration.changed_param,
            declaration.old_value,
            declaration.new_value,
            declaration.reason,
            declaration.hypothesis,
            declaration.params_fingerprint,
        ),
    )
    conn.commit()


def require_declaration(conn: _Db, experiment_id: str) -> ExperimentDeclaration:
    """Fetch the declaration or raise the FIX-C8 refusal (fail-closed)."""
    if not _EXPERIMENT_ID_PATTERN.match(experiment_id):
        raise ValueError(
            "experiment_id must match [A-Za-z0-9][A-Za-z0-9._:-]{0,63}, "
            f"got {experiment_id!r}"
        )
    row = conn.execute(_SELECT_DECLARATION_SQL, (experiment_id,)).fetchone()
    if row is None:
        raise ExperimentNotDeclaredError(
            f"experiment '{experiment_id}' has no registered declaration — "
            "FIX-C8/R10: declare the hypothesis before running (refusal is "
            "the intended outcome of an undeclared run)"
        )
    return ExperimentDeclaration(
        experiment_id=str(row[1]),
        hypothesis=str(row[2]),
        changed_param=str(row[3]),
        old_value=None if row[4] is None else str(row[4]),
        new_value=str(row[5]),
        reason=str(row[6]),
        params_fingerprint=str(row[7]),
        experiment_date=row[8],
        db_id=str(row[0]),
    )


def run_guarded(conn: _Db, experiment_id: str, runner: Runner) -> ExperimentResult:
    """Run ``runner`` only behind a registered declaration (FIX-C8 gate).

    The declaration is fetched FIRST; a missing one raises
    :class:`ExperimentNotDeclaredError` and the runner is never invoked. The
    result is appended as a new row (append-only — no updates anywhere).
    """
    declaration = require_declaration(conn, experiment_id)
    result = runner(declaration)
    if result.verdict not in _VERDICTS:
        raise ValueError(f"verdict must be one of {_VERDICTS}, got {result.verdict!r}")
    if result.result_kind not in _RESULT_KINDS:
        raise ValueError(
            f"result_kind must be one of {_RESULT_KINDS}, got {result.result_kind!r}"
        )
    insert_sql = (
        _INSERT_IS_RESULT_SQL
        if result.result_kind == "is_result"
        else _INSERT_OOS_RESULT_SQL
    )
    conn.execute(
        insert_sql,
        (
            declaration.experiment_id,
            declaration.experiment_date,
            declaration.changed_param,
            declaration.old_value,
            declaration.new_value,
            declaration.reason,
            declaration.hypothesis,
            declaration.params_fingerprint,
            declaration.db_id,
            result.result_payload,
            result.verdict,
            result.report_path,
        ),
    )
    conn.commit()
    return result


# ─────────────────────────────────────────────────────────────────────────
# CLI — the one command of session P1-5 step 2 (exit codes in the
# module docstring; every outcome emits one JSON line on stdout).
# ─────────────────────────────────────────────────────────────────────────

_DSN_ENV_NAMES: tuple[str, ...] = ("MATS_EXPERIMENTS_DSN", "DATABASE_URL")


def _emit(event: str, **fields: object) -> None:
    """One structured JSON line on stdout (§4.3-5 — no bare prints)."""
    sys.stdout.write(json.dumps({"event": event, **fields}) + "\n")


def _resolve_dsn(explicit: str | None) -> str:
    if explicit:
        return explicit
    for name in _DSN_ENV_NAMES:
        value = os.environ.get(name, "")
        if value:
            return value
    raise SystemExit("4: no DSN — pass --dsn or set MATS_EXPERIMENTS_DSN/DATABASE_URL")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backtester.experiments",
        description="Experiment registry command (FIX-C8 / R10).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dsn", default=None, help="libpq DSN (else env)")
    common.add_argument("--experiment-id", required=True)

    declare = sub.add_parser("declare", parents=[common])
    declare.add_argument("--hypothesis", required=True)
    declare.add_argument("--changed-param", required=True)
    declare.add_argument("--new-value", required=True)
    declare.add_argument("--old-value", default=None)
    declare.add_argument("--reason", required=True)
    declare.add_argument("--params-fingerprint", required=True)
    declare.add_argument("--date", default=None, help="YYYY-MM-DD (else today)")

    sub.add_parser("run", parents=[common])
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    # The opener seam is Any on purpose: the real db_connect returns a
    # psycopg Connection, tests inject their recording fake — both satisfy
    # the narrow _Db surface the flow functions actually use.
    open_connection: Callable[[str], Any] = db_connect,
    runner: Runner | None = None,
) -> int:
    """CLI entry — injectable connection opener and runner for tests."""
    args = _build_parser().parse_args(argv)
    conn: Any = None
    try:
        conn = open_connection(_resolve_dsn(args.dsn))
        if args.command == "declare":
            experiment_date = (
                date.fromisoformat(args.date) if args.date is not None else date.today()
            )
            declare_experiment(
                conn,
                ExperimentDeclaration(
                    experiment_id=args.experiment_id,
                    hypothesis=args.hypothesis,
                    changed_param=args.changed_param,
                    old_value=args.old_value,
                    new_value=args.new_value,
                    reason=args.reason,
                    params_fingerprint=args.params_fingerprint,
                    experiment_date=experiment_date,
                ),
            )
            _emit("declared", experiment_id=args.experiment_id)
            return 0
        # command == "run" — the FIX-C8 gate first, the runner second.
        wired = runner if runner is not None else _RUNNER
        if wired is None:
            require_declaration(conn, args.experiment_id)
            raise RunnerNotWiredError(
                "declaration verified, but no run implementation is wired "
                "yet (session P1-5 step 3)"
            )
        result = run_guarded(conn, args.experiment_id, wired)
        _emit(
            "result_recorded",
            experiment_id=args.experiment_id,
            verdict=result.verdict,
            result_kind=result.result_kind,
        )
        return 0
    except ExperimentNotDeclaredError as error:
        _emit("refused_no_declaration", experiment_id=args.experiment_id)
        sys.stderr.write(f"2: {error}\n")
        return 2
    except RunnerNotWiredError as error:
        sys.stderr.write(f"3: {error}\n")
        return 3
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
