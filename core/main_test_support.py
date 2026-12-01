"""Pure boot-gate checks for the trading-core kernel (P0-14).

The lifespan startup sequence needs these checks to be testable without
spinning the ASGI app: they are pure functions over (params, environment)
raising classified errors, and :mod:`core.main` is their only consumer.

``main_doc`` documents the governing structure as executable assertions
(rule C4 — one kernel process, one scheduler, four mandated jobs); this
module holds the fail-closed runtime decisions those assertions govern.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.config.mode import ModeConflictError, resolve_paper_mode

if TYPE_CHECKING:
    from collections.abc import Mapping

    from core.config.params import Params

__all__ = [
    "CoreBootError",
    "HaltBootReport",
    "KernelBuildError",
    "verify_boot_halt",
    "verify_boot_mode",
    "verify_kernel_structure",
]


class CoreBootError(Exception):
    """The kernel must refuse to boot — fail-closed startup (R2)."""


class KernelBuildError(Exception):
    """The kernel structure contradicts the governing documentation (C4)."""


def verify_boot_mode(
    params: Params,
    *,
    environ: Mapping[str, str] | None = None,
    legacy_value: str | None = None,
) -> str:
    """Resolve the governing ``PAPER_MODE`` or refuse the boot.

    Wraps :func:`core.config.mode.resolve_paper_mode`; a conflict raises
    :class:`CoreBootError` with the classified reason embedded (the kernel
    logs the error string and exits non-zero).

    Args:
        params: The validated params tree (``params.mode.paper_mode`` decides).
        environ: Environment mapping to inspect (defaults to ``os.environ``);
            tests inject mappings — C6, no process state.
        legacy_value: Direct injection of the legacy raw value (tests).

    Returns:
        The governing mode token (``"paper"``) for health/audit fields.

    Raises:
        CoreBootError: on any mode conflict (classified inside the error).
    """
    try:
        decision = resolve_paper_mode(
            params, environ=environ, legacy_value=legacy_value
        )
    except ModeConflictError as exc:
        # Decision: refuse the boot — a wrong mode is not recoverable
        # inside the kernel and a conflict is never a green light (R1).
        raise CoreBootError(str(exc)) from exc
    return "paper" if decision.paper_mode else "halted"


def verify_kernel_structure(
    *,
    scheduler_job_ids: list[str] | None = None,
    uvicorn_workers: int | None = None,
    secondary_schedulers: list[object] | None = None,
) -> list[str]:
    """Assert the C4 kernel facts; return advisory notes (empty when clean).

    Args:
        scheduler_job_ids: Job ids registered in THE one scheduler
            (``None`` skips the check — unit tests exercise it directly).
        uvicorn_workers: The ``--workers`` value the process was launched
            with (``None`` skips — e.g. pure unit context).
        secondary_schedulers: Any extra scheduler instances the caller
            believes exist (must be ``None``/empty).

    Returns:
        Advisory notes (non-fatal), e.g. a missing non-mandated job.

    Raises:
        KernelBuildError: on any C4 contradiction — extra/unknown jobs,
            a worker count other than 1, or a secondary scheduler.
    """
    notes: list[str] = []

    mandated = _mandated_job_ids()
    if scheduler_job_ids is not None:
        unknown = sorted(set(scheduler_job_ids) - set(mandated))
        if unknown:
            # Decision: refuse — a job outside the four mandated ones is
            # exactly the drift C4 exists to prevent.
            raise KernelBuildError(
                f"unknown scheduler jobs {unknown} — the kernel runs exactly "
                f"the mandated four {sorted(mandated)}"
            )
        missing = sorted(set(mandated) - set(scheduler_job_ids))
        if missing:
            notes.append(f"advisory: mandated jobs not yet registered: {missing}")

    if uvicorn_workers is not None and uvicorn_workers != 1:
        # Decision: refuse — workers>1 duplicates the scheduler and the
        # WebSocket consumer (Master-Plan §14.4 comment, rule C4).
        raise KernelBuildError(
            f"uvicorn must run with exactly 1 worker, got {uvicorn_workers} "
            "(the scheduler and fills consumer must be single-instance)"
        )

    if secondary_schedulers:
        # Decision: refuse — one scheduler only (C4/Master-Plan §3.2-2).
        raise KernelBuildError(
            f"secondary schedulers detected: {len(secondary_schedulers)} — "
            "the kernel runs exactly one APScheduler instance"
        )

    return notes


def _mandated_job_ids() -> frozenset[str]:
    """The four job ids mandated by the governing docs (H3 verbatim)."""
    return frozenset({"scanner", "reconciler", "eod_flatten", "daily_report"})


@dataclass(frozen=True)
class HaltBootReport:
    """The boot-time halt verdict (P0-15, step 3 — L6/R9).

    The §4.5-L6 semantics: a halted kernel BOOTS and keeps retrying the
    flatten every 10 seconds — refusing to boot would kill the mandated
    retry loop. What the boot gate installs is ENTRY REFUSAL: the kernel
    refuses to open new positions while ``trading_halt=true`` stands (or
    unexpected positions exist), until a manual untie documented in
    ``manual_actions`` (the agent never unties — R9).
    """

    is_halted: bool
    reason_code: str | None
    unexpected_positions: bool
    new_entries_refused: bool
    critical: bool


def verify_boot_halt(
    *,
    is_halted: bool,
    reason_code: str | None = None,
    unexpected_positions: bool = False,
) -> HaltBootReport:
    """The boot-time halt check: entry refusal while the halt stands (R9).

    Args:
        halted: The persisted ``trading_halt`` row says halted (the boot
            gate reads it through the system-state store).
        reason_code: The halt's classified reason (surfaced in /health).
        unexpected_positions: Broker positions not in the system's books
            (the §7.6 next-day condition; the live broker leg activates
            with P2-8 — at P0-15 no broker reader exists, so the check is
            vacuously clean, documented wiring not a skip).

    Returns:
        :class:`HaltBootReport` — the kernel stores it on ``app.state``
        and reflects it in ``/health``; ``new_entries_refused`` drives
        the decision-path halt gate.
    """
    if is_halted:
        # CRITICAL is the L6 record: the boot gate re-raises the alarm on
        # every restart so the halt is never silently forgotten.
        return HaltBootReport(
            is_halted=True,
            reason_code=reason_code,
            unexpected_positions=unexpected_positions,
            new_entries_refused=True,
            critical=True,
        )
    if unexpected_positions:
        return HaltBootReport(
            is_halted=False,
            reason_code=None,
            unexpected_positions=True,
            new_entries_refused=True,
            critical=False,
        )
    return HaltBootReport(
        is_halted=False,
        reason_code=None,
        unexpected_positions=False,
        new_entries_refused=False,
        critical=False,
    )
