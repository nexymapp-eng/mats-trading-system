"""Unit tests for FR-034: Optimistic Locking.

Covers:
- optimistic_update with matching version → success
- optimistic_update with version mismatch → OptimisticLockError
- optimistic_update_with_retry re-fetches on conflict → success
- optimistic_update_with_retry exhausts retries → raises OptimisticLockError
- get_with_version returns row data
- get_with_version for missing row → returns None
- OptimisticLockError attributes
"""

from unittest.mock import MagicMock, patch

import pytest

from shared.optimistic_lock import (
    OptimisticLockError,
    get_with_version,
    optimistic_update,
    optimistic_update_with_retry,
)

# ---------------------------------------------------------------------------
# FR-034-1: Successful optimistic update (version matches)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_optimistic_update_success():
    """When version matches, update succeeds and returns updated row."""
    db = MagicMock()
    # .update(payload).eq("id", rid).eq("version", ver).execute()
    tbl = MagicMock()
    tbl.update.return_value.eq.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[{"id": "rec-1", "version": 2, "status": "closed"}])
    )
    db.table.return_value = tbl

    with patch("shared.optimistic_lock.get_supabase_client", return_value=db):
        result = await optimistic_update(
            table="trades",
            record_id="rec-1",
            updates={"status": "closed"},
            expected_version=1,
        )

    assert result["id"] == "rec-1"
    assert result["version"] == 2

    # Verify update payload includes version increment
    update_call = tbl.update
    update_call.assert_called_once()
    update_payload = update_call.call_args[0][0]
    assert update_payload["version"] == 2  # expected_version + 1
    assert update_payload["status"] == "closed"


# ---------------------------------------------------------------------------
# FR-034-2: Version mismatch → OptimisticLockError
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_optimistic_update_version_conflict():
    """When version doesn't match, raise OptimisticLockError."""
    update_db = MagicMock()
    tbl = MagicMock()
    tbl.update.return_value.eq.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[])
    )
    update_db.table.return_value = tbl

    select_db = MagicMock()
    sel_tbl = MagicMock()
    sel_tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"id": "rec-1", "version": 3}]
    )
    select_db.table.return_value = sel_tbl

    call_count = 0

    def get_client():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return update_db  # For the update attempt
        return select_db  # For get_with_version (diagnostic)

    with (
        patch("shared.optimistic_lock.get_supabase_client", side_effect=get_client),
        pytest.raises(OptimisticLockError) as exc_info,
    ):
        await optimistic_update(
            table="trades",
            record_id="rec-1",
            updates={"status": "closed"},
            expected_version=1,
        )

    assert exc_info.value.table == "trades"
    assert exc_info.value.record_id == "rec-1"
    assert exc_info.value.expected_version == 1
    assert exc_info.value.current_version == 3


# ---------------------------------------------------------------------------
# FR-034-3: optimistic_update_with_retry success on first try
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_optimistic_update_with_retry_success_on_first_try():
    """When first attempt succeeds, no retry needed."""
    select_db = MagicMock()
    sel_tbl = MagicMock()
    sel_tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"id": "rec-1", "version": 1}]
    )
    select_db.table.return_value = sel_tbl

    update_db = MagicMock()
    upd_tbl = MagicMock()
    upd_tbl.update.return_value.eq.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[{"id": "rec-1", "version": 2, "status": "closed"}])
    )
    update_db.table.return_value = upd_tbl

    call_count = 0

    def get_client():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return select_db  # get_with_version (initial read)
        return update_db  # optimistic_update (succeeds)

    with patch("shared.optimistic_lock.get_supabase_client", side_effect=get_client):
        result = await optimistic_update_with_retry(
            table="trades",
            record_id="rec-1",
            updates={"status": "closed"},
        )

    assert result["id"] == "rec-1"


# ---------------------------------------------------------------------------
# FR-034-4: Retry on conflict then success
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_optimistic_update_with_retry_retries_on_conflict():
    """When first attempt fails (version conflict), retry with current version succeeds."""
    from unittest.mock import AsyncMock

    with (
        patch(
            "shared.optimistic_lock.get_with_version",
            return_value={"id": "rec-1", "version": 2},
        ),
        patch(
            "shared.optimistic_lock.optimistic_update",
            new_callable=AsyncMock,
        ) as mock_update,
    ):
        mock_update.side_effect = [
            OptimisticLockError(
                table="trades",
                record_id="rec-1",
                expected_version=2,
                current_version=2,
            ),
            {"id": "rec-1", "version": 3, "status": "closed"},
        ]

        result = await optimistic_update_with_retry(
            table="trades",
            record_id="rec-1",
            updates={"status": "closed"},
            max_retries=1,
        )

    assert result["version"] == 3
    assert mock_update.call_count == 2
    # Second retry should use the re-fetched version (2)
    assert mock_update.call_args_list[1][0][3] == 2


# ---------------------------------------------------------------------------
# FR-034-5: Exhausted retries → raises OptimisticLockError
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_optimistic_update_with_retry_exhausted():
    """When all retries exhausted, raises OptimisticLockError."""
    select_db = MagicMock()
    sel_tbl = MagicMock()
    sel_tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"id": "rec-1", "version": 5}]
    )
    select_db.table.return_value = sel_tbl

    fail_update = MagicMock()
    fail_tbl = MagicMock()
    fail_tbl.update.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[]
    )
    fail_update.table.return_value = fail_tbl

    call_count = 0

    def get_client():
        nonlocal call_count
        call_count += 1
        if call_count % 2 == 1:
            return select_db  # get_with_version reads
        return fail_update  # optimistic_update fails

    with (
        patch("shared.optimistic_lock.get_supabase_client", side_effect=get_client),
        pytest.raises(OptimisticLockError),
    ):
        await optimistic_update_with_retry(
            table="trades",
            record_id="rec-1",
            updates={"status": "closed"},
            max_retries=1,
        )


# ---------------------------------------------------------------------------
# FR-034-6: get_with_version returns row data
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_with_version_returns_row():
    """get_with_version returns the full row including version."""
    db = MagicMock()
    tbl = MagicMock()
    tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"id": "rec-1", "version": 3, "status": "open"}]
    )
    db.table.return_value = tbl

    with patch("shared.optimistic_lock.get_supabase_client", return_value=db):
        result = await get_with_version("trades", "rec-1")

    assert result is not None
    assert result["version"] == 3
    assert result["status"] == "open"


# ---------------------------------------------------------------------------
# FR-034-7: get_with_version for missing row → returns None
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_with_version_missing_row():
    """get_with_version returns None for non-existent row."""
    db = MagicMock()
    tbl = MagicMock()
    tbl.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    db.table.return_value = tbl

    with patch("shared.optimistic_lock.get_supabase_client", return_value=db):
        result = await get_with_version("trades", "nonexistent-id")

    assert result is None


# ---------------------------------------------------------------------------
# FR-034-8: OptimisticLockError attributes
# ---------------------------------------------------------------------------


def test_optimistic_lock_error_attributes():
    """OptimisticLockError should carry table, record_id, and version info."""
    err = OptimisticLockError(
        table="portfolio",
        record_id="port-1",
        expected_version=2,
        current_version=5,
    )

    assert err.table == "portfolio"
    assert err.record_id == "port-1"
    assert err.expected_version == 2
    assert err.current_version == 5
    assert "portfolio" in str(err)
    assert "version 2" in str(err)
    assert "version 5" in str(err)


# ---------------------------------------------------------------------------
# S1 Tests: Dynamic update_fn and Semantic Conflict Prevention
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_optimistic_update_with_retry_update_fn():
    """When update_fn is passed, it recomputes update on conflict based on new row."""
    from unittest.mock import AsyncMock

    initial_row = {"id": "port-1", "version": 1, "current_balance": 1000.0}
    updated_row_v2 = {"id": "port-1", "version": 2, "current_balance": 800.0}

    with (
        patch("shared.optimistic_lock.get_with_version") as mock_get,
        patch(
            "shared.optimistic_lock.optimistic_update", new_callable=AsyncMock
        ) as mock_update,
    ):
        mock_get.side_effect = [initial_row, updated_row_v2]
        mock_update.side_effect = [
            OptimisticLockError(
                table="portfolio",
                record_id="port-1",
                expected_version=1,
                current_version=2,
            ),
            {"id": "port-1", "version": 3, "current_balance": 700.0},
        ]

        def deduct_100(row):
            return {"current_balance": row["current_balance"] - 100.0}

        res = await optimistic_update_with_retry(
            table="portfolio",
            record_id="port-1",
            update_fn=deduct_100,
            max_retries=1,
        )

        assert res["version"] == 3
        # First call passed current_balance 900 (1000 - 100)
        assert mock_update.call_args_list[0][0][2] == {"current_balance": 900.0}
        # Second call passed current_balance 700 (800 - 100)
        assert mock_update.call_args_list[1][0][2] == {"current_balance": 700.0}


@pytest.mark.asyncio
async def test_optimistic_update_with_retry_semantic_conflict_raises():
    """When static updates modify a field that changed concurrently, raise OptimisticLockError."""
    from unittest.mock import AsyncMock

    initial_row = {"id": "port-1", "version": 1, "current_balance": 1000.0}
    updated_row_v2 = {
        "id": "port-1",
        "version": 2,
        "current_balance": 800.0,
    }  # changed balance

    with (
        patch("shared.optimistic_lock.get_with_version") as mock_get,
        patch(
            "shared.optimistic_lock.optimistic_update", new_callable=AsyncMock
        ) as mock_update,
    ):
        mock_get.side_effect = [initial_row, updated_row_v2]
        mock_update.side_effect = [
            OptimisticLockError(
                table="portfolio",
                record_id="port-1",
                expected_version=1,
                current_version=2,
            ),
        ]

        with pytest.raises(OptimisticLockError):
            await optimistic_update_with_retry(
                table="portfolio",
                record_id="port-1",
                updates={"current_balance": 900.0},
                max_retries=1,
            )
