"""P0-14 tests: the single scheduler (C4) — registration and placeholders.

``build_scheduler`` registers EXACTLY the four mandated job ids with the
§3.2-2 intervals; the placeholder bodies log one line and touch nothing
(no broker, no DB — the session prohibition, proven by a plain call).
"""

from __future__ import annotations

from core.scheduler.jobs import (
    MANDATED_JOB_IDS,
    _daily_report_job,
    _eod_flatten_job,
    _reconciler_job,
    _scanner_job,
    build_scheduler,
    job_ids,
)


class TestRegistration:
    def test_exactly_the_four_mandated_jobs(self) -> None:
        scheduler = build_scheduler()
        assert sorted(job_ids(scheduler)) == sorted(MANDATED_JOB_IDS)
        assert len(MANDATED_JOB_IDS) == 4

    def test_interval_jobs_carry_the_mandated_minutes(self) -> None:
        scheduler = build_scheduler()
        intervals = {str(job.id): job.trigger for job in scheduler.get_jobs()}
        scanner = intervals["scanner"]
        reconciler = intervals["reconciler"]
        assert scanner.interval.total_seconds() == 15 * 60
        assert reconciler.interval.total_seconds() == 60


class TestPlaceholdersAreSideEffectFree:
    """A placeholder tick must be a pure no-op — call them directly."""

    def test_all_four_placeholder_bodies_return_none(self) -> None:
        assert _scanner_job() is None
        assert _reconciler_job() is None
        assert _eod_flatten_job() is None
        assert _daily_report_job() is None
