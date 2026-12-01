"""Health Checker Module for Monitoring Agent.

Periodically checks the health of all agents by calling their /health
endpoints, classifies their status, detects transitions, and persists
status updates to Supabase.

Status Classification:
- running:  response received in < DEGRADED_THRESHOLD_SECONDS (5s)
- degraded: response received in DEGRADED_THRESHOLD_SECONDS to HEALTH_CHECK_TIMEOUT_SECONDS (5-30s)
- stopped:  no response or response > HEALTH_CHECK_TIMEOUT_SECONDS (30s)

Boundary rules:
- Exactly 5.0s = degraded
- Exactly 30.0s = stopped

Initial discovery: First check populates known_agents WITHOUT generating alerts.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx

from shared.config import (
    BROKER_AGENT_HOST,
    BROKER_PORT,
    DEGRADED_THRESHOLD_SECONDS,
    HEALTH_CHECK_TIMEOUT_SECONDS,
    MONITORING_PORT,
    NEWS_AGENT_HOST,
    NEWS_PORT,
    ORCHESTRATOR_HOST,
    ORCHESTRATOR_PORT,
    RISK_AGENT_HOST,
    RISK_PORT,
    SHARIAH_AGENT_HOST,
    SHARIAH_PORT,
    TECHNICAL_AGENT_HOST,
    TECHNICAL_PORT,
)
from shared.logger import log, system_alert
from shared.supabase_client import get_supabase_client

# ---------------------------------------------------------------------------
# Agent registry — all agents in the system (excluding monitoring itself).
# Hosts come from shared.config so they resolve correctly outside Docker
# (where AGENT_HOST=127.0.0.1) and inside Docker (compose service names).
# ---------------------------------------------------------------------------
AGENTS: list[dict[str, Any]] = [
    {"name": "orchestrator", "host": ORCHESTRATOR_HOST, "port": ORCHESTRATOR_PORT},
    {"name": "shariah_compliance", "host": SHARIAH_AGENT_HOST, "port": SHARIAH_PORT},
    {
        "name": "technical_analysis",
        "host": TECHNICAL_AGENT_HOST,
        "port": TECHNICAL_PORT,
    },
    {"name": "news_sentiment", "host": NEWS_AGENT_HOST, "port": NEWS_PORT},
    {"name": "risk_management", "host": RISK_AGENT_HOST, "port": RISK_PORT},
    {"name": "broker_execution", "host": BROKER_AGENT_HOST, "port": BROKER_PORT},
    # Monitoring agent NOT included - it updates its own status directly
]

AGENT_NAME = "monitoring"

# ---------------------------------------------------------------------------
# In-memory state — tracks previous status per agent for transition detection
# ---------------------------------------------------------------------------
known_agents: dict[str, str] = {}  # {agent_name: last_status}


# ---------------------------------------------------------------------------
# Status classification
# ---------------------------------------------------------------------------
def classify_status(response_time_seconds: float) -> str:
    """Classify agent status based on response time.

    Args:
        response_time_seconds: Time taken for the /health response.

    Returns:
        One of: "running", "degraded", "stopped"
    """
    if response_time_seconds >= HEALTH_CHECK_TIMEOUT_SECONDS:
        return "stopped"
    if response_time_seconds >= DEGRADED_THRESHOLD_SECONDS:
        return "degraded"
    return "running"


# ---------------------------------------------------------------------------
async def check_agent_health(
    agent_name: str,
    agent_host: str,
    agent_port: int,
) -> dict[str, Any]:
    """Check health of a single agent via its /health endpoint.

    For the monitoring agent itself, skip HTTP and return "running" directly.

    Args:
        agent_name: Name of the agent to check.
        agent_host: Hostname of the agent (Docker service name).
        agent_port: Port the agent runs on.

    Returns:
        Dict with: agent_name, agent_port, status, response_time_ms,
        error_message, timestamp
    """
    # Self-health: skip HTTP for own port
    if agent_port == MONITORING_PORT:
        return {
            "agent_name": agent_name,
            "agent_port": agent_port,
            "status": "running",
            "response_time_ms": 0,
            "error_message": None,
            "timestamp": datetime.now(tz=UTC).isoformat(),
        }

    try:
        async with httpx.AsyncClient(timeout=HEALTH_CHECK_TIMEOUT_SECONDS) as client:
            start = asyncio.get_running_loop().time()
            resp = await client.get(f"http://{agent_host}:{agent_port}/health")
            elapsed = asyncio.get_running_loop().time() - start

            if resp.status_code >= 500 or resp.is_error:
                return {
                    "agent_name": agent_name,
                    "agent_port": agent_port,
                    "status": "stopped",
                    "response_time_ms": int(elapsed * 1000),
                    "error_message": f"HTTP {resp.status_code}: {resp.text[:100]}",
                    "timestamp": datetime.now(tz=UTC).isoformat(),
                }

            status = classify_status(elapsed)
            return {
                "agent_name": agent_name,
                "agent_port": agent_port,
                "status": status,
                "response_time_ms": int(elapsed * 1000),
                "error_message": None,
                "timestamp": datetime.now(tz=UTC).isoformat(),
            }
    except Exception as exc:
        return {
            "agent_name": agent_name,
            "agent_port": agent_port,
            "status": "stopped",
            "response_time_ms": None,
            "error_message": str(exc),
            "timestamp": datetime.now(tz=UTC).isoformat(),
        }


# ---------------------------------------------------------------------------
# Check all agents concurrently
# ---------------------------------------------------------------------------
async def check_all_agents() -> list[dict[str, Any]]:
    """Check health of all agents concurrently using asyncio.gather.

    Returns:
        List of health check result dicts.
    """
    tasks = [check_agent_health(a["name"], a["host"], a["port"]) for a in AGENTS]
    results = await asyncio.gather(*tasks)
    return list(results)


# ---------------------------------------------------------------------------
# Transition detection
# ---------------------------------------------------------------------------
def detect_transitions(
    current_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Detect status transitions by comparing current vs previous state.

    Initial discovery (agent not in known_agents) does NOT generate alerts.

    Args:
        current_results: List of current health check results.

    Returns:
        List of transition dicts: {agent_name, agent_port, previous_status, new_status}
    """
    transitions: list[dict[str, Any]] = []

    for result in current_results:
        agent_name = result["agent_name"]
        new_status = result["status"]

        if agent_name not in known_agents:
            # Initial discovery — no alert, just record
            known_agents[agent_name] = new_status
            log(
                "INFO",
                AGENT_NAME,
                "Initial agent discovery",
                agent=agent_name,
                status=new_status,
            )
            continue

        previous_status = known_agents[agent_name]
        if previous_status != new_status:
            transitions.append(
                {
                    "agent_name": agent_name,
                    "agent_port": result["agent_port"],
                    "previous_status": previous_status,
                    "new_status": new_status,
                    "error_message": result.get("error_message"),
                }
            )
            known_agents[agent_name] = new_status

    return transitions


# ---------------------------------------------------------------------------
# Supabase persistence
# ---------------------------------------------------------------------------
def update_agent_status(result: dict[str, Any]) -> None:
    """UPSERT agent_status row and calculate uptime_pct from history.

    Args:
        result: Health check result dict.
    """
    try:
        client = get_supabase_client()
        agent_name = result["agent_name"]

        # Calculate uptime_pct from last 24h of agent_status_history
        uptime_pct = _calculate_uptime_pct(agent_name)

        # Determine consecutive_failures
        consecutive_failures = 0
        if result["status"] == "stopped":
            # Fetch current consecutive_failures and increment
            try:
                current = (
                    client.table("agent_status")
                    .select("consecutive_failures")
                    .eq("agent_name", agent_name)
                    .execute()
                )
                if current.data:
                    consecutive_failures = (
                        current.data[0].get("consecutive_failures", 0) + 1
                    )
                else:
                    consecutive_failures = 1
            except Exception:
                consecutive_failures = 1

        client.table("agent_status").upsert(
            {
                "agent_name": agent_name,
                "agent_port": result["agent_port"],
                "status": result["status"],
                "last_health_check": result["timestamp"],
                "response_time_ms": result.get("response_time_ms"),
                "error_message": result.get("error_message"),
                "uptime_pct": float(uptime_pct),
                "consecutive_failures": consecutive_failures,
            },
            on_conflict="agent_name",
        ).execute()

    except Exception as exc:
        import traceback

        error_details = traceback.format_exc()
        log(
            "ERROR",
            AGENT_NAME,
            "Failed to update agent_status",
            agent=result["agent_name"],
            error=str(exc),
            details=error_details,
        )


_ALERT_DEBOUNCE_SECONDS = 300
_last_transition_alert_time: dict[str, float] = {}


def _calculate_uptime_pct(agent_name: str) -> Decimal:
    """Calculate uptime percentage from agent_status_history over last 24h.

    Args:
        agent_name: Name of the agent.

    Returns:
        Uptime percentage as Decimal (0-100). Returns 100.0 if no history.
    """
    try:
        client = get_supabase_client()
        # Query last 24h of history
        cutoff = (datetime.now(tz=UTC) - timedelta(hours=24)).isoformat()
        result = (
            client.table("agent_status_history")
            .select("new_status")
            .eq("agent_name", agent_name)
            .gte("changed_at", cutoff)
            .order("changed_at", desc=True)
            .limit(1000)
            .execute()
        )

        if not result.data:
            # Fall back to checking all history
            result = (
                client.table("agent_status_history")
                .select("new_status")
                .eq("agent_name", agent_name)
                .order("changed_at", desc=True)
                .limit(1000)
                .execute()
            )

        if not result.data:
            return Decimal("100.0")

        total = len(result.data)
        running_count = sum(1 for r in result.data if r["new_status"] == "running")
        return (
            Decimal(str(round(running_count / total * 100, 1)))
            if total > 0
            else Decimal("100.0")
        )

    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            f"Failed to calculate uptime_pct for {agent_name}: {exc}",
        )
        return Decimal("100.0")


def update_agent_status_history(transition: dict[str, Any]) -> None:
    """INSERT a status transition record into agent_status_history.

    Args:
        transition: Transition dict with agent_name, previous_status, new_status.
    """
    try:
        client = get_supabase_client()
        client.table("agent_status_history").insert(
            {
                "agent_name": transition["agent_name"],
                "previous_status": transition["previous_status"],
                "new_status": transition["new_status"],
                "error_message": transition.get("error_message"),
            }
        ).execute()
    except Exception as exc:
        log(
            "ERROR",
            AGENT_NAME,
            "Failed to insert agent_status_history",
            agent=transition["agent_name"],
            error=str(exc),
        )


# ---------------------------------------------------------------------------
# Main orchestration — called by APScheduler
# ---------------------------------------------------------------------------
async def check_cycle() -> None:
    """Main health check cycle called by APScheduler.

    1. Check all agents concurrently
    2. Detect transitions
    3. Update agent_status rows (non-blocking thread)
    4. For each transition: insert history + generate alert (debounced) + notify orchestrator
    """
    log("DEBUG", AGENT_NAME, "Health check cycle started")

    # 1. Check all agents
    results = await check_all_agents()

    # 2. Detect transitions
    transitions = detect_transitions(results)

    # 3. Update agent_status for all agents (non-blocking thread)
    for result in results:
        await asyncio.to_thread(update_agent_status, result)

    # 4. Process transitions: history + alerts + notifications
    if transitions:
        from agents.monitoring.alert_manager import generate_alert, notify_orchestrator

        now_ts = time.time()
        for transition in transitions:
            # Insert history record
            await asyncio.to_thread(update_agent_status_history, transition)

            agent_name = transition["agent_name"]
            last_alert = _last_transition_alert_time.get(agent_name, 0)
            if now_ts - last_alert >= _ALERT_DEBOUNCE_SECONDS:
                # Generate alert
                alert = generate_alert(transition)
                if alert:
                    # Notify orchestrator (best effort, async)
                    await notify_orchestrator(alert)
                    _last_transition_alert_time[agent_name] = now_ts
            else:
                log(
                    "INFO",
                    AGENT_NAME,
                    f"Suppressed flapping alert for {agent_name} (debounced)",
                    previous=transition["previous_status"],
                    new=transition["new_status"],
                )

            log(
                "INFO",
                AGENT_NAME,
                "Status transition detected",
                agent=transition["agent_name"],
                previous=transition["previous_status"],
                new=transition["new_status"],
            )

    log(
        "DEBUG",
        AGENT_NAME,
        "Health check cycle completed",
        agents_checked=len(results),
        transitions_detected=len(transitions),
    )

    # Portfolio reconciliation drift check (P3.1). Alerts when the active
    # portfolio accounting diverges from the sum of open trades + balance.
    await asyncio.to_thread(check_portfolio_reconciliation)

    # Update own status to running at the end of each cycle
    try:
        client = get_supabase_client()
        await asyncio.to_thread(
            lambda: (
                client.table("agent_status")
                .upsert(
                    {
                        "agent_name": "monitoring",
                        "agent_port": MONITORING_PORT,
                        "status": "running",
                        "last_health_check": datetime.now(tz=UTC).isoformat(),
                        "response_time_ms": 0,
                        "error_message": None,
                        "consecutive_failures": 0,
                    },
                    on_conflict="agent_name",
                )
                .execute()
            )
        )
    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Failed to update own status",
            error=str(exc),
        )


# ---------------------------------------------------------------------------
# Portfolio reconciliation drift check (P3.1)
# ---------------------------------------------------------------------------
def check_portfolio_reconciliation() -> None:
    """Query portfolio_reconciliation_status and alert on accounting drift.

    The view is service-role only. When the active portfolio row reports a
    non-zero reconciliation_diff, a critical system_alert is emitted so the
    operator can halt trading and diagnose the mismatch.
    """
    try:
        client = get_supabase_client()
        result = client.table("portfolio_reconciliation_status").select("*").execute()
        rows = result.data or []
        for row in rows:
            if not row.get("is_active", True):
                continue
            diff = row.get("reconciliation_diff")
            if diff is None:
                continue
            try:
                diff_value = abs(float(diff))
            except (TypeError, ValueError):
                continue
            if diff_value > 0:
                system_alert(
                    severity="critical",
                    category="portfolio_reconciliation_drift",
                    title="Portfolio reconciliation drift detected",
                    message=(
                        f"Active portfolio {row.get('portfolio_id')} has "
                        f"reconciliation_diff={diff}. Trading should be halted "
                        f"until the mismatch is diagnosed."
                    ),
                    agent_name=AGENT_NAME,
                )
                log(
                    "CRITICAL",
                    AGENT_NAME,
                    "Portfolio reconciliation drift detected",
                    portfolio_id=str(row.get("portfolio_id")),
                    reconciliation_diff=diff,
                )
    except Exception as exc:
        log(
            "WARNING",
            AGENT_NAME,
            "Reconciliation check failed",
            error=str(exc),
        )
