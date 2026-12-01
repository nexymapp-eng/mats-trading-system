"""The ONE scheduler of the trading-core kernel (rule C4).

Master-Plan §3.2-2 verbatim: a single APScheduler inside trading-core owns
``scanner`` (15m), ``reconciler`` (1m), ``eod_flatten``, and
``daily_report``. There is no second scheduler and no host cron inside
the container — this module is the only place a job may be registered.

P0-14 scope: placeholder jobs. Each job logs a structured tick and exits
cleanly — they hold the mandated slots so the kernel structure is final
from day one, while their real logic lands in its owning session:

* ``scanner``  — strategy scan (P1 wires the data feed behind it);
* ``reconciler`` — broker/ledger matching every minute (P2-7; the
  advisory DB lock guarding it against duplicate runners is added in
  that same session — deliberately NOT here);
* ``eod_flatten`` — the EOD state machine trigger (P0-15);
* ``daily_report`` — the daily ops report (P3 wires distribution).

Implementation: ``AsyncIOScheduler`` (the app runs on one asyncio loop).
Jobs run on the same loop (``max_instances=1`` each — a slow tick never
stacks); the scheduler holds no trigger-time business constants — the
intervals are the §3.2-2 mandated schedule itself (H3).
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "MANDATED_JOB_IDS",
    "bind_eod_machine",
    "build_scheduler",
    "job_ids",
    "shutdown_scheduler",
    "start_scheduler",
]

_LOG = logging.getLogger("core.scheduler")
_LOG_EVENT = "scheduler_job_tick"

# The P0-15 EOD machine binding: None until the kernel wires it at boot
# (the placeholder keeps the slot until then — P2-8 binds the real broker
# gateway and the live DB store into the same seam).
_EOD_LOCK = threading.Lock()
_EOD_STATE: dict[str, Any] = {"machine": None, "clock": None}

# The four mandated job ids (§3.2-2 verbatim, mirrored in core/main_doc).
MANDATED_JOB_IDS: tuple[str, ...] = (
    "scanner",
    "reconciler",
    "eod_flatten",
    "daily_report",
)


def _tick(job_id: str) -> None:
    """Shared placeholder body: one structured log line, nothing else.

    Decision: log-and-exit — a placeholder must have NO side effects on
    the decision path, the database, or any external system (session
    prohibition: no broker calls before P2).
    """
    _LOG.info("placeholder tick (event=%s job=%s)", _LOG_EVENT, job_id)


def _eod_placeholder() -> None:
    """Backward-compatible alias for the pre-binding tick (tests)."""
    _tick("eod_flatten")


def _scanner_job() -> None:
    """Placeholder: strategy scan tick (real logic: P1 feed wiring)."""
    _tick("scanner")


def _reconciler_job() -> None:
    """Placeholder: reconciler tick (real logic + advisory lock: P2-7)."""
    _tick("reconciler")


def _eod_flatten_job() -> None:
    """The EOD state machine tick (P0-15 — the §7.6 chain runs here).

    Hard deadline policy (params ``monitors.eod_flatten
    .eod_check_timeout_s``): the machine's ``evaluate`` runs in a worker
    thread joined under that cap — a hung broker read can never hold the
    loop past it. A timeout is classified (``EOD_CHECK_UNAVAILABLE``) and
    NEVER treated as flat (R2): the next tick re-observes, and the 16:05
    deadline escalates on evidence, not on silence.
    """
    with _EOD_LOCK:
        machine = _EOD_STATE["machine"]
        clock = _EOD_STATE["clock"]
    if machine is None or clock is None:
        # Placeholder until the kernel binds the machine (boot wiring).
        _tick("eod_flatten")
        return
    from core.config.params import get_params

    timeout_s = get_params().monitors.eod_flatten.eod_check_timeout_s
    result: dict[str, Any] = {}

    def _run() -> None:
        result["outcome"] = machine.evaluate(clock(), machine.list_positions)

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()
    worker.join(timeout=timeout_s)
    if worker.is_alive():
        _LOG.error(
            "eod evaluate exceeded its cap (event=%s timeout_s=%s)",
            "eod_check_unavailable",
            timeout_s,
        )
        return
    outcome = result.get("outcome")
    if outcome is None:
        _LOG.error(
            "eod evaluate worker died without an outcome (event=%s)",
            "eod_check_unavailable",
        )
        return
    _LOG.info(
        "eod tick (event=%s phase=%s reason=%s)",
        "eod_machine_tick",
        outcome.phase.value if hasattr(outcome, "phase") else str(outcome),
        getattr(outcome, "reason", ""),
    )


def bind_eod_machine(machine: Any, *, clock: Any) -> None:
    """Bind the EOD machine + injected clock (C6) for the scheduler tick.

    Called once by the kernel at boot; ``machine`` must expose
    ``evaluate(now, list_positions)`` and ``list_positions`` (the
    :class:`core.monitors.eod_flatten.EodMachine` shape; P2-8 swaps the
    drill double for the real gateway without touching this seam).
    """
    with _EOD_LOCK:
        _EOD_STATE["machine"] = machine
        _EOD_STATE["clock"] = clock


def _daily_report_job() -> None:
    """Placeholder: daily-report tick (real report: P3 distribution)."""
    _tick("daily_report")


_JOB_FUNCS: dict[str, Any] = {
    "scanner": _scanner_job,
    "reconciler": _reconciler_job,
    "eod_flatten": _eod_flatten_job,
    "daily_report": _daily_report_job,
    # Tests may still call the pure placeholder directly via _eod_placeholder.
    "eod_flatten_placeholder": _eod_placeholder,
}

# The §3.2-2 intervals (minutes) for the cron-anchored jobs; eod_flatten
# and daily_report are session-time anchored by their owning sessions.
_JOB_INTERVALS_MINUTES: dict[str, int] = {
    "scanner": 15,
    "reconciler": 1,
}


def build_scheduler() -> AsyncIOScheduler:
    """Create the single scheduler with exactly the four mandated jobs.

    The instance is NOT started here — :func:`start_scheduler` does that
    after the boot gates pass (structure asserted before any tick).
    """
    scheduler = AsyncIOScheduler(
        job_defaults={"max_instances": 1, "coalesce": True},
    )
    for job_id in MANDATED_JOB_IDS:
        interval = _JOB_INTERVALS_MINUTES.get(job_id)
        if interval is not None:
            scheduler.add_job(
                _JOB_FUNCS[job_id],
                trigger="interval",
                minutes=interval,
                id=job_id,
                name=job_id,
            )
        else:
            # Session-time anchored slots: hold the job identity now; the
            # owning session (P0-15 / P3) replaces the placeholder with
            # the calendar-anchored trigger (core/data/calendar.py).
            scheduler.add_job(
                _JOB_FUNCS[job_id],
                trigger="interval",
                hours=24,
                id=job_id,
                name=job_id,
            )
    return scheduler


def start_scheduler(scheduler: AsyncIOScheduler) -> None:
    """Start the one scheduler (after the C4 structure gate passed)."""
    if scheduler.running:
        # Decision: refuse — starting twice would duplicate ticks; the
        # single-instance invariant is structural, not advisory.
        raise RuntimeError("scheduler already running — single-instance violation")
    scheduler.start()
    _LOG.info(
        "scheduler started (event=%s jobs=%s)",
        "scheduler_start",
        job_ids(scheduler),
    )


def shutdown_scheduler(scheduler: AsyncIOScheduler) -> None:
    """Stop the scheduler cleanly on kernel shutdown."""
    if scheduler.running:
        scheduler.shutdown(wait=False)


def job_ids(scheduler: AsyncIOScheduler) -> list[str]:
    """Registered job ids in registration order (for /health + evidence)."""
    jobs: Sequence[Any] = scheduler.get_jobs()
    return [str(job.id) for job in jobs]
