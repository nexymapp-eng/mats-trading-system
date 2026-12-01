"""Periodic reconciliation service between MATS internal database and IBKR broker.

Enforces MATS Fail-Safe Principle 5 (Reconciliation over Continuity):
- Compares active 'open' trades in Supabase with actual positions held at IBKR.
- If total discrepancy exceeds MAX_RECONCILIATION_MISMATCH_USD ($1.00), automatically:
  1. Writes a critical severity system_alerts row in Supabase.
  2. Sets risk_constants.LIVE_TRADING_ENABLED = False in memory AND persists it
     to runtime_config so a broker restart cannot silently re-arm live trading.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from agents.broker_execution import order_store
from agents.broker_execution.execution_adapter import BrokerExecutionAdapter
from agents.broker_execution.ibkr_gateway_client import BrokerSessionExpiredError
from agents.broker_execution.kill_switch import persist_live_trading_enabled
from shared import risk_constants
from shared.supabase_client import get_supabase_client

logger = logging.getLogger(__name__)

# Grace period in seconds for recently submitted orders to avoid false mismatch races
RECONCILIATION_ORDER_GRACE_SECONDS = 60

# A SUBMIT_UNKNOWN order still unresolved after this many reconciliation
# cycles escalates to a CRITICAL alert + kill-switch (fail-safe: an order may
# be live at the broker and nobody knows its state).
UNKNOWN_ESCALATION_THRESHOLD = 3


async def reconcile_orders(
    adapter: BrokerExecutionAdapter,
    supabase_client: Any,
) -> dict[str, Any]:
    """Resolve non-terminal broker orders (F01-2 / AUD-19-P1-1).

    UNKNOWN → confirmed-state resolution:
      - Rows WITH a broker_order_id (SUBMITTED / PARTIALLY_FILLED): query the
        broker by broker_order_id and map the reported status.
      - Rows WITHOUT a broker_order_id (SUBMIT_UNKNOWN / PENDING_SUBMIT): the
        ONLY admissible evidence is the broker echoing back our
        client_order_id with a real order id. Absence from the open-orders
        list is NOT proof of cancellation (a filled order also disappears
        from that list) — such rows are never guessed.

    Fail-safe: a failed broker lookup keeps the row in its current state
    (UNKNOWN ≠ FILLED ≠ REJECTED ≠ SUCCESS). Every attempt is recorded
    (reconciliation_count) and rows exceeding UNKNOWN_ESCALATION_THRESHOLD
    are escalated for the caller.
    """
    if supabase_client is None:
        return {"status": "skipped", "reason": "supabase unavailable"}

    try:
        unresolved = order_store.get_unresolved_orders(supabase_client)
    except Exception as exc:
        logger.error(
            "Failed to fetch unresolved broker_orders — order resolution SKIPPED "
            "(no state will be guessed): %s",
            exc,
        )
        return {"status": "error", "reason": f"broker_orders unavailable: {exc}"}

    summary: dict[str, Any] = {
        "status": "ok",
        "total": len(unresolved),
        "resolved": 0,
        "still_unresolved": 0,
        "escalated": [],
    }

    for row in unresolved:
        coid = row.get("client_order_id", "")
        try:
            await _resolve_single_order(adapter, supabase_client, row, summary)
        except Exception as exc:
            logger.error("Order reconciliation failed for %s: %s", coid, exc)
            summary["still_unresolved"] += 1

    return summary


async def _resolve_single_order(
    adapter: BrokerExecutionAdapter,
    supabase_client: Any,
    row: dict[str, Any],
    summary: dict[str, Any],
) -> None:
    """Resolve one unresolved broker_orders row against the broker."""
    coid = row["client_order_id"]
    internal = row.get("internal_status")
    broker_id = row.get("broker_order_id")

    def _keep_unresolved(note: str) -> None:
        try:
            order_store.record_reconciliation_attempt(supabase_client, coid, note)
        except Exception as exc:
            logger.error(
                "Failed to record reconciliation attempt for %s: %s", coid, exc
            )
        summary["still_unresolved"] += 1

    if (
        internal
        in (order_store.STATUS_SUBMIT_UNKNOWN, order_store.STATUS_PENDING_SUBMIT)
        and not broker_id
    ):
        # No broker order id is known: hunt for our client_order_id echo.
        evidence = await adapter.find_order_by_client_order_id(coid)
        if evidence is None:
            _keep_unresolved(
                "no client_order_id echo in broker open orders (absence is not proof of cancel)"
            )
            attempts = int(row.get("reconciliation_count", 0)) + 1
            if (
                internal == order_store.STATUS_SUBMIT_UNKNOWN
                and attempts >= UNKNOWN_ESCALATION_THRESHOLD
            ):
                summary["escalated"].append(
                    {"client_order_id": coid, "attempts": attempts}
                )
            return

        mapped = order_store.map_broker_status(evidence.get("order_status"))
        if mapped is None:
            _keep_unresolved(
                f"unmapped broker status: {evidence.get('order_status')!r}"
            )
            return

        result = order_store.resolve_unknown(
            supabase_client,
            client_order_id=coid,
            resolution_status=mapped,
            broker_order_id=evidence.get("broker_order_id"),
            broker_status=evidence.get("order_status"),
            filled_qty=evidence.get("filled_qty"),
            remaining_qty=evidence.get("remaining_qty"),
            avg_fill_price=evidence.get("avg_fill_price"),
            raw_response=evidence.get("raw"),
            source="reconciliation",
        )
        if result["updated"]:
            summary["resolved"] += 1
        return

    # Row already carries a broker order id: query it directly.
    status = await adapter.get_order_status(broker_id or coid)
    if status.get("status") != "success":
        _keep_unresolved(f"broker status lookup failed: {status.get('reason')}")
        return

    mapped = order_store.map_broker_status(status.get("order_status"))
    if mapped is None:
        _keep_unresolved(f"unmapped broker status: {status.get('order_status')!r}")
        return

    if mapped == internal:
        _keep_unresolved(f"broker still reports {mapped}")
        return

    result = order_store.resolve_unknown(
        supabase_client,
        client_order_id=coid,
        resolution_status=mapped,
        broker_order_id=broker_id,
        broker_status=status.get("order_status"),
        filled_qty=status.get("filled_qty"),
        remaining_qty=status.get("remaining_qty"),
        avg_fill_price=status.get("avg_fill_price"),
        raw_response=status.get("raw"),
        source="reconciliation",
    )
    if result["updated"]:
        summary["resolved"] += 1
    else:
        summary["still_unresolved"] += 1


async def reconcile_positions(
    adapter: BrokerExecutionAdapter | None = None,
    supabase_client: Any | None = None,
    grace_seconds: int = RECONCILIATION_ORDER_GRACE_SECONDS,
) -> dict[str, Any]:
    """Execute a single position reconciliation cycle.

    Args:
        adapter: Execution adapter instance (defaults to new BrokerExecutionAdapter).
        supabase_client: Supabase client instance (defaults to singleton get_supabase_client()).
        grace_seconds: Grace window in seconds for recently registered orders.

    Returns:
        Summary dict of reconciliation cycle.
    """
    if adapter is None:
        adapter = BrokerExecutionAdapter()

    if supabase_client is None:
        try:
            supabase_client = get_supabase_client()
        except Exception as exc:
            logger.warning(f"Supabase client unavailable for reconciliation: {exc}")
            supabase_client = None

    # 1. Fetch DB open trades
    # NOTE: the trades table has NO 'side'/'current_price' columns — the
    # direction lives in 'direction' and the current open exposure is
    # 'remaining_quantity' (falls back to 'quantity' for legacy rows).
    db_trades: list[dict[str, Any]] = []
    db_fetch_failed = False
    if supabase_client is not None:
        try:
            res = (
                supabase_client.table("trades")
                .select(
                    "id, symbol, direction, quantity, remaining_quantity, entry_price, created_at"
                )
                .eq("status", "open")
                .execute()
            )
            db_trades = res.data or []
        except Exception as exc:
            logger.error(
                f"Failed to fetch open trades from Supabase during reconciliation: {exc}"
            )
            db_fetch_failed = True

    # A Supabase outage is NOT evidence of a broker mismatch. Without a DB
    # snapshot there is nothing to compare against, so report an error and
    # leave the kill-switch untouched instead of treating every IBKR position
    # as a discrepancy and disabling live trading falsely.
    if db_fetch_failed:
        logger.error(
            "Reconciliation aborted: cannot compare without DB open trades "
            "(kill-switch NOT tripped on Supabase outage)"
        )
        return {
            "status": "error",
            "reason": "Failed to fetch open trades from Supabase",
            "total_mismatch_usd": 0.0,
            "live_trading_enabled": risk_constants.LIVE_TRADING_ENABLED,
        }

    # Map DB open positions by symbol (signed like IBKR: buy = positive, sell = negative).
    now_utc = datetime.now(tz=UTC)
    db_positions: dict[str, Decimal] = {}
    db_prices: dict[str, Decimal] = {}
    symbol_recent_trades: dict[str, list[dict[str, Any]]] = {}

    for t in db_trades:
        sym = str(t.get("symbol", "")).upper()
        raw_qty = t.get("remaining_quantity")
        if raw_qty is None:
            raw_qty = t.get("quantity")
        qty = abs(Decimal(str(raw_qty or 0.0)))
        direction = str(t.get("direction") or "buy").lower()
        if direction == "sell":
            qty = -qty
        db_positions[sym] = db_positions.get(sym, Decimal("0")) + qty

        # Track recent trades for convergence grace window
        created_at_str = t.get("created_at")
        if created_at_str:
            try:
                # parse iso timestamp
                created_dt = datetime.fromisoformat(
                    created_at_str.replace("Z", "+00:00")
                )
                age_seconds = (now_utc - created_dt).total_seconds()
                if 0 <= age_seconds <= grace_seconds:
                    symbol_recent_trades.setdefault(sym, []).append(t)
            except Exception:
                pass

        # The trades table has no current_price column; entry_price is the
        # only DB-side reference price available for mismatch estimation.
        price = Decimal(str(t.get("entry_price", 0.0)))
        if price > Decimal("0"):
            db_prices[sym] = price

    # 2. Fetch actual IBKR open positions
    ibkr_positions_list: list[dict[str, Any]] = []
    try:
        ibkr_positions_list = await adapter.get_open_positions()
    except BrokerSessionExpiredError as exc:
        logger.error(f"IBKR session expired during reconciliation: {exc}")
        return {
            "status": "session_expired",
            "reason": f"IBKR session expired or unauthenticated: {exc}",
            "total_mismatch_usd": 0.0,
            "live_trading_enabled": risk_constants.LIVE_TRADING_ENABLED,
        }
    except Exception as exc:
        if "401" in str(exc) or "expired" in str(exc).lower():
            logger.error(f"IBKR session error during reconciliation: {exc}")
            return {
                "status": "session_expired",
                "reason": f"IBKR session expired: {exc}",
                "total_mismatch_usd": 0.0,
                "live_trading_enabled": risk_constants.LIVE_TRADING_ENABLED,
            }
        logger.error(
            f"Failed to fetch open positions from IBKR during reconciliation: {exc}"
        )
        # If IBKR call fails during reconciliation, we log and return error
        return {
            "status": "error",
            "reason": f"Failed to fetch IBKR positions: {exc}",
            "total_mismatch_usd": 0.0,
            "live_trading_enabled": risk_constants.LIVE_TRADING_ENABLED,
        }

    ibkr_positions: dict[str, Decimal] = {}
    ibkr_prices: dict[str, Decimal] = {}
    for p in ibkr_positions_list:
        sym = str(p.get("symbol", "")).upper()
        # IBKR reports shorts as negative positions; keep the sign so the
        # comparison against the (also signed) DB map is apples-to-apples.
        qty = Decimal(str(p.get("position", 0.0)))
        ibkr_positions[sym] = ibkr_positions.get(sym, Decimal("0")) + qty
        mkt_price = Decimal(str(p.get("market_price", 0.0)))
        if mkt_price > Decimal("0"):
            ibkr_prices[sym] = mkt_price

    # 3. Compare quantities and calculate USD mismatch
    all_symbols = set(db_positions.keys()).union(set(ibkr_positions.keys()))
    total_mismatch_usd = Decimal("0.00")
    symbol_discrepancies: list[dict[str, Any]] = []

    for sym in all_symbols:
        db_qty = db_positions.get(sym, Decimal("0"))
        ibkr_qty = ibkr_positions.get(sym, Decimal("0"))
        diff_qty = abs(db_qty - ibkr_qty)

        if diff_qty > Decimal("0"):
            # Check if this discrepancy is due to an in-flight order within the grace period (defect B3)
            if sym in symbol_recent_trades:
                logger.info(
                    f"Reconciliation: discrepancy on {sym} ignored due to in-flight order "
                    f"within grace period ({grace_seconds}s)"
                )
                continue

            # Estimate USD mismatch using available price (defect N6: avoid arbitrary hardcoded price)
            ref_price = ibkr_prices.get(sym) or db_prices.get(sym)
            if ref_price is None or ref_price <= Decimal("0"):
                logger.warning(
                    f"Reconciliation: no reference price available for {sym}; USD mismatch calculation may be understated"
                )
                ref_price = Decimal("0.00")

            mismatch_usd = diff_qty * ref_price
            total_mismatch_usd += mismatch_usd
            symbol_discrepancies.append(
                {
                    "symbol": sym,
                    "db_quantity": float(db_qty),
                    "ibkr_quantity": float(ibkr_qty),
                    "difference_quantity": float(diff_qty),
                    "estimated_mismatch_usd": float(mismatch_usd),
                }
            )

    # 4. Check against MAX_RECONCILIATION_MISMATCH_USD threshold
    max_allowed = risk_constants.MAX_RECONCILIATION_MISMATCH_USD
    mismatch_detected = total_mismatch_usd > max_allowed

    if mismatch_detected:
        msg = (
            f"CRITICAL: Reconciliation mismatch of ${total_mismatch_usd:.2f} exceeds "
            f"max allowed limit (${max_allowed:.2f})! Disabling LIVE_TRADING_ENABLED immediately."
        )
        logger.critical(msg)

        # KILL-SWITCH: Turn off live trading in memory AND persist it so a
        # restart of the broker agent cannot silently re-arm live trading.
        risk_constants.LIVE_TRADING_ENABLED = False
        try:
            persist_live_trading_enabled(False)
        except Exception as exc:
            logger.error(f"Failed to persist live-trading kill switch: {exc}")

        # Write system alert to Supabase (aligned with schema: defect N1)
        if supabase_client is not None:
            try:
                alert_payload = {
                    "severity": "critical",
                    "category": "broker_mismatch",
                    "title": "Broker Position Mismatch Detected",
                    "message": (
                        f"{msg} | Total Mismatch: ${total_mismatch_usd:.2f} (max: ${max_allowed:.2f}) "
                        f"| Discrepancies: {symbol_discrepancies}"
                    ),
                    "agent_name": "broker_execution",
                }
                supabase_client.table("system_alerts").insert(alert_payload).execute()
            except Exception as exc:
                logger.error(
                    f"Failed to record critical system_alert in Supabase: {exc}"
                )

    # 5. Reconcile broker order lifecycle states (F01-2 / AUD-19-P1-1):
    #    UNKNOWN orders are resolved ONLY via broker evidence, never guessed.
    orders_summary = await reconcile_orders(adapter, supabase_client)

    # Escalation: a SUBMIT_UNKNOWN order that remains unresolved after
    # UNKNOWN_ESCALATION_THRESHOLD cycles may be live at the broker with
    # nobody knowing its state — fail-safe requires disabling live trading.
    escalated = orders_summary.get("escalated") or []
    if escalated:
        esc_msg = (
            "CRITICAL: SUBMIT_UNKNOWN broker orders exceeded the unresolved-"
            f"attempt threshold and remain unexplained: {escalated} — "
            "Disabling LIVE_TRADING_ENABLED (fail-safe)."
        )
        logger.critical(esc_msg)
        risk_constants.LIVE_TRADING_ENABLED = False
        try:
            persist_live_trading_enabled(False)
        except Exception as exc:
            logger.error(f"Failed to persist live-trading kill switch: {exc}")
        if supabase_client is not None:
            try:
                supabase_client.table("system_alerts").insert(
                    {
                        "severity": "critical",
                        "category": "broker_mismatch",
                        "title": "Unresolved UNKNOWN Broker Orders",
                        "message": f"{esc_msg} | Orders: {escalated}",
                        "agent_name": "broker_execution",
                    }
                ).execute()
            except Exception as exc:
                logger.error(
                    f"Failed to record unresolved-order escalation alert: {exc}"
                )

    # 6. Log reconciliation result audit
    log_entry = {
        "status": "mismatch_detected" if mismatch_detected else "ok",
        "total_mismatch_usd": float(total_mismatch_usd),
        "live_trading_enabled": risk_constants.LIVE_TRADING_ENABLED,
        "discrepancies": symbol_discrepancies,
        "orders": orders_summary,
    }

    if supabase_client is not None:
        try:
            supabase_client.table("broker_execution_log").insert(
                {
                    "event_type": "reconciliation",
                    "request_payload": {
                        "db_positions": {s: float(q) for s, q in db_positions.items()}
                    },
                    "response_payload": log_entry,
                }
            ).execute()
        except Exception as exc:
            logger.error(
                "AUDIT TRAIL FAILURE: could not record reconciliation log to "
                "broker_execution_log: %s",
                exc,
            )

    logger.info(
        f"Reconciliation cycle completed: mismatch=${total_mismatch_usd:.2f}, "
        f"live_trading_enabled={risk_constants.LIVE_TRADING_ENABLED}"
    )
    return log_entry


def start_reconciliation_scheduler(
    adapter: BrokerExecutionAdapter | None = None,
    interval_seconds: int = 300,
) -> AsyncIOScheduler:
    """Initialize and start background APScheduler for periodic position reconciliation."""
    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        reconcile_positions,
        "interval",
        seconds=interval_seconds,
        kwargs={"adapter": adapter},
        id="broker_reconciliation_job",
        replace_existing=True,
    )
    scheduler.start()
    logger.info(
        f"Position reconciliation scheduler started (interval: {interval_seconds}s)"
    )
    return scheduler
