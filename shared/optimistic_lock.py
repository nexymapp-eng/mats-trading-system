"""Optimistic Locking Helper for MATS (FR-034).

Provides row-level versioning for concurrent-safe updates to
portfolio and trades tables. Uses a version column that increments
on every UPDATE.

Constitution Principle IV: Fail Safe, Not Silent — on conflict,
the update is rejected with a clear error rather than silently
overwriting data.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from shared.db_typing import rows_of
from shared.logger import log as db_log
from shared.supabase_client import get_supabase_client

if TYPE_CHECKING:
    from collections.abc import Callable


class OptimisticLockError(Exception):
    """Raised when an optimistic lock update fails due to version conflict.

    Attributes:
        table: The table where the conflict occurred.
        record_id: The ID of the contested record.
        expected_version: The version the caller expected.
        current_version: The actual version in the database (or None if unknown).
    """

    def __init__(
        self,
        table: str,
        record_id: str,
        expected_version: int,
        current_version: int | None = None,
    ) -> None:
        self.table = table
        self.record_id = record_id
        self.expected_version = expected_version
        self.current_version = current_version
        super().__init__(
            f"Optimistic lock conflict on {table}/{record_id}: "
            f"expected version {expected_version}, "
            f"current version {current_version or 'unknown'}"
        )


async def optimistic_update(
    table: str,
    record_id: str,
    updates: dict[str, Any],
    expected_version: int,
) -> dict[str, Any]:
    """Perform a versioned UPDATE with optimistic locking.

    The `version` column is automatically incremented. The UPDATE
    includes a WHERE clause ensuring the version matches the
    expected_version. If 0 rows are affected, the record was
    modified by another request.

    Args:
        table: Supabase table name (e.g., "portfolio", "trades").
        record_id: UUID of the record to update.
        updates: Dict of column → value pairs to set (excluding version).
        expected_version: The version the caller read before updating.

    Returns:
        The updated row data from Supabase.

    Raises:
        OptimisticLockError: If the version doesn't match (concurrent modification).
        Exception: If the Supabase call fails for other reasons.
    """
    client = get_supabase_client()

    # Increment version in the update payload
    updates_with_version = {**updates, "version": expected_version + 1}

    result = (
        client.table(table)
        .update(updates_with_version)
        .eq("id", record_id)
        .eq("version", expected_version)
        .execute()
    )

    if not result.data or len(result.data) == 0:
        # Version mismatch — fetch current row for diagnostic info
        db_log(
            "warning",
            "optimistic_lock",
            f"Lock conflict on {table}/{record_id}: "
            f"expected v{expected_version}, got conflict",
        )

        # Try to fetch current version for error details
        current_row = await get_with_version(table, record_id)
        current_ver = current_row.get("version") if current_row else None

        raise OptimisticLockError(
            table=table,
            record_id=record_id,
            expected_version=expected_version,
            current_version=current_ver,
        )

    db_log(
        "debug",
        "optimistic_lock",
        f"Successful update on {table}/{record_id}: "
        f"v{expected_version} → v{expected_version + 1}",
    )

    return rows_of(result.data)[0]


async def get_with_version(
    table: str,
    record_id: str,
) -> dict[str, Any] | None:
    """Fetch a row including its version column for optimistic locking.

    Args:
        table: Supabase table name.
        record_id: UUID of the record.

    Returns:
        Row dict including version field, or None if not found.
    """
    try:
        client = get_supabase_client()
        result = client.table(table).select("*").eq("id", record_id).execute()

        if result.data and len(result.data) > 0:
            return rows_of(result.data)[0]
        return None

    except Exception as e:
        db_log("error", "optimistic_lock", f"Failed to fetch {table}/{record_id}: {e}")
        return None


async def optimistic_update_with_retry(
    table: str,
    record_id: str,
    updates: dict[str, Any] | None = None,
    max_retries: int = 1,
    update_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Perform an optimistic update with automatic retry on version conflict.

    On conflict, re-evaluates the update to prevent Last-Write-Wins (defect S1):
    - If `update_fn` is provided: on conflict, it is called with the freshly retrieved row
      to compute the new updates dict.
    - If a static `updates` dict is passed: on conflict, checks that the fields in `updates`
      have not been modified by the concurrent writer (semantic safety). If any updated field
      was modified in the database by the concurrent transaction, raises OptimisticLockError
      immediately rather than overwriting.

    Args:
        table: Supabase table name.
        record_id: UUID of the record to update.
        updates: Dict of column → value pairs to set (used if update_fn is None).
        max_retries: Number of retry attempts (default: 1).
        update_fn: Optional function computing updates from latest record dict.

    Returns:
        The updated row data.

    Raises:
        OptimisticLockError: If all retries are exhausted or semantic conflict is detected.
    """
    if updates is None and update_fn is None:
        raise ValueError("Either updates or update_fn must be provided")

    last_error: OptimisticLockError | None = None

    # First attempt: read current version
    current_row = await get_with_version(table, record_id)
    if not current_row:
        raise OptimisticLockError(
            table=table,
            record_id=record_id,
            expected_version=0,
            current_version=None,
        )

    initial_row = current_row
    expected_version = current_row.get("version", 1)

    for attempt in range(max_retries + 1):
        if update_fn is not None:
            current_updates = update_fn(current_row)
        else:
            if updates is None:  # unreachable: guarded at function entry
                raise ValueError("Either updates or update_fn must be provided")
            current_updates = updates

        try:
            return await optimistic_update(
                table, record_id, current_updates, expected_version
            )
        except OptimisticLockError as e:
            last_error = e
            if attempt < max_retries:
                # Re-fetch current version for retry
                new_row = await get_with_version(table, record_id)
                if new_row:
                    # Semantic conflict check for static updates:
                    if update_fn is None and updates is not None:
                        # Check if any modified field was changed by the concurrent update
                        conflicted_keys = [
                            k
                            for k in updates
                            if k in initial_row
                            and k in new_row
                            and initial_row[k] != new_row[k]
                        ]
                        if conflicted_keys:
                            db_log(
                                "warning",
                                "optimistic_lock",
                                f"Semantic conflict on {table}/{record_id} for keys {conflicted_keys}: "
                                "aborting retry to prevent Last-Write-Wins overwrite",
                            )
                            raise OptimisticLockError(
                                table=table,
                                record_id=record_id,
                                expected_version=expected_version,
                                current_version=new_row.get("version"),
                            ) from e

                    current_row = new_row
                    expected_version = current_row.get("version", 1)
                    db_log(
                        "info",
                        "optimistic_lock",
                        f"Retrying {table}/{record_id} with version {expected_version}",
                    )
                    continue
                else:
                    raise

    # All retries exhausted
    raise last_error  # type: ignore[must-exist-last_error]
