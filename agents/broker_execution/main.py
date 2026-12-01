"""FastAPI entry point for MATS Broker Execution Agent (Port 8006).

Provides REST endpoints for executing orders, querying balances, inspecting active positions,
checking session health, and triggering position reconciliation.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel, Field

from agents.broker_execution.execution_adapter import BrokerExecutionAdapter
from agents.broker_execution.ibkr_gateway_client import IBKRGatewayClient
from agents.broker_execution.reconciliation import (
    reconcile_positions,
    start_reconciliation_scheduler,
)
from shared import risk_constants
from shared.auth import verify_api_key
from shared.supabase_client import get_supabase_client

logger = logging.getLogger(__name__)

# Global instances
gateway_client = IBKRGatewayClient()
adapter = BrokerExecutionAdapter(gateway_client=gateway_client)
scheduler = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager to control background reconciliation scheduler."""
    global scheduler
    logger.info("Initializing Broker Execution Agent service on port 8006...")

    # Restore the persisted kill switch so a restart cannot silently re-arm
    # live trading after a reconciliation mismatch. Fail-closed: any error
    # while loading keeps LIVE_TRADING_ENABLED at its default (False).
    try:
        from agents.broker_execution.kill_switch import load_live_trading_enabled

        persisted = load_live_trading_enabled()
        # Always take the persisted value: missing/error -> False (fail closed).
        risk_constants.LIVE_TRADING_ENABLED = bool(persisted)
        logger.info(
            f"Live trading after restart: LIVE_TRADING_ENABLED={risk_constants.LIVE_TRADING_ENABLED} "
            f"(persisted={persisted})"
        )
    except Exception as exc:
        logger.warning(
            f"Could not restore live-trading flag at startup (keeping False): {exc}"
        )

    scheduler = start_reconciliation_scheduler(
        adapter=adapter,
        interval_seconds=risk_constants.RECONCILIATION_INTERVAL_SECONDS,
    )
    yield
    if scheduler and scheduler.running:
        scheduler.shutdown()
        logger.info("Reconciliation scheduler shut down.")


app = FastAPI(
    title="MATS Broker Execution Agent",
    description="Real trading execution agent for Interactive Brokers (IBKR)",
    version="1.0.0",
    lifespan=lifespan,
)


class OrderRequest(BaseModel):
    symbol: str = Field(..., description="Stock symbol, e.g. AAPL")
    side: str = Field(..., description="BUY or SELL")
    quantity: float | None = Field(default=None, description="Shares quantity")
    notional: float | None = Field(default=None, description="Notional USD amount")
    order_type: str = Field(default="MKT", description="Order type: MKT or LMT")
    price: float | None = Field(
        default=None, description="Limit price if order_type=LMT"
    )
    client_order_id: str | None = Field(
        default=None,
        description="Idempotency key: retries of the SAME request must reuse it",
    )
    trade_id: str | None = Field(
        default=None, description="Linked trades.id (audit linkage)"
    )
    intent: str = Field(
        default="entry", description="entry | exit_partial | exit_full | unwind"
    )


async def _record_audit_log(
    event_type: str, request_payload: Any, response_payload: Any
) -> None:
    """Record raw request and raw response to Supabase broker_execution_log table asynchronously.

    The audit trail for financial operations is mandatory (Constitution III).
    A failed write is logged at ERROR level with an explicit marker — it is
    never silently swallowed at debug level.
    """
    # Order -> audit linkage: promote identifiers from the result so every
    # audit row can be traced to its order without parsing raw payloads.
    linkage: dict[str, Any] = {}
    if isinstance(response_payload, dict):
        for key in (
            "client_order_id",
            "order_id",
            "symbol",
            "side",
            "status",
            "reason",
        ):
            if response_payload.get(key) is not None:
                linkage[key] = response_payload[key]

    def _write_db() -> None:
        try:
            sb = get_supabase_client()
            sb.table("broker_execution_log").insert(
                {
                    "event_type": event_type,
                    "request_payload": {"request": request_payload, **linkage},
                    "response_payload": response_payload,
                }
            ).execute()
        except Exception as exc:
            logger.error(
                "AUDIT TRAIL FAILURE: could not write '%s' audit row to "
                "broker_execution_log: %s — order linkage: %s",
                event_type,
                exc,
                linkage,
            )

    try:
        await asyncio.to_thread(_write_db)
    except Exception as exc:
        logger.error(
            "AUDIT TRAIL FAILURE: failed to dispatch '%s' audit log async task: %s",
            event_type,
            exc,
        )


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Health check endpoint returning explicit diagnostic state fields.

    Returns:
        Dict with status, gateway_connected, session_valid, and live_trading_enabled.
    """
    session_info = await gateway_client.check_session_alive()
    session_status = session_info.get("status", "unknown")

    gateway_connected = session_info.get("connected", False)
    session_valid = session_status == "active"
    live_enabled = risk_constants.LIVE_TRADING_ENABLED

    if gateway_connected and session_valid:
        overall_status = "healthy"
    elif gateway_connected:
        overall_status = "degraded"
    else:
        overall_status = "unhealthy"

    return {
        "status": overall_status,
        "gateway_connected": gateway_connected,
        "session_valid": session_valid,
        "live_trading_enabled": live_enabled,
        "details": session_info,
    }


@app.post("/order")
async def place_order(
    req: OrderRequest,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Place order endpoint with strict fail-safe security checks."""
    raw_req = req.model_dump()
    result = await adapter.place_order(
        symbol=req.symbol,
        side=req.side,
        quantity=req.quantity,
        notional=req.notional,
        order_type=req.order_type,
        price=req.price,
        client_order_id=req.client_order_id,
        trade_id=req.trade_id,
        intent=req.intent,
    )
    await _record_audit_log("place_order", raw_req, result)
    return result


@app.get("/balance")
async def get_balance(
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get account cash balance and buying power."""
    result = await adapter.get_account_balance()
    await _record_audit_log("get_balance", {}, result)
    return result


@app.get("/positions")
async def get_positions(
    api_key_id: str = Depends(verify_api_key),
) -> list[dict[str, Any]]:
    """Get list of active open IBKR positions."""
    result = await adapter.get_open_positions()
    await _record_audit_log("get_positions", {}, result)
    return result


@app.get("/order/{order_id}")
async def get_order_status(
    order_id: str,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Get status of an order by ID."""
    result = await adapter.get_order_status(order_id)
    await _record_audit_log("get_order_status", {"order_id": order_id}, result)
    return result


@app.delete("/order/{order_id}")
async def cancel_order(
    order_id: str,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Cancel an active order by ID."""
    result = await adapter.cancel_order(order_id)
    await _record_audit_log("cancel_order", {"order_id": order_id}, result)
    return result


@app.post("/reconcile")
async def trigger_reconciliation(
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Manually trigger position reconciliation."""
    result = await reconcile_positions(adapter=adapter)
    await _record_audit_log("reconcile", {}, result)
    return result
