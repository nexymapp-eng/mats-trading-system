"""The EOD Flatten state machine — literal Master-Plan §7.6 (P0-15, FIX-C3).

``EOD_IDLE (14:00) → EOD_NO_ENTRY (15:15) → EOD_FLATTEN_ISSUED (15:45) →
EOD_VERIFYING (poll every 10 s) → EOD_RECONCILING (three-way match) →
EOD_FLAT_CONFIRMED (the mandatory daily record in system_state)`` — and at
the deadline (16:05) any failure or leftover → ``EOD_FLATTEN_FAILED``:
``trading_halt=true`` frozen in ``system_state`` + a CRITICAL record + a
sell retry every 10 seconds (L6, §4.5).

The plan's rule is verbatim here: "نجح التصفير" does NOT mean "the job
ran" — it means **zero positions confirmed from the broker + the ledger
match**. Success is an INSTALLED state with proof, which is why the
daily record is written only after the machine holds that proof (session
criterion 2) and why an unproven poll failure can never be flat (criterion 3).

P0-15 wiring (P2-8 turns the placeholders live):

* ``issue``   — placeholder broker action: :func:`flatten_positions` over
  the injected gateway shape (no real broker call exists in core/ — the
  session prohibition; P2 wires :class:`BrokerGateway`);
* ``reconcile`` — placeholder three-way match: system orders x broker x
  settlement ledger. In P0 the system-orders and ledger legs are injected
  readers defaulting to empty (no order store exists yet — its table
  belongs to P2-4); the machine treats ``None`` as an unmatched leg and
  refuses confirmation (fail-closed, R2).

Determinism and structure:

* C6 — the clock is injected (``now``); the machine holds no wall clock;
* R5 — every time threshold comes from params (``market.session``,
  ``execution``) built into :class:`EodMachineConfig` at composition; the
  reason vocabulary is the params ladder (``monitors.eod_flatten``);
* the halt freeze and the flat confirmation are injected callables bound
  to the system-state store (:mod:`core.monitors.system_state`) — the
  machine produces the records, the store owns the writes;
* one ``evaluate`` call is capped by ``eod_check_timeout_s`` (params) —
  the scheduler wrapper in :mod:`core.scheduler.jobs` enforces the same
  deadline so a hung broker read can never block the loop past it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime, time, timedelta

    from core.config.params import AuditRecord, EodFlattenMonitor, HaltAttemptRecord

__all__ = [
    "EodMachine",
    "EodMachineConfig",
    "EodObservation",
    "EodOutcome",
    "EodPhase",
    "EodPosition",
    "flatten_positions",
]


class EodPhase(StrEnum):
    """The §7.6 state chain — names are the plan's verbatim (H3)."""

    EOD_IDLE = "EOD_IDLE"
    EOD_NO_ENTRY = "EOD_NO_ENTRY"
    EOD_FLATTEN_ISSUED = "EOD_FLATTEN_ISSUED"
    EOD_VERIFYING = "EOD_VERIFYING"
    EOD_RECONCILING = "EOD_RECONCILING"
    EOD_FLAT_CONFIRMED = "EOD_FLAT_CONFIRMED"
    EOD_FLATTEN_FAILED = "EOD_FLATTEN_FAILED"


class EodObservation(StrEnum):
    """The classified result of one broker-positions poll."""

    NO_OPEN_POSITIONS = "no_open_positions"
    POSITIONS_PRESENT = "positions_present"
    POLL_FAILURE = "poll_failure"


_REASON_ATTR: dict[EodPhase, str] = {
    EodPhase.EOD_IDLE: "reason_idle",
    EodPhase.EOD_NO_ENTRY: "reason_no_entry",
    EodPhase.EOD_FLATTEN_ISSUED: "reason_flatten_issued",
    EodPhase.EOD_VERIFYING: "reason_verifying",
    EodPhase.EOD_RECONCILING: "reason_reconciling",
    EodPhase.EOD_FLAT_CONFIRMED: "reason_flat_confirmed",
    EodPhase.EOD_FLATTEN_FAILED: "reason_flatten_failed",
}


@dataclass(frozen=True)
class EodPosition:
    """One open position as the machine sees it (duck-typed at the edges)."""

    symbol: str
    qty: float


@dataclass(frozen=True)
class EodMachineConfig:
    """Params-derived machine constants (R5 — built once at composition).

    Times are exchange-local wall times from ``market.session`` and
    ``execution`` (14:00 idle probe is derived as the midpoint between
    the open and the 15:15 no-entry gate, per §7.6's 14:00 anchor).
    """

    session_open: time
    no_entry_time: time
    flatten_time: time
    session_close: time
    deadline: time
    verify_poll: timedelta
    check_timeout: timedelta
    reasons: EodFlattenMonitor
    flatten_actions: Callable[[tuple[EodPosition, ...]], Any] | None = None


class HaltFreezeAttempt(Protocol):
    """The store-bound freeze call (``SystemStateStore.freeze_halt``)."""

    def __call__(self, *, reason_code: str) -> HaltAttemptRecord: ...


class FlatConfirmAttempt(Protocol):
    """The store-bound confirm call (``SystemStateStore.confirm_flat``)."""

    def __call__(self, *, session_date: str, symbol_count: int) -> AuditRecord: ...


@dataclass(frozen=True)
class EodOutcome:
    """One ``evaluate`` verdict — the machine's classified audit record."""

    phase: EodPhase
    reason: str
    attempts: int = 0
    remaining_symbols: tuple[str, ...] = ()
    halt_freeze: HaltAttemptRecord | None = None
    flat_confirm: AuditRecord | None = None


@dataclass
class EodMachine:
    """The §7.6 chain as a step machine over injected time and readers.

    Args:
        config: Params-derived constants (see :class:`EodMachineConfig`).
        freeze_attempt: Bound to the system-state store (halt freeze).
        confirm_attempt: Bound to the system-state store (daily record).
        reconcile: Optional injected three-way match (system x broker x
            ledger); ``None`` keeps the placeholder refuse-confirmation
            contract (no proof, no record — P2-7 wires the real one).
    """

    config: EodMachineConfig
    freeze_attempt: HaltFreezeAttempt
    confirm_attempt: FlatConfirmAttempt
    reconcile: Callable[[], bool] | None = None
    gateway: Any = None
    log: logging.Logger = field(
        default_factory=lambda: logging.getLogger("core.monitors.eod_flatten")
    )

    def bind_gateway(self, gateway: Any) -> None:
        """Bind the broker-shaped double that executes the FLATTEN_ISSUED action.

        P0-15 wiring: the kernel binds a drill double (P2-8 binds the real
        gateway). Unbound, the issue action still runs its observation and
        any ``flatten_actions`` callable from the config.
        """
        self.gateway = gateway

    def __post_init__(self) -> None:
        self._issued: bool = False
        self._verify_failures: int = 0
        self._last_remaining: tuple[str, ...] = ()
        self._position_snapshot: tuple[EodPosition, ...] = ()
        self._confirmed_date: str | None = None

    # ── the state chain (one evaluate = one scheduler tick) ───────────────
    def evaluate(
        self, now: datetime, list_positions: Callable[[], Sequence[Any]]
    ) -> EodOutcome:
        """Advance the §7.6 chain to the phase ``now`` mandates.

        Raises:
            ValueError: ``now`` is naive (C6 — the machine never guesses
                a timezone; fail-closed on the clock itself).
        """
        _assert_aware(now)
        config = self.config
        reasons = config.reasons
        clock = now.timetz().replace(tzinfo=None)

        if clock < config.no_entry_time:
            return EodOutcome(EodPhase.EOD_IDLE, reasons.reason_idle)
        if clock < config.flatten_time:
            return EodOutcome(EodPhase.EOD_NO_ENTRY, reasons.reason_no_entry)

        # The confirmed day is terminal: EOD_FLAT_CONFIRMED holds until the
        # date rolls over (the durable truth is the system_state record;
        # this guard only stops the same process from re-issuing after it).
        today = _et_date_key(now)
        if self._confirmed_date == today:
            return EodOutcome(EodPhase.EOD_IDLE, reasons.reason_idle)

        if not self._issued:
            self._issue(now, list_positions)
            if clock < config.deadline:
                return EodOutcome(
                    EodPhase.EOD_FLATTEN_ISSUED, reasons.reason_flatten_issued
                )
            # Woken up at/after the deadline (fresh restart): verify
            # decisively in the same tick — a machine that opens its eyes
            # past 16:05 never waits another cycle to classify (R2).
            return self._verify_tick(now, list_positions, decisive=True)

        # The FLATTEN_ISSUED action ran; every later tick is a verify poll
        # (10 s cadence = the scheduler interval) until proof or deadline.
        if clock < config.deadline:
            return self._verify_tick(now, list_positions, decisive=False)
        return self._verify_tick(now, list_positions, decisive=True)

    # ── phase actions ─────────────────────────────────────────────────────
    def observe(
        self, now: datetime, list_positions: Callable[[], Sequence[Any]]
    ) -> EodObservation:
        """One poll of the broker's positions, classified (never silent).

        ANY reader failure — connection, timeout, malformed payload — is
        a POLL_FAILURE: silence is never flat (R2). The exceptions are
        deliberately caught wide: the injected reader is the system
        boundary and every failure mode it can raise must classify, not
        propagate into the scheduler loop (documented decision, §4.3-4).
        """
        _assert_aware(now)
        try:
            positions = list(list_positions())
        except Exception as exc:  # classified boundary — see docstring
            self.log.warning(
                "broker positions poll failed (event=%s error=%r)",
                "eod_poll_failure",
                exc,
            )
            return EodObservation.POLL_FAILURE
        snapshot = tuple(
            EodPosition(symbol=str(position.symbol), qty=float(position.qty))
            for position in positions
            if float(position.qty) > 0
        )
        self._position_snapshot = snapshot
        self._last_remaining = tuple(position.symbol for position in snapshot)
        if snapshot:
            return EodObservation.POSITIONS_PRESENT
        return EodObservation.NO_OPEN_POSITIONS

    def _issue(
        self, now: datetime, list_positions: Callable[[], Sequence[Any]]
    ) -> None:
        """The FLATTEN_ISSUED action (idempotent per cycle).

        Placeholder wiring: positions come from the injected reader and
        the sell/cancel actions go through the gateway-shaped double.
        A read failure here does not abort the cycle — the verify ticks
        that follow will keep failing until the deadline classifies it.
        """
        self._issued = True
        self._verify_failures = 0
        observation = self.observe(now, list_positions)
        if observation is EodObservation.POLL_FAILURE:
            return  # nothing to act on — verification will surface it
        if not self._position_snapshot:
            return
        try:
            if self.gateway is not None:
                sells = flatten_positions(self._position_snapshot, gateway=self.gateway)
                self.log.info(
                    "flatten issued via gateway (event=%s sells=%s)",
                    "eod_flatten_issued",
                    sells,
                )
            elif self.config.flatten_actions is not None:
                self.config.flatten_actions(self._position_snapshot)
                self.log.info(
                    "flatten issued (event=%s sells=%s)",
                    "eod_flatten_issued",
                    len(self._position_snapshot),
                )
        except Exception as exc:  # classified boundary — see docstring
            # A failed sell/cancel must not crash the scheduler loop: the
            # 10 s verify ticks keep observing, and the deadline (16:05)
            # classifies leftovers as EOD_FLATTEN_FAILED (R2 — fail
            # closed, never silently).
            self.log.warning(
                "flatten action failed (event=%s error=%r)",
                "eod_flatten_action_failure",
                exc,
            )

    def _verify_tick(
        self,
        now: datetime,
        list_positions: Callable[[], Sequence[Any]],
        *,
        decisive: bool,
    ) -> EodOutcome:
        """One 10-second verify poll; at/after the deadline it is decisive."""
        reasons = self.config.reasons
        observation = self.observe(now, list_positions)

        if observation is EodObservation.NO_OPEN_POSITIONS:
            clean = self._reconcile_clean()
            if clean:
                return self._confirm(now)
            if decisive:
                return self._escalate(
                    now,
                    reason_code=reasons.reason_flatten_failed,
                    attempts=self._verify_failures + 1,
                    reconciliation=False,
                )
            self._verify_failures += 1
            return EodOutcome(
                EodPhase.EOD_VERIFYING,
                reasons.reason_verifying,
                attempts=self._verify_failures,
            )

        self._verify_failures += 1
        if decisive:
            return self._escalate(
                now,
                reason_code=reasons.reason_flatten_failed,
                attempts=self._verify_failures,
                reconciliation=True,
            )
        return EodOutcome(
            EodPhase.EOD_VERIFYING,
            reasons.reason_verifying,
            attempts=self._verify_failures,
            remaining_symbols=self._last_remaining,
        )

    def _reconcile_clean(self) -> bool:
        """The RECONCILING three-way match (placeholder refuse-until-P2).

        Returns True only when all three legs are provably empty: broker
        flat (the poll that got us here), system orders empty, ledger
        empty. The machine treats a missing matcher as an unmatched leg
        and refuses confirmation — criterion 3's "no success without
        verification" is structural, not advisory.
        """
        if self.reconcile is None:
            return False
        return bool(self.reconcile())

    def _confirm(self, now: datetime) -> EodOutcome:
        """Write the mandatory daily record (only after the three-way match)."""
        today = _et_date_key(now)
        record = self.confirm_attempt(session_date=today, symbol_count=0)
        self._confirmed_date = today
        self._reset_cycle()
        self.log.info(
            "EOD flat confirmed (event=%s date=%s version=%s)",
            "eod_flat_confirmed",
            _et_date_key(now),
            record.version_after,
        )
        return EodOutcome(
            EodPhase.EOD_FLAT_CONFIRMED,
            self.config.reasons.reason_flat_confirmed,
            flat_confirm=record,
        )

    def _escalate(
        self,
        now: datetime,
        *,
        reason_code: str,
        attempts: int,
        reconciliation: bool,
    ) -> EodOutcome:
        """EOD_FLATTEN_FAILED: freeze the L6 halt + CRITICAL + record."""
        freeze = self.freeze_attempt(reason_code=reason_code)
        outcome = EodOutcome(
            EodPhase.EOD_FLATTEN_FAILED,
            reason_code,
            attempts=attempts,
            remaining_symbols=self._last_remaining,
            halt_freeze=freeze,
        )
        self._reset_cycle()
        self.log.critical(
            "EOD flatten failed — trading halt frozen (event=%s date=%s "
            "reason=%s attempts=%s freeze_won=%s leftovers=%s "
            "reconciliation_clean=%s retry_cadence_s=%s)",
            "eod_flatten_failed",
            _et_date_key(now),
            reason_code,
            attempts,
            freeze.won,
            list(outcome.remaining_symbols),
            not reconciliation,
            int(self.config.verify_poll.total_seconds()),
        )
        return outcome

    def _reset_cycle(self) -> None:
        self._issued = False
        self._verify_failures = 0
        self._last_remaining = ()
        self._position_snapshot = ()


def _assert_aware(now: datetime) -> None:
    """C6 guard: the machine refuses a naive clock (fail-closed)."""
    if now.tzinfo is None or now.tzinfo.utcoffset(now) is None:
        raise ValueError("EOD machine requires a timezone-aware now (C6)")


def _et_date_key(now: datetime) -> str:
    """The exchange-local date key for the daily record (ISO)."""
    return now.strftime("%Y-%m-%d")


def flatten_positions(
    positions: Sequence[Any],
    *,
    gateway: Any,
    cancel_first: bool = True,
) -> int:
    """The §7.6 FLATTEN_ISSUED action: cancel pending, then sell every open.

    Returns the number of sells issued. `gateway` is the broker-shaped
    double (``core.execution.sim_gateway.SimGateway`` in P0-15) exposing
    ``cancel_pending_orders()`` and ``place_market_sell(symbol, qty)``;
    a raise from either surfaces verbatim — the caller classifies it,
    never swallows it (R2). Real broker wiring is P2 (session prohibition).
    """
    if cancel_first:
        gateway.cancel_pending_orders()
    sells = 0
    for position in positions:
        if float(position.qty) > 0:
            gateway.place_market_sell(position.symbol, float(position.qty))
            sells += 1
    return sells
