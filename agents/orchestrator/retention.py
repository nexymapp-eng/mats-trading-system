"""Unified Data Retention Job for MATS Orchestrator (FR-032).

Single source of truth for database cleanup. Every operational table shares one
window (RETENTION_DAYS, default 7 days) so the Supabase Free Tier 500MB budget
is never consumed by stale rows.

Safety rules:
- Open trades are NEVER deleted (status = 'open'), including partially closed
  trades, which keep status = 'open' until remaining_quantity reaches zero.
- Child rows referencing an open trade are NEVER deleted, even if old.
- Cancelled trades keep closed_at = NULL forever, so they are aged by
  opened_at with a dedicated window (SM12, CANCELLED_TRADES_RETENTION_DAYS).
- security_audit_log is policy-change compliance evidence and uses its own
  90-day floor instead of the shared RETENTION_DAYS window (SM12).
- Every table is independent: one failure does not block the rest.
- Deletes run in day-sized batches to avoid statement timeouts.
- Results are written to app_logs; failures raise a system_alert.

Runs as APScheduler Job 6 daily at 03:00 UTC — fully automatic, no manual step.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from shared.config import (
    CANCELLED_TRADES_RETENTION_DAYS,
    RETENTION_DAYS,
    RETENTION_MAX_BATCHES,
    SECURITY_AUDIT_RETENTION_DAYS,
)
from shared.logger import log as db_log
from shared.logger import system_alert
from shared.supabase_client import get_supabase_client

AGENT_NAME = "orchestrator.retention"

_PAGE_SIZE = 1000

# PostgREST filters ride in the URL query string; Supabase's edge proxy caps
# the request line (typically ~8KB). Each quoted UUID costs ~40 chars, so a
# single `not_.in_` exclusion list over ~150 ids can exceed the limit and fail
# the whole delete (CODE_REVIEW_FINDINGS 7.7). Above that threshold retention
# switches to id-based deletion (select rows, filter open-trade children
# client-side, delete in chunks) instead of stuffing the list into one filter.
_MAX_EXCLUSION_IDS = 150
_DELETE_CHUNK = 100

# ---------------------------------------------------------------------------
# Runtime stats — updated after every successful run
# ---------------------------------------------------------------------------
_last_run_stats: dict[str, Any] = {
    "last_run_at": None,
    "next_run_at": None,
    "retention_days": RETENTION_DAYS,
    "rows_deleted": {},
    "total_deleted": 0,
    "protected_open_trades": 0,
    "status": "never_run",  # never_run | ok | partial_failure | aborted
    "failed_tables": [],
}


@dataclass(frozen=True)
class TablePolicy:
    """Retention policy for a single table.

    Attributes:
        table: Supabase table name.
        time_column: Timestamp column used to decide row age.
        trade_fk: Column holding a trades.id reference, when the table is a
            child of trades. Rows pointing at an open trade are preserved.
        expiry_column: Alternative column meaning "already expired"; when set,
            rows are removed by expiry instead of by age.
    """

    table: str
    time_column: str
    trade_fk: str | None = None
    expiry_column: str | None = None


# Every operational table shares the same window. Tables intentionally absent:
# - portfolio / assets / watchlist: configuration, not time-series data.
# - performance_metrics: small aggregate history kept for reporting.
TABLE_POLICIES: tuple[TablePolicy, ...] = (
    TablePolicy("news_items", "collected_at"),
    TablePolicy("ohlcv_cache", "fetched_at"),
    TablePolicy("ai_response_cache", "created_at", expiry_column="expires_at"),
    TablePolicy("app_logs", "created_at"),
    TablePolicy("technical_reports", "created_at"),
    TablePolicy("sentiment_reports", "created_at"),
    TablePolicy("risk_assessments", "created_at"),
    TablePolicy("smart_exit_signals", "created_at", trade_fk="trade_id"),
    TablePolicy("trade_modifications", "modified_at", trade_fk="trade_id"),
    TablePolicy("trade_partial_closes", "closed_at", trade_fk="trade_id"),
    TablePolicy("agent_status_history", "changed_at"),
    TablePolicy("system_alerts", "created_at"),
    TablePolicy("trade_cooldowns", "cooldown_until", trade_fk="trade_id"),
)

# SM12: security_audit_log is deliberately NOT in TABLE_POLICIES. It holds
# RLS policy-change evidence (a compliance record) and must survive at least
# SECURITY_AUDIT_RETENTION_DAYS (default 90) — see _cleanup_security_audit_log.
SECURITY_AUDIT_TABLE = "security_audit_log"

# Deleted last, after its children, so CASCADE has nothing left to do.
TRADES_POLICY = TablePolicy("trades", "closed_at")


def _fetch_open_trade_ids(client) -> set[str]:
    """Collect the ids of every trade that is still open.

    A partially closed trade keeps status = 'open' in the database, so this
    single filter protects partial exits as well.

    Returns:
        Set of trade ids that must never be touched by retention.
    """
    open_ids: set[str] = set()
    offset = 0
    while True:
        response = (
            client.table("trades")
            .select("id")
            .eq("status", "open")
            .range(offset, offset + _PAGE_SIZE - 1)
            .execute()
        )
        rows = response.data or []
        open_ids.update(str(row["id"]) for row in rows if row.get("id"))
        if len(rows) < _PAGE_SIZE:
            break
        offset += _PAGE_SIZE
    return open_ids


def _oldest_timestamp(client, policy: TablePolicy) -> datetime | None:
    """Return the oldest timestamp present in the table, if any."""
    response = (
        client.table(policy.table)
        .select(policy.time_column)
        .not_.is_(policy.time_column, "null")
        .order(policy.time_column, desc=False)
        .limit(1)
        .execute()
    )
    rows = response.data or []
    if not rows:
        return None
    raw = rows[0].get(policy.time_column)
    if not raw:
        return None
    parsed = datetime.fromisoformat(str(raw).replace(" ", "T").replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _eligible_row_ids(
    client,
    policy: TablePolicy,
    start: datetime | None,
    end: datetime,
    open_trade_ids: set[str],
) -> list[str]:
    """Ids inside a window that are safe to delete (not children of open trades).

    Used as the safe fallback when the open-trade exclusion set is too large to
    express as a single PostgREST ``not_.in_`` filter. Rows are selected within
    the window and open-trade children are filtered client-side, so a child row
    of an open trade can never be touched regardless of list size.
    """
    fields = ["id"]
    if policy.trade_fk:
        fields.append(policy.trade_fk)
    query = client.table(policy.table).select(",".join(fields))
    query = query.lt(policy.time_column, end.isoformat())
    if start is not None:
        query = query.gte(policy.time_column, start.isoformat())
    rows = (query.execute().data) or []

    ids: list[str] = []
    for row in rows:
        rid = row.get("id")
        if not rid:
            continue
        fk = row.get(policy.trade_fk) if policy.trade_fk else None
        if fk is not None and str(fk) in open_trade_ids:
            continue  # child of an open trade — never touched by retention
        ids.append(str(rid))
    return ids


def _delete_window_by_ids(
    client,
    policy: TablePolicy,
    start: datetime | None,
    end: datetime,
    open_trade_ids: set[str],
) -> int:
    """Delete a window by explicit row ids, safe for huge exclusion lists.

    Falls back to this when ``open_trade_ids`` is too large for one filter:
    only ids verified client-side to belong to non-open trades are deleted,
    in chunks small enough to stay under the PostgREST URL limit.
    """
    ids = _eligible_row_ids(client, policy, start, end, open_trade_ids)
    deleted = 0
    for i in range(0, len(ids), _DELETE_CHUNK):
        chunk = ids[i : i + _DELETE_CHUNK]
        id_list = ",".join(f'"{cid}"' for cid in chunk)
        result = client.table(policy.table).delete().in_("id", f"({id_list})").execute()
        deleted += len(result.data) if result.data else 0
    return deleted


def _delete_window(
    client,
    policy: TablePolicy,
    start: datetime | None,
    end: datetime,
    open_trade_ids: set[str],
) -> int:
    """Delete one time window from a table, skipping open-trade children.

    Args:
        client: Supabase client.
        policy: Table policy being applied.
        start: Inclusive lower bound; None means "no lower bound".
        end: Exclusive upper bound (the retention cutoff for the last batch).
        open_trade_ids: Trade ids that must be preserved.

    Returns:
        Number of rows deleted in this window.
    """
    query = client.table(policy.table).delete().lt(policy.time_column, end.isoformat())
    if start is not None:
        query = query.gte(policy.time_column, start.isoformat())

    if policy.trade_fk and open_trade_ids:
        if len(open_trade_ids) > _MAX_EXCLUSION_IDS:
            # Rare edge — the exclusion list would blow the PostgREST URL
            # limit. Delete by explicit ids instead (safe, more queries).
            return _delete_window_by_ids(client, policy, start, end, open_trade_ids)
        # Supabase PostgREST negated IN filter — keeps rows of open trades.
        id_list = ",".join(f'"{tid}"' for tid in open_trade_ids)
        query = query.not_.in_(policy.trade_fk, f"({id_list})")

    result = query.execute()
    return len(result.data) if result.data else 0


def _cleanup_table(
    client,
    policy: TablePolicy,
    cutoff: datetime,
    open_trade_ids: set[str],
) -> int:
    """Apply the retention window to a single table using daily batches.

    Returns:
        Rows deleted, or -1 when the table could not be cleaned at all.
    """
    try:
        if policy.expiry_column:
            result = (
                client.table(policy.table)
                .delete()
                .lt(policy.expiry_column, datetime.now(UTC).isoformat())
                .execute()
            )
            return len(result.data) if result.data else 0

        oldest = _oldest_timestamp(client, policy)
        if oldest is None or oldest >= cutoff:
            return 0

        deleted = 0
        window_start = oldest.replace(hour=0, minute=0, second=0, microsecond=0)
        batches = 0
        while window_start < cutoff and batches < RETENTION_MAX_BATCHES:
            window_end = min(window_start + timedelta(days=1), cutoff)
            try:
                deleted += _delete_window(
                    client, policy, window_start, window_end, open_trade_ids
                )
            except Exception as batch_exc:
                db_log(
                    "warning",
                    AGENT_NAME,
                    f"Batch delete failed on {policy.table} "
                    f"[{window_start.date()} → {window_end.date()}]: {batch_exc}",
                )
            window_start = window_end
            batches += 1
        return deleted
    except Exception as exc:
        db_log("error", AGENT_NAME, f"Failed to cleanup {policy.table}: {exc}")
        return -1


def _cleanup_closed_trades(client, cutoff: datetime) -> int:
    """Delete closed trades older than the cutoff.

    Cancelled trades are handled separately by ``_cleanup_cancelled_trades``
    (their closed_at stays NULL and can never match a closed_at window).
    Open trades are excluded by the status filter, and children were already
    removed by the table loop, so no open position can be affected.

    Returns:
        Rows deleted, or -1 on failure.
    """
    try:
        result = (
            client.table("trades")
            .delete()
            .eq("status", "closed")
            .lt("closed_at", cutoff.isoformat())
            .execute()
        )
        return len(result.data) if result.data else 0
    except Exception as exc:
        db_log("error", AGENT_NAME, f"Failed to cleanup trades: {exc}")
        return -1


def _cancelled_trades_cutoff() -> datetime:
    return datetime.now(UTC) - timedelta(days=CANCELLED_TRADES_RETENTION_DAYS)


def _cleanup_cancelled_trades(client) -> int:
    """SM12: delete cancelled trades aged by ``opened_at``.

    Cancelled trades keep ``closed_at = NULL`` forever, so a closed_at-based
    window can never select them (``lt`` on NULL matches nothing) and they
    accumulated indefinitely. They are eligible for archival after
    CANCELLED_TRADES_RETENTION_DAYS (default 90) from opened_at.

    Returns:
        Rows deleted, or -1 on failure.
    """
    try:
        result = (
            client.table("trades")
            .delete()
            .eq("status", "cancelled")
            .lt("opened_at", _cancelled_trades_cutoff().isoformat())
            .execute()
        )
        return len(result.data) if result.data else 0
    except Exception as exc:
        db_log("error", AGENT_NAME, f"Failed to cleanup cancelled trades: {exc}")
        return -1


def _security_audit_cutoff() -> datetime:
    return datetime.now(UTC) - timedelta(days=SECURITY_AUDIT_RETENTION_DAYS)


def _cleanup_security_audit_log(client) -> int:
    """SM12: clean security_audit_log on its own 90-day retention floor.

    The table holds RLS policy-change evidence (added with its audit test in
    migration 20260817000002). Deleting it on the shared 7-day window erased
    the very trail it exists to preserve, so it uses SECURITY_AUDIT_RETENTION_DAYS.

    Returns:
        Rows deleted, or -1 on failure.
    """
    try:
        result = (
            client.table(SECURITY_AUDIT_TABLE)
            .delete()
            .lt("created_at", _security_audit_cutoff().isoformat())
            .execute()
        )
        return len(result.data) if result.data else 0
    except Exception as exc:
        db_log("error", AGENT_NAME, f"Failed to cleanup {SECURITY_AUDIT_TABLE}: {exc}")
        return -1


def _count_cancelled_trades(client) -> int:
    """Dry-run count of cancelled trades eligible for deletion."""
    try:
        response = (
            client.table("trades")
            .select("*", count="exact")
            .eq("status", "cancelled")
            .lt("opened_at", _cancelled_trades_cutoff().isoformat())
            .limit(1)
            .execute()
        )
        return response.count or 0
    except Exception as exc:
        db_log(
            "warning",
            AGENT_NAME,
            f"Dry-run count failed for cancelled trades: {exc}",
        )
        return -1


def _count_security_audit_log(client) -> int:
    """Dry-run count of security_audit_log rows eligible for deletion."""
    try:
        response = (
            client.table(SECURITY_AUDIT_TABLE)
            .select("*", count="exact")
            .lt("created_at", _security_audit_cutoff().isoformat())
            .limit(1)
            .execute()
        )
        return response.count or 0
    except Exception as exc:
        db_log(
            "warning",
            AGENT_NAME,
            f"Dry-run count failed for {SECURITY_AUDIT_TABLE}: {exc}",
        )
        return -1


def run_data_retention_sync(dry_run: bool = False) -> dict[str, int]:
    """Execute the unified retention policy across all tables.

    Args:
        dry_run: When True, report how many rows are eligible without deleting.

    Returns:
        Dict mapping table name to rows deleted (-1 marks a failed table).
    """
    client = get_supabase_client()
    cutoff = datetime.now(UTC) - timedelta(days=RETENTION_DAYS)
    results: dict[str, int] = {}

    db_log(
        "info",
        AGENT_NAME,
        f"Starting data retention cleanup (window={RETENTION_DAYS}d, "
        f"cutoff={cutoff.date()}, dry_run={dry_run})",
    )

    try:
        open_trade_ids = _fetch_open_trade_ids(client)
    except Exception as exc:
        # Without the open-trade list we cannot guarantee safety — abort.
        db_log("error", AGENT_NAME, f"Cannot resolve open trades, aborting: {exc}")
        system_alert(
            severity="error",
            category="system",
            title="Data retention aborted",
            message=f"Failed to resolve open trades before cleanup: {exc}",
            agent_name=AGENT_NAME,
        )
        return {}

    if dry_run:
        for policy in (*TABLE_POLICIES, TRADES_POLICY):
            results[policy.table] = _count_eligible(
                client, policy, cutoff, open_trade_ids
            )
        results["trades_cancelled"] = _count_cancelled_trades(client)
        results[SECURITY_AUDIT_TABLE] = _count_security_audit_log(client)
        db_log("info", AGENT_NAME, f"Data retention dry-run complete: {results}")
        return results

    for policy in TABLE_POLICIES:
        results[policy.table] = _cleanup_table(client, policy, cutoff, open_trade_ids)

    results["trades"] = _cleanup_closed_trades(client, cutoff)
    results["trades_cancelled"] = _cleanup_cancelled_trades(client)
    results[SECURITY_AUDIT_TABLE] = _cleanup_security_audit_log(client)

    failed = [table for table, count in results.items() if count == -1]
    total = sum(count for count in results.values() if count > 0)

    db_log(
        "info",
        AGENT_NAME,
        f"Data retention cleanup complete: {total} rows removed",
        deleted_rows=results,
        retention_days=RETENTION_DAYS,
        protected_open_trades=len(open_trade_ids),
    )

    if failed:
        system_alert(
            severity="warning",
            category="system",
            title="Data retention partially failed",
            message=f"Tables that could not be cleaned: {', '.join(failed)}",
            agent_name=AGENT_NAME,
        )

    # Persist stats for the /maintenance/retention/status endpoint
    _last_run_stats.update(
        {
            "last_run_at": datetime.now(UTC).isoformat(),
            "retention_days": RETENTION_DAYS,
            "rows_deleted": results,
            "total_deleted": total,
            "protected_open_trades": len(open_trade_ids),
            "status": "partial_failure" if failed else "ok",
            "failed_tables": failed,
        }
    )

    return results


def _count_eligible(
    client,
    policy: TablePolicy,
    cutoff: datetime,
    open_trade_ids: set[str] | None = None,
) -> int:
    """Count rows eligible for deletion without deleting them.

    Respects ``trade_fk`` so that child rows of open trades are excluded from
    the dry-run count, matching what the real delete would skip.
    """
    try:
        query = client.table(policy.table).select("*", count="exact").limit(1)
        if policy.expiry_column:
            query = query.lt(policy.expiry_column, datetime.now(UTC).isoformat())
        else:
            query = query.lt(policy.time_column, cutoff.isoformat())
        if policy.table == "trades":
            query = query.neq("status", "open")
        # Exclude children that belong to open trades. When the exclusion set
        # is too large for a single PostgREST filter, count eligible rows
        # client-side instead (same safety semantics as _delete_window).
        if policy.trade_fk and open_trade_ids:
            if len(open_trade_ids) > _MAX_EXCLUSION_IDS:
                return len(
                    _eligible_row_ids(client, policy, None, cutoff, open_trade_ids)
                )
            id_list = ",".join(f'"{tid}"' for tid in open_trade_ids)
            query = query.not_.in_(policy.trade_fk, f"({id_list})")
        response = query.execute()
        return response.count or 0
    except Exception as exc:
        db_log("warning", AGENT_NAME, f"Dry-run count failed for {policy.table}: {exc}")
        return -1


async def run_data_retention() -> dict[str, int]:
    """Async entry point used by the APScheduler nightly job.

    Returns:
        Dict mapping table name to number of rows deleted.
    """
    return await asyncio.to_thread(run_data_retention_sync, False)


def get_retention_stats() -> dict[str, Any]:
    """Return a snapshot of the last retention run for the status endpoint.

    The dict is safe to serialise as JSON and expose via the REST API.
    """
    return dict(_last_run_stats)
