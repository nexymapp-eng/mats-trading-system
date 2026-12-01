"""Persistent broker order state store (AUD-19-P1-1 / F01-1 / F01-2).

The database — not Python memory — is the source of truth for order intent
and internal lifecycle state. Every order is written to ``broker_orders``
BEFORE any network submission (write-ahead), and every outcome — including
SUBMIT_UNKNOWN — is persisted immediately so a crash or restart can never
orphan an order.

Governing rules (FIXS/LIVE-EXECUTION-DESIGN.md, enforced also by DB trigger):
- ``client_order_id`` is unique and never reused (exactly-once identity).
- UNKNOWN is never a rejection: SUBMIT_UNKNOWN may only be resolved by
  reconciliation, and only with broker_order_id evidence.
- Terminal states (FILLED/CANCELED/REJECTED/EXPIRED) are immutable.
- filled_qty is monotonic non-decreasing.
- All money/quantity values use Decimal (stored as strings into NUMERIC
  columns) — never float.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

logger = logging.getLogger(__name__)

TABLE = "broker_orders"
AUDIT_TABLE = "broker_execution_log"

# Internal lifecycle statuses (must match 20260831000001 migration CHECK).
STATUS_PENDING_SUBMIT = "PENDING_SUBMIT"
STATUS_SUBMITTED = "SUBMITTED"
STATUS_PARTIALLY_FILLED = "PARTIALLY_FILLED"
STATUS_FILLED = "FILLED"
STATUS_CANCELED = "CANCELED"
STATUS_REJECTED = "REJECTED"
STATUS_EXPIRED = "EXPIRED"
STATUS_SUBMIT_UNKNOWN = "SUBMIT_UNKNOWN"
STATUS_SUBMIT_FAILED = "SUBMIT_FAILED"

TERMINAL_STATUSES = frozenset(
    {STATUS_FILLED, STATUS_CANCELED, STATUS_REJECTED, STATUS_EXPIRED}
)
NON_TERMINAL_STATUSES = frozenset(
    {
        STATUS_PENDING_SUBMIT,
        STATUS_SUBMITTED,
        STATUS_PARTIALLY_FILLED,
        STATUS_SUBMIT_UNKNOWN,
        STATUS_SUBMIT_FAILED,
    }
)

# A PENDING_SUBMIT row older than this is an orphan (process died between
# persist and outcome write) — reconciliation treats it like UNKNOWN: it
# queries the broker instead of assuming the order was never sent.
ORPHANED_PENDING_SUBMIT_SECONDS = 900


def _dec(value: Any) -> str | None:
    """Normalize numeric input to a string suitable for a NUMERIC column."""
    if value is None:
        return None
    if isinstance(value, bool):  # bool is an int subclass — reject explicitly
        raise ValueError("Boolean is not a valid order quantity/price")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"Non-finite Decimal rejected for DB write: {value}")
        return str(value)
    if isinstance(value, (int, float, str)):
        try:
            d = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError(f"Invalid numeric value: {value!r}") from exc
        if not d.is_finite():
            raise ValueError(f"Non-finite numeric rejected for DB write: {value!r}")
        return str(d)
    raise ValueError(f"Unsupported numeric type: {type(value).__name__}")


def map_broker_status(broker_status: str | None) -> str | None:
    """Map a broker-reported order status to an internal lifecycle status.

    Returns None for unrecognized statuses — the caller MUST leave the row in
    its current state rather than guess (UNKNOWN ≠ FILLED ≠ REJECTED).
    """
    if not broker_status:
        return None
    s = str(broker_status).strip().lower().replace("_", "").replace(" ", "")
    if s in {"filled"}:
        return STATUS_FILLED
    if s in {"cancelled", "canceled", "cancelrejected"}:
        return STATUS_CANCELED
    if s in {"rejected", "apifailed", "rejectedatexchange"}:
        return STATUS_REJECTED
    if s in {"expired", "inactive"}:
        return STATUS_EXPIRED
    if s in {"partiallyfilled", "partialfill"}:
        return STATUS_PARTIALLY_FILLED
    if s in {
        "presubmitted",
        "pendingsubmit",
        "submitted",
        "accepted",
        "submittedok",
        "pendingcancel",
    }:
        return STATUS_SUBMITTED
    return None


# ---------------------------------------------------------------------------
# Row access
# ---------------------------------------------------------------------------


def get_order(supabase_client: Any, client_order_id: str) -> dict[str, Any] | None:
    """Fetch a single broker order row by client_order_id (or None)."""
    res = (
        supabase_client.table(TABLE)
        .select("*")
        .eq("client_order_id", client_order_id)
        .execute()
    )
    rows = getattr(res, "data", None) or []
    return rows[0] if rows else None


def get_unresolved_orders(supabase_client: Any) -> list[dict[str, Any]]:
    """Fetch all orders in a non-terminal state (reconciliation worklist)."""
    res = (
        supabase_client.table(TABLE)
        .select("*")
        .in_("internal_status", sorted(NON_TERMINAL_STATUSES))
        .execute()
    )
    return list(getattr(res, "data", None) or [])


def stale_pending_cutoff() -> str:
    """ISO timestamp before which a PENDING_SUBMIT row is considered orphaned."""
    return (
        datetime.now(UTC) - timedelta(seconds=ORPHANED_PENDING_SUBMIT_SECONDS)
    ).isoformat()


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def persist_order_request(
    supabase_client: Any,
    *,
    client_order_id: str,
    symbol: str,
    side: str,
    order_type: str = "market",
    intent: str = "entry",
    trade_id: str | None = None,
    requested_qty: Any = None,
    requested_notional: Any = None,
    requested_price: Any = None,
    raw_request: Any = None,
) -> dict[str, Any]:
    """Write-ahead the order intent: create the PENDING_SUBMIT row BEFORE any
    network submission.

    Idempotent on client_order_id: if the row already exists it is returned
    unchanged with ``created=False`` and the caller MUST NOT re-submit.

    Returns:
        {"order": <row dict>, "created": bool}
    """
    payload: dict[str, Any] = {
        "client_order_id": client_order_id,
        "symbol": symbol.upper(),
        "side": side.lower(),
        "order_type": order_type.lower(),
        "intent": intent,
        "internal_status": STATUS_PENDING_SUBMIT,
        "requested_qty": _dec(requested_qty),
        "requested_notional": _dec(requested_notional),
        "requested_price": _dec(requested_price),
    }
    if trade_id:
        payload["trade_id"] = trade_id
    if raw_request is not None:
        payload["raw_request"] = raw_request

    res = (
        supabase_client.table(TABLE)
        .upsert(payload, on_conflict="client_order_id", ignore_duplicates=True)
        .execute()
    )
    inserted = getattr(res, "data", None) or []
    if inserted:
        return {"order": inserted[0], "created": True}

    existing = get_order(supabase_client, client_order_id)
    if existing is None:
        raise RuntimeError(
            f"broker_orders upsert conflict for {client_order_id} but no existing row found — "
            "DB state is inconsistent; refusing to submit"
        )
    return {"order": existing, "created": False}


def mark_outcome(
    supabase_client: Any,
    client_order_id: str,
    *,
    status: str | None = None,
    broker_order_id: str | None = None,
    broker_status: str | None = None,
    filled_qty: Any = None,
    remaining_qty: Any = None,
    avg_fill_price: Any = None,
    error_code: str | None = None,
    error_message: str | None = None,
    raw_response: Any = None,
    reconciliation_note: str | None = None,
    reconciliation_count: int | None = None,
    last_reconciled_at: str | None = None,
    submitted_at: str | None = None,
    filled_at: str | None = None,
    cancelled_at: str | None = None,
) -> dict[str, Any]:
    """Update a NON-TERMINAL order row with a new outcome (optimistic on version).

    Terminal rows are never modified (returns {"updated": False, "order": row}).
    The DB trigger enforces the same rules as a second line of defense.
    """
    current = get_order(supabase_client, client_order_id)
    if current is None:
        raise RuntimeError(
            f"Cannot mark outcome: no broker_orders row for {client_order_id}"
        )
    if current["internal_status"] in TERMINAL_STATUSES:
        logger.warning(
            "Refusing to update terminal broker order %s (status=%s) — outcome ignored",
            client_order_id,
            current["internal_status"],
        )
        return {"order": current, "updated": False}

    payload: dict[str, Any] = {"version": int(current.get("version", 1)) + 1}
    if status is not None:
        if status not in NON_TERMINAL_STATUSES | TERMINAL_STATUSES:
            raise ValueError(f"Invalid internal_status: {status}")
        payload["internal_status"] = status
    if broker_order_id is not None:
        payload["broker_order_id"] = broker_order_id
    if broker_status is not None:
        payload["broker_status"] = broker_status
    if filled_qty is not None:
        payload["filled_qty"] = _dec(filled_qty)
    if remaining_qty is not None:
        payload["remaining_qty"] = _dec(remaining_qty)
    if avg_fill_price is not None:
        payload["avg_fill_price"] = _dec(avg_fill_price)
    if error_code is not None:
        payload["error_code"] = error_code
    if error_message is not None:
        payload["error_message"] = error_message
    if raw_response is not None:
        payload["raw_response"] = raw_response
    if reconciliation_note is not None:
        payload["reconciliation_note"] = reconciliation_note
    if reconciliation_count is not None:
        payload["reconciliation_count"] = reconciliation_count
    if last_reconciled_at is not None:
        payload["last_reconciled_at"] = last_reconciled_at
    if submitted_at is not None:
        payload["submitted_at"] = submitted_at
    if filled_at is not None:
        payload["filled_at"] = filled_at
    if cancelled_at is not None:
        payload["cancelled_at"] = cancelled_at

    res = (
        supabase_client.table(TABLE)
        .update(payload)
        .eq("client_order_id", client_order_id)
        .eq("version", int(current.get("version", 1)))
        .select()
        .execute()
    )
    updated = getattr(res, "data", None) or []
    if updated:
        return {"order": updated[0], "updated": True}

    # Version conflict: another writer moved the row first. Re-read and report
    # without modifying — deterministic and idempotent under concurrency.
    fresh = get_order(supabase_client, client_order_id)
    logger.warning(
        "Optimistic-conflict updating broker order %s (expected version=%s); row now: %s",
        client_order_id,
        current.get("version", 1),
        (fresh or {}).get("internal_status"),
    )
    return {"order": fresh, "updated": False}


def resolve_unknown(
    supabase_client: Any,
    *,
    client_order_id: str,
    resolution_status: str,
    broker_order_id: str | None = None,
    broker_status: str | None = None,
    filled_qty: Any = None,
    remaining_qty: Any = None,
    avg_fill_price: Any = None,
    raw_response: Any = None,
    source: str = "reconciliation",
) -> dict[str, Any]:
    """Deterministically resolve an UNKNOWN (or stale pending) order to a
    confirmed state using broker evidence.

    Rules:
    - Idempotent: resolving an already-resolved row is a no-op returning the
      existing row (``already_resolved=True``).
    - Evidence-required: resolution to a confirmed state without a
      broker_order_id raises — the DB trigger rejects it as well.
    - Auditable: every successful resolution writes a broker_execution_log row.
    """
    current = get_order(supabase_client, client_order_id)
    if current is None:
        raise RuntimeError(
            f"Cannot resolve: no broker_orders row for {client_order_id}"
        )

    if current["internal_status"] in TERMINAL_STATUSES:
        if current["internal_status"] == resolution_status:
            return {"order": current, "updated": False, "already_resolved": True}
        raise RuntimeError(
            f"Refusing to re-resolve terminal order {client_order_id} "
            f"from {current['internal_status']} to {resolution_status}"
        )

    if resolution_status not in TERMINAL_STATUSES | {
        STATUS_SUBMITTED,
        STATUS_PARTIALLY_FILLED,
    }:
        raise ValueError(f"Invalid resolution status: {resolution_status}")

    evidence_id = broker_order_id or current.get("broker_order_id")
    if not evidence_id:
        raise RuntimeError(
            f"Resolution of {client_order_id} to {resolution_status} requires broker_order_id "
            "evidence — UNKNOWN cannot be guessed"
        )

    result = mark_outcome(
        supabase_client,
        client_order_id,
        status=resolution_status,
        broker_order_id=evidence_id,
        broker_status=broker_status,
        filled_qty=filled_qty,
        remaining_qty=remaining_qty,
        avg_fill_price=avg_fill_price,
        raw_response=raw_response,
        reconciliation_note=f"resolved by {source}",
        filled_at=datetime.now(UTC).isoformat()
        if resolution_status == STATUS_FILLED
        else None,
        cancelled_at=datetime.now(UTC).isoformat()
        if resolution_status == STATUS_CANCELED
        else None,
    )
    if result["updated"]:
        try:
            supabase_client.table(AUDIT_TABLE).insert(
                {
                    "event_type": "order_resolution",
                    "request_payload": {
                        "client_order_id": client_order_id,
                        "from_status": current["internal_status"],
                        "source": source,
                    },
                    "response_payload": {
                        "to_status": resolution_status,
                        "broker_order_id": evidence_id,
                        "broker_status": broker_status,
                    },
                }
            ).execute()
        except Exception as exc:  # audit failure must be loud, never silent
            logger.error(
                "AUDIT TRAIL FAILURE: could not record order_resolution for %s in %s: %s",
                client_order_id,
                AUDIT_TABLE,
                exc,
            )
    return {
        "order": result["order"],
        "updated": result["updated"],
        "already_resolved": False,
    }


def record_reconciliation_attempt(
    supabase_client: Any, client_order_id: str, note: str
) -> dict[str, Any]:
    """Increment the reconciliation counter for an unresolved order and refresh
    last_reconciled_at (used for stale-UNKNOWN escalation)."""
    current = get_order(supabase_client, client_order_id)
    if current is None:
        raise RuntimeError(
            f"Cannot record attempt: no broker_orders row for {client_order_id}"
        )
    if current["internal_status"] in TERMINAL_STATUSES:
        return {"order": current, "updated": False}
    return mark_outcome(
        supabase_client,
        client_order_id,
        reconciliation_count=int(current.get("reconciliation_count", 0)) + 1,
        last_reconciled_at=datetime.now(UTC).isoformat(),
        reconciliation_note=note,
    )
