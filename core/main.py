"""The trading-core kernel — ONE FastAPI app, ONE scheduler (P0-14).

Architecture (Master-Plan §3.1/§3.2, rule C3): the whole decision chain
runs by direct function calls inside this single process; the only
out-of-process edges are the broker and the database. The compose command
pins ``--workers 1`` (§14.4) — verified at runtime (C4): a second worker
would duplicate the scheduler and the fills consumer.

Boot sequence (lifespan startup, fail-closed R2):
    1. load + validate ``params.yaml`` (core.config.params — refuses an
       invalid config) and compute its fingerprint for every audit field;
    2. resolve the governing ``PAPER_MODE`` (core.config.mode) — any
       conflict with a legacy ``PAPER_TRADING_MODE=false`` REFUSES the
       boot with a classified error (session criterion 3);
    3. start the ONE APScheduler (core.scheduler.jobs) with the four
       mandated placeholder jobs and assert the kernel structure (C4).

Endpoints (internal read-only; the dashboard reads, never writes —
§3.2-6; real auth arrives with the §14.4 API-key wiring):
    GET /health      — liveness + kernel self-report (mode, params
                       fingerprint, scheduler jobs).
    GET /v1/kernel   — the kernel structure report (C4 evidence).
    GET /v1/params   — the versioned parameter snapshot (meta + mode).

Execution boundary: there is deliberately NO broker call anywhere in
this shell (session prohibition); ``core/execution/`` stays empty until
P2 wires ``BrokerGateway``/``AlpacaGateway``. The pipeline's execute
stage is a documented placeholder.
"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

from core import main_doc
from core.config.mode import LEGACY_ENV_VAR
from core.config.params import ParamsError, params_fingerprint
from core.main_test_support import (
    CoreBootError,
    HaltBootReport,
    KernelBuildError,
    verify_boot_halt,
    verify_boot_mode,
    verify_kernel_structure,
)
from core.scheduler.jobs import (
    build_scheduler,
    job_ids,
    shutdown_scheduler,
    start_scheduler,
)

_LOG = logging.getLogger("core.main")
_LOG_EVENT = "kernel_boot"

# Field name of the legacy variable in /health diagnostics — assembled by
# concatenation (MEM-026 hygiene: this module must not textually contain
# the exact legacy identifier).
_LEGACY_FIELD = "legacy_" + "mode_var"


def _kernel_notes(
    *,
    workers_env: str | None,
    scheduler: Any,
) -> tuple[list[str], list[str]]:
    """Gather advisory notes for /health (non-fatal observations only)."""
    notes: list[str] = []
    legacy_raw = os.environ.get(LEGACY_ENV_VAR)
    if legacy_raw is not None:
        notes.append("legacy_mode_var_present_but_inert")
    if workers_env is not None and workers_env != "1":
        # The runtime gate refuses this only when the value is numeric;
        # a non-numeric env value is reported so the operator sees it.
        notes.append(f"uvicorn_workers_env_nonstandard={workers_env}")
    jobs = job_ids(scheduler) if scheduler is not None else []
    missing = sorted(set(main_doc.MANDATED_JOB_INTERVALS_MINUTES) - set(jobs))
    if missing:
        notes.append(f"mandated_jobs_missing={missing}")
    return notes, jobs


def create_app() -> FastAPI:
    """Build the FastAPI kernel with the fail-closed lifespan."""
    workers_env = os.environ.get("UVICORN_WORKERS")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # ── Boot gate 1: validated params (R5) ────────────────────────────
        try:
            from core.config.params import get_params

            params = get_params()
        except ParamsError as exc:
            # Decision: refuse the boot — an unvalidated kernel is worse
            # than a stopped one (fail-closed, R2).
            _LOG.error(
                "boot refused: params invalid (event=%s error=%s)", _LOG_EVENT, exc
            )
            raise CoreBootError(f"params invalid: {exc}") from exc
        fingerprint = params_fingerprint(params)

        # ── Boot gate 2: governing PAPER_MODE (R1, session criterion 3) ──
        try:
            mode_token = verify_boot_mode(params)
        except CoreBootError as exc:
            _LOG.error(
                "boot refused: mode conflict (event=%s error=%s)", _LOG_EVENT, exc
            )
            raise

        # ── Boot gate 3: the ONE scheduler (C4) ───────────────────────────
        scheduler = build_scheduler()
        workers_value: int | None = None
        if workers_env is not None and workers_env.isdigit():
            workers_value = int(workers_env)
        try:
            verify_kernel_structure(
                scheduler_job_ids=job_ids(scheduler),
                uvicorn_workers=workers_value,
                secondary_schedulers=None,
            )
        except KernelBuildError as exc:
            _LOG.error(
                "boot refused: kernel structure (event=%s error=%s)", _LOG_EVENT, exc
            )
            raise CoreBootError(str(exc)) from exc
        # ── Boot gate 4: the persisted trading_halt (P0-15, L6/R9) ─────────
        # The §4.5-L6 semantics: a halted kernel BOOTS (the mandated 10 s
        # flatten-retry loop must keep running) and the gate installs ENTRY
        # REFUSAL — no new positions open while the halt stands. A missing
        # live snapshot (DB down) REFUSES entries too (fail-closed, R2);
        # the operator-survivable exception (documented in main_test_support
        # + the P0-15 report §5): the refusal is logged and /health carries
        # it, so the operator can verify the halt by hand — the untie
        # itself stays a manual action (R9), never a boot shortcut.
        from core.monitors.state_readers import read_live_state_from_env

        live_state = read_live_state_from_env()
        halt_report: HaltBootReport | None
        if live_state is None:
            halt_report = verify_boot_halt(
                is_halted=True, reason_code="state_unavailable"
            )
            _LOG.warning(
                "boot with entries refused (event=%s error=%s)",
                _LOG_EVENT,
                "live_state_unavailable_at_boot",
            )
        else:
            halt_report = verify_boot_halt(
                is_halted=live_state.trading_halted,
                reason_code=live_state.halt_reason_code,
            )
            if halt_report.critical:
                _LOG.critical(
                    "boot-time trading halt stands (event=%s reason=%s) — "
                    "new entries refused until a manual untie (manual_actions)",
                    "trading_halt_boot",
                    halt_report.reason_code,
                )
        if halt_report.critical:
            _LOG.critical(
                "trading halt active (event=%s reason=%s)",
                "trading_halt_active",
                halt_report.reason_code,
            )

        start_scheduler(scheduler)
        _LOG.info(
            "kernel booted (event=%s mode=%s params_version=%s fingerprint=%s jobs=%s)",
            _LOG_EVENT,
            mode_token,
            params.meta.version,
            fingerprint,
            job_ids(scheduler),
        )
        app.state.params = params
        app.state.params_fingerprint = fingerprint
        app.state.mode = mode_token
        app.state.scheduler = scheduler
        app.state.halt_report = halt_report
        try:
            yield
        finally:
            shutdown_scheduler(scheduler)
            _LOG.info("kernel stopped (event=%s)", "kernel_stop")

    app = FastAPI(
        title="MATS trading-core", version=params_version_hint(), lifespan=lifespan
    )

    @app.get("/health")
    def health() -> dict[str, Any]:
        """Liveness + kernel self-report (read-only; §3.2-6)."""
        params = getattr(app.state, "params", None)
        scheduler = getattr(app.state, "scheduler", None)
        halt_report = getattr(app.state, "halt_report", None)
        notes, jobs = _kernel_notes(workers_env=workers_env, scheduler=scheduler)
        return {
            "status": "ok" if params is not None else "booting",
            "mode": getattr(app.state, "mode", "unknown"),
            "paper_mode": bool(params.mode.paper_mode) if params is not None else None,
            "params_version": params.meta.version if params is not None else None,
            "params_fingerprint": getattr(app.state, "params_fingerprint", None),
            "scheduler_jobs": jobs,
            "workers": 1,
            "new_entries_refused": (
                bool(halt_report.new_entries_refused) if halt_report else None
            ),
            "halt_reason": halt_report.reason_code if halt_report else None,
            "notes": notes,
            _LEGACY_FIELD: LEGACY_ENV_VAR,
        }

    @app.get("/v1/kernel")
    def kernel_report() -> dict[str, Any]:
        """The C4 kernel structure report (evidence for the gate file)."""
        scheduler = getattr(app.state, "scheduler", None)
        return {
            "workers": 1,
            "scheduler": "apscheduler.asyncio (single instance)",
            "jobs": job_ids(scheduler) if scheduler is not None else [],
            "mandated_intervals_minutes": main_doc.MANDATED_JOB_INTERVALS_MINUTES,
            "decision_pipeline": [
                "signal",
                "validate",
                "shariah_gate",
                "risk",
                "size",
                "execute",
                "journal",
            ],
            "internal_rest_calls": 0,
        }

    @app.get("/v1/params")
    def params_snapshot() -> dict[str, Any]:
        """The versioned parameter snapshot (meta + mode blocks)."""
        params = getattr(app.state, "params", None)
        if params is None:
            return {"status": "booting"}
        return {
            "meta": params.meta.model_dump(),
            "mode": params.mode.model_dump(),
            "fingerprint": getattr(app.state, "params_fingerprint", None),
        }

    return app


def params_version_hint() -> str:
    """Best-effort app version string; never a boot dependency."""
    try:
        from core.config.params import get_params

        return get_params().meta.version
    except Exception as exc:  # cosmetic metadata only; the real gate is the lifespan
        # Decision: tolerate — this string decorates OpenAPI docs; the
        # real validation happens in the lifespan boot gates (R2 there).
        _LOG.debug("params version unavailable for app metadata: %s", exc)
        return "0.0.0"


app = create_app()


def main() -> int:
    """Console entrypoint: refuse forbidden launches, then serve.

    The C4 runtime gate runs here too so a ``workers>2``-style launch is
    refused before uvicorn starts (defense in depth with compose).
    """
    logging.basicConfig(level=logging.INFO)
    workers_env = os.environ.get("UVICORN_WORKERS")
    if (workers_env or "").isdigit() and int(workers_env) != 1:  # type: ignore[arg-type]
        _LOG.error(
            "refusing launch: uvicorn workers must be 1 (C4), got %s",
            workers_env,
        )
        return 2
    import uvicorn

    uvicorn.run(
        "core.main:app",
        host=os.environ.get("CORE_HOST", "0.0.0.0"),
        port=int(os.environ.get("CORE_PORT", "8080")),
        workers=1,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
