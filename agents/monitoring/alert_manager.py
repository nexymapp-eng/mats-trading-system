"""Alert Manager Module for Monitoring Agent.

Generates system alerts when agent status transitions occur and
notifies the Orchestrator for immediate Telegram delivery.

Transition Severity Mapping:
- running → stopped:   severity=error,   category=agent_down
- running → degraded:  severity=warning, category=system
- degraded → stopped:  severity=error,   category=agent_down
- stopped → running:   severity=info,    category=system (recovery)
- degraded → running:  severity=info,    category=system (recovery)
- stopped → degraded:  severity=warning, category=system
"""

from __future__ import annotations

from typing import Any

import httpx

from shared.config import MATS_API_KEY, ORCHESTRATOR_HOST, ORCHESTRATOR_PORT
from shared.logger import log, system_alert
from shared.supabase_client import get_supabase_client

AGENT_NAME = "monitoring"

# ---------------------------------------------------------------------------
# Transition severity mapping
# ---------------------------------------------------------------------------
TRANSITION_SEVERITY: dict[tuple[str, str], tuple[str, str]] = {
    # (previous_status, new_status) → (severity, category)
    ("running", "stopped"): ("error", "agent_down"),
    ("running", "degraded"): ("warning", "system"),
    ("degraded", "stopped"): ("error", "agent_down"),
    ("stopped", "running"): ("info", "system"),
    ("degraded", "running"): ("info", "system"),
    ("stopped", "degraded"): ("warning", "system"),
}


# ---------------------------------------------------------------------------
# Alert generation
# ---------------------------------------------------------------------------
def generate_alert(transition: dict[str, Any]) -> dict[str, Any] | None:
    """Generate a system alert for a status transition.

    Inserts into system_alerts table and returns the alert dict
    (including the generated id) for orchestrator notification.

    Args:
        transition: Dict with agent_name, agent_port, previous_status, new_status,
                    and optional error_message.

    Returns:
        Alert dict with id, severity, category, title, message — or None if
        the transition is not in TRANSITION_SEVERITY.
    """
    key = (transition["previous_status"], transition["new_status"])
    severity_category = TRANSITION_SEVERITY.get(key)

    if severity_category is None:
        log(
            "WARNING",
            AGENT_NAME,
            "Unknown transition type — no alert generated",
            previous=transition["previous_status"],
            new=transition["new_status"],
        )
        return None

    severity, category = severity_category
    agent_name = transition["agent_name"]
    agent_port = transition["agent_port"]

    # Build title and message
    if key[1] == "stopped":
        title = f"Agent Down: {agent_name}"
        message = f"{agent_name.replace('_', ' ').title()} agent is not responding on port {agent_port}"
    elif key[1] == "degraded":
        title = f"Agent Degraded: {agent_name}"
        message = f"{agent_name.replace('_', ' ').title()} agent is responding slowly on port {agent_port}"
    elif key[1] == "running" and key[0] in ("stopped", "degraded"):
        title = f"Agent Recovered: {agent_name}"
        message = f"{agent_name.replace('_', ' ').title()} agent is back to running on port {agent_port}"
    else:
        title = f"Status Change: {agent_name}"
        message = f"{agent_name} changed from {key[0]} to {key[1]} on port {agent_port}"

    try:
        system_alert(
            severity=severity,
            category=category,
            title=title,
            message=message,
            agent_name=agent_name,
        )

        client = get_supabase_client()
        result = (
            client.table("system_alerts")
            .select("id")
            .eq("category", category)
            .eq("title", title)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        alert_id = result.data[0]["id"] if result.data else None
        alert_id_str = str(alert_id) if alert_id is not None else None

        log(
            "INFO",
            AGENT_NAME,
            "System alert generated",
            alert_id=alert_id_str,
            severity=severity,
            category=category,
            title=title,
        )

        return {
            "id": alert_id_str,
            "severity": severity,
            "category": category,
            "title": title,
            "message": message,
            "agent_name": agent_name,
        }

    except Exception as exc:
        log(
            "ERROR",
            AGENT_NAME,
            "Failed to insert system_alert",
            agent=agent_name,
            error=str(exc),
        )
        return None


# ---------------------------------------------------------------------------
# Orchestrator notification
# ---------------------------------------------------------------------------
async def notify_orchestrator(alert: dict[str, Any]) -> None:
    """Notify the Orchestrator about a generated alert for Telegram delivery.

    On success: update system_alerts.telegram_sent = true
    On failure: leave telegram_sent = false, log warning, never raise

    Args:
        alert: Alert dict from generate_alert() with id, severity, title, message.
    """
    try:
        headers = {"Content-Type": "application/json"}
        if MATS_API_KEY:
            headers["X-API-Key"] = MATS_API_KEY
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                f"http://{ORCHESTRATOR_HOST}:{ORCHESTRATOR_PORT}/notifications/send",
                json={
                    "alert_id": alert.get("id") or "",
                    "severity": alert["severity"],
                    "title": alert["title"],
                    "message": alert["message"],
                },
                headers=headers,
            )

            if response.status_code == 200:
                # Mark telegram_sent = true if valid alert id exists
                alert_id = alert.get("id")
                if alert_id and alert_id != "None":
                    try:
                        supabase = get_supabase_client()
                        supabase.table("system_alerts").update(
                            {"telegram_sent": True}
                        ).eq("id", alert_id).execute()
                        log(
                            "INFO",
                            AGENT_NAME,
                            "Orchestrator notified — Telegram alert sent",
                            alert_id=alert_id,
                        )
                    except Exception as exc:
                        log(
                            "WARNING",
                            AGENT_NAME,
                            "Failed to update telegram_sent flag",
                            alert_id=alert_id,
                            error=str(exc),
                        )
            else:
                log(
                    "WARNING",
                    AGENT_NAME,
                    "Orchestrator returned non-200",
                    alert_id=alert.get("id"),
                    status_code=response.status_code,
                )

    except Exception as exc:
        # Orchestrator unreachable — alert stays with telegram_sent=false
        log(
            "WARNING",
            AGENT_NAME,
            "Failed to notify orchestrator — alert persists with telegram_sent=false",
            alert_id=alert.get("id"),
            error=str(exc),
        )
