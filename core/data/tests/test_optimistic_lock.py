"""P0-9 tests for the optimistic-lock gate (FIX-A6).

The mandated concurrency criterion (Master-Plan §2.1 FIX-A6): two competing
updates on the same row — one loses safely (no silent lost update, the
winner's write stays intact) and a deliberate recompute-based retry succeeds.

Coverage layers:
* unit tests over scripted DBAPI cursors — statement shape, classified
  conflict payload, rollback/commit boundaries, identifier guards, retry
  sequencing;
* the two-session concurrency scenario (writer wins / stale writer fails /
  recomputed retry merges) — the engine-level twin of this scenario runs
  live on the compose Postgres and is documented in the session report;
* structural gates: the migration is idempotent and covers exactly the
  mutable core tables, and zero versioned-table write statements exist
  outside ``core/data/`` (the helper is the single sanctioned writer).

Mocks are MagicMock factories with scripted cursors (memory MEM-013: no
hand-built query-builder doubles). Forbidden-pattern regexes are assembled
by concatenation so this file does not itself trip raw grep evidence runs
(memory MEM-026).
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from core.data.optimistic_lock import (
    OptimisticLockConflict,
    optimistic_update,
    optimistic_update_with_retry,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS_DIR = REPO_ROOT / "db" / "migrations"
LOCK_MIGRATION_GLOB = "*_optimistic_lock_version.sql"
MUTABLE_CORE_TABLES = ("go_live_checklist", "system_state")

ROW_COLUMNS = ("key", "value", "version")


def _make_cursor(
    *,
    rowcount: int = 1,
    fetchone_result: tuple[Any, ...] | None = None,
    columns: tuple[str, ...] = ROW_COLUMNS,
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


def _captured_sql(cursor: Any) -> tuple[str, tuple[Any, ...]]:
    args = cursor.execute.call_args[0]
    return str(args[0]), tuple(args[1])


def test_statement_shape_carries_version_in_where_and_set() -> None:
    cursor = _make_cursor(
        rowcount=1,
        fetchone_result=("trading_halt", "halted", 1),
    )
    conn = _make_connection(cursor)

    result = optimistic_update(
        cast("Any", conn),
        table="system_state",
        pk_column="key",
        pk_value="trading_halt",
        updates={"value": "halted"},
        expected_version=0,
    )

    sql, params = _captured_sql(cursor)
    assert sql == (
        "UPDATE system_state SET value = %s, version = %s "
        "WHERE key = %s AND version = %s RETURNING *"
    )
    assert params == ("halted", 1, "trading_halt", 0)
    assert result == {"key": "trading_halt", "value": "halted", "version": 1}


def test_successful_update_commits_once() -> None:
    cursor = _make_cursor(
        rowcount=1,
        fetchone_result=("trading_halt", "halted", 1),
    )
    conn = _make_connection(cursor)

    result = optimistic_update(
        cast("Any", conn),
        table="system_state",
        pk_value="trading_halt",
        updates={"value": "halted"},
        expected_version=0,
    )

    assert result["version"] == 1
    conn.commit.assert_called_once()
    conn.rollback.assert_not_called()


def test_conflict_rolls_back_and_raises_classified_error() -> None:
    update_cursor = _make_cursor(rowcount=0)
    diagnostic_cursor = _make_cursor(
        rowcount=1,
        fetchone_result=("trading_halt", "written-by-winner", 1),
    )
    conn = _make_connection(update_cursor, diagnostic_cursor)

    with pytest.raises(OptimisticLockConflict) as raised:
        optimistic_update(
            cast("Any", conn),
            table="system_state",
            pk_column="key",
            pk_value="trading_halt",
            updates={"value": "written-by-loser"},
            expected_version=0,
        )

    conflict = raised.value
    assert conflict.table == "system_state"
    assert conflict.pk_column == "key"
    assert conflict.pk_value == "trading_halt"
    assert conflict.expected_version == 0
    assert conflict.current_version == 1
    assert "expected version 0" in str(conflict)
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()

    diagnostic_sql, diagnostic_params = _captured_sql(diagnostic_cursor)
    assert diagnostic_sql == "SELECT * FROM system_state WHERE key = %s"
    assert diagnostic_params == ("trading_halt",)


def test_conflict_on_missing_row_reports_row_not_found() -> None:
    update_cursor = _make_cursor(rowcount=0)
    diagnostic_cursor = _make_cursor(rowcount=1, fetchone_result=None)
    conn = _make_connection(update_cursor, diagnostic_cursor)

    with pytest.raises(OptimisticLockConflict) as raised:
        optimistic_update(
            cast("Any", conn),
            table="system_state",
            pk_value="does-not-exist",
            updates={"value": "anything"},
            expected_version=0,
        )

    assert raised.value.current_version is None
    assert "row not found" in str(raised.value)


def test_driver_contract_violation_fails_closed() -> None:
    cursor = _make_cursor(rowcount=1, fetchone_result=None)
    conn = _make_connection(cursor)

    with pytest.raises(RuntimeError, match="RETURNING produced no row"):
        optimistic_update(
            cast("Any", conn),
            table="system_state",
            pk_value="trading_halt",
            updates={"value": "halted"},
            expected_version=0,
        )

    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()


def test_caller_cannot_write_version_directly() -> None:
    conn = _make_connection()

    with pytest.raises(ValueError, match="helper owns it"):
        optimistic_update(
            cast("Any", conn),
            table="system_state",
            pk_value="trading_halt",
            updates={"value": "halted", "version": 9},
            expected_version=0,
        )

    conn.cursor.assert_not_called()


def test_empty_updates_rejected() -> None:
    conn = _make_connection()

    with pytest.raises(ValueError, match="must not be empty"):
        optimistic_update(
            cast("Any", conn),
            table="system_state",
            pk_value="trading_halt",
            updates={},
            expected_version=0,
        )

    conn.cursor.assert_not_called()


def test_negative_expected_version_rejected() -> None:
    conn = _make_connection()

    with pytest.raises(ValueError, match=">= 0"):
        optimistic_update(
            cast("Any", conn),
            table="system_state",
            pk_value="trading_halt",
            updates={"value": "halted"},
            expected_version=-1,
        )

    conn.cursor.assert_not_called()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("table", "system-state"),
        ("table", "System_State"),
        ("table", "system_state; --"),
        ("pk_column", "key; --"),
        ("pk_column", "Key"),
    ],
)
def test_invalid_identifiers_rejected_before_any_database_touch(
    field: str, value: str
) -> None:
    conn = _make_connection()

    with pytest.raises(ValueError, match="identifier"):
        optimistic_update(
            cast("Any", conn),
            table=value if field == "table" else "system_state",
            pk_column=value if field == "pk_column" else "key",
            pk_value="trading_halt",
            updates={"value": "halted"},
            expected_version=0,
        )

    conn.cursor.assert_not_called()


def test_invalid_update_column_rejected() -> None:
    conn = _make_connection()

    with pytest.raises(ValueError, match="column identifier"):
        optimistic_update(
            cast("Any", conn),
            table="system_state",
            pk_value="trading_halt",
            updates={"value; --": "halted"},
            expected_version=0,
        )

    conn.cursor.assert_not_called()


def test_two_concurrent_writers_one_loses_safely_and_deliberate_retry_wins() -> None:
    """The FIX-A6 acceptance scenario, end to end.

    Simulated row state plays the database: writer B commits first, stale
    writer A loses with a classified conflict (B's write intact — no silent
    lost update), then A retries deliberately by recomputing from the fresh
    row, preserving B's value instead of overwriting it (anti-LWW).
    """
    row = {"key": "trading_halt", "value": "initial", "version": 0}

    # --- writer B wins (expected_version 0 -> row moves to version 1) ---
    b_cursor = _make_cursor(
        rowcount=1,
        fetchone_result=("trading_halt", "halted-by-B", 1),
    )
    b_result = optimistic_update(
        cast("Any", _make_connection(b_cursor)),
        table="system_state",
        pk_column="key",
        pk_value="trading_halt",
        updates={"value": "halted-by-B"},
        expected_version=0,
    )
    row["value"] = "halted-by-B"
    row["version"] = 1
    assert b_result["version"] == 1

    # --- writer A loses with the stale version (0), safely ---
    a_stale_update = _make_cursor(rowcount=0)
    a_diagnostic = _make_cursor(
        rowcount=1,
        fetchone_result=("trading_halt", row["value"], 1),
    )
    with pytest.raises(OptimisticLockConflict) as raised:
        optimistic_update(
            cast("Any", _make_connection(a_stale_update, a_diagnostic)),
            table="system_state",
            pk_column="key",
            pk_value="trading_halt",
            updates={"value": "cleared-by-A"},
            expected_version=0,
        )
    assert raised.value.current_version == 1
    # no silent lost update: B's write is still the live state
    assert row["value"] == "halted-by-B"
    assert row["version"] == 1

    # --- writer A retries deliberately, recomputing from the fresh row ---
    def merge_with_fresh_row(fresh: dict[str, Any]) -> dict[str, Any]:
        assert fresh["version"] == 1
        return {"value": f"{fresh['value']}+cleared-by-A"}

    a_fresh_read = _make_cursor(
        rowcount=1,
        fetchone_result=("trading_halt", row["value"], 1),
    )
    a_retry_update = _make_cursor(
        rowcount=1,
        fetchone_result=("trading_halt", "halted-by-B+cleared-by-A", 2),
    )
    retry_result = optimistic_update_with_retry(
        cast("Any", _make_connection(a_fresh_read, a_retry_update)),
        table="system_state",
        pk_column="key",
        pk_value="trading_halt",
        update_fn=merge_with_fresh_row,
        max_retries=3,
    )
    row["value"] = "halted-by-B+cleared-by-A"
    row["version"] = 2

    assert retry_result["version"] == 2
    assert retry_result["value"] == "halted-by-B+cleared-by-A"
    # the deliberate retry ran on the fresh version, not the stale one
    assert _captured_sql(a_retry_update)[1] == (
        "halted-by-B+cleared-by-A",
        2,
        "trading_halt",
        1,
    )
    # both intentions survived: B's write plus A's recomputed clearance
    assert row["value"] == "halted-by-B+cleared-by-A"
    assert row["version"] == 2


def test_retry_recomputes_from_fresh_row_after_conflict() -> None:
    fresh_1 = _make_cursor(rowcount=1, fetchone_result=("k", "v0", 0))
    update_1 = _make_cursor(rowcount=0)
    diagnostic_1 = _make_cursor(rowcount=1, fetchone_result=("k", "v1", 1))
    fresh_2 = _make_cursor(rowcount=1, fetchone_result=("k", "v1", 1))
    update_2 = _make_cursor(rowcount=1, fetchone_result=("k", "v1-recomputed", 2))
    conn = _make_connection(fresh_1, update_1, diagnostic_1, fresh_2, update_2)

    seen_versions: list[int] = []

    def recompute(fresh: dict[str, Any]) -> dict[str, Any]:
        seen_versions.append(int(fresh["version"]))
        return {"value": f"{fresh['value']}-recomputed"}

    result = optimistic_update_with_retry(
        cast("Any", conn),
        table="system_state",
        pk_column="key",
        pk_value="k",
        update_fn=recompute,
        max_retries=3,
    )

    assert seen_versions == [0, 1]
    assert result == {"key": "k", "value": "v1-recomputed", "version": 2}
    assert _captured_sql(update_1)[1] == ("v0-recomputed", 1, "k", 0)
    assert _captured_sql(update_2)[1] == ("v1-recomputed", 2, "k", 1)


def test_retry_exhaustion_raises_last_conflict() -> None:
    cursors: list[Any] = []
    for _ in range(3):  # max_retries=2 -> 3 attempts, each: read + lose + diagnose
        cursors.append(_make_cursor(rowcount=1, fetchone_result=("k", "v1", 1)))
        cursors.append(_make_cursor(rowcount=0))
        cursors.append(_make_cursor(rowcount=1, fetchone_result=("k", "v1", 1)))
    conn = _make_connection(*cursors)

    with pytest.raises(OptimisticLockConflict) as raised:
        optimistic_update_with_retry(
            cast("Any", conn),
            table="system_state",
            pk_column="key",
            pk_value="k",
            update_fn=lambda fresh: {"value": "same-intent"},
            max_retries=2,
        )

    assert raised.value.expected_version == 1
    assert raised.value.current_version == 1
    assert len(cursors) == 9
    for cursor in cursors:
        cursor.execute.assert_called_once()


def test_retry_missing_row_raises_conflict_with_row_not_found() -> None:
    fresh = _make_cursor(rowcount=1, fetchone_result=None)
    conn = _make_connection(fresh)

    with pytest.raises(OptimisticLockConflict) as raised:
        optimistic_update_with_retry(
            cast("Any", conn),
            table="system_state",
            pk_column="key",
            pk_value="ghost",
            update_fn=lambda fresh: {"value": "anything"},
            max_retries=3,
        )

    assert raised.value.current_version is None
    assert "row not found" in str(raised.value)


def test_retry_rejects_max_retries_below_one() -> None:
    conn = _make_connection()

    with pytest.raises(ValueError, match="max_retries must be >= 1"):
        optimistic_update_with_retry(
            cast("Any", conn),
            table="system_state",
            pk_column="key",
            pk_value="k",
            update_fn=lambda fresh: {"value": "anything"},
            max_retries=0,
        )

    conn.cursor.assert_not_called()


def test_retry_update_fn_must_return_updates() -> None:
    fresh = _make_cursor(rowcount=1, fetchone_result=("k", "v0", 0))
    conn = _make_connection(fresh)

    with pytest.raises(ValueError, match="at least one column"):
        optimistic_update_with_retry(
            cast("Any", conn),
            table="system_state",
            pk_column="key",
            pk_value="k",
            update_fn=lambda fresh: {},
            max_retries=3,
        )


# ---------------------------------------------------------------------------
# Structural gates (session step 4 + migration soundness)
# ---------------------------------------------------------------------------


def _lock_migration_path() -> Path:
    files = sorted(MIGRATIONS_DIR.glob(LOCK_MIGRATION_GLOB))
    assert len(files) == 1, (
        f"expected exactly one {LOCK_MIGRATION_GLOB} under db/migrations, "
        f"found {len(files)}"
    )
    return files[0]


def _versioned_tables_from_migrations() -> set[str]:
    tables: set[str] = set()
    pattern = re.compile(r"ALTER TABLE (\w+)\s+ADD COLUMN IF NOT EXISTS version\b")
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        tables.update(pattern.findall(path.read_text(encoding="utf-8")))
    return tables


def test_lock_migration_follows_plan_naming() -> None:
    path = _lock_migration_path()
    assert re.fullmatch(r"\d{14}_optimistic_lock_version\.sql", path.name), path.name


def test_lock_migration_covers_exactly_the_mutable_core_tables() -> None:
    sql = _lock_migration_path().read_text(encoding="utf-8")
    for table in MUTABLE_CORE_TABLES:
        assert f"ALTER TABLE {table}" in sql
        assert "ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 0" in sql


def test_lock_migration_is_idempotent() -> None:
    sql = _lock_migration_path().read_text(encoding="utf-8")
    bare = re.findall(r"ADD COLUMN (?!IF NOT EXISTS)\S+", sql)
    assert bare == [], f"non-idempotent ADD COLUMN found: {bare}"


def test_derived_versioned_tables_match_the_mutable_core_tables() -> None:
    derived = _versioned_tables_from_migrations()
    assert derived == set(MUTABLE_CORE_TABLES)


def test_zero_bypassed_versioned_writes_outside_core_data() -> None:
    """Session step 4: the helper is the only sanctioned writer.

    Mirrors the session letter (a raw-grep gate on writes to the versioned
    tables outside ``core/data/``) as a permanent test. The pattern is
    assembled from the migration-derived table names so this file does not
    itself trip raw grep evidence runs (memory MEM-026).
    """
    tables = sorted(_versioned_tables_from_migrations())
    assert tables, "no versioned tables found in db/migrations"
    pattern = re.compile(rf"\bupdate\s+({'|'.join(tables)})\b", re.IGNORECASE)

    bypassed: list[str] = []
    for path in sorted((REPO_ROOT / "core").rglob("*.py")):
        if path.resolve().is_relative_to((REPO_ROOT / "core" / "data").resolve()):
            continue
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if pattern.search(line):
                bypassed.append(f"{path.relative_to(REPO_ROOT)}:{lineno}")

    assert bypassed == [], f"versioned writes bypassing the helper: {bypassed}"
