"""Structured database logger for MATS.

Implements Constitution Principle III (Log Everything).
All agent actions are logged to Supabase for audit trail.

Two logging functions:
- log(): Writes to app_logs table + console (general operational logs)
- system_alert(): Writes to BOTH app_logs AND system_alerts tables + console
  (reserved for alert-level events: agent down, circuit breaker, trade events)

Graceful degradation: If Supabase is unreachable, logs to console only (no crash).
"""

from __future__ import annotations

import atexit
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

from shared.supabase_client import get_supabase_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Background DB writer
# ---------------------------------------------------------------------------
# Supabase inserts are dispatched to a shared background executor so a slow
# database round-trip never blocks the caller (or the event loop of an async
# agent). Console logging stays synchronous; only the DB persistence is
# fire-and-forget. `_flush_log_queue()` is exposed for tests and shutdown.
_LOG_EXECUTOR = ThreadPoolExecutor(
    max_workers=2,
    thread_name_prefix="mats-log",
)
_pending_log_futures: list[Any] = []
_pending_log_futures_lock = threading.Lock()


def submit_db_write(write_fn: Callable[[], None]) -> None:
    """Dispatch a database write to the shared background executor.

    Fire-and-forget by design: failures are swallowed by the caller's
    try/except so DB hiccups never crash the agent. Used by logger and
    other modules (e.g. shared.auth) that persist audit rows.
    """
    try:
        future = _LOG_EXECUTOR.submit(write_fn)
    except RuntimeError:
        # Executor already shut down (process exiting) — drop the write.
        return
    with _pending_log_futures_lock:
        _pending_log_futures.append(future)
        # Keep only unfinished futures to bound memory on long-running agents.
        if len(_pending_log_futures) > 1000:
            _pending_log_futures[:] = [f for f in _pending_log_futures if not f.done()][
                -500:
            ]


def _flush_log_queue(timeout: float = 30.0) -> None:
    """Block until all pending DB writes complete (tests / shutdown)."""
    with _pending_log_futures_lock:
        pending = [f for f in _pending_log_futures if not f.done()]
    if pending:
        wait(pending, timeout=timeout)


def _shutdown_log_executor() -> None:
    """Drain pending writes then stop the background executor (atexit)."""
    _flush_log_queue()
    _LOG_EXECUTOR.shutdown(wait=True, cancel_futures=False)


atexit.register(_shutdown_log_executor)
_ALERT_COOLDOWN_SECONDS = 900
_DEDUPED_ALERT_CATEGORIES = {
    "agent_down",
    "news_health_flapping",
    "technical_analysis_bad_request",
    "multiple_portfolios_detected",
    "portfolio_reconciliation_drift",
}

# Console formatter for structured output
_console_handler = logging.StreamHandler()
_console_handler.setFormatter(
    logging.Formatter(
        "%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )
)


def _get_logger(agent_name: str) -> logging.Logger:
    """Get or create a logger for an agent.

    Args:
        agent_name: Name of the agent producing the log.

    Returns:
        Configured Logger instance.
    """
    log = logging.getLogger(f"mats.{agent_name}")
    if not log.handlers:
        log.addHandler(_console_handler)
        log.setLevel(logging.DEBUG)
    return log


def log(
    level: str,
    agent_name: str,
    message: str,
    **context: object,
) -> None:
    """Log a message to both console and app_logs table.

    Args:
        level: Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL).
        agent_name: Name of the agent producing the log.
        message: Human-readable log message.
        **context: Arbitrary structured context (stored as JSONB).
    """
    # Always log to console
    log_level = getattr(logging, level.upper(), logging.INFO)
    _get_logger(agent_name).log(log_level, message)

    # Attempt to persist to Supabase (skip DEBUG logs to prevent database bloat)
    if level.upper() == "DEBUG":
        return

    def _write_to_db() -> None:
        try:
            client = get_supabase_client()
            row = {
                "agent_name": agent_name,
                "level": level.upper(),
                "message": message,
                "context": context if context else {},
            }
            client.table("app_logs").insert(row).execute()  # pyright: ignore[reportArgumentType, reportUnknownMemberType]
        except Exception:
            # Graceful degradation: console-only logging when Supabase is unreachable
            logger.warning("Failed to write log to app_logs table — console-only mode")

    submit_db_write(_write_to_db)


def system_alert(
    severity: str,
    category: str,
    title: str,
    message: str,
    agent_name: str = "",
) -> None:
    """Create a system alert in both app_logs and system_alerts tables.

    Also logs to console at the appropriate level.

    Args:
        severity: Alert severity (critical, error, warning, info).
        category: Alert category (agent_down, circuit_breaker, trade, system).
        title: Short descriptive title.
        message: Detailed alert message.
        agent_name: Source agent name (optional).
    """
    # Map severity to log level
    severity_to_level = {
        "critical": logging.CRITICAL,
        "error": logging.ERROR,
        "warning": logging.WARNING,
        "info": logging.INFO,
    }
    log_level = severity_to_level.get(severity, logging.INFO)

    # Log to console
    _get_logger(agent_name or "system").log(
        log_level, "[ALERT] [%s] %s: %s", category, title, message
    )

    # Write to both tables (fire-and-forget on the background executor)
    def _write_alert_to_db() -> None:
        try:
            client = get_supabase_client()
            if category in _DEDUPED_ALERT_CATEGORIES:
                cutoff = (
                    datetime.now(tz=UTC) - timedelta(seconds=_ALERT_COOLDOWN_SECONDS)
                ).isoformat()
                recent = (
                    client.table("system_alerts")
                    .select("id")
                    .eq("category", category)
                    .eq("title", title)
                    .gte("created_at", cutoff)
                    .limit(1)
                    .execute()
                )
                if recent.data:
                    return

            # Write to app_logs table
            app_log_row = {
                "agent_name": agent_name or "system",
                "level": severity.upper(),
                "message": f"[ALERT] {title}: {message}",
                "context": {"category": category, "severity": severity},
            }
            client.table("app_logs").insert(app_log_row).execute()  # pyright: ignore[reportArgumentType, reportUnknownMemberType]

            # Write to system_alerts table
            alert_row = {
                "severity": severity,
                "category": category,
                "title": title,
                "message": message,
                "agent_name": agent_name,
            }
            client.table("system_alerts").insert(alert_row).execute()  # pyright: ignore[reportArgumentType, reportUnknownMemberType]

        except Exception:
            # Graceful degradation: console-only when Supabase is unreachable
            logger.warning(
                "Failed to write system alert to database — console-only mode"
            )

    submit_db_write(_write_alert_to_db)
