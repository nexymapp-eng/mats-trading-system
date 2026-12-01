"""Optimistic locking for the core stack — the single versioned-write gate
(session P0-9, FIX-A6).

FIX-A6 (Master-Plan §2.1): the legacy FIX-2/FIX-3 deleted the optimistic
lock instead of repairing a NULL version. This module restores it for the
Postgres core stack: every competing write to a mutable core table goes
through :func:`optimistic_update`, which conditions the statement on the
row's current ``version`` and increments it. Zero affected rows is a
classified :class:`OptimisticLockConflict` — never a silent lost update
(constitution R2: fail closed, not silent).

The legacy reference (``shared/optimistic_lock.py``) is a Supabase-client
implementation; its semantics are preserved here deliberately:

* version lives in the WHERE clause and the SET clause of one statement —
  not as a read-modify-write race window;
* the conflict carries the table, key, expected version, and the version
  visible to the caller after the conflict (diagnostics, same connection);
* deliberate retry is *recompute-based only* (``optimistic_update_with_retry``
  hands the fresh row to the caller's callback): a blind static retry — the
  Last-Write-Wins hole the legacy code had to defend against (defect S1) —
  is impossible by construction because the API accepts no static updates.

Driver contract: this module is duck-typed over the minimal DBAPI surface
(psycopg-3 style) — ``cursor()`` context manager, ``execute``/``fetchone``,
``rowcount``, ``description`` (columns expose ``.name``), and
``commit``/``rollback``. It imports no driver: the connection layer is
wired in session P0-14. Transactions are owned by the helper: one gate call
is one atomic write (commit on success, rollback on conflict).

SQL safety: table/column/pk identifiers are validated against
``^[a-z][a-z0-9_]*$`` and interpolated; every value is a bound parameter.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


class OptimisticLockConflict(Exception):  # noqa: N818 — see docstring note
    """A versioned write affected zero rows — the row moved (or vanished).

    Naming note (N818): the identifier is mandated verbatim by the
    governing session spec (P0-9 step 2: "استثناء مصنَّف
    OptimisticLockConflict"); the legacy reference kept an ``*Error``
    suffix only because that spec predates this one.

    ``current_version`` is the version visible to the caller's connection
    right after the conflict; ``None`` means the row does not exist.
    Callers either retry deliberately through
    :func:`optimistic_update_with_retry` (which re-reads and recomputes) or
    surface the failure — swallowing it is a rule-R2 violation.
    """

    def __init__(
        self,
        *,
        table: str,
        pk_column: str,
        pk_value: Any,
        expected_version: int,
        current_version: int | None,
    ) -> None:
        self.table = table
        self.pk_column = pk_column
        self.pk_value = pk_value
        self.expected_version = expected_version
        self.current_version = current_version
        detail = (
            "row not found"
            if current_version is None
            else (f"current version {current_version}")
        )
        super().__init__(
            f"optimistic lock conflict on {table}/{pk_column}={pk_value!r}: "
            f"expected version {expected_version}, {detail}"
        )


class _Column(Protocol):
    """One column of a result cursor's description (psycopg-3 style)."""

    name: str


class _Cursor(Protocol):
    """Minimal psycopg-3-style cursor surface this module relies on."""

    rowcount: int
    description: Sequence[_Column] | None

    def execute(self, query: str, params: Any = None) -> None: ...

    def fetchone(self) -> tuple[Any, ...] | None: ...

    def __enter__(self) -> _Cursor: ...

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool | None: ...


class _Connection(Protocol):
    """Minimal psycopg-3-style connection surface this module relies on."""

    def cursor(self) -> _Cursor: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _validate_identifier(kind: str, value: str) -> str:
    """Return ``value`` if it is a plain lowercase SQL identifier."""
    if not _IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"invalid {kind} identifier: {value!r}")
    return value


def _row_as_dict(
    description: Sequence[_Column], row: tuple[Any, ...]
) -> dict[str, Any]:
    return {column.name: value for column, value in zip(description, row, strict=True)}


def _fetch_versioned_row(
    conn: _Connection, *, table: str, pk_column: str, pk_value: Any
) -> dict[str, Any] | None:
    """Read one row with its ``version`` field (diagnostics / retry base)."""
    _validate_identifier("table", table)
    _validate_identifier("primary-key column", pk_column)
    sql = f"SELECT * FROM {table} WHERE {pk_column} = %s"
    with conn.cursor() as cursor:
        cursor.execute(sql, (pk_value,))
        description = cursor.description
        row = cursor.fetchone()
    if description is None or row is None:
        return None
    return _row_as_dict(description, row)


def _current_version(
    conn: _Connection, *, table: str, pk_column: str, pk_value: Any
) -> int | None:
    row = _fetch_versioned_row(
        conn, table=table, pk_column=pk_column, pk_value=pk_value
    )
    if row is None:
        return None
    return int(row["version"])


def optimistic_update(
    conn: _Connection,
    *,
    table: str,
    pk_value: Any,
    updates: dict[str, Any],
    expected_version: int,
    pk_column: str = "id",
) -> dict[str, Any]:
    """One versioned write: the only gate for competing core-table updates.

    Builds one statement of the shape::

        <write {table}> SET {col = %s, ...}, version = %s
            WHERE {pk_column} = %s AND version = %s RETURNING *

    ``version`` is owned by this helper: it must not appear in ``updates``
    and is always set to ``expected_version + 1``. Zero affected rows means
    another writer moved the row (or it never existed) — the transaction is
    rolled back and :class:`OptimisticLockConflict` is raised with the
    version visible to this connection. The caller's expected version is
    its responsibility: read the row (including ``version``), then call.

    Args:
        conn: DBAPI connection (transaction is owned by this call).
        table: target table (validated identifier).
        pk_value: value of the primary key for the row.
        updates: column -> new value; must be non-empty and exclude
            ``version``.
        expected_version: the version the caller read before writing.
        pk_column: primary-key column name (defaults to ``id``; the core
            tables use ``key`` and ``item_no``).

    Returns:
        The rewritten row (RETURNING), as a column-name dict including the
        new ``version``.

    Raises:
        ValueError: empty ``updates``, ``version`` inside ``updates``,
            negative ``expected_version``, or an invalid identifier.
        OptimisticLockConflict: zero rows matched — lost the race or the
            row is missing.
    """
    _validate_identifier("table", table)
    _validate_identifier("primary-key column", pk_column)
    if not updates:
        raise ValueError("updates must not be empty")
    if "version" in updates:
        raise ValueError("updates must not contain 'version' — the helper owns it")
    for column in updates:
        _validate_identifier("column", column)
    if expected_version < 0:
        raise ValueError("expected_version must be >= 0 (versions start at 0)")

    new_version = expected_version + 1
    set_clause = ", ".join(f"{column} = %s" for column in updates)
    sql = (
        f"UPDATE {table} SET {set_clause}, version = %s "
        f"WHERE {pk_column} = %s AND version = %s RETURNING *"
    )
    params: list[Any] = [
        *updates.values(),
        new_version,
        pk_value,
        expected_version,
    ]

    current_version: int | None = None
    description: Sequence[_Column] | None = None
    row: tuple[Any, ...] | None = None
    with conn.cursor() as cursor:
        cursor.execute(sql, params)
        affected = cursor.rowcount
        if affected == 0:
            current_version = _current_version(
                conn, table=table, pk_column=pk_column, pk_value=pk_value
            )
        else:
            description = cursor.description
            row = cursor.fetchone()

    if affected == 0:
        conn.rollback()
        raise OptimisticLockConflict(
            table=table,
            pk_column=pk_column,
            pk_value=pk_value,
            expected_version=expected_version,
            current_version=current_version,
        )

    if description is None or row is None:
        # The driver reported affected rows but returned none of them —
        # a contract violation on its side. Fail closed (R2), not silent.
        conn.rollback()
        raise RuntimeError(
            f"versioned statement on {table} reported {affected} affected "
            "row(s) but RETURNING produced no row"
        )

    conn.commit()
    return _row_as_dict(description, row)


def optimistic_update_with_retry(
    conn: _Connection,
    *,
    table: str,
    pk_value: Any,
    update_fn: Callable[[dict[str, Any]], dict[str, Any]],
    pk_column: str = "id",
    max_retries: int = 3,
) -> dict[str, Any]:
    """Deliberate (recompute-based) retry on top of :func:`optimistic_update`.

    On conflict this helper re-reads the fresh row and hands it to
    ``update_fn(fresh_row)`` which must return the updates to apply against
    the new version. Because updates are always recomputed from the row
    just read, the legacy Last-Write-Wins hazard (blind static retry) is
    structurally impossible here.

    Args:
        conn: DBAPI connection (transaction owned per attempt).
        table: target table (validated identifier).
        pk_value: value of the primary key for the row.
        update_fn: callable receiving the fresh row dict (including
            ``version``) and returning a non-empty updates dict without
            ``version``.
        pk_column: primary-key column name (defaults to ``id``).
        max_retries: number of retries after the first conflict
            (total attempts = ``max_retries + 1``; minimum 1 retry).

    Returns:
        The final rewritten row, as :func:`optimistic_update` returns.

    Raises:
        ValueError: invalid identifiers, ``max_retries < 1``, or
            ``update_fn`` returning an empty/``version``-carrying dict.
        OptimisticLockConflict: the row does not exist, or every attempt
            lost the race — the last conflict propagates as-is.
    """
    _validate_identifier("table", table)
    _validate_identifier("primary-key column", pk_column)
    if max_retries < 1:
        raise ValueError("max_retries must be >= 1")

    attempts_remaining = max_retries + 1
    while True:
        fresh = _fetch_versioned_row(
            conn, table=table, pk_column=pk_column, pk_value=pk_value
        )
        if fresh is None:
            raise OptimisticLockConflict(
                table=table,
                pk_column=pk_column,
                pk_value=pk_value,
                expected_version=0,
                current_version=None,
            )
        updates = update_fn(fresh)
        if not updates:
            raise ValueError("update_fn must return at least one column to change")
        attempts_remaining -= 1
        try:
            return optimistic_update(
                conn,
                table=table,
                pk_column=pk_column,
                pk_value=pk_value,
                updates=updates,
                expected_version=int(fresh["version"]),
            )
        except OptimisticLockConflict:
            if attempts_remaining <= 0:
                raise
            continue
