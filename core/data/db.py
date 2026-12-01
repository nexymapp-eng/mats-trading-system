"""The core stack's connection layer — one place that imports the driver.

Session P0-16-F1 (debt-ledger 150/83): the G0-7 live drill found that the
kernel could not write the L6 halt to the live database for a driver reason,
not a logic one. ``psycopg`` 3 does **not** adapt a bare ``dict`` to ``jsonb``
(``psycopg2`` did); the store's docstring claimed otherwise and every mock
kept agreeing. This module makes the documented contract true once, for every
connection created through it:

* :func:`enable_dict_jsonb_adaptation` registers a ``dict`` dumper for the
  JSONB columns of §14.3 (``system_state.value`` and, later, the audit
  payload columns). It is process-global and idempotent.
* :func:`connect` opens a connection with that adaptation in place.

Design notes:
* The driver import stays inside the functions (C6: importing this module
  performs no I/O and needs no live driver).
* Callers keep passing plain dicts — :mod:`core.monitors.system_state` and
  :mod:`core.data.optimistic_lock` stay driver-agnostic, and a plain
  ``psycopg.connect`` elsewhere would silently lose JSONB adaptation, which
  is exactly the defect this module closes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from psycopg import Connection

__all__ = ["connect", "enable_dict_jsonb_adaptation"]

_JSONB_ADAPTATION_ENABLED = False


def enable_dict_jsonb_adaptation() -> None:
    """Teach psycopg 3 to dump ``dict`` parameters as ``jsonb`` (idempotent)."""
    global _JSONB_ADAPTATION_ENABLED
    if _JSONB_ADAPTATION_ENABLED:
        return
    import psycopg
    from psycopg.types.json import JsonbBinaryDumper, JsonbDumper

    psycopg.adapters.register_dumper(dict, JsonbDumper)
    psycopg.adapters.register_dumper(dict, JsonbBinaryDumper)
    _JSONB_ADAPTATION_ENABLED = True


def connect(dsn: str, **kwargs: Any) -> Connection[Any]:
    """Open a connection with JSONB dict adaptation enabled.

    Args:
        dsn: libpq connection string (the app role's DSN at runtime).
        **kwargs: passed through to ``psycopg.connect`` (e.g. ``autocommit``).

    Returns:
        A live psycopg connection; the caller owns transactions.
    """
    import psycopg

    enable_dict_jsonb_adaptation()
    return psycopg.connect(dsn, **kwargs)
