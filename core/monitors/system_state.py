"""The single reader/writer of ``system_state`` (P0-15, FIX-C3).

The table exists since P0-8 (migration ``20260912120000_core_init.sql``,
§14.3-9 verbatim: ``key TEXT PK, value JSONB NOT NULL, updated_at``) and
carries the optimistic-lock ``version`` column since P0-9 (migration
``20260912130000_optimistic_lock_version.sql``). This module is the ONLY
sanctioned access point for it outside :mod:`core.data`: every versioned
write goes through the P0-9 gate :func:`core.data.optimistic_lock.optimistic_update`
(never a hand-built statement — the P0-9 structural guard enforces that for
the whole tree, and this store exists so the machine never has to bypass it).

Keys (the migration's own comment names them — H3 verbatim):

* ``trading_halt``             — the L6 kill-switch row; payload carries
  ``halted`` plus the full :class:`HaltAttemptRecord` / flat-confirm audit
  trail (see :func:`SystemStateStore.freeze_halt`);
* ``eod_flat_confirmed_date``  — the §7.6 mandatory daily flat record.

Fail-closed contracts (R2):

* :meth:`SystemStateStore.freeze_halt` is a **first-write-or-fail** freeze:
  it targets version 0 explicitly and NEVER retries. A halt that had to
  overwrite a competing state is a classified failure (``won=False``),
  never a silent success — the boot gate reads exactly this record.
* :meth:`SystemStateStore.confirm_flat` is read-then-write with a bounded
  recompute loop; exhaustion is a classified failed record, not an
  exception escaping the machine.
* Row creation is an idempotent ``INSERT ... ON CONFLICT DO NOTHING`` at
  version 0 — creation is not a competing mutation, so it sits outside the
  optimistic gate by design (and outside the P0-9 guard's letter, which
  governs versioned writes).

Driver contract (same duck-typing as :mod:`core.data.optimistic_lock`):
psycopg-3 style connection/cursor; JSONB values are passed as Python
objects and come back already parsed. Passing plain dicts requires the
adaptation registered by :mod:`core.data.db` — psycopg 3 does NOT adapt a
bare ``dict`` to ``jsonb`` on its own (the P0-16-F1 drill found this the
hard way: every JSONB write raised ``cannot adapt type 'dict'``). Open
connections through :func:`core.data.db.connect`, never ``psycopg.connect``
directly. The connection is injected (C6) — this module performs no I/O at
import and holds no clock: timestamps enter through the injected ``now``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from core.config.params import AuditRecord, HaltAttemptRecord
from core.data.optimistic_lock import OptimisticLockConflict, optimistic_update

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    "LiveSystemState",
    "SystemStateError",
    "SystemStateKeys",
    "SystemStateStore",
]

_MAX_CONFIRM_ATTEMPTS = (
    3  # bounded recompute loop — same policy as the P0-9 gate default
)

# The §14.3-9 table: every key below is a ROW of this one table (the key
# value is a parameter, never an interpolated identifier).
_TABLE = "system_state"


class SystemStateKeys(StrEnum):
    """The §14.3-9 keys this store owns (migration comment verbatim, H3)."""

    TRADING_HALT = "trading_halt"
    EOD_FLAT_CONFIRMED_DATE = "eod_flat_confirmed_date"


class SystemStateError(Exception):
    """A structured store contract violation (fail-closed, R2)."""


def _utcnow() -> datetime:
    """Fallback clock — production wiring injects one (C6)."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class LiveSystemState:
    """One consistent read of the operational state the kernel cares about.

    Produced from a single connection so the boot gate and the machine
    never mix two snapshots (the P0-9 lesson: reads come from the same
    view as the writes they judge).
    """

    halt_record: dict[str, Any] | None
    confirmed_date: str | None

    @property
    def trading_halted(self) -> bool:
        """True only when the halt row itself says halted (missing row = False)."""
        if self.halt_record is None:
            return False
        return bool(self.halt_record.get("halted", False))

    @property
    def halt_reason_code(self) -> str | None:
        if self.halt_record is None:
            return None
        reason = self.halt_record.get("reason_code")
        return str(reason) if reason is not None else None


@dataclass
class SystemStateStore:
    """The sanctioned reader/writer of the §14.3-9 keys (C5 single-writer).

    Args:
        conn: Injected psycopg-3-style connection (C6 — no I/O at import).
        now: Injected clock for payload timestamps (C6).
        halt_attempts: Injected sink mirroring every freeze attempt (the
            wiring layer fans these out; tests collect them). Default: none.
        flat_attempts: Injected sink mirroring every confirm attempt.
    """

    conn: Any
    now: Callable[[], datetime] = _utcnow
    halt_attempts: list[HaltAttemptRecord] = field(default_factory=list)
    flat_attempts: list[AuditRecord] = field(default_factory=list)

    # ── row creation (idempotent, version 0) ──────────────────────────────
    def _ensure_row(self, key: SystemStateKeys) -> None:
        # The placeholder payload is an empty JSON object, NOT SQL NULL:
        # §14.3-9 declares `value JSONB NOT NULL`, so a NULL insert is refused
        # by the live schema (NotNullViolation — found by the G0-7 live drill
        # in P0-16-F1; the mock-based unit tests could not see it). `{}` reads
        # back as "row exists, no state recorded yet": trading_halted=False,
        # halt_reason_code=None — the same semantics as an absent halt.
        sql = (
            f"INSERT INTO {_TABLE} (key, value, version, updated_at) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (key) DO NOTHING"
        )
        with self.conn.cursor() as cursor:
            cursor.execute(sql, (key.value, {}, 0, self.now()))
        self.conn.commit()

    # ── reads ─────────────────────────────────────────────────────────────
    def read_raw(self, key: SystemStateKeys) -> Any:
        """The parsed JSONB payload of one key (``None`` when absent)."""
        sql = f"SELECT value FROM {_TABLE} WHERE key = %s"
        with self.conn.cursor() as cursor:
            cursor.execute(sql, (key.value,))
            row = cursor.fetchone()
        return None if row is None else row[0]

    def read_live_system_state(self) -> LiveSystemState:
        """One consistent snapshot of halt + daily flat confirmation."""
        halt = self.read_raw(SystemStateKeys.TRADING_HALT)
        confirmed = self.read_raw(SystemStateKeys.EOD_FLAT_CONFIRMED_DATE)
        return LiveSystemState(
            halt_record=halt if isinstance(halt, dict) else None,
            confirmed_date=(
                str(confirmed.get("date")) if isinstance(confirmed, dict) else None
            ),
        )

    # ── the L6 freeze: first-write-or-fail ────────────────────────────────
    def freeze_halt(self, *, reason_code: str) -> HaltAttemptRecord:
        """Write ``trading_halt`` at version 0 — never over a living row.

        The mandated L6 semantics (§4.5): the halt lands as the FIRST
        versioned write on the key. Any existing version > 0 (or a
        vanished row) is a classified failed attempt recorded verbatim —
        the caller (the EOD machine) turns ``won=False`` into
        ``EOD_FLATTEN_FAILED`` escalation, never into a re-freeze loop.
        """
        self._ensure_row(SystemStateKeys.TRADING_HALT)
        payload: dict[str, Any] = {
            "halted": True,
            "reason_code": reason_code,
            "frozen_at": self.now().isoformat(),
        }
        try:
            row = optimistic_update(
                self.conn,
                table=_TABLE,
                pk_column="key",
                pk_value=SystemStateKeys.TRADING_HALT.value,
                updates={"value": payload},
                expected_version=0,
            )
        except OptimisticLockConflict as conflict:
            record = HaltAttemptRecord(
                expected_version=0,
                version_after=None,
                attempts=1,
                reason_code=reason_code,
                won=False,
            )
            self.halt_attempts.append(record)
            raise SystemStateError(
                "halt freeze did not land as the first write "
                f"({conflict}) — recorded as a failed attempt (R2)"
            ) from conflict
        record = HaltAttemptRecord(
            expected_version=0,
            version_after=int(row["version"]),
            attempts=1,
            reason_code=reason_code,
            won=True,
        )
        self.halt_attempts.append(record)
        return record

    # ── the §7.6 daily confirmation ───────────────────────────────────────
    def confirm_flat(self, *, session_date: str, symbol_count: int) -> AuditRecord:
        """Record ``eod_flat_confirmed_date`` for ``session_date``.

        Bounded recompute loop over the optimistic gate; exhaustion is a
        classified failed record (``won=False``), never a silent drop.
        """
        self._ensure_row(SystemStateKeys.EOD_FLAT_CONFIRMED_DATE)
        payload: dict[str, Any] = {
            "date": session_date,
            "open_positions": symbol_count,
            "confirmed_at": self.now().isoformat(),
        }
        attempts = 0
        last_conflict: OptimisticLockConflict | None = None
        while attempts < _MAX_CONFIRM_ATTEMPTS:
            attempts += 1
            fresh = self._read_version(SystemStateKeys.EOD_FLAT_CONFIRMED_DATE)
            if fresh is None:
                last_conflict = OptimisticLockConflict(
                    table=_TABLE,
                    pk_column="key",
                    pk_value=SystemStateKeys.EOD_FLAT_CONFIRMED_DATE.value,
                    expected_version=0,
                    current_version=None,
                )
                break
            try:
                optimistic_update(
                    self.conn,
                    table=_TABLE,
                    pk_column="key",
                    pk_value=SystemStateKeys.EOD_FLAT_CONFIRMED_DATE.value,
                    updates={"value": payload},
                    expected_version=fresh,
                )
                self.flat_attempts.append(
                    AuditRecord(
                        expected_version=fresh,
                        version_after=fresh + 1,
                        attempts=attempts,
                        reason_code="EOD_FLAT_CONFIRMED",
                        won=True,
                    )
                )
                return self.flat_attempts[-1]
            except OptimisticLockConflict as conflict:
                last_conflict = conflict
        record = AuditRecord(
            expected_version=0,
            version_after=None,
            attempts=attempts,
            reason_code="EOD_FLAT_CONFIRMED",
            won=False,
        )
        self.flat_attempts.append(record)
        raise SystemStateError(
            f"flat confirmation lost the race {attempts} time(s) "
            f"({last_conflict}) — recorded as a failed attempt (R2)"
        )

    def _read_version(self, key: SystemStateKeys) -> int | None:
        sql = f"SELECT version FROM {_TABLE} WHERE key = %s"
        with self.conn.cursor() as cursor:
            cursor.execute(sql, (key.value,))
            row = cursor.fetchone()
        return None if row is None else int(row[0])
