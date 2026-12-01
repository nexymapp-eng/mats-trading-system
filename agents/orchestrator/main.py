"""Orchestrator Agent — Port 8000.

Brain of MATS. Coordinates all agents, manages trade lifecycle,
enforces risk rules, and serves as the API gateway.

Constitution Principles:
- I: Agent Isolation First — communicates via HTTP only
- III: Log Everything — all decisions logged to Supabase
- IV: Fail Safe, Not Fail Silent — timeouts, no retries, explicit failures
- V: Shariah Compliance — Step 1 of workflow
- VI: Codified Risk Management — all params from shared/risk_constants.py
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import Depends, FastAPI, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

# Import scanner module for _scanner_paused flag access
from agents.orchestrator import scanner as scanner_module

# Orchestrator sub-modules (imported at top to avoid E402)
from agents.orchestrator.position_monitor import monitor_positions
from agents.orchestrator.retention import (
    get_retention_stats,
    run_data_retention,
    run_data_retention_sync,
)
from agents.orchestrator.scanner import (
    _scan_lock,
    daily_reset,
    scan_watchlist,
)
from agents.orchestrator.telegram_bot import daily_summary_job, poll_and_send_alerts
from agents.orchestrator.workflow import WorkflowEngine

# Shared configuration
from shared.asset_types import resolve_asset_type
from shared.auth import verify_api_key
from shared.config import (
    AGENT_CALL_TIMEOUT_SECONDS,
    GOOGLE_AI_KEY_DAILY_LIMIT,
    INITIAL_CAPITAL,
    MATS_API_KEY,
    NEWS_AGENT_HOST,
    ORCHESTRATOR_PORT,
    RETENTION_DAYS,
    RISK_AGENT_HOST,
    RISK_PORT,
    SHARIAH_AGENT_HOST,
    SHARIAH_PORT,
    TECHNICAL_AGENT_HOST,
)
from shared.logger import log as db_log
from shared.logger import system_alert

# FastAPI resolves these model annotations at startup (get_type_hints), so they
# must stay importable at runtime rather than moving into a TYPE_CHECKING block.
from shared.models import (  # noqa: TC001
    CloseTradeRequest,
    ManualTradeRequest,
    TradeModifyRequest,
)
from shared.optimistic_lock import (
    OptimisticLockError,
    optimistic_update,
    optimistic_update_with_retry,
)
from shared.portfolio import get_active_portfolio
from shared.risk_constants import (
    CIRCUIT_BREAKER_RESET_HOUR_UTC,
    SCAN_INTERVAL_MINUTES,
)
from shared.utils import safe_decimal

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

# Global scheduler instance
_scheduler: AsyncIOScheduler | None = None
_start_time: float = time.time()

# Shared HTTP client reused across proxy/agent calls. Creating a fresh
# httpx.AsyncClient per request (old behaviour) churned connection pools;
# one client with per-call timeouts is safe for concurrent use.
_shared_http_client: httpx.AsyncClient | None = None


def _get_shared_http_client() -> httpx.AsyncClient:
    """Return the module-level shared AsyncClient, creating it lazily."""
    global _shared_http_client
    if _shared_http_client is None or _shared_http_client.is_closed:
        _shared_http_client = httpx.AsyncClient(
            timeout=30.0,
            headers={"User-Agent": "mats-orchestrator/1.0"},
        )
    return _shared_http_client


# ---------------------------------------------------------------------------
# Request/Response Models
# ---------------------------------------------------------------------------


class MATSEnvelope(BaseModel):
    """Standard MATS response envelope."""

    success: bool
    data: dict[str, Any] | None
    error: dict[str, Any] | None = None
    timestamp: str
    agent: str = "orchestrator"


def _make_envelope(
    success: bool,
    data: dict[str, Any] | None,
    error: dict[str, Any] | None = None,
) -> MATSEnvelope:
    """Create a standard MATS response envelope."""
    return MATSEnvelope(
        success=success,
        data=data,
        error=error,
        timestamp=datetime.now(UTC).isoformat(),
        agent="orchestrator",
    )


def _format_decimal_text(value: Decimal | None) -> str:
    """Format Decimal values for human-readable messages."""
    if value is None:
        return "None"

    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _agent_headers() -> dict[str, str]:
    """Headers for authenticated agent-to-agent HTTP calls."""
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if MATS_API_KEY:
        headers["X-API-Key"] = MATS_API_KEY
    return headers


async def _register_risk_cooldown(symbol: str, trade_id: str, closed_at: str) -> None:
    """Best-effort cooldown registration that never blocks trade closure."""
    url = f"http://{RISK_AGENT_HOST}:{RISK_PORT}/cooldown/register"

    payload = {
        "symbol": symbol,
        "trade_id": trade_id,
        "closed_at": closed_at,
    }

    db_log("info", "orchestrator", f"Registering cooldown for {symbol} at {url}")

    try:
        http_client = _get_shared_http_client()
        resp = await http_client.post(
            url, json=payload, headers=_agent_headers(), timeout=5.0
        )
        if resp.status_code != 200:
            db_log(
                "warning",
                "orchestrator",
                f"Cooldown registration for {symbol} returned {resp.status_code}: {resp.text}",
            )
        else:
            db_log("info", "orchestrator", f"Cooldown registered for {symbol}")
    except Exception as exc:
        db_log(
            "warning",
            "orchestrator",
            f"Cooldown registration failed for {symbol}: {exc}",
        )


# ---------------------------------------------------------------------------
# Scheduler Startup/Shutdown
# ---------------------------------------------------------------------------


async def _start_scheduler() -> AsyncIOScheduler:
    """Create and start the APScheduler with all 5 background jobs."""
    global _scheduler

    scheduler = AsyncIOScheduler()

    # Job 1: Position monitor — every 60 seconds
    scheduler.add_job(
        monitor_positions,
        IntervalTrigger(seconds=60),
        id="position_monitor",
        name="Position Monitor",
        replace_existing=True,
        misfire_grace_time=60,
    )

    # Job 2: Watchlist scanner — every SCAN_INTERVAL_MINUTES minutes (now 5)
    scheduler.add_job(
        scan_watchlist,
        IntervalTrigger(minutes=SCAN_INTERVAL_MINUTES),
        id="watchlist_scanner",
        name="Watchlist Scanner",
        replace_existing=True,
        misfire_grace_time=300,
    )

    # Job 3: Alert poller — every 60 seconds
    scheduler.add_job(
        poll_and_send_alerts,
        IntervalTrigger(seconds=60),
        id="alert_poller",
        name="Alert Poller",
        replace_existing=True,
        misfire_grace_time=60,
    )

    # Job 4: Daily reset — midnight UTC
    scheduler.add_job(
        daily_reset,
        CronTrigger(hour=CIRCUIT_BREAKER_RESET_HOUR_UTC, minute=0, timezone="UTC"),
        id="daily_reset",
        name="Daily Reset",
        replace_existing=True,
    )

    # Job 5: Daily summary — 21:00 UTC
    scheduler.add_job(
        daily_summary_job,
        CronTrigger(hour=21, minute=0, timezone="UTC"),
        id="daily_summary",
        name="Daily Summary",
        replace_existing=True,
    )

    # Job 6: Data retention cleanup — 03:00 UTC (FR-032)
    scheduler.add_job(
        run_data_retention,
        CronTrigger(hour=3, minute=0, timezone="UTC"),
        id="data_retention",
        name="Data Retention Cleanup",
        replace_existing=True,
    )

    # Job 7: Weekly Strategy Analyzer (Task H)
    try:
        from scripts.weekly_strategy_analyzer import register_weekly_job

        register_weekly_job(scheduler)
    except Exception as e:
        db_log("error", "orchestrator", f"Failed to register weekly analyzer: {e}")

    scheduler.start()
    _scheduler = scheduler
    db_log(
        "info",
        "orchestrator",
        "Scheduler started with 7 jobs: position_monitor, watchlist_scanner, "
        "alert_poller, daily_reset, daily_summary, data_retention, weekly_strategy_analyzer",
    )

    return scheduler


async def _stop_scheduler() -> None:
    """Stop the scheduler gracefully."""
    global _scheduler
    if _scheduler:
        _scheduler.shutdown()
        db_log("info", "orchestrator", "Scheduler stopped")
        _scheduler = None


def _get_scheduler_state() -> dict[str, str]:
    """Get current state of all scheduler jobs."""
    # Default to "stopped" if scheduler not running
    if not _scheduler:
        return {
            "position_monitor": "stopped",
            "watchlist_scanner": "stopped",
            "alert_poller": "stopped",
            "daily_reset": "stopped",
            "daily_summary": "stopped",
            "data_retention": "stopped",
            "weekly_strategy_analyzer": "stopped",
        }

    # Map job IDs to states
    try:
        jobs = _scheduler.get_jobs()
        job_states: dict[str, str] = {}
        job_ids = [
            "position_monitor",
            "watchlist_scanner",
            "alert_poller",
            "daily_reset",
            "daily_summary",
            "data_retention",
            "weekly_strategy_analyzer",
        ]
        for job_id in job_ids:
            job = next((j for j in jobs if j.id == job_id), None)
            if job and job.next_run_time:
                job_states[job_id] = "running"
            else:
                job_states[job_id] = "stopped"
        return job_states
    except Exception:
        return {
            "position_monitor": "unknown",
            "watchlist_scanner": "unknown",
            "alert_poller": "unknown",
            "daily_reset": "unknown",
            "daily_summary": "unknown",
            "data_retention": "unknown",
        }


# ---------------------------------------------------------------------------
# Lifespan Context Manager
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    """FastAPI lifespan: start scheduler on startup, stop on shutdown."""
    # Startup
    db_log("info", "orchestrator", "Starting Orchestrator agent...")
    await _start_scheduler()

    # 4. Backfill missed scans in background (FR-035)
    try:
        from agents.orchestrator.scanner import backfill_missed_scans

        _spawn_background(backfill_missed_scans())
    except Exception as e:
        db_log("warning", "orchestrator", f"Failed to start backfill task: {e}")

    yield

    # Shutdown
    db_log("info", "orchestrator", "Shutting down Orchestrator agent...")
    await _stop_scheduler()

    # Close the shared HTTP client
    global _shared_http_client
    if _shared_http_client is not None:
        await _shared_http_client.aclose()
        _shared_http_client = None


# ---------------------------------------------------------------------------
# FastAPI Application
# ---------------------------------------------------------------------------

# Strong references for fire-and-forget background tasks so they are never
# garbage-collected mid-flight (RUF006).
_background_tasks: set[asyncio.Task] = set()


def _spawn_background(coro: Any) -> None:
    """Schedule a coroutine in the background and keep a strong task reference."""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


app = FastAPI(
    title="MATS Orchestrator Agent",
    description="Trading decision engine — coordinates all agents and enforces risk rules",
    version="1.0.0",
    lifespan=lifespan,
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Health Check Endpoint (T006)
# ---------------------------------------------------------------------------


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Health check endpoint.

    Returns agent status, uptime, and scheduler job states.

    SC-001: Must respond within 2 seconds.
    """
    uptime = time.time() - _start_time

    return {
        "status": "healthy",
        "agent": "orchestrator",
        "port": ORCHESTRATOR_PORT,
        "uptime_seconds": round(uptime, 1),
        "version": "1.0.0",
        "timestamp": datetime.now(UTC).isoformat(),
        "scheduler_jobs": _get_scheduler_state(),
    }


@app.get("/cooldown/{symbol:path}")
async def get_symbol_cooldown(
    symbol: str,
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Proxy cooldown state from the risk agent with a safe fallback."""
    del api_key_id
    url = f"http://{RISK_AGENT_HOST}:{RISK_PORT}/cooldown/check/{symbol}"
    try:
        http_client = _get_shared_http_client()
        response = await http_client.get(url, headers=_agent_headers(), timeout=2.0)
        response.raise_for_status()
        return JSONResponse(content=response.json(), status_code=200)
    # FAIL-CLOSED: risk agent unreachable — mirror workflow._check_risk_cooldown,
    # which treats ConnectError as blocked. The UI must not report "not blocked"
    # while the engine rejects the same trade.
    except httpx.ConnectError as exc:
        db_log(
            "warning",
            "orchestrator",
            f"Cooldown proxy: risk agent unreachable for {symbol}: {exc}",
        )
        return JSONResponse(
            content={
                "is_blocked": True,
                "reason": "risk_agent_unavailable",
                "unblocks_at": None,
            },
            status_code=200,
        )
    # FAIL-OPEN: timeouts and HTTP errors are transient — the engine also
    # proceeds on these (workflow._check_risk_cooldown), so stay aligned.
    except Exception as exc:
        db_log(
            "warning",
            "orchestrator",
            f"Cooldown proxy failed for {symbol}: {exc}",
        )
        return JSONResponse(
            content={
                "is_blocked": False,
                "reason": "risk_agent_unavailable",
                "unblocks_at": None,
            },
            status_code=200,
        )


# ---------------------------------------------------------------------------
# Maintenance — Data Retention Endpoints (FR-032)
# ---------------------------------------------------------------------------


@app.get("/maintenance/retention/status")
async def retention_status(
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Return statistics from the last data retention run.

    Shows the last run timestamp, how many rows were deleted from each table,
    the total count, and whether the run completed successfully.
    Safe to call at any time — reads from in-memory cache only.
    """
    stats = get_retention_stats()
    # Compute next scheduled run: next 03:00 UTC
    now_utc = datetime.now(UTC)
    next_run = now_utc.replace(hour=3, minute=0, second=0, microsecond=0)
    if next_run <= now_utc:
        next_run = next_run + timedelta(days=1)
    stats["next_run_at"] = next_run.isoformat()
    return JSONResponse(
        content={
            "success": True,
            "data": stats,
            "timestamp": now_utc.isoformat(),
            "agent": "orchestrator",
        }
    )


@app.post("/maintenance/retention/dry-run")
async def retention_dry_run(
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Preview how many rows would be deleted without actually deleting anything.

    Returns a per-table breakdown of eligible rows (older than RETENTION_DAYS).
    Useful to verify the retention window before committing a real run.
    Open trades and their child rows are excluded from all counts.
    """
    try:
        db_log("info", "orchestrator", "Manual retention dry-run requested via API")
        results = await asyncio.to_thread(run_data_retention_sync, True)
        total = sum(v for v in results.values() if v > 0)
        return JSONResponse(
            content={
                "success": True,
                "data": {
                    "dry_run": True,
                    "eligible_rows": results,
                    "total_eligible": total,
                    "retention_days": RETENTION_DAYS,
                    "note": "No rows were deleted. Use POST /maintenance/retention/run to delete.",
                },
                "timestamp": datetime.now(UTC).isoformat(),
                "agent": "orchestrator",
            }
        )
    except Exception as exc:
        db_log("error", "orchestrator", f"Retention dry-run failed: {exc}")
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": {"code": "RETENTION_DRY_RUN_FAILED", "message": str(exc)},
                "timestamp": datetime.now(UTC).isoformat(),
                "agent": "orchestrator",
            },
        )


@app.post("/maintenance/retention/run")
async def retention_run(
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Trigger an immediate data retention cleanup (outside the nightly schedule).

    Deletes all rows older than RETENTION_DAYS from every operational table.
    Open trades (status='open') and their child rows are NEVER deleted.
    This is the same logic as the nightly 03:00 UTC job — fully safe to run
    at any time. Results are persisted and visible on GET /maintenance/retention/status.
    """
    try:
        db_log("info", "orchestrator", "Manual retention run requested via API")
        results = await run_data_retention()
        failed = [t for t, c in results.items() if c == -1]
        total = sum(c for c in results.values() if c > 0)
        return JSONResponse(
            content={
                "success": True,
                "data": {
                    "dry_run": False,
                    "rows_deleted": results,
                    "total_deleted": total,
                    "retention_days": RETENTION_DAYS,
                    "failed_tables": failed,
                    "status": "partial_failure" if failed else "ok",
                },
                "timestamp": datetime.now(UTC).isoformat(),
                "agent": "orchestrator",
            }
        )
    except Exception as exc:
        db_log("error", "orchestrator", f"Retention run failed: {exc}")
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": {"code": "RETENTION_RUN_FAILED", "message": str(exc)},
                "timestamp": datetime.now(UTC).isoformat(),
                "agent": "orchestrator",
            },
        )


# ---------------------------------------------------------------------------
# Trading Workflow Endpoint Stub (to be implemented in Phase 3 - US1)
# ---------------------------------------------------------------------------


@app.post("/analyze/{symbol:path}")
async def analyze_symbol(
    symbol: str,
    asset_type: str | None = None,
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Run the full 5-step trading workflow for a single asset.

    Args:
        symbol: Trading symbol (e.g., BTCUSDT, AAPL)
        asset_type: Asset type ('crypto' or 'stock')

    Returns:
        TradingDecision with action (BUY/SELL/HOLD/REJECTED)
        and full decision details.
    """
    try:
        resolved_asset_type = resolve_asset_type(symbol, asset_type)
        engine = WorkflowEngine()
        decision = await engine.run_workflow(
            symbol=symbol, asset_type=resolved_asset_type
        )

        import json

        envelope = _make_envelope(
            success=True,
            data=json.loads(decision.model_dump_json()),
        )
        return JSONResponse(content=envelope.model_dump(), status_code=200)
    except Exception as e:
        # Log full traceback server-side for operators, but never echo it to
        # the client — stack traces leak internal paths and line numbers.
        import traceback

        traceback.print_exc()
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL_ERROR", "message": f"{type(e).__name__}: {e!s}"},
        )
        return JSONResponse(content=envelope.model_dump(mode="json"), status_code=500)


# ---------------------------------------------------------------------------
# Trade Management Endpoint Stubs (to be implemented in Phase 8 - US6)
# ---------------------------------------------------------------------------


@app.get("/trades/active")
async def get_active_trades(api_key_id: str = Depends(verify_api_key)) -> JSONResponse:
    """Get all currently open paper trades with unrealized PnL (T042)."""
    from shared.price_fetcher import get_current_price, is_market_open
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()
        result = client.table("trades").select("*").eq("status", "open").execute()
        trades = result.data or []

        # Fetch all prices concurrently (N+1 → parallel) so a slow provider
        # call for one symbol does not delay the rest. Each entry is
        # (price, is_stale) on success, (None, False) when the market is
        # closed or the fetch failed.
        async def _fetch_price_for_trade(
            trade: dict[str, Any],
        ) -> tuple[Decimal | None, bool]:
            symbol = str(trade.get("symbol", ""))
            asset_type = resolve_asset_type(symbol, trade.get("asset_type"))
            market_closed = asset_type.lower() in (
                "stock",
                "us_stock",
            ) and not is_market_open(asset_type)
            if market_closed:
                return None, False
            try:
                price_result = await asyncio.to_thread(
                    get_current_price, symbol, asset_type
                )
                return (
                    safe_decimal(price_result.price),
                    bool(getattr(price_result, "is_stale", False)),
                )
            except Exception as price_err:
                db_log(
                    "warning",
                    "orchestrator",
                    f"Could not fetch price for {symbol}: {price_err}",
                )
                return None, False

        price_results = await asyncio.gather(
            *[_fetch_price_for_trade(trade) for trade in trades],
            return_exceptions=True,
        )

        enriched = []
        for trade, fetched in zip(trades, price_results, strict=False):
            symbol = trade.get("symbol", "")
            asset_type = resolve_asset_type(symbol, trade.get("asset_type"))
            direction = trade.get("direction", "buy").lower()
            entry_price = safe_decimal(trade.get("entry_price"))
            quantity = safe_decimal(
                trade.get("remaining_quantity"),
                default=safe_decimal(trade.get("quantity")),
            )
            realized_pnl = safe_decimal(trade.get("realized_pnl"))

            market_closed = asset_type.lower() in (
                "stock",
                "us_stock",
            ) and not is_market_open(asset_type)

            if isinstance(fetched, BaseException):
                current_price, price_is_stale = None, False
            else:
                current_price, price_is_stale = fetched

            if not isinstance(current_price, Decimal):
                current_price = None

            position_value = entry_price * quantity
            unrealized_pnl = None
            unrealized_pnl_pct = None

            if current_price is not None:
                if direction == "buy":
                    unrealized_pnl = (current_price - entry_price) * quantity
                else:
                    unrealized_pnl = (entry_price - current_price) * quantity
                if position_value > 0:
                    unrealized_pnl_pct = (
                        unrealized_pnl / position_value * Decimal("100")
                    )

            trade_payload: dict[str, Any] = dict(trade)
            trade_payload["current_price"] = (
                float(current_price) if current_price is not None else None
            )
            trade_payload["position_value"] = float(position_value)
            trade_payload["unrealized_pnl"] = (
                float(unrealized_pnl) if unrealized_pnl is not None else None
            )
            trade_payload["total_open_pnl"] = float(
                realized_pnl
                + (unrealized_pnl if unrealized_pnl is not None else Decimal("0"))
            )
            trade_payload["unrealized_pnl_pct"] = (
                float(unrealized_pnl_pct) if unrealized_pnl_pct is not None else None
            )
            trade_payload["market_closed"] = market_closed
            # S3/F13-1: when the quote came from a stale source
            # (previous_close / delayed fallback) the PnL values above are
            # derived from the last known price, not the live market price —
            # expose that explicitly so the UI/consumers can label it.
            trade_payload["price_is_stale"] = bool(
                price_is_stale and current_price is not None
            )
            enriched.append(trade_payload)

        envelope = _make_envelope(
            success=True, data={"trades": enriched, "count": len(enriched)}
        )
        return JSONResponse(content=envelope.model_dump(), status_code=200)

    except Exception as e:
        db_log("error", "orchestrator", f"GET /trades/active error: {e}")
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL_ERROR", "message": str(e)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


@app.get("/trades/history")
async def get_trade_history(
    limit: int = 20,
    offset: int = 0,
    symbol: str | None = None,
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Get paginated history of closed trades (T043)."""
    from shared.supabase_client import get_supabase_client

    try:
        limit = min(limit, 100)
        client = get_supabase_client()

        query = client.table("trades").select("*", count="exact").eq("status", "closed")
        if symbol:
            query = query.eq("symbol", symbol.upper())
        result = (
            query.order("closed_at", desc=True)
            .range(offset, offset + limit - 1)
            .execute()
        )

        envelope = _make_envelope(
            success=True,
            data={
                "trades": result.data or [],
                "total": result.count or 0,
                "limit": limit,
                "offset": offset,
            },
        )
        return JSONResponse(content=envelope.model_dump(), status_code=200)

    except Exception as e:
        db_log("error", "orchestrator", f"GET /trades/history error: {e}")
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL_ERROR", "message": str(e)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


# ---------------------------------------------------------------------------
# Portfolio Endpoint Stub (to be implemented in Phase 8 - US6)
# ---------------------------------------------------------------------------


@app.get("/portfolio")
async def get_portfolio(api_key_id: str = Depends(verify_api_key)) -> JSONResponse:
    """Get current portfolio state (T041)."""
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()
        portfolio = get_active_portfolio(client, "*")
        if not portfolio:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={"code": "NOT_FOUND", "message": "Active portfolio not found"},
            )
            return JSONResponse(content=envelope.model_dump(), status_code=404)

        # Count open positions
        open_resp = (
            client.table("trades")
            .select("id", count="exact")
            .eq("status", "open")
            .execute()
        )
        portfolio["open_positions_count"] = open_resp.count or 0

        envelope = _make_envelope(success=True, data=portfolio)
        return JSONResponse(content=envelope.model_dump(), status_code=200)

    except Exception as e:
        db_log("error", "orchestrator", f"GET /portfolio error: {e}")
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL_ERROR", "message": str(e)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


# ---------------------------------------------------------------------------
# Watchlist Scanner Endpoint Stub (to be implemented in Phase 6 - US4)
# ---------------------------------------------------------------------------


@app.post("/scan")
async def trigger_scan(api_key_id: str = Depends(verify_api_key)) -> JSONResponse:
    """Trigger immediate watchlist scan (T035).

    Returns 409 if scan already running, 503 if circuit breaker active.
    """
    from shared.supabase_client import get_supabase_client

    # 409 if scan already in progress
    if _scan_lock.locked():
        envelope = _make_envelope(
            success=False,
            data=None,
            error={
                "code": "SCAN_IN_PROGRESS",
                "message": "A watchlist scan is already running",
            },
        )
        return JSONResponse(content=envelope.model_dump(), status_code=409)

    # 503 if circuit breaker is active
    try:
        client = get_supabase_client()
        portfolio = get_active_portfolio(client, "is_trading_halted, is_trading_paused")
        if portfolio and portfolio.get("is_trading_halted", False):
            envelope = _make_envelope(
                success=False,
                data=None,
                error={
                    "code": "TRADING_HALTED",
                    "message": "Trading is halted — circuit breaker active",
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=503)

        # 503 if trading is manually paused
        if portfolio and portfolio.get("is_trading_paused", False):
            envelope = _make_envelope(
                success=False,
                data=None,
                error={
                    "code": "TRADING_PAUSED",
                    "message": "Trading is paused by operator",
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=503)
    except Exception as e:
        db_log("warning", "orchestrator", f"Could not check portfolio before scan: {e}")

    result = await scan_watchlist()
    data = {
        "assets_scanned": result.assets_scanned if result else 0,
        "agent_failures": result.agent_failures if result else 0,
        "scan_duration_seconds": result.scan_duration_seconds if result else 0,
        "started_at": result.started_at if result else None,
        "completed_at": result.completed_at if result else None,
        "decisions": [
            {
                "symbol": d.symbol,
                "action": d.action,
                "rejection_reason": d.rejection_reason,
                "trade_executed": d.trade_executed,
            }
            for d in (result.decisions if result else [])
        ],
    }
    envelope = _make_envelope(success=True, data=data)
    return JSONResponse(content=envelope.model_dump(), status_code=200)


# ---------------------------------------------------------------------------
# Manual Trade Endpoint (FR-033)
# ---------------------------------------------------------------------------


@app.post("/trades/manual")
async def create_manual_trade(
    body: ManualTradeRequest,
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Open a manual trade with optional operator override (FR-033).

    If operator_override=True: bypasses Shariah check and signal agreement,
    but still enforces risk management (position size, concurrent positions,
    circuit breaker, mandatory stop-loss).

    If operator_override=False: runs the full workflow including Shariah check.
    """
    from agents.orchestrator.risk_manager import RiskManager
    from agents.orchestrator.telegram_bot import TelegramNotifier
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()
        risk_manager = RiskManager()

        # --- Circuit breaker check (ALWAYS enforced) ---
        cb_halted, cb_reason = await risk_manager.check_circuit_breaker()
        if cb_halted:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={
                    "code": "TRADING_HALTED",
                    "message": f"Circuit breaker active: {cb_reason}",
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=503)

        # --- If NOT operator_override, run full Shariah check ---
        if not body.operator_override:
            try:
                shariah_url = f"http://{SHARIAH_AGENT_HOST}:{SHARIAH_PORT}/compliance/{body.symbol}"
                http_client = _get_shared_http_client()
                resp = await http_client.get(
                    shariah_url,
                    headers=_agent_headers(),
                    timeout=AGENT_CALL_TIMEOUT_SECONDS,
                )
                resp.raise_for_status()
                shariah_body = resp.json()

                if not shariah_body.get("success"):
                    envelope = _make_envelope(
                        success=False,
                        data=None,
                        error={
                            "code": "SHARIAH_CHECK_FAILED",
                            "message": f"Shariah check failed: {shariah_body.get('error')}",
                        },
                    )
                    return JSONResponse(content=envelope.model_dump(), status_code=422)

                shariah_data = shariah_body.get("data", {})
                if shariah_data.get("status") != "halal":
                    envelope = _make_envelope(
                        success=False,
                        data=None,
                        error={
                            "code": "SHARIAH_REJECTED",
                            "message": f"Asset {body.symbol} is {shariah_data.get('status')} — not halal",
                        },
                    )
                    return JSONResponse(content=envelope.model_dump(), status_code=403)

            except Exception as e:
                db_log(
                    "error",
                    "orchestrator",
                    f"Shariah check failed for manual trade: {e}",
                )
                envelope = _make_envelope(
                    success=False,
                    data=None,
                    error={
                        "code": "SHARIAH_UNAVAILABLE",
                        "message": f"Shariah service unavailable: {e}",
                    },
                )
                return JSONResponse(content=envelope.model_dump(), status_code=503)

        # --- Risk management checks (ALWAYS enforced) ---
        # When the operator supplies an explicit quantity, it is validated
        # against the 2% position-size cap inside run_manual_checks.
        risk_result = await risk_manager.run_manual_checks(
            entry_price=body.entry_price,
            direction=body.direction,
            asset_type=body.asset_type,
            proposed_quantity=body.quantity,
        )

        if not risk_result.position_size_ok:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={
                    "code": "POSITION_SIZE_EXCEEDED",
                    "message": risk_result.rejection_reason
                    or "Position size exceeds limit",
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=422)

        if not risk_result.concurrent_positions_ok:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={
                    "code": "MAX_POSITIONS_REACHED",
                    "message": risk_result.rejection_reason
                    or "Maximum concurrent positions reached",
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=422)

        if not risk_result.daily_loss_ok:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={
                    "code": "DAILY_LOSS_LIMIT",
                    "message": risk_result.rejection_reason
                    or "Daily loss limit reached",
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=422)

        # --- Calculate quantity if not provided ---
        quantity = body.quantity
        if quantity is None or quantity <= 0:
            if risk_result.position_size_usd and body.entry_price > 0:
                quantity = risk_result.position_size_usd / body.entry_price
            else:
                envelope = _make_envelope(
                    success=False,
                    data=None,
                    error={
                        "code": "INVALID_QUANTITY",
                        "message": "Cannot calculate quantity — provide quantity or ensure position sizing works",
                    },
                )
                return JSONResponse(content=envelope.model_dump(), status_code=422)

        # --- Capital limit enforcement (always enforced) ---
        # Sizes the trade down to available capital if the requested
        # quantity exceeds it, and rejects if nothing can fit.
        (
            capital_allowed,
            adjusted_quantity,
            capital_msg,
        ) = await risk_manager.check_capital_limit(quantity, body.entry_price)
        if not capital_allowed:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={
                    "code": "CAPITAL_LIMIT_REACHED",
                    "message": capital_msg
                    or "Capital limit reached — trade cannot be opened",
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=422)
        quantity = adjusted_quantity

        # --- Resolve portfolio and asset IDs ---
        portfolio = get_active_portfolio(client, "id")
        if not portfolio:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={"code": "NOT_FOUND", "message": "Active portfolio not found"},
            )
            return JSONResponse(content=envelope.model_dump(), status_code=404)
        portfolio_id = portfolio["id"]

        asset_resp = (
            client.table("assets").select("id").eq("symbol", body.symbol).execute()
        )
        if not asset_resp.data:
            db_log(
                "warning",
                "orchestrator",
                f"Auto-creating asset {body.symbol} ({body.asset_type}) — "
                f"operator should verify this entry in the assets table",
            )
            create_resp = (
                client.table("assets")
                .insert(
                    {
                        "symbol": body.symbol,
                        "name": body.symbol,
                        "asset_type": body.asset_type,
                        "is_active": True,
                    }
                )
                .execute()
            )
            asset_id = create_resp.data[0]["id"]
        else:
            asset_id = asset_resp.data[0]["id"]

        # --- Insert trade ---
        trade_payload = {
            "portfolio_id": portfolio_id,
            "asset_id": asset_id,
            "symbol": body.symbol,
            "direction": body.direction,
            "status": "open",
            "entry_price": str(body.entry_price),
            "quantity": str(quantity),
            "stop_loss": str(body.stop_loss),
            "take_profit": str(body.take_profit) if body.take_profit else None,
            "decision_score": None,
            "decision_rationale": f"Manual trade (operator_override={body.operator_override}): {body.rationale or 'No rationale provided'}",
            "is_manual": True,
            "operator_rationale": body.rationale,
        }

        try:
            capital_deployed = body.entry_price * quantity
            rpc_resp = client.rpc(
                "open_trade_atomic",
                {
                    "p_trade": trade_payload,
                    "p_capital": str(capital_deployed),
                },
            ).execute()
            rpc_data = rpc_resp.data[0] if rpc_resp.data else {}

            if not rpc_data.get("success"):
                raise RuntimeError(
                    f"open_trade_atomic rejected: "
                    f"{rpc_data.get('error_msg', 'unknown')}"
                )

            trade_id = rpc_data["trade_id"]
            trade_data = (
                client.table("trades")
                .select("*")
                .eq("id", trade_id)
                .single()
                .execute()
                .data
            )

            # Notify Telegram
            notifier = TelegramNotifier()
            override_label = (
                "🔧 MANUAL OVERRIDE" if body.operator_override else "📋 MANUAL"
            )
            await notifier.send_message(
                f"{override_label} Trade Opened\n"
                f"Symbol: {body.symbol}\n"
                f"Direction: {body.direction.upper()}\n"
                f"Entry: ${body.entry_price}\n"
                f"Stop Loss: ${body.stop_loss}\n"
                f"{'Take Profit: $' + str(body.take_profit) if body.take_profit else 'No TP'}\n"
                f"Rationale: {body.rationale or 'N/A'}"
            )

            envelope = _make_envelope(success=True, data=trade_data)
            return JSONResponse(content=envelope.model_dump(), status_code=201)

        except Exception as e:
            db_log("error", "orchestrator", f"Manual trade open failed: {e}")
            envelope = _make_envelope(
                success=False,
                data=None,
                error={"code": "DB_ERROR", "message": str(e)},
            )
            return JSONResponse(content=envelope.model_dump(), status_code=500)

    except Exception as e:
        db_log("error", "orchestrator", f"POST /trades/manual error: {e}")
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL_ERROR", "message": str(e)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


@app.post("/trades/{trade_id}/close")
async def close_trade(
    trade_id: str,
    body: CloseTradeRequest,
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Close an open trade by ID.

    Fixes:
    - No optimistic lock / version check — direct UPDATE.
    - If already closed: returns 200 with 'already closed' message.
    - If price fetch fails: uses entry_price with PnL=0.
    - Telegram notification is non-blocking.

    Args:
        trade_id: UUID of the trade to close.
        body: CloseTradeRequest with optional exit_price override.
        api_key_id: Verified API key ID.

    Returns:
        JSON envelope with closed trade details including exit_price and PnL.
    """
    from agents.orchestrator.telegram_bot import TelegramNotifier
    from shared.price_fetcher import get_current_price, is_market_open
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()

        # Step 1: Fetch trade by ID (any status)
        trade_resp = client.table("trades").select("*").eq("id", trade_id).execute()

        if not trade_resp.data:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={
                    "code": "NOT_FOUND",
                    "message": f"Trade {trade_id} not found",
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=404)

        trade = trade_resp.data[0]

        # Step 2: If already closed, return 200 gracefully
        if trade.get("status") == "closed":
            envelope = _make_envelope(
                success=True,
                data={
                    "trade_id": trade_id,
                    "symbol": trade.get("symbol", ""),
                    "status": "already_closed",
                    "message": "Trade is already closed",
                    "closed_at": trade.get("closed_at"),
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=200)

        symbol = trade.get("symbol", "")
        asset_type = trade.get("asset_type", "crypto")
        direction = str(trade.get("direction", "buy")).lower()
        entry_price = safe_decimal(trade.get("entry_price"))
        quantity = safe_decimal(trade.get("quantity"))
        original_quantity = safe_decimal(
            trade.get("original_quantity"), default=quantity
        )
        remaining_quantity = safe_decimal(
            trade.get("remaining_quantity"),
            default=quantity,
        )
        realized_pnl_so_far = safe_decimal(trade.get("realized_pnl"))

        # Step 3: Determine exit price — it is mandatory for correct PnL accounting
        if body.exit_price is not None:
            exit_price = safe_decimal(body.exit_price)
        else:
            try:
                price_result = get_current_price(symbol, asset_type)
                # S3/F13-1 (Fail-Closed): during an open session a stale
                # price (previous_close / delayed fallback) must never be
                # booked as the live exit price — abort the close exactly
                # like a failed price fetch. When the market is closed the
                # last close is the expected best-available price (existing
                # policy) and is allowed through.
                if getattr(price_result, "is_stale", False) and is_market_open(
                    str(asset_type)
                ):
                    db_log(
                        "error",
                        "orchestrator",
                        f"manual_close: stale price for {symbol} while market is open — aborting close",
                    )
                    raise HTTPException(
                        status_code=503,
                        detail=(
                            f"Price for {symbol} is stale (previous_close/delayed) "
                            "while the market is open — aborting close to avoid "
                            "PnL corruption"
                        ),
                    )
                exit_price = safe_decimal(price_result.price)
            except HTTPException:
                raise
            except Exception as price_err:
                db_log(
                    "error",
                    "orchestrator",
                    f"manual_close: price fetch failed for {symbol}: {price_err}",
                )
                raise HTTPException(
                    status_code=503,
                    detail=(
                        f"Cannot fetch current price for {symbol} — "
                        "aborting close to avoid PnL corruption"
                    ),
                ) from price_err  # body.partial_quantity is already validated > 0 by the model
        # (CloseTradeRequest: Field(gt=0)); only the remaining_quantity
        # fallback needs a guard here.

        if body.partial_quantity is not None:
            requested_quantity = body.partial_quantity
        else:
            requested_quantity = remaining_quantity
            if requested_quantity <= 0:
                return JSONResponse(
                    content={"detail": "Close quantity must be positive"},
                    status_code=400,
                )
        if requested_quantity > remaining_quantity:
            return JSONResponse(
                content={
                    "detail": (
                        f"partial_quantity {requested_quantity} exceeds remaining_quantity "
                        f"{remaining_quantity}"
                    )
                },
                status_code=400,
            )

        is_partial_close = (
            body.partial_quantity is not None
            and requested_quantity < remaining_quantity
        )

        # Step 4: Calculate PnL for the slice being closed
        if direction == "buy":
            slice_pnl = (exit_price - entry_price) * requested_quantity
        else:
            slice_pnl = (entry_price - exit_price) * requested_quantity

        slice_pnl_pct = (
            (slice_pnl / (entry_price * requested_quantity)) * 100
            if (entry_price * requested_quantity) > 0
            else Decimal("0")
        )

        if is_partial_close:
            new_remaining = remaining_quantity - requested_quantity
            new_realized = realized_pnl_so_far + slice_pnl

            rpc_resp = client.rpc(
                "close_trade_atomic",
                {
                    "p_trade_id": trade_id,
                    "p_close_type": "manual",
                    "p_quantity": str(requested_quantity),
                    "p_close_price": str(exit_price),
                    "p_realized_pnl": str(slice_pnl),
                    "p_close_reason": body.close_reason,
                    "p_is_final": False,
                    "p_operator_rationale": body.operator_rationale,
                    "p_is_manual": body.is_manual,
                },
            ).execute()
            rpc_data = rpc_resp.data[0] if rpc_resp.data else {}
            if not rpc_data.get("success"):
                db_log(
                    "warning",
                    "orchestrator",
                    f"close_trade_atomic (partial) failed for {trade_id}: "
                    f"{rpc_data.get('error_msg', 'unknown')}",
                )
                envelope = _make_envelope(
                    success=False,
                    data=None,
                    error={
                        "code": "CLOSE_TRADE_FAILED",
                        "message": rpc_data.get(
                            "error_msg", "close_trade_atomic failed"
                        ),
                    },
                )
                return JSONResponse(content=envelope.model_dump(), status_code=409)

            try:
                notifier = TelegramNotifier()
                await notifier.send_message(
                    f"Trade partially closed\n"
                    f"Symbol: {symbol}\n"
                    f"Exit: ${float(exit_price):.4f}\n"
                    f"Closed qty: {float(requested_quantity):.8f}\n"
                    f"Remaining qty: {float(new_remaining):.8f}\n"
                    f"Realized P&L: ${float(slice_pnl):.2f} ({float(slice_pnl_pct):+.2f}%)\n"
                    f"Reason: {body.close_reason}"
                )
            except Exception as tg_err:
                db_log(
                    "warning",
                    "orchestrator",
                    f"Telegram notification failed for partial close {trade_id}: {tg_err}",
                )

            envelope = _make_envelope(
                success=True,
                data={
                    "trade_id": trade_id,
                    "symbol": symbol,
                    "status": "partially_closed",
                    "exit_price": float(exit_price),
                    "closed_quantity": float(requested_quantity),
                    "remaining_quantity": float(new_remaining),
                    "realized_pnl": float(new_realized),
                    "close_reason": body.close_reason,
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=200)

        total_pnl = realized_pnl_so_far + slice_pnl
        total_pnl_pct = (
            (total_pnl / (entry_price * original_quantity)) * 100
            if (entry_price * original_quantity) > 0
            else Decimal("0")
        )
        closed_at = datetime.now(UTC).isoformat()

        rpc_resp = client.rpc(
            "close_trade_atomic",
            {
                "p_trade_id": trade_id,
                "p_close_type": "manual",
                "p_quantity": str(requested_quantity),
                "p_close_price": str(exit_price),
                "p_realized_pnl": str(slice_pnl),
                "p_close_reason": body.close_reason,
                "p_is_final": True,
                "p_total_pnl": str(total_pnl),
                "p_total_pnl_pct": str(total_pnl_pct),
                "p_operator_rationale": body.operator_rationale,
                "p_is_manual": body.is_manual,
                "p_smart_exit_signal_id": str(body.smart_exit_signal_id)
                if body.smart_exit_signal_id
                else None,
            },
        ).execute()
        rpc_data = rpc_resp.data[0] if rpc_resp.data else {}
        if not rpc_data.get("success"):
            db_log(
                "warning",
                "orchestrator",
                f"close_trade_atomic (final) failed for {trade_id}: "
                f"{rpc_data.get('error_msg', 'unknown')}",
            )
            envelope = _make_envelope(
                success=False,
                data=None,
                error={
                    "code": "CLOSE_TRADE_FAILED",
                    "message": rpc_data.get("error_msg", "close_trade_atomic failed"),
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=409)

        try:
            notifier = TelegramNotifier()
            await notifier.send_message(
                f"Trade closed\n"
                f"Symbol: {symbol}\n"
                f"Exit: ${float(exit_price):.4f}\n"
                f"P&L: ${float(total_pnl):.2f} ({float(total_pnl_pct):+.2f}%)\n"
                f"Reason: {body.close_reason}"
            )
        except Exception as tg_err:
            db_log(
                "warning",
                "orchestrator",
                f"Telegram notification failed for trade close {trade_id}: {tg_err}",
            )

        await _register_risk_cooldown(symbol, trade_id, closed_at)

        envelope = _make_envelope(
            success=True,
            data={
                "trade_id": trade_id,
                "symbol": symbol,
                "exit_price": float(exit_price),
                "closed_quantity": float(requested_quantity),
                "pnl": float(total_pnl),
                "pnl_pct": float(total_pnl_pct),
                "close_reason": body.close_reason,
                "smart_exit_triggered": body.close_reason == "smart_exit",
                "smart_exit_signal_id": str(body.smart_exit_signal_id)
                if body.smart_exit_signal_id
                else None,
            },
        )
        return JSONResponse(content=envelope.model_dump(), status_code=200)

    except HTTPException:
        raise
    except Exception as e:
        db_log("error", "orchestrator", f"POST /trades/{trade_id}/close error: {e}")
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL_ERROR", "message": str(e)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


# ---------------------------------------------------------------------------
# Notifications Endpoint Stub (to be implemented in Phase 7 - US5)
# ---------------------------------------------------------------------------


class NotificationRequest(BaseModel):
    """Request body for POST /notifications/send."""

    alert_id: str
    severity: str
    category: str
    title: str
    message: str


@app.post("/notifications/send")
async def send_notification(
    body: NotificationRequest, api_key_id: str = Depends(verify_api_key)
) -> JSONResponse:
    """Send a system alert via Telegram and mark it as sent (T039)."""
    from agents.orchestrator.telegram_bot import TelegramNotifier, _escape_md
    from shared.supabase_client import get_supabase_client

    # The info emoji is an intentional Telegram icon for info severity.
    severity_emoji = {"critical": "🚨", "error": "❌", "warning": "⚠️", "info": "ℹ️"}  # noqa: RUF001

    emoji = severity_emoji.get(body.severity, "📢")
    escaped_title = _escape_md(body.title)
    escaped_message = _escape_md(body.message)
    text = f"{emoji} *{escaped_title}*\n\n{escaped_message}"

    notifier = TelegramNotifier()
    sent = await notifier.send_message(text)

    if sent:
        try:
            if body.alert_id and body.alert_id != "None":
                client = get_supabase_client()
                client.table("system_alerts").update({"telegram_sent": True}).eq(
                    "id", body.alert_id
                ).execute()
        except Exception as e:
            db_log(
                "warning",
                "orchestrator",
                f"Could not mark alert {body.alert_id} as sent: {e}",
            )

        envelope = _make_envelope(
            success=True,
            data={"telegram_sent": True, "alert_id": body.alert_id},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=200)
    else:
        envelope = _make_envelope(
            success=False,
            data=None,
            error={
                "code": "TELEGRAM_UNAVAILABLE",
                "message": "Telegram delivery failed",
            },
        )
        return JSONResponse(content=envelope.model_dump(), status_code=503)


# ---------------------------------------------------------------------------
# Status Summary Endpoint (Feature 1)
# ---------------------------------------------------------------------------


@app.get("/status/summary")
async def get_status_summary(
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Real-time system status for dashboard status bar."""
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()

        # Portfolio data
        portfolio_data = (
            get_active_portfolio(
                client,
                "current_balance, daily_pnl, is_trading_halted",
            )
            or {}
        )

        # Open trades count + deployed capital
        open_trades = (
            client.table("trades")
            .select("entry_price, quantity")
            .eq("status", "open")
            .execute()
        )

        deployed = sum(
            float(t["entry_price"]) * float(t["quantity"])
            for t in (open_trades.data or [])
        )

        # Today's start timestamp
        today_start = (
            datetime.now(UTC)
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .isoformat()
        )

        # Trades opened today (regardless of status)
        today_trades = (
            client.table("trades").select("pnl").gte("opened_at", today_start).execute()
        )

        # PnL only from today's closed trades
        pnl_today = sum(
            float(t["pnl"] or 0)
            for t in (today_trades.data or [])
            if t.get("pnl") is not None
        )

        # Gemma usage today (count from app_logs)
        gemma_today = (
            client.table("app_logs")
            .select("id", count="exact")
            .gte("created_at", today_start)
            .eq("agent_name", "ai_client")
            .execute()
        )
        gemma_calls = gemma_today.count or 0

        # Agent health
        agents = client.table("agent_status").select("agent_name, status").execute()

        all_healthy = all(a["status"] == "running" for a in (agents.data or []))

        # Next scan estimate (scanner runs every SCAN_INTERVAL_MINUTES = 5 min)
        last_watchlist_scan = (
            client.table("watchlist")
            .select("last_scanned_at")
            .order("last_scanned_at", desc=True)
            .limit(1)
            .execute()
        )

        scan_interval_seconds = SCAN_INTERVAL_MINUTES * 60
        next_scan_seconds = scan_interval_seconds
        if last_watchlist_scan.data and last_watchlist_scan.data[0].get(
            "last_scanned_at"
        ):
            last_scan = datetime.fromisoformat(
                last_watchlist_scan.data[0]["last_scanned_at"].replace("Z", "+00:00")
            )
            elapsed = (datetime.now(UTC) - last_scan).total_seconds()
            next_scan_seconds = max(0, int(scan_interval_seconds - elapsed))

        summary = {
            "all_healthy": all_healthy,
            "circuit_breaker_active": portfolio_data.get("is_trading_halted", False),
            "last_scan_seconds_ago": int(scan_interval_seconds - next_scan_seconds),
            "next_scan_seconds": next_scan_seconds,
            "capital_deployed": round(deployed, 2),
            "capital_limit": float(INITIAL_CAPITAL),
            "capital_available": round(max(0, INITIAL_CAPITAL - deployed), 2),
            "capital_pct": round((deployed / INITIAL_CAPITAL) * 100, 1)
            if INITIAL_CAPITAL > 0
            else 0.0,
            "open_positions": len(open_trades.data or []),
            "gemma_calls_today": gemma_calls,
            "gemma_limit": GOOGLE_AI_KEY_DAILY_LIMIT,
            "trades_today": len(today_trades.data or []),
            "pnl_today": round(pnl_today, 2),
            "portfolio_balance": float(portfolio_data.get("current_balance", 0)),
        }
        envelope = _make_envelope(success=True, data=summary)
        return JSONResponse(content=envelope.model_dump())

    except Exception as e:
        logging.error(f"Status summary error: {e}", exc_info=True)
        envelope = _make_envelope(
            success=False,
            data={
                "all_healthy": False,
                "capital_deployed": 0,
                "capital_limit": float(INITIAL_CAPITAL),
            },
            error={"code": "STATUS_ERROR", "message": f"{type(e).__name__}"},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


# ---------------------------------------------------------------------------
# Scanner Control Endpoints (Feature 2)
# ---------------------------------------------------------------------------


@app.post("/scanner/pause")
async def pause_scanner(api_key_id: str = Depends(verify_api_key)) -> JSONResponse:
    """Pause the watchlist scanner."""
    scanner_module._scanner_paused = True

    # Pause APScheduler job
    try:
        if _scheduler:
            _scheduler.pause_job("watchlist_scanner")
    except Exception:
        pass  # Job might not exist by that name

    db_log("info", "orchestrator", "Scanner paused by user")
    envelope = _make_envelope(
        success=True, data={"status": "paused", "message": "Watchlist scanner paused"}
    )
    return JSONResponse(content=envelope.model_dump(), status_code=200)


@app.post("/scanner/resume")
async def resume_scanner(api_key_id: str = Depends(verify_api_key)) -> JSONResponse:
    """Resume the watchlist scanner."""
    scanner_module._scanner_paused = False

    # Resume APScheduler job
    try:
        if _scheduler:
            _scheduler.resume_job("watchlist_scanner")
    except Exception:
        pass

    db_log("info", "orchestrator", "Scanner resumed by user")
    envelope = _make_envelope(
        success=True, data={"status": "running", "message": "Watchlist scanner resumed"}
    )
    return JSONResponse(content=envelope.model_dump(), status_code=200)


@app.get("/scanner/status")
async def scanner_status(api_key_id: str = Depends(verify_api_key)) -> JSONResponse:
    """Get current scanner state."""
    job = _scheduler.get_job("watchlist_scanner") if _scheduler else None
    data = {
        "paused": scanner_module._scanner_paused,
        "next_run": str(job.next_run_time if job else "unknown"),
    }
    envelope = _make_envelope(success=True, data=data)
    return JSONResponse(content=envelope.model_dump(), status_code=200)


# ---------------------------------------------------------------------------
# Trading Pause/Resume Endpoints (Operator Kill-Switch)
# ---------------------------------------------------------------------------


@app.post("/trading/pause")
async def pause_trading(
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Pause all new trade entries (operator kill-switch).

    Sets portfolio.is_trading_paused=true. Existing open positions are NOT
    closed — only new trade entries are blocked. The operator must explicitly
    call /trading/resume to re-enable trading.
    """
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()
        portfolio = get_active_portfolio(client, "id")
        if not portfolio:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={"code": "NOT_FOUND", "message": "No active portfolio found"},
            )
            return JSONResponse(content=envelope.model_dump(), status_code=404)

        portfolio_id = portfolio["id"]

        await optimistic_update_with_retry(
            table="portfolio",
            record_id=portfolio_id,
            updates={
                "is_trading_paused": True,
                "pause_reason": "Paused by operator via dashboard",
            },
        )

        db_log("warning", "orchestrator", "Trading paused by operator")
        system_alert(
            severity="warning",
            category="trading_pause",
            title="Trading Paused",
            message="Trading paused by operator — new entries blocked",
        )

        envelope = _make_envelope(
            success=True,
            data={
                "status": "paused",
                "message": "Trading paused — new entries blocked",
            },
        )
        return JSONResponse(content=envelope.model_dump(), status_code=200)

    except Exception as e:
        db_log("error", "orchestrator", f"Error pausing trading: {e}")
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL", "message": str(e)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


@app.post("/trading/resume")
async def resume_trading(
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Resume trading after a manual pause."""
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()
        portfolio = get_active_portfolio(client, "id")
        if not portfolio:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={"code": "NOT_FOUND", "message": "No active portfolio found"},
            )
            return JSONResponse(content=envelope.model_dump(), status_code=404)

        portfolio_id = portfolio["id"]

        await optimistic_update_with_retry(
            table="portfolio",
            record_id=portfolio_id,
            updates={
                "is_trading_paused": False,
                "pause_reason": None,
            },
        )

        db_log("info", "orchestrator", "Trading resumed by operator")
        system_alert(
            severity="info",
            category="trading_pause",
            title="Trading Resumed",
            message="Trading resumed by operator — new entries enabled",
        )

        envelope = _make_envelope(
            success=True,
            data={
                "status": "running",
                "message": "Trading resumed — new entries enabled",
            },
        )
        return JSONResponse(content=envelope.model_dump(), status_code=200)

    except Exception as e:
        db_log("error", "orchestrator", f"Error resuming trading: {e}")
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL", "message": str(e)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


@app.get("/trades/prices")
async def get_trade_prices(api_key_id: str = Depends(verify_api_key)) -> JSONResponse:
    """Return live price snapshots for all open trades.

    Fetches all open trades from Supabase, then concurrently fetches
    current market prices using asyncio.gather + asyncio.to_thread.
    Never cached — always returns fresh prices.
    """
    from shared.price_fetcher import get_current_price
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()
        result = client.table("trades").select("*").eq("status", "open").execute()
        trades = result.data or []
        now_iso = datetime.now(UTC).isoformat()

        if not trades:
            return JSONResponse(
                content={
                    "prices": [],
                    "last_updated": now_iso,
                    "total_unrealized_pnl": "0",
                },
                status_code=200,
            )

        async def _fetch_price_for_trade(trade: dict[str, Any]):
            symbol = str(trade.get("symbol", ""))
            asset_type = resolve_asset_type(symbol, trade.get("asset_type"))
            return await asyncio.to_thread(get_current_price, symbol, asset_type)

        price_results = await asyncio.gather(
            *[_fetch_price_for_trade(trade) for trade in trades],
            return_exceptions=True,
        )

        prices: list[dict[str, Any]] = []
        total_unrealized_pnl = Decimal("0")
        flat_threshold_pct = Decimal("0.1")

        for trade, price_result in zip(trades, price_results, strict=True):
            trade_id = str(trade.get("id", ""))
            symbol = trade.get("symbol", "")
            entry_price = safe_decimal(trade.get("entry_price"))
            stop_loss = safe_decimal(trade.get("stop_loss"))
            take_profit = (
                safe_decimal(trade.get("take_profit"))
                if trade.get("take_profit") is not None
                else None
            )
            quantity = safe_decimal(
                trade.get("remaining_quantity"),
                default=safe_decimal(trade.get("quantity")),
            )
            direction = str(trade.get("direction", "buy")).lower()

            current_price: Decimal | None = None
            price_is_stale = False
            unrealized_pnl: Decimal | None = None
            unrealized_pnl_pct: Decimal | None = None
            distance_to_sl_pct: Decimal | None = None
            distance_to_tp_pct: Decimal | None = None
            price_direction = "flat"
            error: str | None = None

            if isinstance(price_result, Exception):
                error = str(price_result)
            else:
                current_price = safe_decimal(price_result.price)
                # S3/F13-1: label stale quotes so consumers never mistake a
                # previous_close/delayed fallback for a live market price.
                price_is_stale = bool(getattr(price_result, "is_stale", False))

            if current_price is not None and current_price > 0:
                if direction == "buy":
                    unrealized_pnl = (current_price - entry_price) * quantity
                else:
                    unrealized_pnl = (entry_price - current_price) * quantity
                total_unrealized_pnl += unrealized_pnl

                if entry_price > 0:
                    price_move = (
                        (current_price - entry_price) / entry_price
                        if direction == "buy"
                        else (entry_price - current_price) / entry_price
                    )
                    unrealized_pnl_pct = price_move * Decimal("100")

                if stop_loss > 0:
                    distance_to_sl_pct = abs(
                        (current_price - stop_loss) / current_price
                    ) * Decimal("100")

                if take_profit is not None and take_profit > 0:
                    distance_to_tp_pct = abs(
                        (take_profit - current_price) / current_price
                    ) * Decimal("100")

                if entry_price > 0:
                    price_change_pct = abs(
                        (current_price - entry_price) / entry_price
                    ) * Decimal("100")
                    if price_change_pct <= flat_threshold_pct:
                        price_direction = "flat"
                    elif (direction == "buy" and current_price > entry_price) or (
                        direction != "buy" and current_price < entry_price
                    ):
                        price_direction = "up"
                    else:
                        price_direction = "down"
                elif (direction == "buy" and current_price > entry_price) or (
                    direction != "buy" and current_price < entry_price
                ):
                    price_direction = "up"
                elif (direction == "buy" and current_price < entry_price) or (
                    direction != "buy" and current_price > entry_price
                ):
                    price_direction = "down"

            prices.append(
                {
                    "trade_id": trade_id,
                    "symbol": symbol,
                    "current_price": current_price,
                    "price_is_stale": price_is_stale,
                    "unrealized_pnl": unrealized_pnl,
                    "unrealized_pnl_pct": unrealized_pnl_pct,
                    "distance_to_sl_pct": distance_to_sl_pct,
                    "distance_to_tp_pct": distance_to_tp_pct,
                    "price_direction": price_direction,
                    "error": error,
                }
            )

        response = {
            "prices": prices,
            "last_updated": now_iso,
            "total_unrealized_pnl": _format_decimal_text(total_unrealized_pnl),
        }
        return JSONResponse(content=jsonable_encoder(response), status_code=200)

    except Exception as e:
        db_log("error", "orchestrator", f"GET /trades/prices error: {e}")
        return JSONResponse(
            content={"detail": "An internal error occurred while fetching prices"},
            status_code=500,
        )


# ---------------------------------------------------------------------------
# Trade Modification Endpoint (PATCH /trades/{trade_id}/modify)
# ---------------------------------------------------------------------------


@app.patch("/trades/{trade_id}/modify")
async def modify_trade(
    trade_id: str,
    body: TradeModifyRequest,
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Modify stop-loss and/or take-profit on an open trade.

    Applies optimistic locking so concurrent operator edits do not
    silently overwrite one another.
    """
    from agents.orchestrator.telegram_bot import TelegramNotifier
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()
        trade_result = client.table("trades").select("*").eq("id", trade_id).execute()

        if not trade_result.data:
            raise HTTPException(status_code=404, detail=f"Trade {trade_id} not found")

        trade = trade_result.data[0]
        if trade.get("status") != "open":
            raise HTTPException(
                status_code=422,
                detail="Cannot modify a closed trade",
            )

        symbol = str(trade.get("symbol", ""))
        direction = str(trade.get("direction", "buy")).lower()
        entry_price = safe_decimal(trade.get("entry_price"))
        current_stop_loss = safe_decimal(trade.get("stop_loss"))
        current_take_profit = (
            safe_decimal(trade.get("take_profit"))
            if trade.get("take_profit") is not None
            else None
        )

        new_stop_loss = body.new_stop_loss
        new_take_profit = body.new_take_profit

        # --- Validation: stop_loss must always be > 0 ---
        if new_stop_loss is not None and new_stop_loss <= 0:
            raise HTTPException(
                status_code=422,
                detail="stop_loss must be greater than 0",
            )

        # --- Validation: take_profit must always be > 0 (SESSION 16 / F14-1) ---
        if new_take_profit is not None and new_take_profit <= 0:
            raise HTTPException(
                status_code=422,
                detail="take_profit must be greater than 0",
            )

        # --- Direction-specific validation ---
        if direction == "buy":
            if new_stop_loss is not None and new_stop_loss >= entry_price:
                raise HTTPException(
                    status_code=422,
                    detail="For BUY trades, stop_loss must be below entry_price",
                )
            if new_take_profit is not None and new_take_profit <= entry_price:
                raise HTTPException(
                    status_code=422,
                    detail="For BUY trades, take_profit must be above entry_price",
                )
        elif direction == "sell":
            if new_stop_loss is not None and new_stop_loss <= entry_price:
                raise HTTPException(
                    status_code=422,
                    detail="For SELL trades, stop_loss must be above entry_price",
                )
            if new_take_profit is not None and new_take_profit >= entry_price:
                raise HTTPException(
                    status_code=422,
                    detail="For SELL trades, take_profit must be below entry_price",
                )

        final_stop_loss = (
            new_stop_loss if new_stop_loss is not None else current_stop_loss
        )
        final_take_profit = (
            new_take_profit if new_take_profit is not None else current_take_profit
        )
        expected_version = body.expected_version
        current_version = trade.get("version")

        # --- Basic sanity check: stop_loss direction (no R:R ratio enforcement) ---
        if (
            direction == "buy"
            and final_stop_loss is not None
            and final_stop_loss >= entry_price
        ):
            raise HTTPException(
                status_code=422,
                detail="For BUY trades, stop_loss must be below entry_price",
            )

        if not isinstance(current_version, int):
            raise HTTPException(
                status_code=409,
                detail="Trade version is unavailable. Reload the trade and retry.",
            )

        if expected_version != current_version:
            raise HTTPException(
                status_code=409,
                detail="Trade was updated by another request. Reload and retry.",
            )

        # --- Versioned UPDATE (fails on concurrent modification) ---
        update_payload: dict[str, Any] = {}
        if new_stop_loss is not None:
            update_payload["stop_loss"] = float(new_stop_loss)
        if new_take_profit is not None:
            update_payload["take_profit"] = float(new_take_profit)

        try:
            updated_trade = await optimistic_update(
                "trades",
                trade_id,
                update_payload,
                expected_version,
            )
        except OptimisticLockError as exc:
            db_log(
                "warning",
                "orchestrator",
                f"Concurrent modify conflict for trade {trade_id}: {exc}",
            )
            raise HTTPException(
                status_code=409,
                detail="Trade was modified concurrently. Reload and retry.",
            ) from exc

        modified_at = datetime.now(UTC).isoformat()

        # --- Build change description ---
        changed_fields: list[str] = []
        if new_stop_loss is not None:
            changed_fields.append(
                "SL: "
                f"{_format_decimal_text(current_stop_loss)} -> "
                f"{_format_decimal_text(final_stop_loss)}"
            )
        if new_take_profit is not None:
            changed_fields.append(
                "TP: "
                f"{_format_decimal_text(current_take_profit)} -> "
                f"{_format_decimal_text(final_take_profit)}"
            )

        # --- Audit log (best-effort) ---
        field_modified = (
            "both"
            if new_stop_loss and new_take_profit
            else "stop_loss"
            if new_stop_loss
            else "take_profit"
        )
        try:
            client.table("trade_modifications").insert(
                {
                    "trade_id": trade_id,
                    "field_modified": field_modified,
                    "old_value": json.dumps(
                        {
                            "stop_loss": str(current_stop_loss),
                            "take_profit": str(current_take_profit),
                        }
                    ),
                    "new_value": json.dumps(
                        {
                            "stop_loss": str(final_stop_loss),
                            "take_profit": str(final_take_profit),
                        }
                    ),
                    "rationale": body.rationale,
                    "modified_at": modified_at,
                }
            ).execute()
        except Exception as audit_err:
            db_log(
                "warning",
                "orchestrator",
                f"Audit log insert failed for trade {trade_id}: {audit_err}",
            )

        # --- System alert (best-effort) ---
        with suppress(Exception):
            client.table("system_alerts").insert(
                {
                    "severity": "info",
                    "category": "trade",
                    "title": "Trade Modified",
                    "message": f"Symbol {symbol}: SL→{final_stop_loss}, TP→{final_take_profit}",
                }
            ).execute()

        # --- Telegram notification (best-effort) ---
        try:
            notifier = TelegramNotifier()
            await notifier.send_message(
                f"\u270f\ufe0f {symbol} modified - {' | '.join(changed_fields)}"
            )
        except Exception:
            pass

        response = {
            "trade_id": trade_id,
            "symbol": symbol,
            "new_stop_loss": final_stop_loss,
            "new_take_profit": final_take_profit,
            "version": updated_trade.get("version"),
            "modified_at": modified_at,
        }
        return JSONResponse(content=jsonable_encoder(response), status_code=200)

    except HTTPException:
        raise
    except Exception as e:
        db_log("error", "orchestrator", f"PATCH /trades/{trade_id}/modify error: {e}")
        return JSONResponse(
            content={"detail": "An internal error occurred while modifying the trade"},
            status_code=500,
        )


# ---------------------------------------------------------------------------
# Watchlist Management Endpoints (FIX-4)
# ---------------------------------------------------------------------------


class WatchlistAddRequest(BaseModel):
    """Request body for POST /watchlist/add."""

    symbol: str
    asset_type: str = "crypto"  # "crypto" | "stock"
    name: str | None = None


@app.post("/watchlist/add")
async def add_to_watchlist(
    body: WatchlistAddRequest,
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Add a symbol to the watchlist.

    1. Ensures the asset exists in the assets table (creates if needed).
    2. Requests immediate Shariah classification and persists result to assets table.
    3. Adds to watchlist with scan_interval=SCAN_INTERVAL_MINUTES, priority=5, is_active=True.
    4. Fires async background task: cache warm-up + initial technical + sentiment reports.
    5. Returns asset details and Shariah status immediately (background work is non-blocking).

    Any failure in background steps is logged as warning only — asset is always added.
    """
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()
        symbol_upper = body.symbol.upper()
        asset_name = body.name or symbol_upper

        # Step 1: Ensure asset exists
        asset_resp = (
            client.table("assets").select("*").eq("symbol", symbol_upper).execute()
        )

        if asset_resp.data:
            asset = asset_resp.data[0]
            asset_id = asset["id"]
        else:
            # Create new asset
            create_resp = (
                client.table("assets")
                .insert(
                    {
                        "symbol": symbol_upper,
                        "name": asset_name,
                        "asset_type": body.asset_type,
                        "is_active": True,
                    }
                )
                .execute()
            )
            asset = create_resp.data[0]
            asset_id = asset["id"]
            db_log(
                "info",
                "orchestrator",
                f"Created new asset: {symbol_upper} ({body.asset_type})",
            )

        # Step 2: Request immediate Shariah classification and persist to assets table.
        # Non-blocking failure: if shariah agent is down, asset is added as unclassified
        # and the scanner will attempt reclassification on the next scan cycle.
        shariah_status = "unclassified"
        try:
            shariah_url = (
                f"http://{SHARIAH_AGENT_HOST}:{SHARIAH_PORT}/compliance/{symbol_upper}"
            )
            async with httpx.AsyncClient(
                timeout=AGENT_CALL_TIMEOUT_SECONDS
            ) as http_client:
                resp = await http_client.get(shariah_url, headers=_agent_headers())
                resp.raise_for_status()
                shariah_body = resp.json()

            if shariah_body.get("success"):
                shariah_data = shariah_body.get("data", {})
                shariah_status = shariah_data.get("status", "unclassified")

            # Persist the classification result to the assets table so the
            # scanner gate (Step 1) sees it immediately on the first scan.
            client.table("assets").update(
                {
                    "shariah_status": shariah_status,
                    "shariah_last_checked": datetime.now(UTC).isoformat(),
                }
            ).eq("symbol", symbol_upper).execute()
            db_log(
                "info",
                "orchestrator",
                f"Shariah classification for {symbol_upper}: {shariah_status} — saved to assets table",
            )
        except Exception as shariah_err:
            db_log(
                "warning",
                "orchestrator",
                f"Shariah classification failed for {symbol_upper}: {shariah_err}",
            )

        # Step 3: Check if already in watchlist
        existing_wl = (
            client.table("watchlist")
            .select("id, is_active")
            .eq("asset_id", asset_id)
            .execute()
        )

        if existing_wl.data:
            wl_entry = existing_wl.data[0]
            if not wl_entry.get("is_active"):
                # Re-activate with updated scan interval
                client.table("watchlist").update(
                    {
                        "is_active": True,
                        "priority": 5,
                        "scan_interval_minutes": SCAN_INTERVAL_MINUTES,
                    }
                ).eq("id", wl_entry["id"]).execute()
                db_log(
                    "info",
                    "orchestrator",
                    f"Re-activated watchlist entry for {symbol_upper}",
                )
            else:
                envelope = _make_envelope(
                    success=True,
                    data={
                        "status": "already_exists",
                        "asset": asset,
                        "shariah_status": shariah_status,
                    },
                )
                return JSONResponse(content=envelope.model_dump(), status_code=200)
        else:
            # Insert new watchlist entry with current scan interval
            client.table("watchlist").insert(
                {
                    "asset_id": asset_id,
                    "symbol": symbol_upper,
                    "priority": 5,
                    "scan_interval_minutes": SCAN_INTERVAL_MINUTES,
                    "is_active": True,
                }
            ).execute()

        # Step 4: Fire background task — cache warm-up + initial technical + sentiment reports.
        # This is completely async and non-blocking. The HTTP response is returned immediately.
        # Any failure here is logged as warning only — it never blocks the asset addition.
        async def _initial_asset_bootstrap(
            sym: str,
            atype: str,
        ) -> None:
            """Non-blocking bootstrap for a newly added watchlist asset."""
            from shared.config import NEWS_PORT, TECHNICAL_PORT

            # 4a. Cache warm-up
            try:
                warmup_url = (
                    f"http://{TECHNICAL_AGENT_HOST}:{TECHNICAL_PORT}/cache/warm"
                )
                hc = _get_shared_http_client()
                await hc.post(
                    warmup_url,
                    json={"symbol": sym, "asset_type": atype},
                    headers=_agent_headers(),
                    timeout=15.0,
                )
                db_log("info", "orchestrator", f"Cache warm-up done for {sym}")
            except Exception as warm_err:
                db_log(
                    "warning",
                    "orchestrator",
                    f"Cache warm-up failed for {sym}: {warm_err}",
                )

            # 4b. Initial technical report
            try:
                tech_url = f"http://{TECHNICAL_AGENT_HOST}:{TECHNICAL_PORT}/analyze"
                hc = _get_shared_http_client()
                await hc.post(
                    tech_url,
                    json={"symbol": sym, "asset_type": atype},
                    headers=_agent_headers(),
                    timeout=60.0,
                )
                db_log(
                    "info",
                    "orchestrator",
                    f"Initial technical report generated for {sym}",
                )
            except Exception as tech_err:
                db_log(
                    "warning",
                    "orchestrator",
                    f"Initial technical report failed for {sym}: {tech_err}",
                )

            # 4c. Initial sentiment/news report
            try:
                news_url = f"http://{NEWS_AGENT_HOST}:{NEWS_PORT}/analyze/{sym}"
                hc = _get_shared_http_client()
                await hc.get(news_url, headers=_agent_headers(), timeout=60.0)
                db_log(
                    "info",
                    "orchestrator",
                    f"Initial sentiment report generated for {sym}",
                )
            except Exception as news_err:
                db_log(
                    "warning",
                    "orchestrator",
                    f"Initial sentiment report failed for {sym}: {news_err}",
                )

        _spawn_background(_initial_asset_bootstrap(symbol_upper, body.asset_type))

        envelope = _make_envelope(
            success=True,
            data={
                "status": "added",
                "asset": asset,
                "shariah_status": shariah_status,
            },
        )
        return JSONResponse(content=envelope.model_dump(), status_code=201)

    except Exception as e:
        db_log("error", "orchestrator", f"POST /watchlist/add error: {e}")
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL_ERROR", "message": str(e)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


@app.delete("/watchlist/{symbol:path}")
async def remove_from_watchlist(
    symbol: str,
    api_key_id: str = Depends(verify_api_key),
) -> JSONResponse:
    """Remove a symbol from the watchlist (soft delete — sets is_active=False)."""
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()
        symbol_upper = symbol.upper()

        # Find the asset
        asset_resp = (
            client.table("assets").select("id").eq("symbol", symbol_upper).execute()
        )

        if not asset_resp.data:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={
                    "code": "NOT_FOUND",
                    "message": f"Asset {symbol_upper} not found",
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=404)

        asset_id = asset_resp.data[0]["id"]

        # Soft delete — set is_active=False
        update_resp = (
            client.table("watchlist")
            .update({"is_active": False})
            .eq("asset_id", asset_id)
            .execute()
        )

        if not update_resp.data:
            envelope = _make_envelope(
                success=False,
                data=None,
                error={
                    "code": "NOT_FOUND",
                    "message": f"Watchlist entry for {symbol_upper} not found",
                },
            )
            return JSONResponse(content=envelope.model_dump(), status_code=404)

        db_log("info", "orchestrator", f"Removed {symbol_upper} from watchlist")
        envelope = _make_envelope(
            success=True,
            data={"status": "removed", "symbol": symbol_upper},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=200)

    except Exception as e:
        db_log("error", "orchestrator", f"DELETE /watchlist/{symbol} error: {e}")
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL_ERROR", "message": str(e)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


@app.get("/watchlist")
async def get_watchlist(api_key_id: str = Depends(verify_api_key)) -> JSONResponse:
    """Get all active watchlist assets with their latest reports."""
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()

        # Fetch active watchlist entries joined with asset info
        watchlist_resp = (
            client.table("watchlist")
            .select("*, assets(*)")
            .eq("is_active", True)
            .order("priority", desc=True)
            .execute()
        )

        items = watchlist_resp.data or []

        # Enrich each item with latest reports (best-effort)
        enriched = []
        for item in items:
            symbol = item.get("symbol", "")
            entry = dict(item)

            # Latest technical report
            try:
                tech_resp = (
                    client.table("technical_reports")
                    .select("id, direction, confidence, created_at")
                    .eq("symbol", symbol)
                    .order("created_at", desc=True)
                    .limit(1)
                    .execute()
                )
                entry["latest_technical"] = (
                    tech_resp.data[0] if tech_resp.data else None
                )
            except Exception:
                entry["latest_technical"] = None

            # Latest sentiment report
            try:
                sent_resp = (
                    client.table("sentiment_reports")
                    .select("id, sentiment, confidence, created_at")
                    .eq("symbol", symbol)
                    .order("created_at", desc=True)
                    .limit(1)
                    .execute()
                )
                entry["latest_sentiment"] = (
                    sent_resp.data[0] if sent_resp.data else None
                )
            except Exception:
                entry["latest_sentiment"] = None

            enriched.append(entry)

        envelope = _make_envelope(
            success=True,
            data={"watchlist": enriched, "count": len(enriched)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=200)

    except Exception as e:
        db_log("error", "orchestrator", f"GET /watchlist error: {e}")
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL_ERROR", "message": str(e)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


# ---------------------------------------------------------------------------
# Scanner Last-Run Endpoint (FIX-5)
# ---------------------------------------------------------------------------


@app.get("/scanner/last-run")
async def scanner_last_run(api_key_id: str = Depends(verify_api_key)) -> JSONResponse:
    """Get the time of the last scan and the number of reports generated.

    Queries the watchlist for the most recent last_scanned_at, and counts
    recent technical reports to indicate report generation activity.
    """
    from shared.supabase_client import get_supabase_client

    try:
        client = get_supabase_client()

        # Most recent scan timestamp
        last_scan_resp = (
            client.table("watchlist")
            .select("last_scanned_at")
            .eq("is_active", True)
            .order("last_scanned_at", desc=True)
            .limit(1)
            .execute()
        )

        last_scan_at = None
        seconds_ago = None
        if last_scan_resp.data and last_scan_resp.data[0].get("last_scanned_at"):
            last_scan_at = last_scan_resp.data[0]["last_scanned_at"]
            try:
                last_dt = datetime.fromisoformat(last_scan_at.replace("Z", "+00:00"))
                seconds_ago = int((datetime.now(UTC) - last_dt).total_seconds())
            except (ValueError, AttributeError):
                pass

        # Reports generated in last 24 hours
        day_ago = (datetime.now(UTC) - timedelta(hours=24)).isoformat()

        tech_count_resp = (
            client.table("technical_reports")
            .select("id", count="exact")
            .gte("created_at", day_ago)
            .execute()
        )
        tech_reports_24h = tech_count_resp.count or 0

        sent_count_resp = (
            client.table("sentiment_reports")
            .select("id", count="exact")
            .gte("created_at", day_ago)
            .execute()
        )
        sent_reports_24h = sent_count_resp.count or 0

        # Scanner paused status
        is_paused = scanner_module._scanner_paused

        data = {
            "last_scan_at": last_scan_at,
            "seconds_since_last_scan": seconds_ago,
            "technical_reports_24h": tech_reports_24h,
            "sentiment_reports_24h": sent_reports_24h,
            "scanner_paused": is_paused,
            "scan_lock_held": _scan_lock.locked(),
        }

        envelope = _make_envelope(success=True, data=data)
        return JSONResponse(content=envelope.model_dump(), status_code=200)

    except Exception as e:
        db_log("error", "orchestrator", f"GET /scanner/last-run error: {e}")
        envelope = _make_envelope(
            success=False,
            data=None,
            error={"code": "INTERNAL_ERROR", "message": str(e)},
        )
        return JSONResponse(content=envelope.model_dump(), status_code=500)


# ---------------------------------------------------------------------------
# Main Entry (for direct uvicorn run)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Main Entry (for direct uvicorn run)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="127.0.0.1",
        port=ORCHESTRATOR_PORT,
        reload=True,
    )
