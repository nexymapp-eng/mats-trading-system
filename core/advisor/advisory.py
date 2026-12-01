"""Advisory record assembly, daily budget, and the append-only writer
(session P0-13, FIX-A9 — the reporting-layer ledger for ai_advisory_log).

R7 boundary, restated where it is enforced: this module is *called by*
the advisor layer only. Nothing in ``core/strategy/`` or
``core/pipeline/`` may import it — the automated import-graph guard in
``core/pipeline/tests/test_ai_isolation.py`` fails the build if that
ever changes.

Schema is Master-Plan §14.3 item 6 verbatim (the migration is
``db/migrations/20260913000000_ai_advisory_log.sql``); the writer is
INSERT-only — append-only per §11.2, there is no update or delete path
in this module at all.

DB driver contract: duck-typed over the minimal DBAPI surface
(psycopg-3 style) exactly like ``core/data/optimistic_lock.py`` — the
connection layer is wired in P0-14, so the writer accepts any object
providing ``cursor()``/``commit``/``rollback`` and imports no driver.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

ADVISORY_TABLE = "ai_advisory_log"

_VALID_DIRECTIONS: frozenset[str] = frozenset(
    {"very_bullish", "bullish", "neutral", "bearish", "very_bearish"}
)


class AdvisoryBudgetExhausted(Exception):  # noqa: N818 — classified condition,
    # not a programming error; same naming rationale as OptimisticLockConflict
    """The advisor hit its ``daily_budget_requests`` ceiling.

    The advisory call is skipped and the fact is surfaced to the caller
    — silently dropping it would corrupt the reporting ledger's
    completeness (R2 spirit applied to reporting, not decisions).
    """


@dataclass(frozen=True)
class AdvisoryRecord:
    """One row of ``ai_advisory_log`` (§14.3-6 columns, verbatim names)."""

    signal_id: Any | None
    symbol: str
    advisory_direction: str
    advisory_confidence: Decimal
    why_wrong: str


class _Cursor(Protocol):
    """Minimal psycopg-3-style cursor surface this writer relies on."""

    def execute(self, query: str, params: Any = None) -> None: ...

    def __enter__(self) -> _Cursor: ...

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool | None: ...


class _Connection(Protocol):
    """Minimal psycopg-3-style connection surface this writer relies on."""

    def cursor(self) -> _Cursor: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


def build_advisory_record(
    *,
    signal_id: Any | None,
    symbol: str,
    advisory_direction: str,
    advisory_confidence: float | Decimal,
    why_wrong: str,
) -> AdvisoryRecord:
    """Assemble and validate one advisory row (pure — no I/O).

    Raises:
        ValueError: empty symbol, unknown direction, or confidence
            outside [0, 100] — a malformed advisory must never reach the
            ledger and fail mid-INSERT.
    """
    if not symbol:
        raise ValueError("symbol must be non-empty")
    if advisory_direction not in _VALID_DIRECTIONS:
        raise ValueError(
            f"advisory_direction must be one of {sorted(_VALID_DIRECTIONS)}, "
            f"got {advisory_direction!r}"
        )
    confidence = Decimal(str(advisory_confidence))
    if not (Decimal("0") <= confidence <= Decimal("100")):
        raise ValueError(
            f"advisory_confidence must be within [0, 100], got {confidence}"
        )
    return AdvisoryRecord(
        signal_id=signal_id,
        symbol=symbol,
        advisory_direction=advisory_direction,
        advisory_confidence=confidence,
        why_wrong=why_wrong,
    )


def check_daily_budget(*, used: int, limit: int) -> None:
    """Enforce the ``ai_advisory.daily_budget_requests`` ceiling (params).

    Args:
        used: requests already spent today (>= 0).
        limit: the configured daily ceiling (>= 0; 0 disables the advisor).

    Raises:
        ValueError: negative arguments.
        AdvisoryBudgetExhausted: ``used >= limit`` — the caller skips the
            advisory request and reports the skip.
    """
    if used < 0:
        raise ValueError(f"used must be >= 0, got {used}")
    if limit < 0:
        raise ValueError(f"limit must be >= 0, got {limit}")
    if used >= limit:
        raise AdvisoryBudgetExhausted(
            f"daily advisory budget exhausted: {used}/{limit} requests used"
        )


def write_advisory_log(conn: _Connection, record: AdvisoryRecord) -> None:
    """Insert one advisory row — the only write path to the ledger.

    INSERT-only by construction (§11.2 append-only): no UPDATE and no
    DELETE exist in this module. The transaction is owned by this call
    (commit on success, rollback on failure — R2: never half-written,
    never silent).
    """
    sql = (
        f"INSERT INTO {ADVISORY_TABLE} "
        "(signal_id, symbol, advisory_direction, advisory_confidence, why_wrong) "
        "VALUES (%s, %s, %s, %s, %s)"
    )
    params: tuple[Any, ...] = (
        record.signal_id,
        record.symbol,
        record.advisory_direction,
        record.advisory_confidence,
        record.why_wrong,
    )
    with conn.cursor() as cursor:
        cursor.execute(sql, params)
    conn.commit()


__all__ = [
    "ADVISORY_TABLE",
    "AdvisoryBudgetExhausted",
    "AdvisoryRecord",
    "build_advisory_record",
    "check_daily_budget",
    "write_advisory_log",
]
