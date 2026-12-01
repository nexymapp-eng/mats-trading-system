"""Scanner module for the Orchestrator agent.

Handles automated scanning tasks including:
- Daily Circuit Breaker Reset (T026)
- Watchlist Scanning with concurrency lock (T033)

FIX-5 changes:
- Scanner always generates reports (calls workflow) regardless of circuit breaker
  or position count. Only trade EXECUTION is blocked by circuit breaker.
- Added _last_scan_result tracking for GET /scanner/last-run.
- Full error handling in scan job function to prevent APScheduler from stopping.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from agents.orchestrator.telegram_bot import TelegramNotifier
from agents.orchestrator.workflow import WorkflowEngine
from shared.asset_types import resolve_asset_type
from shared.logger import log, system_alert
from shared.logger import log as db_log
from shared.optimistic_lock import OptimisticLockError, optimistic_update_with_retry
from shared.portfolio import get_active_portfolio
from shared.risk_constants import (
    CIRCUIT_BREAKER_HALTS_SCANNING,
    SCAN_INTERVAL_MINUTES,
    SCANNER_MAX_ASSETS_PER_CYCLE,
    SCANNER_MAX_CONCURRENT_WORKFLOWS,
)
from shared.supabase_client import get_supabase_client

# Module-level lock to prevent overlapping scans (T033)
_scan_lock = asyncio.Lock()

# Global flag for scanner state (Feature 2)
_scanner_paused = False

# Last scan result for diagnostics (FIX-5)
_last_scan_result: Any = None  # will be ScanResult at runtime
_last_scan_time: str | None = None


def _normalize_symbol(symbol: str) -> str:
    """Clean symbol for API compatibility (remove slashes, etc)."""
    return symbol.upper().replace("/", "").replace("-", "").strip()


def _parse_last_scanned(value: Any) -> datetime | None:
    """Parse Supabase timestamp values into UTC datetimes."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _scan_interval_for_item(item: dict[str, Any]) -> int:
    try:
        interval = int(item.get("scan_interval_minutes") or SCAN_INTERVAL_MINUTES)
    except (TypeError, ValueError):
        interval = SCAN_INTERVAL_MINUTES
    return max(interval, SCAN_INTERVAL_MINUTES)


def _is_due_for_scan(item: dict[str, Any], now: datetime) -> bool:
    last_scanned = _parse_last_scanned(item.get("last_scanned_at"))
    if last_scanned is None:
        return True
    return last_scanned <= now - timedelta(minutes=_scan_interval_for_item(item))


@dataclass
class TradingDecision:
    """Lightweight decision result returned from each watchlist asset scan."""

    symbol: str
    action: str
    rejection_reason: str | None = None
    trade_executed: bool = False


@dataclass
class ScanResult:
    """Result of a full watchlist scan cycle."""

    assets_scanned: int = 0
    decisions: list[TradingDecision] = field(default_factory=list)
    agent_failures: int = 0
    scan_duration_seconds: float = 0.0
    started_at: str = ""
    completed_at: str = ""
    reports_generated: int = 0  # FIX-5: track report count


async def daily_reset() -> None:
    """Reset the daily P&L and circuit breaker at midnight UTC.

    Implements T026: Runs as APScheduler CronTrigger(hour=0, minute=0, timezone='UTC').
    Resets portfolio.daily_pnl=0 and clears is_trading_halted regardless of halt state.
    """
    try:
        client = get_supabase_client()
        portfolio = get_active_portfolio(
            client,
            "id, is_trading_halted, daily_pnl, halt_reason",
        )

        if not portfolio:
            db_log(
                "warning",
                "orchestrator.scanner",
                "Active portfolio not found for daily reset",
            )
            return

        is_trading_halted = portfolio.get("is_trading_halted", False)
        previous_pnl = Decimal(str(portfolio.get("daily_pnl", "0")))

        # Reset daily_pnl to 0 at midnight (new trading day).
        # IMPORTANT: current_balance and total_pnl are real cumulative values
        # that reflect actual portfolio state — they must NEVER be reset here.
        portfolio_id = portfolio.get("id")

        try:
            await optimistic_update_with_retry(
                table="portfolio",
                record_id=portfolio_id,
                updates={
                    "is_trading_halted": False,
                    "daily_pnl": 0.0,  # Reset to 0 each new day
                    "halt_reason": None,
                    # current_balance and total_pnl are NOT reset here —
                    # they accumulate over the full portfolio lifetime.
                },
            )
        except OptimisticLockError as e:
            db_log(
                "warning",
                "orchestrator.scanner",
                f"Conflict during daily reset, will retry next cycle: {e}",
            )
            return

        if is_trading_halted:
            telegram_notifier = TelegramNotifier()
            await telegram_notifier.send_circuit_breaker_reset(previous_pnl)

            system_alert(
                severity="warning",
                category="circuit_breaker",
                title="Circuit Breaker Reset",
                message=f"Circuit breaker reset. Previous day losses: {previous_pnl}",
                agent_name="orchestrator",
            )
            log(
                "WARNING",
                "orchestrator",
                f"Circuit breaker reset. Previous day losses: {previous_pnl}",
                previous_pnl=str(previous_pnl),
            )
        else:
            log(
                "INFO",
                "orchestrator",
                f"Daily P&L reset to 0. Previous value: {previous_pnl}",
                previous_pnl=str(previous_pnl),
            )

        db_log("info", "orchestrator.scanner", "Daily reset executed successfully")

    except Exception as e:
        db_log("error", "orchestrator.scanner", f"Failed to execute daily reset: {e}")
        log(
            "ERROR", "orchestrator", f"Failed to execute daily reset: {e}", error=str(e)
        )


async def scan_watchlist() -> ScanResult | None:
    """Scan all active watchlist assets sequentially through the trading workflow.

    FIX-5 changes:
    1. Reports are ALWAYS generated regardless of circuit breaker status.
       Only trade execution is blocked when circuit breaker is active.
    2. Reports are ALWAYS generated regardless of open position count.
    3. Full error handling prevents APScheduler job from dying.
    4. Tracks _last_scan_result for diagnostics.

    Returns:
        ScanResult on success, None if skipped.
    """
    global _last_scan_result, _last_scan_time

    if _scanner_paused:
        log("INFO", "orchestrator", "Scanner is paused — skipping this cycle")
        db_log(
            "info", "orchestrator.scanner", "Scanner is paused — skipping this cycle"
        )
        return None

    # Check concurrency lock (Step 2) — non-blocking guard.
    if _scan_lock.locked():
        log("WARNING", "orchestrator", "Scan already running, skipping cycle")
        db_log(
            "warning", "orchestrator.scanner", "Scan already running — skipping cycle"
        )
        return None
    await _scan_lock.acquire()

    try:
        client = get_supabase_client()

        # Check circuit breaker — when CIRCUIT_BREAKER_HALTS_SCANNING is on, an
        # active breaker halts the whole scan cycle (no reports, no execution).
        # Otherwise it only gates trade execution while reports keep generating.
        try:
            portfolio = get_active_portfolio(client, "is_trading_halted")
            if portfolio and portfolio.get("is_trading_halted", False):
                if CIRCUIT_BREAKER_HALTS_SCANNING:
                    log(
                        "INFO",
                        "orchestrator",
                        "Scanner: circuit breaker active — halting scan cycle",
                    )
                    db_log(
                        "info",
                        "orchestrator.scanner",
                        "Circuit breaker active — scan cycle halted (CIRCUIT_BREAKER_HALTS_SCANNING)",
                    )
                    return None
                log(
                    "INFO",
                    "orchestrator",
                    "Scanner: circuit breaker active — reports will still be generated, but no trades will execute",
                )
                db_log(
                    "info",
                    "orchestrator.scanner",
                    "Circuit breaker active — generating reports only (no trade execution)",
                )
        except Exception as e:
            db_log(
                "error",
                "orchestrator.scanner",
                f"Failed to check portfolio for scanner: {e}",
            )

        started_at = datetime.now(UTC).isoformat()
        start_time = asyncio.get_running_loop().time()

        result = ScanResult(started_at=started_at)

        try:
            # Task G: Check pending entries for confirmation or expiry
            try:
                from agents.orchestrator.entry_confirmation import (
                    check_and_confirm_pending_entries,
                )

                await check_and_confirm_pending_entries()
            except Exception as conf_err:
                db_log(
                    "warning",
                    "orchestrator.scanner",
                    f"Failed to check pending entries: {conf_err}",
                )

            # Fetch active watchlist assets (Step 4)
            watchlist_resp = (
                client.table("watchlist")
                .select("*")
                .eq("is_active", True)
                .order("priority", desc=True)
                .execute()
            )

            watchlist = watchlist_resp.data or []

            if not watchlist:
                db_log(
                    "info", "orchestrator.scanner", "No active watchlist assets to scan"
                )
                result.completed_at = datetime.now(UTC).isoformat()
                result.scan_duration_seconds = (
                    asyncio.get_running_loop().time() - start_time
                )
                _last_scan_result = result
                _last_scan_time = result.completed_at
                return result

            now = datetime.now(UTC)
            due_watchlist = [item for item in watchlist if _is_due_for_scan(item, now)]

            if not due_watchlist:
                db_log(
                    "info",
                    "orchestrator.scanner",
                    "No watchlist assets due for scan",
                )
                result.completed_at = datetime.now(UTC).isoformat()
                result.scan_duration_seconds = (
                    asyncio.get_running_loop().time() - start_time
                )
                _last_scan_result = result
                _last_scan_time = result.completed_at
                return result

            due_watchlist.sort(
                key=lambda item: (
                    -(item.get("priority") or 0),
                    _parse_last_scanned(item.get("last_scanned_at"))
                    or datetime.min.replace(tzinfo=UTC),
                )
            )
            selected_watchlist = due_watchlist[:SCANNER_MAX_ASSETS_PER_CYCLE]

            # Inject symbols with confirmed pending entries so they don't wait
            try:
                pending_resp = (
                    client.table("pending_entries")
                    .select("symbol")
                    .eq("confirmed", True)
                    .execute()
                )
                pending_symbols = {
                    r["symbol"].upper()
                    for r in (pending_resp.data or [])
                    if r.get("symbol")
                }
                selected_symbols = {
                    item.get("symbol", "").upper() for item in selected_watchlist
                }
                missing = pending_symbols - selected_symbols
                injected_count = 0
                if missing:
                    for item in due_watchlist:
                        sym = item.get("symbol", "").upper()
                        if sym in missing:
                            selected_watchlist.append(item)
                            missing.discard(sym)
                            injected_count += 1
                    if missing:
                        for item in watchlist:
                            sym = item.get("symbol", "").upper()
                            if sym in missing:
                                selected_watchlist.append(item)
                                missing.discard(sym)
                                injected_count += 1
                    db_log(
                        "info",
                        "orchestrator.scanner",
                        f"Injected {injected_count} pending-entry symbols into scan batch",
                    )
            except Exception as pe_err:
                db_log(
                    "warning",
                    "orchestrator.scanner",
                    f"Failed to check pending entries for injection: {pe_err}",
                )

            # Enforce scanner batch cap after merging pending entries
            if len(selected_watchlist) > SCANNER_MAX_ASSETS_PER_CYCLE:
                selected_watchlist = selected_watchlist[:SCANNER_MAX_ASSETS_PER_CYCLE]

            if len(due_watchlist) > len(selected_watchlist):
                db_log(
                    "info",
                    "orchestrator.scanner",
                    f"Scan throttled: {len(selected_watchlist)}/{len(due_watchlist)} due assets selected",
                )

            # Process due assets with controlled parallelism.
            semaphore = asyncio.Semaphore(SCANNER_MAX_CONCURRENT_WORKFLOWS)

            async def process_asset(item, engine: WorkflowEngine):
                raw_symbol = item.get("symbol", "")
                symbol = _normalize_symbol(raw_symbol)
                asset_type = resolve_asset_type(raw_symbol, item.get("asset_type"))
                watchlist_id = item.get("id")

                async with semaphore:
                    try:
                        decision_obj = await engine.run_workflow(symbol, asset_type)
                        decision = TradingDecision(
                            symbol=symbol,
                            action=decision_obj.action,
                            rejection_reason=decision_obj.rejection_reason,
                            trade_executed=decision_obj.trade_executed,
                        )
                        return decision, watchlist_id, symbol, None
                    except Exception as e:
                        return None, watchlist_id, symbol, e

            async with WorkflowEngine() as engine:
                tasks = [process_asset(item, engine) for item in selected_watchlist]
                results = await asyncio.gather(*tasks)

            for decision, watchlist_id, symbol, error in results:
                if error:
                    db_log(
                        "error",
                        "orchestrator.scanner",
                        f"Error processing watchlist asset {symbol}: {error}",
                    )
                    log(
                        "ERROR",
                        "orchestrator",
                        f"Error processing watchlist asset {symbol}: {error}",
                        symbol=symbol,
                        error=str(error),
                    )
                    system_alert(
                        severity="warning",
                        category="system",
                        title=f"Scan failed: {symbol}",
                        message=str(error),
                        agent_name="orchestrator",
                    )
                    result.agent_failures += 1
                    result.assets_scanned += 1
                elif decision:
                    result.decisions.append(decision)
                    result.assets_scanned += 1
                    # Count reports generated (any decision that ran the workflow)
                    if decision.action in (
                        "BUY",
                        "SELL",
                        "HOLD",
                        "REJECTED",
                        "SKIPPED",
                    ):
                        result.reports_generated += 1

                # Always update last_scanned_at
                if watchlist_id:
                    try:
                        client.table("watchlist").update(
                            {"last_scanned_at": datetime.now(UTC).isoformat()}
                        ).eq("id", watchlist_id).execute()
                    except Exception as update_err:
                        db_log(
                            "warning",
                            "orchestrator.scanner",
                            f"Failed to update last_scanned_at for {symbol}: {update_err}",
                        )

            result.completed_at = datetime.now(UTC).isoformat()
            result.scan_duration_seconds = (
                asyncio.get_running_loop().time() - start_time
            )

            log(
                "INFO",
                "orchestrator",
                f"Watchlist scan complete: {result.assets_scanned} assets, "
                f"{result.reports_generated} reports, "
                f"{result.agent_failures} failures, {result.scan_duration_seconds:.1f}s",
                assets_scanned=result.assets_scanned,
                agent_failures=result.agent_failures,
                reports_generated=result.reports_generated,
            )
            db_log(
                "info",
                "orchestrator.scanner",
                f"Scan complete: {result.assets_scanned} assets scanned, "
                f"{result.reports_generated} reports generated, "
                f"{result.agent_failures} failures",
            )

            # Update global tracking
            _last_scan_result = result
            _last_scan_time = result.completed_at

            return result

        except Exception as e:
            # FIX-5: Full error handling prevents APScheduler from killing the job
            db_log(
                "error", "orchestrator.scanner", f"Fatal error in scan_watchlist: {e}"
            )
            log("ERROR", "orchestrator", f"Watchlist scan failed: {e}", error=str(e))
            result.completed_at = datetime.now(UTC).isoformat()
            result.scan_duration_seconds = (
                asyncio.get_running_loop().time() - start_time
            )
            _last_scan_result = result
            _last_scan_time = result.completed_at
            return result

    finally:
        _scan_lock.release()


async def backfill_missed_scans() -> int:
    """Backfill missed watchlist scans on startup (FR-035).

    Queries the watchlist for assets that haven't been scanned in the
    last SCAN_INTERVAL_MINUTES. If stale assets are found, runs an
    immediate scan to catch up.

    Called during orchestrator startup after scheduler start and
    pending trade replay. Non-fatal — errors are logged but don't
    block startup.

    Returns:
        Number of stale assets found (0 if no backfill needed).
    """
    try:
        client = get_supabase_client()

        # Calculate the staleness threshold
        from datetime import timedelta

        threshold = datetime.now(UTC) - timedelta(minutes=SCAN_INTERVAL_MINUTES)

        # Find stale watchlist entries
        stale_resp = (
            client.table("watchlist")
            .select("id, symbol, last_scanned_at")
            .eq("is_active", True)
            .execute()
        )

        if not stale_resp.data:
            db_log(
                "info",
                "orchestrator.backfill",
                "No active watchlist entries — skipping backfill",
            )
            return 0

        stale_assets = []
        for item in stale_resp.data:
            last_scanned = item.get("last_scanned_at")
            if last_scanned is None:
                # Never scanned — definitely stale
                stale_assets.append(item)
            else:
                # Check if older than threshold
                try:
                    scanned_dt = datetime.fromisoformat(
                        last_scanned.replace("Z", "+00:00")
                    )
                    if scanned_dt < threshold:
                        stale_assets.append(item)
                except (ValueError, AttributeError):
                    # Can't parse timestamp — treat as stale
                    stale_assets.append(item)

        stale_count = len(stale_assets)

        if stale_count == 0:
            db_log(
                "info",
                "orchestrator.backfill",
                "No stale watchlist entries — no backfill needed",
            )
            return 0

        db_log(
            "info",
            "orchestrator.backfill",
            f"Found {stale_count} stale watchlist entries — running backfill scan",
        )

        # Run a single scan to catch up (uses existing scan_watchlist)
        result = await scan_watchlist()

        if result:
            log(
                "INFO",
                "orchestrator",
                f"Backfill scan completed: {result.assets_scanned} assets scanned, "
                f"{result.agent_failures} failures",
                assets_scanned=result.assets_scanned,
                agent_failures=result.agent_failures,
            )
            db_log(
                "info",
                "orchestrator.backfill",
                f"Backfill complete: {result.assets_scanned} assets, "
                f"{result.agent_failures} failures",
            )
        else:
            db_log(
                "warning",
                "orchestrator.backfill",
                "Backfill scan returned None (skipped or circuit breaker active)",
            )

        return stale_count

    except Exception as e:
        db_log(
            "error", "orchestrator.backfill", f"Backfill scan failed (non-fatal): {e}"
        )
        log("ERROR", "orchestrator", f"Backfill scan failed: {e}", error=str(e))
        return 0
