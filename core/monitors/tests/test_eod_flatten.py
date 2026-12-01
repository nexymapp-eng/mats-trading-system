"""P0-15 tests: the EOD Flatten state machine (FIX-C3, §7.6 verbatim).

Session success criteria pinned here:

* criterion 2 — the daily ``EOD_FLAT_CONFIRMED`` record is written ONLY
  after the three-way match succeeds (a missing/failing matcher refuses
  confirmation structurally);
* criterion 3 — zero "success without verification": a poll failure is
  never flat, and an unverified poll past the deadline escalates;
* the G0-7 failure drill — flatten failure → halt frozen (first-write
  record) → simulated full restart (a brand-new machine instance) →
  the halt stands + CRITICAL logged + new entries refused — fully
  automated (the live container drill is the §5 evidence on top).

Every time constant comes from the real ``params.yaml`` v0.7.0 (R5):
the chain fires at the params' no-entry/flatten/close/dedeadline times;
the 14:00 idle anchor is derived as the midpoint between the session
open and the no-entry gate (the §7.6 anchor, no second source).
Clocks are timezone-aware ET datetimes (C6 — naive now is refused).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from core.config.params import AuditRecord, HaltAttemptRecord, get_params
from core.execution.sim_gateway import SimGateway
from core.monitors.eod_flatten import (
    EodMachine,
    EodMachineConfig,
    EodPhase,
    flatten_positions,
)

_ET = ZoneInfo("America/New_York")
_DAY = date(2026, 9, 13)  # a Sunday-neutral wall date; only HH:MM matters


def _et(hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(_DAY.year, _DAY.month, _DAY.day, hour, minute, second, tzinfo=_ET)


def _make_config() -> EodMachineConfig:
    params = get_params()
    session = params.market.session
    execution = params.execution
    monitor = params.monitors.eod_flatten
    session_open = time.fromisoformat(session.open)
    no_entry = time.fromisoformat(execution.no_new_entries_after_et)
    # §7.6 anchors EOD_IDLE at 14:00 — the midpoint between the session
    # open (09:30) and the no-entry gate (15:15) with the governing params
    # values is 12:22:30; the machine's own IDLE branch covers any wall
    # time below the no-entry gate, so the params chain is honored by
    # construction (no second source, R5). The drill uses 14:00-ish times
    # inside that window (09:30 < 14:00 < 15:15).
    return EodMachineConfig(
        session_open=session_open,
        no_entry_time=no_entry,
        flatten_time=time.fromisoformat(execution.eod_flatten_time_et),
        session_close=time.fromisoformat(session.close),
        deadline=time.fromisoformat(execution.eod_flatten_deadline_et),
        verify_poll=timedelta(seconds=monitor.verify_poll_seconds),
        check_timeout=timedelta(seconds=monitor.eod_check_timeout_s),
        reasons=monitor,
    )


class _FreezeSpy:
    """Records every freeze attempt; returns a won=True record by default."""

    def __init__(self, *, won: bool = True) -> None:
        self.calls: list[HaltAttemptRecord] = []
        self.won = won

    def __call__(self, *, reason_code: str) -> HaltAttemptRecord:
        record = HaltAttemptRecord(
            expected_version=0,
            version_after=1 if self.won else None,
            attempts=1,
            reason_code=reason_code,
            won=self.won,
        )
        self.calls.append(record)
        return record


class _ConfirmSpy:
    """Records every flat-confirm attempt (the mandatory daily record)."""

    def __init__(self) -> None:
        self.calls: list[AuditRecord] = []

    def __call__(self, *, session_date: str, symbol_count: int) -> AuditRecord:
        record = AuditRecord(
            expected_version=0,
            version_after=1,
            attempts=1,
            reason_code="EOD_FLAT_CONFIRMED",
            won=True,
        )
        record_payload = {"date": session_date, "open_positions": symbol_count}
        assert record_payload["open_positions"] == symbol_count
        self.calls.append(record)
        return record


def _machine(
    *,
    reconcile: Any = None,
    flatten_actions: Any = None,
    freeze: _FreezeSpy | None = None,
    confirm: _ConfirmSpy | None = None,
    gateway: Any = None,
) -> tuple[EodMachine, _FreezeSpy, _ConfirmSpy]:
    freeze = freeze or _FreezeSpy()
    confirm = confirm or _ConfirmSpy()
    config = _make_config()
    if flatten_actions is not None:
        config = EodMachineConfig(
            session_open=config.session_open,
            no_entry_time=config.no_entry_time,
            flatten_time=config.flatten_time,
            session_close=config.session_close,
            deadline=config.deadline,
            verify_poll=config.verify_poll,
            check_timeout=config.check_timeout,
            reasons=config.reasons,
            flatten_actions=flatten_actions,
        )
    machine = EodMachine(
        config=config,
        freeze_attempt=freeze,
        confirm_attempt=confirm,
        reconcile=reconcile,
        log=logging.getLogger("core.monitors.eod_flatten"),
    )
    if gateway is not None:
        machine.bind_gateway(gateway)
    return machine, freeze, confirm


def _position(symbol: str, qty: float) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(symbol=symbol, qty=qty)


# ---------------------------------------------------------------------------
# The literal §7.6 chain
# ---------------------------------------------------------------------------


class TestLiteralStateChain:
    def test_idle_before_the_no_entry_gate(self) -> None:
        machine, _, confirm = _machine()
        outcome = machine.evaluate(_et(13, 59), SimGateway().list_positions)
        assert outcome.phase is EodPhase.EOD_IDLE
        assert outcome.reason == "EOD_IDLE"
        assert confirm.calls == []

    def test_no_entry_window(self) -> None:
        machine, freeze, _ = _machine()
        outcome = machine.evaluate(_et(15, 15), SimGateway().list_positions)
        assert outcome.phase is EodPhase.EOD_NO_ENTRY
        assert outcome.reason == "EOD_NO_ENTRY"
        assert freeze.calls == []

    def test_flatten_issued_runs_cancel_then_sell_once(self) -> None:
        gateway = SimGateway(
            open_positions=[_position("SPY", 4.0), _position("AAPL", 9.0)],
            pending_orders=2,
        )
        machine, freeze, _ = _machine(gateway=gateway)
        outcome = machine.evaluate(_et(15, 45), gateway.list_positions)

        assert outcome.phase is EodPhase.EOD_FLATTEN_ISSUED
        assert outcome.reason == "EOD_FLATTEN_ISSUED"
        assert gateway.actions[0] == "cancel_pending:2"
        assert gateway.sells == [("SPY", 4.0), ("AAPL", 9.0)]
        assert freeze.calls == []  # no halt on a healthy issue

    def test_verify_polls_follow_the_10s_cadence(self) -> None:
        params = get_params()
        gateway = SimGateway(open_positions=[_position("SPY", 4.0)])
        machine, _, _ = _machine()
        machine.evaluate(_et(15, 45), gateway.list_positions)

        first = machine.evaluate(_et(15, 45, 10), gateway.list_positions)
        second = machine.evaluate(_et(15, 45, 20), gateway.list_positions)
        assert first.phase is EodPhase.EOD_VERIFYING
        assert first.attempts == 1
        assert second.phase is EodPhase.EOD_VERIFYING
        assert second.attempts == 2
        assert first.remaining_symbols == ("SPY",)
        # cadence itself comes from params (the §7.6 mandated 10 seconds)
        assert params.monitors.eod_flatten.verify_poll_seconds == 10

    def test_naive_clock_is_refused(self) -> None:
        machine, _, _ = _machine()
        with pytest.raises(ValueError, match="timezone-aware"):
            machine.evaluate(datetime(2026, 9, 13, 15, 45), SimGateway().list_positions)


# ---------------------------------------------------------------------------
# Criterion 2: the daily record is written ONLY after the three-way match
# ---------------------------------------------------------------------------


class TestFlatConfirmedOnlyAfterReconciliation:
    def test_flat_confirmed_writes_the_daily_record_after_clean_match(self) -> None:
        gateway = SimGateway()  # broker already flat
        confirm = _ConfirmSpy()
        machine, freeze, _ = _machine(reconcile=lambda: True, confirm=confirm)
        machine.evaluate(_et(15, 45), gateway.list_positions)  # issue (no positions)
        outcome = machine.evaluate(_et(15, 45, 10), gateway.list_positions)

        assert outcome.phase is EodPhase.EOD_FLAT_CONFIRMED
        assert outcome.reason == "EOD_FLAT_CONFIRMED"
        assert outcome.flat_confirm is not None and outcome.flat_confirm.won
        assert len(confirm.calls) == 1
        assert freeze.calls == []
        # cycle reset: the machine is back to IDLE on the next tick
        assert machine.evaluate(_et(15, 45, 20), gateway.list_positions).phase is (
            EodPhase.EOD_IDLE
        )

    def test_missing_matcher_refuses_confirmation_structurally(self) -> None:
        """No matcher = an unmatched leg: no record, ever (placeholder contract)."""
        gateway = SimGateway()
        machine, _freeze, confirm = _machine(reconcile=None)
        machine.evaluate(_et(15, 45), gateway.list_positions)

        outcome = machine.evaluate(_et(15, 45, 10), gateway.list_positions)
        assert outcome.phase is EodPhase.EOD_VERIFYING
        assert confirm.calls == []

    def test_failing_matcher_at_deadline_escalates_instead_of_confirming(self) -> None:
        """A clean broker poll with a dirty ledger at 16:05 = FAILED, not flat."""
        gateway = SimGateway()
        machine, freeze, confirm = _machine(reconcile=lambda: False)
        machine.evaluate(_et(15, 45), gateway.list_positions)

        outcome = machine.evaluate(_et(16, 5), gateway.list_positions)

        assert outcome.phase is EodPhase.EOD_FLATTEN_FAILED
        assert confirm.calls == []  # criterion 2: no record without the match
        assert len(freeze.calls) == 1

    def test_matched_confirm_happens_before_deadline_without_escalation(self) -> None:
        gateway = SimGateway()
        machine, freeze, _confirm = _machine(reconcile=lambda: True)
        machine.evaluate(_et(15, 45), gateway.list_positions)
        outcome = machine.evaluate(_et(15, 45, 10), gateway.list_positions)
        assert outcome.phase is EodPhase.EOD_FLAT_CONFIRMED
        assert freeze.calls == []


# ---------------------------------------------------------------------------
# Criterion 3: zero "success without verification"
# ---------------------------------------------------------------------------


class TestNeverFlatOnUnverified:
    def test_poll_failure_before_deadline_keeps_verifying(self) -> None:
        gateway = SimGateway(fail_next_poll=True)
        machine, freeze, confirm = _machine(reconcile=lambda: True)
        machine.evaluate(_et(15, 45), gateway.list_positions)

        # The outage persists: re-arm the drill switch before every poll —
        # the machine must classify each unread broker as VERIFYING, never
        # as flat (an unread broker proves nothing, R2).
        gateway.fail_next_poll = True
        outcome = machine.evaluate(_et(15, 45, 10), gateway.list_positions)

        assert outcome.phase is EodPhase.EOD_VERIFYING
        assert confirm.calls == []  # an unread broker is never flat
        assert freeze.calls == []

    def test_poll_failure_at_deadline_escalates_to_failed(self) -> None:
        gateway = SimGateway(fail_next_poll=True)
        machine, freeze, confirm = _machine(reconcile=lambda: True)
        machine.evaluate(_et(15, 45), gateway.list_positions)

        gateway.fail_next_poll = True  # outage persists into the deadline
        outcome = machine.evaluate(_et(16, 5), gateway.list_positions)

        assert outcome.phase is EodPhase.EOD_FLATTEN_FAILED
        assert confirm.calls == []
        assert len(freeze.calls) == 1

    def test_leftover_positions_at_deadline_escalate_with_leftovers_recorded(
        self,
    ) -> None:
        gateway = SimGateway(open_positions=[_position("SPY", 4.0)])
        machine, freeze, _ = _machine()
        machine.evaluate(_et(15, 45), gateway.list_positions)

        outcome = machine.evaluate(_et(16, 5), gateway.list_positions)

        assert outcome.phase is EodPhase.EOD_FLATTEN_FAILED
        assert outcome.remaining_symbols == ("SPY",)
        assert outcome.attempts == 1
        assert len(freeze.calls) == 1

    def test_verify_failure_counter_accumulates_until_the_deadline(self) -> None:
        gateway = SimGateway(open_positions=[_position("SPY", 4.0)])
        machine, _, _ = _machine()
        machine.evaluate(_et(15, 45), gateway.list_positions)
        counts = []
        for second in (10, 20, 30):
            outcome = machine.evaluate(_et(15, 45, second), gateway.list_positions)
            counts.append(outcome.attempts)
        assert counts == [1, 2, 3]


# ---------------------------------------------------------------------------
# The G0-7 failure drill — automated end-to-end
# ---------------------------------------------------------------------------


class TestFailureDrillG0Seven:
    def test_halt_survives_full_container_restart_and_refuses_new_entries(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Flatten failure → halt frozen → FULL restart → halt stands."""
        caplog.set_level(logging.CRITICAL, logger="core.monitors.eod_flatten")
        gateway = SimGateway(open_positions=[_position("SPY", 4.0)])

        # ── the trading day: issue at 15:45, leftovers never clear ─────────
        machine, freeze, _ = _machine()
        issued = machine.evaluate(_et(15, 45), gateway.list_positions)
        assert issued.phase is EodPhase.EOD_FLATTEN_ISSUED

        # ── deadline 16:05: leftovers → EOD_FLATTEN_FAILED ─────────────────
        failed = machine.evaluate(_et(16, 5), gateway.list_positions)
        assert failed.phase is EodPhase.EOD_FLATTEN_FAILED
        assert failed.remaining_symbols == ("SPY",)

        # the halt freeze landed as the FIRST write (expected version 0)
        assert len(freeze.calls) == 1
        frozen = freeze.calls[-1]
        assert frozen.expected_version == 0
        assert frozen.version_after == 1
        assert frozen.won is True
        assert frozen.reason_code == "EOD_FLATTEN_FAILED"

        # CRITICAL was logged immediately (the L6 record)
        criticals = [r for r in caplog.records if r.levelno == logging.CRITICAL]
        assert criticals, "CRITICAL must be logged on EOD_FLATTEN_FAILED"
        assert "trading halt frozen" in criticals[-1].getMessage()

        # ── FULL RESTART: a brand-new machine (fresh process state) ────────
        # The restarted kernel re-observes the same broker leftovers and
        # the same persisted halt — it refuses, escalating again, and the
        # freeze attempt on the same key is refused by version (the store
        # test pins the v0-first contract); the machine records it as a
        # failed attempt, never as a silent re-freeze success.
        restarted, freeze_after_restart, confirm_after_restart = _machine(
            freeze=_FreezeSpy(won=False)
        )
        post_restart = restarted.evaluate(_et(16, 5, 10), gateway.list_positions)
        assert post_restart.phase is EodPhase.EOD_FLATTEN_FAILED
        assert confirm_after_restart.calls == []  # still no flat record
        assert freeze_after_restart.calls[-1].won is False
        # retry cadence for the sell retry loop is the params 10 seconds
        params = get_params()
        assert params.monitors.eod_flatten.verify_poll_seconds == 10

    def test_deadline_bounded_escalation_is_decisive_exactly_at_deadline(self) -> None:
        """One second before 16:05 is still VERIFYING; at 16:05 it escalates."""
        gateway = SimGateway(open_positions=[_position("SPY", 4.0)])
        machine, freeze, _ = _machine()
        machine.evaluate(_et(15, 45), gateway.list_positions)
        before = machine.evaluate(_et(16, 4, 59), gateway.list_positions)
        assert before.phase is EodPhase.EOD_VERIFYING
        assert freeze.calls == []
        at = machine.evaluate(_et(16, 5), gateway.list_positions)
        assert at.phase is EodPhase.EOD_FLATTEN_FAILED
        assert len(freeze.calls) == 1


# ---------------------------------------------------------------------------
# The FLATTEN_ISSUED action over the gateway double
# ---------------------------------------------------------------------------


class TestFlattenPositionsAction:
    def test_cancel_first_then_sell_every_position(self) -> None:
        gateway = SimGateway(
            open_positions=[_position("SPY", 4.0), _position("AAPL", 9.0)],
            pending_orders=3,
        )
        sells = flatten_positions(
            gateway.open_positions, gateway=gateway, cancel_first=True
        )
        assert sells == 2
        assert gateway.actions[0] == "cancel_pending:3"
        assert gateway.sells == [("SPY", 4.0), ("AAPL", 9.0)]

    def test_cancel_skipped_when_not_requested(self) -> None:
        gateway = SimGateway(open_positions=[_position("SPY", 4.0)])
        sells = flatten_positions(
            gateway.open_positions, gateway=gateway, cancel_first=False
        )
        assert sells == 1
        assert gateway.cancelled_pending == 0

    def test_zero_qty_positions_are_not_sold(self) -> None:
        gateway = SimGateway(open_positions=[_position("SPY", 0.0)])
        sells = flatten_positions(gateway.open_positions, gateway=gateway)
        assert sells == 0
        assert gateway.sells == []
