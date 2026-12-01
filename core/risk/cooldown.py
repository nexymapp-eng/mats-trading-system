"""Post-trade cooldown evaluation — zero I/O (P0-4, architecture rule C1).

Pure port of ``agents/risk_management/cooldown_tracker.py`` for the new
core, consumed identically by trading-core and the backtester (golden rule
C2): the window arithmetic (:92, ``closed_at + window``) and the
block/expiry comparison (:70, ``cooldown_until > now``) are verbatim; the
Supabase queries (:17-43, :103) are NOT ported — cooldown records arrive
as pure inputs and the future pipeline adapter (P0-6) owns the fail-closed
data access. The legacy orchestrator wrapper (workflow.py:517-532) that
swallowed ``TimeoutException``/``HTTPError`` into "not blocked" is
deliberately NOT ported — its fail-closed replacement is P0-6's
deliverable; this module contributes the fail-closed-by-construction pure
layer (invalid data raises, nothing is silently lenient).

Semantics preserved verbatim:
- a symbol is blocked while ``cooldown_until > now`` (strict comparison:
  an expiry of exactly ``now`` re-opens entry, :70);
- when several records exist for a symbol, the LATEST ``cooldown_until``
  is the decision input — the legacy query (ORDER BY ... DESC LIMIT 1,
  :33-43) picked exactly that and its comment (:33-35) proves it is the
  most restrictive deterministic pick;
- no cooldown record at all means the symbol is NOT blocked (:48-53) — a
  positive no-cooldown signal, distinct from an unreachable data source.

Documented deviations (SESSION-P0-4 §2/§6):
1. The window is a mandatory :class:`CooldownConfig` argument read from
   ``params.yaml`` (``risk.cooldown_after_trade_close_hours``) instead of
   the legacy ``shared/risk_constants`` import (R5). The params key is
   deliberately distinct from ``cooldown_after_daily_halt_hours`` — the
   post-halt pause and the post-trade symbol cooldown are different
   mechanisms.
2. Datetimes must be timezone-aware and ``now`` is a mandatory argument;
   naive inputs raise. The legacy mixed naive/aware parsing of raw DB
   strings and read the clock internally (:67) — both violate C1/C6.
3. A record whose expiry is missing/None returned NOT blocked in the
   legacy code (:59-64); the port fails closed — an unreadable expiry is
   incomprehensible input, and R2 treats incomprehensible input as
   no-trade.
4. The legacy persist path (``register_trade_cooldown`` :84-110) is I/O
   by definition; only its pure window arithmetic is ported
   (:func:`cooldown_expiry`).
5. The legacy open-trade guard (a still-open trade blocks the symbol,
   :17-31) is a portfolio-state check, not a cooldown-record check; it is
   NOT ported here — pipeline composition (P0-14) gates on open positions
   before cooldown, and modelling position data here would break the
   single-responsibility split this session documents.

Contract (C1/C6): inputs are datetimes/dataclasses, outputs are
dataclasses; no DB/HTTP/file/time access; identical inputs always yield
identical outputs.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.config.params import Params

__all__ = [
    "CooldownConfig",
    "CooldownDecision",
    "CooldownRecord",
    "cooldown_expiry",
    "is_symbol_blocked",
    "most_restrictive_record",
]


def _require_aware(value: datetime, name: str) -> None:
    """Reject naive datetimes — incomprehensible time input fails closed."""
    if value.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware — fail-closed")


@dataclass(frozen=True)
class CooldownConfig:
    """Post-trade cooldown window (params ``risk.cooldown_after_trade_close_hours``).

    Raises:
        ValueError: if the window is negative.
    """

    hours_after_trade_close: float

    def __post_init__(self) -> None:
        if self.hours_after_trade_close < 0:
            raise ValueError(
                "hours_after_trade_close must be >= 0, got "
                f"{self.hours_after_trade_close}"
            )

    @classmethod
    def from_params(cls, params: Params) -> CooldownConfig:
        """Build the window from the validated params tree (R5 — one source)."""
        return cls(
            hours_after_trade_close=float(params.risk.cooldown_after_trade_close_hours)
        )


@dataclass(frozen=True)
class CooldownRecord:
    """Pure image of one ``trade_cooldowns`` row.

    The caller passes the most restrictive record for the symbol (the
    latest ``cooldown_until`` — see :func:`most_restrictive_record`).

    Raises:
        ValueError: on empty identifiers or a naive expiry (fail-closed;
            the legacy None-expiry branch :59-64 returned NOT blocked).
    """

    symbol: str
    trade_id: str
    cooldown_until: datetime  # timezone-aware

    def __post_init__(self) -> None:
        if not self.symbol.strip():
            raise ValueError("symbol must be non-empty — fail-closed")
        if not self.trade_id.strip():
            raise ValueError("trade_id must be non-empty — fail-closed")
        _require_aware(self.cooldown_until, "cooldown_until")


@dataclass(frozen=True)
class CooldownDecision:
    """Outcome of the cooldown evaluation (legacy check dict, :12-81)."""

    is_blocked: bool
    reason: str  # "cooldown_active" | "not_blocked" (legacy vocabulary)
    unblocks_at: datetime | None


def cooldown_expiry(closed_at: datetime, config: CooldownConfig) -> datetime:
    """Expiry instant of a post-trade cooldown (legacy :92 verbatim).

    ``closed_at + hours_after_trade_close``.

    Args:
        closed_at: Close instant of the trade (timezone-aware).
        config: Window from ``params.yaml`` (mandatory).

    Returns:
        The aware expiry instant.

    Raises:
        ValueError: if ``closed_at`` is naive (fail-closed).
    """
    _require_aware(closed_at, "closed_at")
    return closed_at + timedelta(hours=config.hours_after_trade_close)


def most_restrictive_record(
    records: Sequence[CooldownRecord],
) -> CooldownRecord | None:
    """The record with the latest ``cooldown_until`` (legacy pick :33-43).

    The legacy query ordered by ``cooldown_until`` descending and took one
    row; its comment (:33-35) proves the pick deterministic and most
    restrictive — if the latest expiry has passed, every earlier record
    has passed too.

    Args:
        records: All cooldown records for ONE symbol.

    Returns:
        The most restrictive record, or ``None`` for an empty sequence
        (the legacy no-record branch :48-53).

    Raises:
        ValueError: if records for different symbols are mixed in
            (fail-closed misuse guard).
    """
    if not records:
        return None
    symbols = {record.symbol.strip().upper() for record in records}
    if len(symbols) != 1:
        raise ValueError("records must belong to a single symbol — fail-closed")
    return max(records, key=lambda record: record.cooldown_until)


def is_symbol_blocked(
    record: CooldownRecord | None, symbol: str, now: datetime
) -> CooldownDecision:
    """Evaluate the cooldown state of one symbol (legacy :66-81 verbatim).

    Args:
        record: The most restrictive cooldown record for the symbol, or
            ``None`` when the data source has no record for it.
        symbol: The symbol under evaluation (comparison case-insensitive,
            mirroring the legacy ``upper()`` normalisation :14).
        now: Current instant — a mandatory argument; this module never
            reads the clock (C1/C6).

    Returns:
        :class:`CooldownDecision` with the legacy reason vocabulary:
        ``cooldown_active`` while ``cooldown_until > now``, else
        ``not_blocked`` (an expired record still carries ``unblocks_at``
        for the audit trail, legacy :77-81).

    Raises:
        ValueError: if ``now`` is naive, the symbol is empty, or the
            record belongs to a different symbol (fail-closed).
    """
    _require_aware(now, "now")
    if not symbol.strip():
        raise ValueError("symbol must be non-empty — fail-closed")
    if record is None:
        return CooldownDecision(
            is_blocked=False, reason="not_blocked", unblocks_at=None
        )
    if record.symbol.strip().upper() != symbol.strip().upper():
        raise ValueError(
            f"cooldown record symbol {record.symbol!r} does not match "
            f"requested {symbol!r} — fail-closed"
        )
    if record.cooldown_until > now:
        return CooldownDecision(
            is_blocked=True,
            reason="cooldown_active",
            unblocks_at=record.cooldown_until,
        )
    return CooldownDecision(
        is_blocked=False, reason="not_blocked", unblocks_at=record.cooldown_until
    )
