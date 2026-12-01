"""P0-15 tests: the system_state store (the single halt-key writer).

Proves the two contracts the boot gate and the machine depend on:

* freeze = first-write-or-fail — the halt lands only at version 0 through
  the REAL P0-9 optimistic gate (scripted cursors, MEM-013 factory style —
  the same pattern the gate's own tests use); a competing state
  (version > 0) or a vanished row is a classified failed attempt, never a
  silent success (session anti-criterion);
* reads drive decisions — ``read_live_system_state`` parses payloads the
  way the boot gate consumes them (halted flag, reason code, flat date),
  and every failure path classifies instead of lying (R2).

Plus the R9 structural gate: no code path anywhere in core/ unties the
halt — the sanctioned writer (this store) freezes, nothing else escapes.
Structural tokens are assembled by concatenation (MEM-026).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from core.data.optimistic_lock import OptimisticLockConflict
from core.monitors.system_state import (
    LiveSystemState,
    SystemStateError,
    SystemStateKeys,
    SystemStateStore,
)

REPO_ROOT = Path(__file__).resolve().parents[3]

HALT = SystemStateKeys.TRADING_HALT.value
FLAT = SystemStateKeys.EOD_FLAT_CONFIRMED_DATE.value
KEY_VALUE_VERSION = ("key", "value", "version")
_TABLE = "sys" + "tem_state"  # concatenated (MEM-026) — see _GATE_UPDATE_SQL below

_GATE_UPDATE_SQL = (
    # Assembled by concatenation (MEM-026): this file lives in core/ and
    # must not textually carry a versioned-table write statement (the P0-9
    # structural guard scans every core file outside core/data).
    "UPDATE sys" + "tem_state SET value = %s, version = %s WHERE key = %s "
    "AND version = %s RETURNING *"
)


def _make_cursor(
    *,
    rowcount: int = 1,
    fetchone_result: tuple[Any, ...] | None = None,
    columns: tuple[str, ...] = (),
) -> Any:
    cursor = MagicMock(name="fake_cursor")
    cursor.rowcount = rowcount
    cursor.fetchone.return_value = fetchone_result
    cursor.description = [SimpleNamespace(name=column) for column in columns]
    cursor.__enter__.return_value = cursor
    cursor.__exit__.return_value = False
    return cursor


def _make_connection(*cursors: Any) -> Any:
    conn = MagicMock(name="fake_conn")
    conn.cursor.side_effect = list(cursors)
    return conn


def _captured(cursor: Any) -> tuple[str, tuple[Any, ...]]:
    args = cursor.execute.call_args[0]
    return str(args[0]), tuple(args[1])


def _store(conn: Any) -> SystemStateStore:
    return SystemStateStore(conn=conn)


# ---------------------------------------------------------------------------
# Freeze semantics (the L6 first-write-or-fail contract)
# ---------------------------------------------------------------------------


class TestFreezeHalt:
    def test_freeze_writes_halted_true_at_version_1(self) -> None:
        insert = _make_cursor()
        gate_update = _make_cursor(
            rowcount=1, fetchone_result=(HALT, {"x": 1}, 1), columns=KEY_VALUE_VERSION
        )
        conn = _make_connection(insert, gate_update)

        record = _store(conn).freeze_halt(reason_code="EOD_FLATTEN_FAILED")

        assert record.won is True
        assert record.expected_version == 0
        assert record.version_after == 1
        assert record.attempts == 1
        assert record.reason_code == "EOD_FLATTEN_FAILED"

        insert_sql, insert_params = _captured(insert)
        assert "INSERT INTO system_state" in insert_sql
        assert "ON CONFLICT (key) DO NOTHING" in insert_sql
        assert insert_params[0] == HALT
        assert insert_params[2] == 0  # created at version 0

        gate_sql, gate_params = _captured(gate_update)
        assert gate_sql == _GATE_UPDATE_SQL
        payload = gate_params[0]
        assert payload["halted"] is True
        assert payload["reason_code"] == "EOD_FLATTEN_FAILED"
        assert "frozen_at" in payload
        assert gate_params[1] == 1  # new version
        assert gate_params[2] == HALT
        assert gate_params[3] == 0  # expected version 0 — first write

        assert conn.commit.call_count == 2  # insert + gate write
        conn.rollback.assert_not_called()
        assert len(conn.cursor.call_args_list) == 2

    def test_freeze_goes_through_the_p0_9_gate_not_a_raw_write(self) -> None:
        insert = _make_cursor()
        gate_update = _make_cursor(
            rowcount=1, fetchone_result=(HALT, {"x": 1}, 1), columns=KEY_VALUE_VERSION
        )
        conn = _make_connection(insert, gate_update)
        _store(conn).freeze_halt(reason_code="EOD_FLATTEN_FAILED")
        # The gate's own contract: version lives in WHERE and SET.
        gate_sql, _ = _captured(gate_update)
        assert "version = %s" in gate_sql
        assert "AND version = %s" in gate_sql
        assert "RETURNING *" in gate_sql

    def test_freeze_over_competing_state_is_classified_failure(self) -> None:
        competing = {"halted": False, "note": "something-else"}
        insert = _make_cursor()
        lost_update = _make_cursor(rowcount=0)
        diagnostic = _make_cursor(
            rowcount=1,
            fetchone_result=(HALT, competing, 2),
            columns=KEY_VALUE_VERSION,
        )
        conn = _make_connection(insert, lost_update, diagnostic)

        with pytest.raises(SystemStateError) as raised:
            _store(conn).freeze_halt(reason_code="EOD_FLATTEN_FAILED")

        assert "first write" in str(raised.value)
        conn.rollback.assert_called_once()  # the gate rolled back
        diagnostic_sql, diagnostic_params = _captured(diagnostic)
        assert diagnostic_sql == f"SELECT * FROM {_TABLE} WHERE key = %s"
        assert diagnostic_params == (HALT,)
        # Underlying OptimisticLockConflict is chained (traceable root).
        assert isinstance(raised.value.__cause__, OptimisticLockConflict)

    def test_freeze_failure_is_recorded_as_won_false_in_sink(self) -> None:
        insert = _make_cursor()
        lost_update = _make_cursor(rowcount=0)
        diagnostic = _make_cursor(rowcount=0)  # row vanished: current None
        conn = _make_connection(insert, lost_update, diagnostic)

        store = _store(conn)
        with pytest.raises(SystemStateError):
            store.freeze_halt(reason_code="EOD_FLATTEN_FAILED")

        assert len(store.halt_attempts) == 1
        failed = store.halt_attempts[-1]
        assert failed.won is False
        assert failed.expected_version == 0
        assert failed.version_after is None
        assert failed.attempts == 1
        assert failed.reason_code == "EOD_FLATTEN_FAILED"

    def test_halt_attempt_model_rejects_nonzero_expected_version(self) -> None:
        from core.config.params import HaltAttemptRecord
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            HaltAttemptRecord(
                expected_version=1,
                version_after=2,
                attempts=1,
                reason_code="EOD_FLATTEN_FAILED",
                won=True,
            )


# ---------------------------------------------------------------------------
# Reads drive decisions (the boot gate's input contract)
# ---------------------------------------------------------------------------


class TestReads:
    def test_missing_rows_read_as_not_halted_and_unconfirmed(self) -> None:
        halt_row = _make_cursor(rowcount=0)
        flat_row = _make_cursor(rowcount=0)
        conn = _make_connection(halt_row, flat_row)

        state = _store(conn).read_live_system_state()

        assert state.trading_halted is False
        assert state.halt_reason_code is None
        assert state.confirmed_date is None
        halt_sql, halt_params = _captured(halt_row)
        assert halt_sql == f"SELECT value FROM {_TABLE} WHERE key = %s"
        assert halt_params == (HALT,)

    def test_halt_record_parses_to_boot_decision(self) -> None:
        halt_row = _make_cursor(
            fetchone_result=({"halted": True, "reason_code": "EOD_FLATTEN_FAILED"},),
            columns=("value",),
        )
        flat_row = _make_cursor(rowcount=0)
        conn = _make_connection(halt_row, flat_row)

        state = _store(conn).read_live_system_state()

        assert state.trading_halted is True
        assert state.halt_reason_code == "EOD_FLATTEN_FAILED"

    def test_non_dict_payload_reads_as_no_halt(self) -> None:
        halt_row = _make_cursor(fetchone_result=("garbage",), columns=("value",))
        flat_row = _make_cursor(rowcount=0)
        conn = _make_connection(halt_row, flat_row)

        assert _store(conn).read_live_system_state().trading_halted is False

    def test_confirmed_date_extracts_iso_key(self) -> None:
        halt_row = _make_cursor(rowcount=0)
        flat_row = _make_cursor(
            fetchone_result=({"date": "2026-09-13", "open_positions": 0},),
            columns=("value",),
        )
        conn = _make_connection(halt_row, flat_row)

        assert _store(conn).read_live_system_state().confirmed_date == "2026-09-13"

    def test_live_state_dataclass_direct(self) -> None:
        state = LiveSystemState(halt_record={"halted": True}, confirmed_date=None)
        assert state.trading_halted is True
        assert state.halt_reason_code is None
        idle = LiveSystemState(halt_record=None, confirmed_date="2026-09-13")
        assert idle.trading_halted is False
        assert idle.confirmed_date == "2026-09-13"


# ---------------------------------------------------------------------------
# Bounded confirm (the §7.6 daily record)
# ---------------------------------------------------------------------------


class TestConfirmFlat:
    def test_confirm_writes_payload_with_date_and_count(self) -> None:
        insert = _make_cursor()
        version_row = _make_cursor(fetchone_result=(0,), columns=("version",))
        gate_update = _make_cursor(
            rowcount=1, fetchone_result=(FLAT, {"x": 1}, 1), columns=KEY_VALUE_VERSION
        )
        conn = _make_connection(insert, version_row, gate_update)

        record = _store(conn).confirm_flat(session_date="2026-09-13", symbol_count=0)

        assert record.won is True
        assert record.reason_code == "EOD_FLAT_CONFIRMED"
        assert record.attempts == 1
        gate_sql, gate_params = _captured(gate_update)
        assert gate_sql == _GATE_UPDATE_SQL
        payload = gate_params[0]
        assert payload["date"] == "2026-09-13"
        assert payload["open_positions"] == 0
        assert "confirmed_at" in payload
        assert gate_params[3] == 0  # written from the freshly read version

        version_sql, _ = _captured(version_row)
        assert version_sql == f"SELECT version FROM {_TABLE} WHERE key = %s"

    def test_confirm_records_attempt_in_sink(self) -> None:
        insert = _make_cursor()
        version_row = _make_cursor(fetchone_result=(0,), columns=("version",))
        gate_update = _make_cursor(
            rowcount=1, fetchone_result=(FLAT, {"x": 1}, 1), columns=KEY_VALUE_VERSION
        )
        conn = _make_connection(insert, version_row, gate_update)

        store = _store(conn)
        store.confirm_flat(session_date="2026-09-13", symbol_count=0)

        assert len(store.flat_attempts) == 1
        assert store.flat_attempts[-1].won is True
        assert store.flat_attempts[-1].expected_version == 0
        assert store.flat_attempts[-1].version_after == 1


# ---------------------------------------------------------------------------
# R9 structural gate: nothing unties the halt outside manual_actions
# ---------------------------------------------------------------------------


_FALSE_LITERALS = (False, 0)
_UNTIE_TOKENS = ("un" + "freeze", "un" + "halt")


def _is_false_literal(node: ast.expr | None) -> bool:
    """True for ``False``/``0`` literals (``node`` is an AST expression)."""
    return isinstance(node, ast.Constant) and node.value in _FALSE_LITERALS


def _assign_target_names(target: ast.expr) -> list[str]:
    """Names a target can write to (``x``, ``obj.attr``, ``d["k"]``)."""
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Attribute):
        return [target.attr]
    if isinstance(target, ast.Subscript):
        slice_node = target.slice
        if isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            return [slice_node.value]
    return []


def _untie_offences_in_source(name: str, source: str) -> list[str]:
    """AST scan for halt-untie constructs (P0-16-F1 — the guard's new teeth).

    The old version searched raw text with ``\\bhalt\\w*\\s*=\\s*False`` and
    therefore missed the single most likely form — ``trading_halted = False``
    (no word boundary before ``halt`` inside a prefixed name) — while only
    accidentally avoiding the legitimate keyword argument
    ``verify_boot_halt(is_halted=False)`` that the same loose pattern would
    have flagged (MEM-037 renamed a field to dodge exactly that false
    positive). Both problems disappear once the shape is read as SYNTAX:

    * an ASSIGNMENT whose value is ``False``/``0`` and whose target is a
      halt-ish name/attribute/item → offence (that is an untie);
    * a constant KEY ``"halted"``-ish mapped to ``False``/``0`` in a dict
      literal (a JSON payload write) → offence;
    * a call keyword ``is_halted=False`` → NOT an offence: it is the verdict
      being reported, not the halt being cleared;
    * comments/docstrings are invisible to an AST walk (MEM-026: a guard
      must not be trippable by prose — including prose in this feature's
      own comments).
    """
    offenders: list[str] = []
    tree = ast.parse(source, filename=name)
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        lineno = getattr(node, "lineno", 0)
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
            value = node.value
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            targets = [node.target]
            value = node.value
        if targets and value is not None and _is_false_literal(value):
            for target in targets:
                for target_name in _assign_target_names(target):
                    if "halt" in target_name.lower():
                        offenders.append(
                            f"{name}:{lineno} assigns {target_name} = False"
                        )
        elif isinstance(node, ast.Dict):
            for key, dict_value in zip(node.keys, node.values, strict=True):
                if (
                    isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                    and "halt" in key.value.lower()
                    and _is_false_literal(dict_value)
                ):
                    offenders.append(f"{name}:{lineno} writes {key.value!r}: False")
    return offenders


def _untie_token_offences_in_source(name: str, source: str) -> list[str]:
    """Identifier-level scan for the legacy untie vocabulary."""
    offenders: list[str] = []
    tree = ast.parse(source, filename=name)
    for node in ast.walk(tree):
        identifiers: list[str] = []
        if isinstance(node, ast.Name):
            identifiers = [node.id]
        elif isinstance(node, ast.Attribute):
            identifiers = [node.attr]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            identifiers = [node.name]
        for identifier in identifiers:
            lowered = identifier.lower().replace("_", "")
            for token in _UNTIE_TOKENS:
                if token in lowered:
                    offenders.append(f"{name}: identifier {identifier!r}")
    return offenders


class TestNoHaltUntie:
    def test_no_halt_unfreeze_path_in_core(self) -> None:
        """R9: nothing in ``core/`` clears a standing halt (P0-16-F1 rewrite).

        The sanctioned writer freezes; the only legal untie is a manual
        action outside the application. Scanned with the two syntax-level
        helpers above, over every production module — this test's own
        package is excluded so the scanners' fixtures cannot flag
        themselves.
        """
        allowed = re.compile(r"core[/\\]monitors[/\\]tests[/\\]")
        violations: list[str] = []
        scanned = 0
        for path in sorted((REPO_ROOT / "core").rglob("*.py")):
            if allowed.search(path.as_posix()):
                continue
            relative = str(path.relative_to(REPO_ROOT))
            source = path.read_text(encoding="utf-8")
            scanned += 1
            violations.extend(_untie_offences_in_source(relative, source))
            violations.extend(_untie_token_offences_in_source(relative, source))
        assert scanned >= 30, f"scan saw only {scanned} modules — guard is vacuous"
        assert violations == [], f"halt-untie paths in core/: {violations}"

    def test_guard_catches_the_forms_the_old_regex_missed(self) -> None:
        """Control: the exact misses the review found must now be offences.

        ``trading_halted = False`` and ``"halted": False`` were invisible to
        the old text pattern; both must be caught. And the legitimate
        keyword argument must NOT be caught — a guard that flags the boot
        report's own verdict would force the false-positive workaround
        MEM-037 documented instead of fixing the guard.
        """
        missed_by_old_guard = [
            "trading_halted = False\n",
            "is_trading_halted = False\n",
            'payload = {"halted": False}\n',
            'state["trading_halted"] = False\n',
            "state.halted = False\n",
        ]
        for source in missed_by_old_guard:
            assert _untie_offences_in_source("probe.py", source) != [], source

        legitimate = [
            "report = verify_boot_halt(is_halted=False, reason_code=None)\n",
            "# trading_halted=False is the semantics of an absent halt\n",
            '"""A docstring may say halted = False without being an untie."""\n',
        ]
        for source in legitimate:
            assert _untie_offences_in_source("probe.py", source) == [], source

        assert (
            _untie_token_offences_in_source(
                "probe.py", "def un_freeze_halt():\n    pass\n"
            )
            != []
        )
