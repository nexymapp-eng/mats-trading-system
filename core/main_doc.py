"""The governing structure of the MATS trading-core kernel (rule C4).

This module is the machine-checkable CONTRACT of the kernel's shape; the
runtime decisions live in :mod:`core.main_test_support` (pure, unit-tested)
and :mod:`core.main` (the FastAPI wiring).

One kernel process
    Master-Plan §3.1/§3.2: a single FastAPI application in a single
    process. The decision chain runs by direct function calls inside that
    process (C3) — the only out-of-process edges are the broker and the
    database. The compose command pins ``--workers 1`` (§14.4): more than
    one worker would duplicate the scheduler and the fills consumer.

One scheduler
    Exactly ONE APScheduler AsyncIOScheduler instance owns the mandated
    jobs: ``scanner`` (15m), ``reconciler`` (1m), ``eod_flatten``, and
    ``daily_report`` (§3.2-2 verbatim). No second scheduler and no host
    cron inside the container (C4). The advisory-lock upgrade for the
    reconciler arrives with P2-7 — this shell registers placeholders that
    log and exit cleanly.

Compliance evidence
    * ``core/main_test_support.verify_kernel_structure`` — the executable
      assertions (unknown/missing jobs, worker count, secondary
      schedulers) with ``core/main/tests/test_main.py`` proving refusal;
    * ``core/scheduler/jobs.py`` — the single scheduler definition;
    * the ``/health`` payload carries ``scheduler_jobs`` so a running
      kernel self-reports its structure.
"""

from __future__ import annotations

MANDATED_JOB_INTERVALS_MINUTES: dict[str, int] = {
    "scanner": 15,
    "reconciler": 1,
}
# eod_flatten and daily_report are session-time anchored (P0-15 wires the
# EOD state machine; the placeholder holds the slot — C4: one scheduler,
# four mandated jobs, no sixth service).

__all__ = ["MANDATED_JOB_INTERVALS_MINUTES"]
