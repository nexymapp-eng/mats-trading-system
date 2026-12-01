"""Monitoring Agent — Port 8004.

Health checks, alert generation, performance metrics, and system monitoring.
Reports agent status and system metrics to the dashboard.

Architecture:
- main.py: FastAPI app, lifespan, endpoints
- health_checker.py: Periodic agent health checks + status tracking
- alert_manager.py: Alert generation + orchestrator notification
- metrics.py: Performance metrics calculation from closed trades
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from shared.auth import verify_api_key
from shared.config import (
    HEALTH_CHECK_INTERVAL_SECONDS,
    METRICS_SCHEDULE_HOUR,
    MONITORING_PORT,
)
from shared.logger import log
from shared.supabase_client import get_supabase_client

# ---------------------------------------------------------------------------
# Application metadata
# ---------------------------------------------------------------------------
AGENT_NAME = "monitoring"
AGENT_PORT = MONITORING_PORT  # 8004
AGENT_VERSION = "1.0.0"
_start_time: float = 0.0

# Scheduler reference for teardown
_scheduler: Any = None


# ---------------------------------------------------------------------------
# Pydantic Response Models
# ---------------------------------------------------------------------------
class ErrorResponse(BaseModel):
    """Structured error object inside the response envelope."""

    code: str
    message: str
    details: dict[str, Any] | None = None


class ResponseEnvelope(BaseModel):
    """Common Response Envelope for all monitoring agent responses."""

    success: bool
    data: Any = None
    error: ErrorResponse | None = None
    timestamp: str
    agent: str = AGENT_NAME


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _make_envelope(
    data: Any = None,
    error: ErrorResponse | None = None,
) -> dict[str, Any]:
    """Build a standard response envelope."""
    return {
        "success": error is None,
        "data": data,
        "error": error.model_dump() if error else None,
        "timestamp": datetime.now(tz=UTC).isoformat(),
        "agent": AGENT_NAME,
    }


def _error_response(
    code: str, message: str, details: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Build an error envelope."""
    return _make_envelope(
        error=ErrorResponse(code=code, message=message, details=details)
    )


# ---------------------------------------------------------------------------
# Lifespan (startup / shutdown)
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize shared resources and scheduler on startup."""
    global _start_time, _scheduler
    _start_time = time.time()

    # Verify shared module connectivity
    try:
        get_supabase_client()
        log("INFO", AGENT_NAME, "Supabase client initialized successfully")
    except Exception as exc:
        log(
            "ERROR", AGENT_NAME, "Supabase client initialization failed", error=str(exc)
        )

    # UPSERT own agent_status row on startup
    try:
        client = get_supabase_client()
        client.table("agent_status").upsert(
            {
                "agent_name": AGENT_NAME,
                "agent_port": AGENT_PORT,
                "status": "running",
                "last_health_check": datetime.now(tz=UTC).isoformat(),
                "response_time_ms": 0,
                "error_message": None,
                "consecutive_failures": 0,
            },
            on_conflict="agent_name",
        ).execute()
    except Exception as exc:
        log(
            "ERROR",
            AGENT_NAME,
            "Failed to upsert own agent_status on startup",
            error=str(exc),
        )

    # Start APScheduler for periodic health checks and daily metrics
    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
        from apscheduler.triggers.cron import CronTrigger
        from apscheduler.triggers.interval import IntervalTrigger

        from agents.monitoring.health_checker import check_cycle
        from agents.monitoring.metrics import calculate_daily_metrics

        _scheduler = AsyncIOScheduler()
        _scheduler.add_job(
            check_cycle,
            IntervalTrigger(seconds=HEALTH_CHECK_INTERVAL_SECONDS),
            id="health_check_cycle",
            name="Agent Health Check Cycle",
        )
        _scheduler.add_job(
            calculate_daily_metrics,
            CronTrigger(hour=METRICS_SCHEDULE_HOUR, minute=0),
            id="daily_metrics",
            name="Daily Performance Metrics Calculation",
        )

        # Database cleanup is owned by the orchestrator's data_retention job
        # (daily 03:00 UTC) — no duplicate cleanup scheduled here.

        _scheduler.start()
        log(
            "INFO",
            AGENT_NAME,
            "APScheduler started",
            health_check_interval=HEALTH_CHECK_INTERVAL_SECONDS,
            metrics_schedule_hour=METRICS_SCHEDULE_HOUR,
        )
    except Exception as exc:
        log("ERROR", AGENT_NAME, "Failed to start APScheduler", error=str(exc))

    log(
        "INFO",
        AGENT_NAME,
        "Monitoring Agent started",
        port=AGENT_PORT,
        version=AGENT_VERSION,
    )

    yield  # Application is running

    # Shutdown
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        log("INFO", AGENT_NAME, "APScheduler shut down")

    # Update own status to stopped
    try:
        client = get_supabase_client()
        client.table("agent_status").upsert(
            {
                "agent_name": AGENT_NAME,
                "agent_port": AGENT_PORT,
                "status": "stopped",
                "last_health_check": datetime.now(tz=UTC).isoformat(),
            },
            on_conflict="agent_name",
        ).execute()
    except Exception:
        pass  # Best effort on shutdown

    log("INFO", AGENT_NAME, "Monitoring Agent shutting down")


# ---------------------------------------------------------------------------
# FastAPI Application
# ---------------------------------------------------------------------------
app = FastAPI(
    title="Monitoring & Performance Agent",
    description="Health checks, alert generation, performance metrics, and system monitoring.",
    version=AGENT_VERSION,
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
# Health Endpoint
# ---------------------------------------------------------------------------
@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Standard agent health check endpoint.

    Returns agent metadata, uptime, and health status.
    """
    uptime = time.time() - _start_time if _start_time else 0
    return _make_envelope(
        data={
            "status": "healthy",
            "agent": AGENT_NAME,
            "port": AGENT_PORT,
            "uptime_seconds": round(uptime, 1),
            "version": AGENT_VERSION,
            "timestamp": datetime.now(tz=UTC).isoformat(),
        },
    )


# ---------------------------------------------------------------------------
# Agent Status Endpoint
# ---------------------------------------------------------------------------
@app.get("/agents/status")
async def get_agents_status(
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return the current status of all monitored agents."""
    try:
        client = get_supabase_client()
        result = client.table("agent_status").select("*").execute()
        agents = result.data if result.data else []

        healthy_count = sum(1 for a in agents if a.get("status") == "running")
        degraded_count = sum(1 for a in agents if a.get("status") == "degraded")
        stopped_count = sum(1 for a in agents if a.get("status") == "stopped")

        return _make_envelope(
            data={
                "agents": agents,
                "total_agents": len(agents),
                "healthy_count": healthy_count,
                "degraded_count": degraded_count,
                "stopped_count": stopped_count,
                "status_summary": {
                    "running": healthy_count,
                    "degraded": degraded_count,
                    "stopped": stopped_count,
                },
            },
        )
    except Exception as exc:
        log("ERROR", AGENT_NAME, "Failed to fetch agent status", error=str(exc))
        return _error_response("SUPABASE_UNAVAILABLE", "Unable to reach Supabase")


# ---------------------------------------------------------------------------
# Performance Metrics Endpoints
# ---------------------------------------------------------------------------
@app.get("/performance/current")
async def get_current_performance(
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return the latest performance metrics snapshot."""
    try:
        client = get_supabase_client()
        result = (
            client.table("performance_metrics")
            .select("*")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        data = result.data[0] if result.data else None
        return _make_envelope(data=data)
    except Exception as exc:
        log("ERROR", AGENT_NAME, "Failed to fetch current performance", error=str(exc))
        return _error_response("SUPABASE_UNAVAILABLE", "Unable to reach Supabase")


@app.get("/performance/history")
async def get_performance_history(
    period: str = "daily",
    limit: int = 30,
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Return historical performance metrics."""
    try:
        client = get_supabase_client()
        result = (
            client.table("performance_metrics")
            .select("*")
            .eq("period", period)
            .order("period_start", desc=True)
            .limit(limit)
            .execute()
        )
        metrics = result.data if result.data else []
        return _make_envelope(
            data={
                "metrics": metrics,
                "total": len(metrics),
                "period": period,
                "limit": limit,
            },
        )
    except Exception as exc:
        log("ERROR", AGENT_NAME, "Failed to fetch performance history", error=str(exc))
        return _error_response("SUPABASE_UNAVAILABLE", "Unable to reach Supabase")


@app.post("/performance/calculate")
async def trigger_metrics_calculation(
    period: str = "daily",
    api_key_id: str = Depends(verify_api_key),
) -> dict[str, Any]:
    """Trigger on-demand metrics calculation for the specified period."""
    try:
        from agents.monitoring.metrics import calculate_metrics

        result = await calculate_metrics(period)
        return _make_envelope(data=result)
    except Exception as exc:
        log("ERROR", AGENT_NAME, "Failed to calculate metrics", error=str(exc))
        return _error_response("INTERNAL_ERROR", "Metrics calculation failed")
