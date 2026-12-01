"""Broker execution adapter enforcing MATS live security rules & IBKR API integration.

Enforces Constitution Principle IV (Fail-Safe) & Live Trading Principles:
- Default OFF: Checks LIVE_TRADING_ENABLED before any write network operation.
- Exactly-once order submission: the order POST is never retried, and a
  client_order_id (IBKR ``cOID``) is attached to every order so a duplicate can
  be detected at the broker instead of creating a second live order (defect B1).
- Timeout is NOT a rejection: a timeout after dispatch leaves the order outcome
  UNDETERMINED, so the result is ``status="unknown"`` and the order must be
  resolved by reconciliation — never by re-sending (defects B1/M1).
- HTTP 200 is NOT proof of acceptance: the response body is fully inspected and
  a real broker order ID is required before reporting ``submitted`` (defect B2).
- Local Pre-Flight Checks: Enforces MIN_LIVE_ORDER_NOTIONAL_USD, MAX_LIVE_ORDER_NOTIONAL_USD, and MAX_LIVE_CONCURRENT_POSITIONS locally before calling IBKR.
- Full Raw Audit: Captures raw request payloads and raw responses for audit logging.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from agents.broker_execution import order_store
from agents.broker_execution.ibkr_gateway_client import (
    BrokerOrderNotSentError,
    BrokerOrderRejectedError,
    BrokerOrderUnknownOutcomeError,
    IBKRGatewayClient,
)
from shared import risk_constants
from shared.supabase_client import get_supabase_client

logger = logging.getLogger(__name__)


def _status_to_internal(status: str) -> str:
    """Map adapter outcome status to an internal broker_orders status."""
    return {
        STATUS_SUBMITTED: order_store.STATUS_SUBMITTED,
        STATUS_REJECTED: order_store.STATUS_REJECTED,
        STATUS_UNKNOWN: order_store.STATUS_SUBMIT_UNKNOWN,
    }[status]


# Terminal outcome of a submission attempt as reported by this adapter.
STATUS_SUBMITTED = "submitted"
STATUS_REJECTED = "rejected"
# UNKNOWN means: an order may exist at the broker. It must never be treated as
# a rejection, must never be re-sent, and must be resolved by reconciliation.
STATUS_UNKNOWN = "unknown"


def generate_client_order_id() -> str:
    """Generate a unique client order ID (IBKR ``cOID``) for idempotency.

    The identifier is never reused, including after a failure: reusing it would
    let a later order be silently deduplicated against an earlier one.
    """
    return f"mats-{uuid.uuid4().hex[:24]}"


class BrokerExecutionAdapter:
    """Unified execution adapter for IBKR operations."""

    def __init__(
        self,
        gateway_client: IBKRGatewayClient | None = None,
        account_id: str | None = None,
        supabase_client: Any | None = None,
    ) -> None:
        self.gateway_client = gateway_client or IBKRGatewayClient()
        self.account_id = account_id
        self.supabase_client = supabase_client
        self._lock = asyncio.Lock()

    def _store_client(self) -> Any:
        """Resolve the Supabase client for the persistent order store.

        Raises when no store is available — callers decide the failure policy
        (fail-closed for live submissions, best-effort for outcome recording).
        """
        if self.supabase_client is not None:
            return self.supabase_client
        return get_supabase_client()

    def _record_outcome(self, client_order_id: str, **kwargs: Any) -> None:
        """Best-effort outcome recording in broker_orders (never raises).

        A recording failure is a loud ERROR (the audit trail may be broken)
        but must not crash the live order path — the row remains in
        PENDING_SUBMIT so reconciliation treats it conservatively.
        """
        try:
            sb = self._store_client()
            order_store.mark_outcome(sb, client_order_id, **kwargs)
        except Exception as exc:
            logger.error(
                "Failed to record order outcome in broker_orders for "
                "client_order_id=%s (kwargs=%s): %s",
                client_order_id,
                {k: v for k, v in kwargs.items() if k != "raw_response"},
                exc,
            )

    async def _resolve_account_id(self) -> str:
        """Resolve account ID from configured setting or fetch primary account from IBKR."""
        if self.account_id:
            return self.account_id
        accounts = await self.gateway_client.get_accounts()
        if not accounts:
            raise RuntimeError("No IBKR accounts found for session")
        # IBKR returns list of account dicts or account ID strings
        first_acc = accounts[0]
        if isinstance(first_acc, dict):
            self.account_id = (
                first_acc.get("accountId")
                or first_acc.get("account")
                or first_acc.get("id")
            )
        elif isinstance(first_acc, str):
            self.account_id = first_acc
        if not self.account_id:
            raise RuntimeError(f"Could not parse account ID from response: {accounts}")
        return self.account_id

    async def place_order(
        self,
        symbol: str,
        side: str,
        quantity: float | None = None,
        notional: float | None = None,
        order_type: str = "MKT",
        price: float | None = None,
        client_order_id: str | None = None,
        trade_id: str | None = None,
        intent: str = "entry",
    ) -> dict[str, Any]:
        """Place an order with strict security controls and persistent lifecycle.

        Security Checks Order (protected under async lock to prevent concurrency race):
        1. Check LIVE_TRADING_ENABLED: If False -> Reject immediately (NO Gateway call).
        2. Validate Notional Limits: Must be between MIN_LIVE_ORDER_NOTIONAL_USD and MAX_LIVE_ORDER_NOTIONAL_USD.
        3. Check Concurrent Positions Limit: Cannot exceed MAX_LIVE_CONCURRENT_POSITIONS.
        4. Write-ahead the order intent to ``broker_orders`` (PENDING_SUBMIT) —
           a live submission with no durable intent row is refused (fail-closed).
        5. Exactly-once dedupe: a request retrying the same ``client_order_id``
           never re-submits; the persisted order state is returned instead.
        6. Submit EXACTLY ONCE and classify the outcome as one of:
             - "submitted": broker accepted AND returned a real order ID.
             - "rejected":  proven that no live order exists (local pre-flight
                            failure, connect-phase failure, explicit rejection).
             - "unknown":   an order MAY exist at the broker. Never retried,
                            never downgraded to a rejection; resolved by
                            reconciliation (``requires_reconciliation=True``).

        Args:
            client_order_id: Optional idempotency key. Callers retrying a timed-out
                request MUST pass the SAME client_order_id — a new one creates a
                second, unrelated order. When None, a fresh id is generated.
            trade_id: Optional linked trades.id for audit linkage.
            intent: Lifecycle intent (entry/exit_partial/exit_full/unwind).

        Returns:
            Dict containing normalized execution status, order_id, client_order_id,
            reason, requires_reconciliation, and raw log payloads.
        """
        side_upper = side.upper()
        symbol_upper = symbol.upper()

        async with self._lock:
            # ------------------------------------------------------------------
            # EXACTLY-ONCE (0): dedupe on a caller-supplied client_order_id.
            # A retry of the same request must never reach the broker again.
            # ------------------------------------------------------------------
            if client_order_id is not None:
                try:
                    existing_row = order_store.get_order(
                        self._store_client(), client_order_id
                    )
                except Exception as exc:
                    logger.error(
                        "Cannot verify idempotency for client_order_id=%s (order store "
                        "unavailable: %s) — fail-closed on live trading",
                        client_order_id,
                        exc,
                    )
                    if risk_constants.LIVE_TRADING_ENABLED:
                        return self._order_outcome(
                            STATUS_REJECTED,
                            reason=(
                                "Order store unavailable: cannot verify client_order_id "
                                "idempotency — refusing to risk a duplicate live order"
                            ),
                            symbol=symbol_upper,
                            side=side_upper,
                            notional=Decimal(str(notional))
                            if notional is not None
                            else Decimal("0.00"),
                            client_order_id=client_order_id,
                        )
                    existing_row = None
                if existing_row is not None:
                    return self._duplicate_outcome(
                        existing_row, order_notional_hint=notional
                    )

            # ------------------------------------------------------------------
            # SECURITY CHECK 1: LIVE_TRADING_ENABLED
            # ------------------------------------------------------------------
            if not risk_constants.LIVE_TRADING_ENABLED:
                logger.info(
                    "Order rejected: live trading disabled (LIVE_TRADING_ENABLED is False)"
                )
                return self._order_outcome(
                    STATUS_REJECTED,
                    reason="live trading disabled",
                    symbol=symbol_upper,
                    side=side_upper,
                    notional=Decimal(str(notional))
                    if notional is not None
                    else Decimal("0.00"),
                )

            # Calculate estimated order notional USD
            order_notional_usd = Decimal("0.00")
            if notional is not None:
                order_notional_usd = Decimal(str(notional))
            elif quantity is not None and price is not None:
                order_notional_usd = Decimal(str(quantity)) * Decimal(str(price))
            else:
                # If notional cannot be computed, reject
                return self._order_outcome(
                    STATUS_REJECTED,
                    reason="Could not determine order notional USD (quantity or price missing)",
                    symbol=symbol_upper,
                    side=side_upper,
                    notional=Decimal("0.00"),
                )

            # ------------------------------------------------------------------
            # SECURITY CHECK 2: Notional USD limits
            # ------------------------------------------------------------------
            min_notional = risk_constants.MIN_LIVE_ORDER_NOTIONAL_USD
            max_notional = risk_constants.MAX_LIVE_ORDER_NOTIONAL_USD
            if order_notional_usd < min_notional or order_notional_usd > max_notional:
                msg = (
                    f"Order notional ${order_notional_usd:.2f} is outside allowed live trading limits "
                    f"[${min_notional:.2f}, ${max_notional:.2f}]"
                )
                logger.warning(f"Order rejected locally: {msg}")
                return self._order_outcome(
                    STATUS_REJECTED,
                    reason=msg,
                    symbol=symbol_upper,
                    side=side_upper,
                    notional=order_notional_usd,
                )

            # ------------------------------------------------------------------
            # SECURITY CHECK 3: Max concurrent live positions
            # ------------------------------------------------------------------
            try:
                current_positions = await self.get_open_positions()
                active_position_count = len(current_positions)
                max_positions = risk_constants.MAX_LIVE_CONCURRENT_POSITIONS
                if active_position_count >= max_positions and side_upper == "BUY":
                    msg = f"Max concurrent live positions limit reached ({active_position_count}/{max_positions})"
                    logger.warning(f"Order rejected locally: {msg}")
                    return self._order_outcome(
                        STATUS_REJECTED,
                        reason=msg,
                        symbol=symbol_upper,
                        side=side_upper,
                        notional=order_notional_usd,
                    )
            except Exception as exc:
                msg = f"Failed to verify open positions count before order placement: {exc}"
                logger.error(msg)
                return self._order_outcome(
                    STATUS_REJECTED,
                    reason=msg,
                    symbol=symbol_upper,
                    side=side_upper,
                    notional=order_notional_usd,
                )

            # ------------------------------------------------------------------
            # Prepare Order Payload & Account ID
            # ------------------------------------------------------------------
            try:
                account_id = await self._resolve_account_id()
            except Exception as exc:
                # No order was sent: rejecting here cannot hide a live order.
                return self._order_outcome(
                    STATUS_REJECTED,
                    reason=f"Could not resolve IBKR account ID: {exc}",
                    symbol=symbol_upper,
                    side=side_upper,
                    notional=order_notional_usd,
                )

            if client_order_id is None:
                client_order_id = generate_client_order_id()
            cash_qty = float(order_notional_usd) if notional is not None else None
            qty = quantity if notional is None else None
            raw_request = {
                "account_id": account_id,
                "orders": [
                    {
                        "cOID": client_order_id,
                        "ticker": symbol_upper,
                        "orderType": order_type.upper(),
                        "side": side_upper,
                        "cashQty": cash_qty,
                        "quantity": qty,
                        "price": price,
                        "tif": "DAY",
                    }
                ],
            }

            # ------------------------------------------------------------------
            # EXACTLY-ONCE (1): write-ahead intent persistence. The row exists
            # in broker_orders BEFORE the request is dispatched, so a crash at
            # any later point leaves a durable, reconcilable record.
            # ------------------------------------------------------------------
            try:
                sb = self._store_client()
                persisted = order_store.persist_order_request(
                    sb,
                    client_order_id=client_order_id,
                    symbol=symbol_upper,
                    side=side_upper,
                    order_type=order_type,
                    intent=intent,
                    trade_id=trade_id,
                    requested_qty=quantity,
                    requested_notional=notional,
                    requested_price=price,
                    raw_request=raw_request,
                )
                if not persisted["created"]:
                    # A concurrent twin created the row first — never submit twice.
                    return self._duplicate_outcome(
                        persisted["order"], order_notional_hint=notional
                    )
            except Exception as exc:
                logger.error(
                    "Write-ahead persistence to broker_orders FAILED for "
                    "client_order_id=%s: %s",
                    client_order_id,
                    exc,
                )
                if risk_constants.LIVE_TRADING_ENABLED:
                    return self._order_outcome(
                        STATUS_REJECTED,
                        reason=(
                            "Order intent persistence failed — refusing to send an "
                            "untracked live order (fail-closed)"
                        ),
                        symbol=symbol_upper,
                        side=side_upper,
                        notional=order_notional_usd,
                        client_order_id=client_order_id,
                        raw_request=raw_request,
                    )

            # Pre-flight check: verify LIVE_TRADING_ENABLED immediately before dispatch
            if not risk_constants.LIVE_TRADING_ENABLED:
                logger.info("Order rejected: live trading disabled before dispatch")
                self._record_outcome(
                    client_order_id,
                    status=order_store.STATUS_REJECTED,
                    error_code="LIVE_TRADING_DISABLED",
                    error_message="live trading disabled before dispatch",
                )
                return self._order_outcome(
                    STATUS_REJECTED,
                    reason="live trading disabled",
                    symbol=symbol_upper,
                    side=side_upper,
                    notional=order_notional_usd,
                )

            # ------------------------------------------------------------------
            # SECURITY CHECK 4: Gateway call — EXACTLY ONCE, with explicit
            # three-way outcome (submitted / rejected / unknown).
            # ------------------------------------------------------------------
            try:
                response = await self.gateway_client.place_order(
                    account_id, raw_request
                )
            except BrokerOrderRejectedError as exc:
                # The broker explicitly refused the order: no live order exists.
                logger.warning(
                    f"Broker rejected order for {symbol_upper}: {exc.reason}"
                )
                self._record_outcome(
                    client_order_id,
                    status=order_store.STATUS_REJECTED,
                    error_code="BROKER_REJECTED",
                    error_message=exc.reason,
                    raw_response={
                        "error": "BrokerOrderRejectedError",
                        "detail": exc.detail,
                    },
                )
                return self._order_outcome(
                    STATUS_REJECTED,
                    reason=f"Broker rejected order: {exc.reason}",
                    symbol=symbol_upper,
                    side=side_upper,
                    notional=order_notional_usd,
                    client_order_id=client_order_id,
                    raw_request=raw_request,
                    raw_response={
                        "error": "BrokerOrderRejectedError",
                        "detail": exc.detail,
                    },
                )
            except BrokerOrderNotSentError as exc:
                # Connect-phase failure: the request never left this process, so it
                # is safe (and correct) to report a rejection.
                logger.error(
                    f"Order for {symbol_upper} never reached the gateway: {exc}"
                )
                self._record_outcome(
                    client_order_id,
                    status=order_store.STATUS_SUBMIT_FAILED,
                    error_code="NOT_SENT",
                    error_message=str(exc),
                    raw_response={
                        "error": "BrokerOrderNotSentError",
                        "detail": str(exc),
                    },
                )
                return self._order_outcome(
                    STATUS_REJECTED,
                    reason=f"Gateway unreachable, order not sent: {exc}",
                    symbol=symbol_upper,
                    side=side_upper,
                    notional=order_notional_usd,
                    client_order_id=client_order_id,
                    raw_request=raw_request,
                    raw_response={
                        "error": "BrokerOrderNotSentError",
                        "detail": str(exc),
                    },
                )
            except BrokerOrderUnknownOutcomeError as exc:
                # CRITICAL FAIL-SAFE: the order may be live at IBKR. Do NOT retry
                # and do NOT downgrade this to a rejection (defects B1/M1).
                logger.critical(
                    f"UNDETERMINED order outcome for {symbol_upper} "
                    f"(client_order_id={client_order_id}): {exc.reason} — "
                    "requires broker reconciliation, no retry issued"
                )
                self._record_outcome(
                    client_order_id,
                    status=order_store.STATUS_SUBMIT_UNKNOWN,
                    error_code="UNDETERMINED_OUTCOME",
                    error_message=exc.reason,
                    raw_response={
                        "error": "BrokerOrderUnknownOutcomeError",
                        "detail": exc.detail,
                    },
                )
                return self._order_outcome(
                    STATUS_UNKNOWN,
                    reason=f"Undetermined broker outcome: {exc.reason}",
                    symbol=symbol_upper,
                    side=side_upper,
                    notional=order_notional_usd,
                    client_order_id=client_order_id,
                    raw_request=raw_request,
                    raw_response={
                        "error": "BrokerOrderUnknownOutcomeError",
                        "detail": exc.detail,
                    },
                    requires_reconciliation=True,
                )
            except Exception as exc:
                # Unexpected local failure. The POST may already have been
                # dispatched, so the outcome is undetermined — never a rejection.
                logger.critical(
                    f"Unexpected error after order dispatch for {symbol_upper} "
                    f"(client_order_id={client_order_id}): {exc}",
                    exc_info=True,
                )
                self._record_outcome(
                    client_order_id,
                    status=order_store.STATUS_SUBMIT_UNKNOWN,
                    error_code=type(exc).__name__,
                    error_message=str(exc),
                    raw_response={"error": type(exc).__name__, "detail": str(exc)},
                )
                return self._order_outcome(
                    STATUS_UNKNOWN,
                    reason=f"Undetermined broker outcome: {type(exc).__name__}: {exc}",
                    symbol=symbol_upper,
                    side=side_upper,
                    notional=order_notional_usd,
                    client_order_id=client_order_id,
                    raw_request=raw_request,
                    raw_response={"error": type(exc).__name__, "detail": str(exc)},
                    requires_reconciliation=True,
                )

            # The gateway client guarantees a real order ID here: it raises
            # BrokerOrderUnknownOutcomeError when no verifiable ID exists, so no
            # placeholder such as "SUBMITTED" can ever be emitted (defect B2).
            order_id = response.get("order_id")
            raw_response = response.get("raw", response)
            if not order_id:
                logger.critical(
                    f"Broker reported success without an order ID for {symbol_upper} "
                    f"(client_order_id={client_order_id}) — treating as UNDETERMINED"
                )
                self._record_outcome(
                    client_order_id,
                    status=order_store.STATUS_SUBMIT_UNKNOWN,
                    error_code="NO_ORDER_ID",
                    error_message="Broker response contained no order ID",
                    raw_response=raw_response,
                )
                return self._order_outcome(
                    STATUS_UNKNOWN,
                    reason="Broker response contained no order ID",
                    symbol=symbol_upper,
                    side=side_upper,
                    notional=order_notional_usd,
                    client_order_id=client_order_id,
                    raw_request=raw_request,
                    raw_response=raw_response,
                    requires_reconciliation=True,
                )

            logger.info(
                f"Order accepted by IBKR: order_id={order_id}, client_order_id={client_order_id}"
            )
            self._record_outcome(
                client_order_id,
                status=order_store.STATUS_SUBMITTED,
                broker_order_id=str(order_id),
                broker_status="Submitted",
                raw_response=raw_response,
                submitted_at=datetime.now(UTC).isoformat(),
            )
            return self._order_outcome(
                STATUS_SUBMITTED,
                reason=None,
                symbol=symbol_upper,
                side=side_upper,
                notional=order_notional_usd,
                client_order_id=client_order_id,
                raw_request=raw_request,
                raw_response=raw_response,
                order_id=str(order_id),
            )

    def _duplicate_outcome(
        self,
        row: dict[str, Any],
        *,
        order_notional_hint: float | None = None,
    ) -> dict[str, Any]:
        """Build the outcome for a retried request whose client_order_id already
        exists in broker_orders. No broker call is made.

        Mapping (conservative — never guesses):
        - accepted/working states -> "submitted" (the original request won the race)
        - proven-negative states  -> "rejected"
        - PENDING_SUBMIT / SUBMIT_UNKNOWN / SUBMIT_FAILED -> "unknown" requiring
          reconciliation (the process may have died between persist and outcome).
        """
        internal = row.get("internal_status")
        if internal in ("SUBMITTED", "PARTIALLY_FILLED", "FILLED"):
            status = STATUS_SUBMITTED
            requires_reconciliation = False
        elif internal in ("REJECTED", "CANCELED", "EXPIRED"):
            status = STATUS_REJECTED
            requires_reconciliation = False
        else:
            status = STATUS_UNKNOWN
            requires_reconciliation = True

        return self._order_outcome(
            status,
            reason=(
                f"duplicate client_order_id — persisted order state "
                f"({internal}) returned without re-submission"
            ),
            symbol=row.get("symbol", ""),
            side=row.get("side", ""),
            notional=Decimal(str(order_notional_hint))
            if order_notional_hint is not None
            else Decimal("0.00"),
            client_order_id=row.get("client_order_id"),
            order_id=row.get("broker_order_id"),
            requires_reconciliation=requires_reconciliation,
            duplicate=True,
        )

    async def find_order_by_client_order_id(
        self, client_order_id: str
    ) -> dict[str, Any] | None:
        """Search the broker's open orders for an echo of our client_order_id.

        This is the ONLY admissible evidence that a SUBMIT_UNKNOWN order
        actually exists at the broker. Returns a normalized evidence dict
        (broker_order_id, order_status, filled_qty, remaining_qty,
        avg_fill_price, raw) or None when no echo is found — None is NOT
        proof of cancellation and must never be treated as one.
        """
        account_id = await self._resolve_account_id()
        raw = await self.gateway_client.get_open_orders(account_id)

        # IBKR may return {"orders": [...]} or a bare list; also may return
        # a list of order-id strings requiring a follow-up — treat both as
        # "no searchable echo" (fail-safe).
        entries: list[Any] = []
        if isinstance(raw, dict):
            orders = raw.get("orders", raw)
            if isinstance(orders, list):
                entries = orders
        elif isinstance(raw, list):
            entries = raw

        coid_keys = (
            "cOID",
            "coid",
            "clientOrderId",
            "client_order_id",
            "clientOrderReference",
        )
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            echoed = next((entry[k] for k in coid_keys if entry.get(k)), None)
            if echoed and str(echoed) == client_order_id:
                order_data = entry
                raw_status = str(
                    order_data.get("order_status")
                    or order_data.get("status")
                    or order_data.get("order_state")
                    or ""
                )
                return {
                    "broker_order_id": str(
                        order_data.get("orderId")
                        or order_data.get("order_id")
                        or order_data.get("id")
                        or ""
                    )
                    or None,
                    "order_status": raw_status or None,
                    "filled_qty": order_data.get("filled_quantity")
                    or order_data.get("cumQty")
                    or order_data.get("filledQty"),
                    "remaining_qty": order_data.get("remaining_quantity")
                    or order_data.get("remQty")
                    or order_data.get("remainingQuantity"),
                    "avg_fill_price": order_data.get("avg_fill_price")
                    or order_data.get("avgPrice")
                    or order_data.get("avgFillPrice"),
                    "raw": entry,
                }
        return None

    @staticmethod
    def _order_outcome(
        status: str,
        *,
        reason: str | None,
        symbol: str,
        side: str,
        notional: Decimal,
        client_order_id: str | None = None,
        raw_request: Any = None,
        raw_response: Any = None,
        order_id: str | None = None,
        requires_reconciliation: bool = False,
        duplicate: bool = False,
        filled_qty: float = 0.0,
        avg_fill_price: float | None = None,
        remaining_qty: float | None = None,
    ) -> dict[str, Any]:
        """Build a normalized order outcome payload."""
        return {
            "status": status,
            "reason": reason,
            "order_id": order_id,
            "client_order_id": client_order_id,
            "symbol": symbol,
            "side": side,
            "notional": float(notional),
            "requires_reconciliation": requires_reconciliation,
            "duplicate": duplicate,
            "filled_qty": filled_qty,
            "avg_fill_price": avg_fill_price,
            "remaining_qty": remaining_qty,
            "raw_request": raw_request,
            "raw_response": raw_response,
        }

    async def get_account_balance(self) -> dict[str, Any]:
        """Fetch account balance and purchasing power from IBKR Gateway."""
        try:
            account_id = await self._resolve_account_id()
            summary = await self.gateway_client.get_account_summary(account_id)
            total_cash = 0.0
            buying_power = 0.0
            net_liq = 0.0

            if isinstance(summary, dict):
                # IBKR returns dict of metric items (e.g. {"totalcashvalue": {"amount": ...}})
                for key, val in summary.items():
                    key_lower = key.lower()
                    amt = 0.0
                    if isinstance(val, dict):
                        amt = float(val.get("amount", 0.0))
                    elif isinstance(val, (int, float, str)):
                        with suppress(ValueError):
                            amt = float(val)

                    if "totalcash" in key_lower:
                        total_cash = amt
                    elif "buyingpower" in key_lower:
                        buying_power = amt
                    elif "netliquidation" in key_lower:
                        net_liq = amt

            return {
                "status": "success",
                "account_id": account_id,
                "total_cash": total_cash,
                "buying_power": buying_power,
                "net_liquidation": net_liq,
                "raw": summary,
            }
        except Exception as exc:
            logger.error(f"Failed to fetch account balance from IBKR: {exc}")
            return {
                "status": "error",
                "reason": str(exc),
                "total_cash": 0.0,
                "buying_power": 0.0,
                "net_liquidation": 0.0,
                "raw": None,
            }

    async def get_open_positions(self) -> list[dict[str, Any]]:
        """Fetch active open positions from IBKR Gateway across all pages (defect B9)."""
        try:
            account_id = await self._resolve_account_id()
            raw_positions = await self.gateway_client.get_positions(account_id)
            parsed_positions = []
            for item in raw_positions:
                if isinstance(item, dict):
                    position_qty = float(item.get("position", 0.0))
                    if position_qty != 0.0:
                        parsed_positions.append(
                            {
                                "symbol": item.get("ticker")
                                or item.get("contractDesc")
                                or item.get("symbol", "UNKNOWN"),
                                "position": position_qty,
                                "market_price": float(item.get("mktPrice", 0.0)),
                                "market_value": float(item.get("mktValue", 0.0)),
                                "raw": item,
                            }
                        )
            return parsed_positions
        except Exception as exc:
            logger.error(f"Failed to fetch open positions from IBKR: {exc}")
            raise

    async def cancel_order(self, order_id: str) -> dict[str, Any]:
        """Cancel active order by order_id."""
        try:
            account_id = await self._resolve_account_id()
            res = await self.gateway_client.cancel_order(account_id, order_id)
            return {"status": "success", "order_id": order_id, "raw": res}
        except Exception as exc:
            logger.error(f"Failed to cancel order {order_id}: {exc}")
            return {
                "status": "error",
                "reason": str(exc),
                "order_id": order_id,
                "raw": None,
            }

    async def get_order_status(self, order_id: str) -> dict[str, Any]:
        """Fetch status for order_id and parse structured lifecycle properties."""
        try:
            res = await self.gateway_client.get_order_status(order_id)
            # IBKR returns dict or list with status details
            order_data = (
                res[0]
                if isinstance(res, list) and res
                else (res if isinstance(res, dict) else {})
            )
            order_status = str(
                order_data.get("order_status")
                or order_data.get("status")
                or order_data.get("order_state")
                or "unknown"
            ).lower()
            filled_qty = float(
                order_data.get("filled_qty")
                or order_data.get("cumQty")
                or order_data.get("filledQuantity")
                or 0.0
            )
            remaining_qty = float(
                order_data.get("remaining_qty")
                or order_data.get("remQty")
                or order_data.get("remainingQuantity")
                or 0.0
            )
            raw_avg_price = (
                order_data.get("avg_fill_price")
                or order_data.get("avgPrice")
                or order_data.get("avgFillPrice")
            )
            avg_fill_price = float(raw_avg_price) if raw_avg_price is not None else None

            return {
                "status": "success",
                "order_id": order_id,
                "order_status": order_status,
                "filled_qty": filled_qty,
                "remaining_qty": remaining_qty,
                "avg_fill_price": avg_fill_price,
                "raw": res,
            }
        except Exception as exc:
            logger.error(f"Failed to get status for order {order_id}: {exc}")
            return {
                "status": "error",
                "reason": str(exc),
                "order_id": order_id,
                "order_status": "error",
                "filled_qty": 0.0,
                "remaining_qty": 0.0,
                "avg_fill_price": None,
                "raw": None,
            }
