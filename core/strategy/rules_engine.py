"""Signal decision core and entry-confirmation gate — zero I/O (P0-3, C1).

The decision kernel of the new strategy core, consumed identically by
trading-core and the backtester (golden rule C2). Ported from the legacy
pending-entry path with the two audit flaws FIXED during the transfer —
they are not reproduced (audit §17, session P0-3 steps 4-5):

- §17-1 (``agents/orchestrator/entry_confirmation.py:59-60``): the legacy
  confirmed-pending lookup matched ``symbol`` alone, so a confirmed BUY
  row could release the wait of a SELL signal on the same symbol.
  :func:`resolve_confirmed_pending` matches on ``(symbol, side)`` and
  ``PendingRow`` carries ``side`` as a mandatory field.
- §17-2 (``entry_confirmation.py:259-306``): the legacy ``_candle_confirmed``
  compared a live spot quote against the signal entry price.
  :func:`is_candle_confirmed` evaluates the close of a fully closed bar
  strictly after the signal candle — the signal's own candle can never
  confirm itself, and no spot price is an input at all.

Ports (verbatim behaviour, source line references):
- Score gate from ``agents/orchestrator/workflow.py:1358-1366``
  (``combined_score < effective_threshold`` → no trade). The legacy
  rejection string carried a penalties suffix that belongs to the legacy
  workflow's score composition, not this kernel.
- ``needs_confirmation`` order and reason strings from
  ``entry_confirmation.py:93-159``: full MTF alignment → immediate; score
  ≥ threshold + margin → immediate; confirmation-list pattern (substring
  match, lowercase) → wait; fresh S/R proximity (< ``sr_proximity_pct``%,
  resistance for BUY / support for SELL) → wait; otherwise immediate.
  The leading DB lookup became :func:`resolve_confirmed_pending` (pure).

Ownership boundaries (SESSION-P0-3 §6, AGENT-MEMORY MEM-018): MTF
timeframe counting is owned by P0-11 (FIX-A7) — this kernel receives
``mtf_aligned`` precomputed; the DB orchestration of ``pending_entries``
(save/confirm/clear) stays with the pipeline; regime score multipliers
stay with the workflow score composition. All thresholds are mandatory
arguments (R5) — callers pass them from ``params.yaml``.

Contract (C1/C6): no DB/HTTP/file access and no clock access — ``now``
and every timestamp are arguments; identical inputs yield identical
decisions.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

__all__ = [
    "ClosedBar",
    "ConfirmationDecision",
    "ConfirmationGateInputs",
    "DecisionInputs",
    "EngineDecision",
    "PendingRow",
    "Side",
    "StrategySignal",
    "decide",
    "execution_index",
    "is_candle_confirmed",
    "needs_confirmation",
    "parse_side",
    "resolve_confirmed_pending",
]

_IMMEDIATE = "immediate"
_CANDLE_CLOSE = "candle_close"


class Side(StrEnum):
    """Trade direction (legacy stored ``BUY``/``SELL`` uppercase)."""

    BUY = "BUY"
    SELL = "SELL"


class StrategySignal(StrEnum):
    """Kernel decision: enter now, wait for confirmation, or reject."""

    ENTER = "ENTER"
    WAIT = "WAIT"
    REJECT = "REJECT"


def parse_side(raw: str) -> Side:
    """Parse a legacy direction string (``buy``/``BUY``/``sell``/``SELL``).

    Raises:
        ValueError: on anything else (fail-closed; the legacy scanner
            logged a warning and kept waiting — an unknown side is a
            caller bug here, not a waitable state).
    """
    normalized = raw.strip().lower()
    if normalized == "buy":
        return Side.BUY
    if normalized == "sell":
        return Side.SELL
    raise ValueError(f"unknown side {raw!r} — expected buy/sell")


@dataclass(frozen=True)
class PendingRow:
    """Pure image of one ``pending_entries`` row.

    ``side`` is mandatory (audit §17-1 fix): the legacy row carried a
    ``direction`` column but the confirmed-lookup ignored it.
    """

    id: str
    symbol: str
    side: Side
    confirmed: bool
    created_at: datetime
    expires_at: datetime | None  # legacy quirk: NULL expiry never expires


@dataclass(frozen=True)
class ClosedBar:
    """One fully closed candle used for confirmation (audit §17-2 fix)."""

    close_ts: datetime  # close time of the bar
    close: float


@dataclass(frozen=True)
class ConfirmationDecision:
    """Outcome of the confirmation gate (legacy ``needs_confirmation`` dict)."""

    needs_wait: bool
    reason: str
    confirmation_type: str  # "candle_close" | "immediate"
    expires_minutes: int


@dataclass(frozen=True)
class ConfirmationGateInputs:
    """Pure inputs of the confirmation gate (legacy tech-report slice).

    Thresholds are mandatory (R5): legacy values are
    ``strong_score_margin=10``, ``sr_proximity_pct=0.3`` (percent),
    ``expiry_minutes=120`` (``PENDING_ENTRY_EXPIRY_MINUTES``); the
    confirmation-name list comes from ``params.yaml``
    (``strategy.confirmation_patterns``).
    """

    symbol: str
    side: Side
    combined_score: float
    effective_threshold: float
    patterns: Sequence[str | dict[str, Any]]
    mtf_aligned: bool
    current_price: float
    support_levels: Sequence[float]
    resistance_levels: Sequence[float]
    confirmation_names: Sequence[str]
    sr_proximity_pct: float
    strong_score_margin: float
    expiry_minutes: int

    def __post_init__(self) -> None:
        if self.sr_proximity_pct <= 0:
            raise ValueError(
                f"sr_proximity_pct must be > 0, got {self.sr_proximity_pct}"
            )
        if self.strong_score_margin < 0:
            raise ValueError(
                f"strong_score_margin must be >= 0, got {self.strong_score_margin}"
            )
        if self.expiry_minutes < 1:
            raise ValueError(f"expiry_minutes must be >= 1, got {self.expiry_minutes}")


@dataclass(frozen=True)
class DecisionInputs:
    """Full kernel inputs for :func:`decide` (one decision, one process)."""

    gate: ConfirmationGateInputs
    pending_rows: Sequence[PendingRow]
    now: datetime


@dataclass(frozen=True)
class EngineDecision:
    """Kernel decision with the legacy reason vocabulary."""

    signal: StrategySignal
    reason: str
    confirmation_type: str  # "candle_close" | "immediate"
    expires_minutes: int
    pending_to_clear_id: str | None = None  # confirmed row to consume


# ───────────────────────────────────────────────────────────────────────────
# Audit §17-1 fix — confirmed-pending resolution on (symbol, side)
# ───────────────────────────────────────────────────────────────────────────


def resolve_confirmed_pending(
    rows: Sequence[PendingRow],
    symbol: str,
    side: Side,
    now: datetime,
) -> PendingRow | None:
    """Latest valid confirmed row for ``(symbol, side)``, else ``None``.

    Fix for audit §17-1: the legacy lookup (entry_confirmation.py:59-67)
    filtered on ``symbol`` + ``confirmed`` only, so a BUY confirmation
    could release a SELL wait on the same symbol. Here the side must
    match exactly. Expired rows are skipped (the caller clears them);
    a ``None`` expiry keeps the legacy never-expires behaviour.
    """
    valid = [
        row
        for row in rows
        if row.symbol == symbol
        and row.side == side
        and row.confirmed
        and (row.expires_at is None or now <= row.expires_at)
    ]
    if not valid:
        return None
    return max(valid, key=lambda row: row.created_at)


# ───────────────────────────────────────────────────────────────────────────
# Audit §17-2 fix — confirmation on a closed bar, never a spot quote
# ───────────────────────────────────────────────────────────────────────────


def is_candle_confirmed(
    side: Side,
    entry_price: float,
    bar: ClosedBar,
    signal_close_ts: datetime,
) -> bool:
    """Confirm a pending entry using a fully closed bar in signal direction.

    Fix for audit §17-2: the legacy check compared the live spot price
    (entry_confirmation.py:259-306) — a momentary quote could confirm an
    entry with no closed candle behind it. Rules here:

    - the bar must close strictly AFTER the signal candle (§6.3: the
      signal's own candle can never confirm itself — next-bar rule);
    - BUY → ``bar.close > entry_price`` strictly; SELL → strictly below;
    - a non-positive entry price keeps the entry waiting (legacy
      fail-safe branch, :300-302) instead of raising.
    """
    if bar.close_ts <= signal_close_ts:
        return False
    if entry_price <= 0:
        return False
    if side is Side.BUY:
        return bar.close > entry_price
    return bar.close < entry_price


# ───────────────────────────────────────────────────────────────────────────
# Confirmation gate — verbatim port of entry_confirmation.py:93-159
# ───────────────────────────────────────────────────────────────────────────


def _pattern_names(patterns: Sequence[str | dict[str, Any]]) -> list[str]:
    """Legacy flattening: items are names or dicts with a ``name`` key."""
    names: list[str] = []
    for pattern in patterns:
        if isinstance(pattern, str):
            names.append(pattern)
        else:
            names.append(str(pattern.get("name", "")))
    return names


def needs_confirmation(inputs: ConfirmationGateInputs) -> ConfirmationDecision:
    """Decide wait-vs-immediate for a score-passing signal (pure).

    Order and reason strings verbatim from the legacy
    ``needs_confirmation`` body (entry_confirmation.py:93-159); the
    leading confirmed-pending DB lookup moved to
    :func:`resolve_confirmed_pending` (§17-1 fix).
    """
    # Full MTF alignment — skip confirmation
    if inputs.mtf_aligned:
        return ConfirmationDecision(
            needs_wait=False,
            reason="Full MTF alignment (3/3) — immediate entry",
            confirmation_type=_IMMEDIATE,
            expires_minutes=0,
        )

    # Very high score — skip confirmation
    if inputs.combined_score >= inputs.effective_threshold + inputs.strong_score_margin:
        return ConfirmationDecision(
            needs_wait=False,
            reason=(
                f"Score {inputs.combined_score:.1f} far above threshold "
                f"{inputs.effective_threshold} "
                f"(+{inputs.strong_score_margin:g}) — immediate"
            ),
            confirmation_type=_IMMEDIATE,
            expires_minutes=0,
        )

    # Pattern requiring confirmation (substring match, lowercase — verbatim)
    matched: str | None = None
    for pattern_name in _pattern_names(inputs.patterns):
        lowered = pattern_name.lower()
        for required in inputs.confirmation_names:
            if required in lowered:
                matched = lowered
                break
        if matched:
            break

    if matched:
        return ConfirmationDecision(
            needs_wait=True,
            reason=(f"Pattern '{matched}' detected — waiting for confirmation candle"),
            confirmation_type=_CANDLE_CLOSE,
            expires_minutes=inputs.expiry_minutes,
        )

    # S/R proximity — fresh breakout needs confirmation (side-aware)
    if inputs.current_price > 0:
        levels = (
            inputs.resistance_levels
            if inputs.side is Side.BUY
            else inputs.support_levels
        )
        for level in levels:
            distance_pct = (
                abs(inputs.current_price - level) / inputs.current_price * 100
            )
            if distance_pct < inputs.sr_proximity_pct:
                return ConfirmationDecision(
                    needs_wait=True,
                    reason=(
                        f"Price {distance_pct:.2f}% from S/R {level:.2f} — "
                        "waiting for breakout confirmation"
                    ),
                    confirmation_type=_CANDLE_CLOSE,
                    expires_minutes=inputs.expiry_minutes,
                )

    # Default: immediate entry
    return ConfirmationDecision(
        needs_wait=False,
        reason="No confirmation pattern detected — immediate entry",
        confirmation_type=_IMMEDIATE,
        expires_minutes=0,
    )


# ───────────────────────────────────────────────────────────────────────────
# Kernel decision — score gate (workflow.py:1358-1366) then the gate above
# ───────────────────────────────────────────────────────────────────────────


def decide(inputs: DecisionInputs) -> EngineDecision:
    """One decision for one signal — the whole kernel in one process (C3).

    Order mirrors the legacy workflow: the score gate rejects first
    (workflow.py:1358-1366), then a valid confirmed pending row for
    ``(symbol, side)`` releases the wait (§17-1 fix), then the
    confirmation gate decides wait-vs-immediate.
    """
    gate = inputs.gate

    # Score gate — verbatim comparison, legacy rejection semantics.
    if gate.combined_score < gate.effective_threshold:
        return EngineDecision(
            signal=StrategySignal.REJECT,
            reason=(
                f"Score {gate.combined_score:.1f} below threshold "
                f"{gate.effective_threshold}"
            ),
            confirmation_type=_IMMEDIATE,
            expires_minutes=0,
        )

    # §17-1 fix: only a confirmation of the SAME side releases the wait.
    confirmed = resolve_confirmed_pending(
        inputs.pending_rows, gate.symbol, gate.side, inputs.now
    )
    if confirmed is not None:
        return EngineDecision(
            signal=StrategySignal.ENTER,
            reason="Previous pending entry was confirmed",
            confirmation_type=_IMMEDIATE,
            expires_minutes=0,
            pending_to_clear_id=confirmed.id,
        )

    gate_result = needs_confirmation(gate)
    if gate_result.needs_wait:
        return EngineDecision(
            signal=StrategySignal.WAIT,
            reason=gate_result.reason,
            confirmation_type=gate_result.confirmation_type,
            expires_minutes=gate_result.expires_minutes,
        )
    return EngineDecision(
        signal=StrategySignal.ENTER,
        reason=gate_result.reason,
        confirmation_type=gate_result.confirmation_type,
        expires_minutes=gate_result.expires_minutes,
    )


# ───────────────────────────────────────────────────────────────────────────
# §6.3 timing rule — execution on the NEXT bar, no look-ahead
# ───────────────────────────────────────────────────────────────────────────


def execution_index(decision_close_index: int, total_bars: int) -> int | None:
    """Index of the bar a decision is executed on, or ``None``.

    Rule §6.3: a signal computed on the close of bar ``i`` executes on
    bar ``i + 1`` — never on the decision bar itself (no look-ahead).
    ``None`` means the decision bar is the last bar: there is no next
    bar yet, so nothing executes and the signal waits for new data.

    Raises:
        ValueError: if ``total_bars < 1`` or the index is out of range.
    """
    if total_bars < 1:
        raise ValueError(f"total_bars must be >= 1, got {total_bars}")
    if not 0 <= decision_close_index < total_bars:
        raise ValueError(
            f"decision_close_index {decision_close_index} out of range "
            f"for {total_bars} bars"
        )
    nxt = decision_close_index + 1
    return nxt if nxt < total_bars else None
