"""Real system-state reads for the kernel wiring (P0-15 step 3).

The boot gate consumes :class:`core.monitors.system_state.LiveSystemState`
through the sanctioned store (single-writer discipline C5). The wiring
needs a REAL reader for the live container drill (the compose Postgres);
this module provides it: fail-closed classification of connect/read
failures (R2) and an operator-survivable factory (a compose outage must
not prevent the operator from seeing a refusal at all — the operator's
broker terminal remains the source of truth for manual checks).

P2-7 will pass its own connection to the same store (one sanctioned
access point, many callers); this module exists so P0-15's drill wiring
is real, not a double.
"""

from __future__ import annotations

import logging

from core.monitors.system_state import LiveSystemState, SystemStateStore

__all__ = ["read_live_state_from_env", "read_live_state_or_none"]

_LOG = logging.getLogger("core.monitors.state_readers")


def read_live_state_or_none(
    dsn: str, *, logger: logging.Logger | None = None
) -> LiveSystemState | None:
    """One live read of the halt keys; ``None`` when the database is down.

    Fail-closed classification (R2): any connect/read failure logs the
    event and returns ``None`` — the CALLER decides what a missing
    snapshot means. The boot gate treats ``None`` as refusal-to-allow
    (documented wiring in :mod:`core.main`); the operator-survivable
    exception is documented there too.
    """
    log = logger if logger is not None else _LOG
    try:
        # The connection layer (core.data.db) owns the driver import and the
        # JSONB dict adaptation the store's writes depend on (P0-16-F1).
        from core.data.db import connect

        with connect(dsn) as conn:
            store = SystemStateStore(conn=conn)
            return store.read_live_system_state()
    except Exception as exc:  # classified boundary — see docstring
        log.warning(
            "live state read failed (event=%s error=%r)",
            "live_state_read_failed",
            exc,
        )
        return None


def read_live_state_from_env(
    *, env: dict[str, str] | None = None, logger: logging.Logger | None = None
) -> LiveSystemState | None:
    """Env-driven live read (the wiring seam; tests inject the mapping)."""
    source = env if env is not None else dict(__import__("os").environ)
    dsn = source.get("DATABASE_URL", "")
    if not dsn:
        log = logger if logger is not None else _LOG
        log.warning(
            "live state read skipped (event=%s)", "live_state_read_skipped_no_dsn"
        )
        return None
    return read_live_state_or_none(dsn, logger=logger)
