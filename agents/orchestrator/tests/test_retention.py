"""Unit tests for the unified data retention policy."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from agents.orchestrator import retention
from agents.orchestrator.retention import TABLE_POLICIES, run_data_retention_sync

OPEN_TRADE_ID = "11111111-1111-1111-1111-111111111111"
CLOSED_TRADE_ID = "22222222-2222-2222-2222-222222222222"


class _Query:
    """Minimal PostgREST query recorder used to assert filter chains."""

    def __init__(self, table: str, calls: list[dict], oldest: datetime | None):
        self.table_name = table
        self.calls = calls
        self.oldest = oldest
        self.record: dict = {"table": table, "op": None, "filters": []}

    def delete(self):
        self.record["op"] = "delete"
        return self

    def select(self, *_args, **kwargs):
        self.record["op"] = "select"
        self.record["count"] = kwargs.get("count")
        return self

    def eq(self, column, value):
        self.record["filters"].append(("eq", column, value))
        return self

    def neq(self, column, value):
        self.record["filters"].append(("neq", column, value))
        return self

    def lt(self, column, value):
        self.record["filters"].append(("lt", column, value))
        return self

    def gte(self, column, value):
        self.record["filters"].append(("gte", column, value))
        return self

    def in_(self, column, value):
        self.record["filters"].append(("in", column, value))
        return self

    def is_(self, column, value):
        self.record["filters"].append(("is", column, value))
        return self

    @property
    def not_(self):
        self.record["negated"] = True
        return _NotProxy(self)

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args):
        return self

    def range(self, *_args):
        return self

    def execute(self):
        if self.record["op"] == "delete":
            self.calls.append(self.record)
            return MagicMock(data=[{"id": "row"}])

        if (
            self.table_name == "trades"
            and ("eq", "status", "open") in self.record["filters"]
        ):
            return MagicMock(data=[{"id": OPEN_TRADE_ID}], count=1)

        self.calls.append(self.record)
        if self.oldest is not None:
            column = _time_column(self.table_name)
            return MagicMock(data=[{column: self.oldest.isoformat()}], count=5)
        return MagicMock(data=[], count=0)


class _NotProxy:
    """Implements the `.not_.in_()` / `.not_.is_()` PostgREST chain."""

    def __init__(self, query: _Query):
        self._query = query

    def in_(self, column, value):
        self._query.record["filters"].append(("not.in", column, value))
        return self._query

    def is_(self, column, value):
        self._query.record["filters"].append(("not.is", column, value))
        return self._query


def _time_column(table: str) -> str:
    for policy in TABLE_POLICIES:
        if policy.table == table:
            return policy.time_column
    return "closed_at"


def _client(oldest: datetime | None) -> tuple[MagicMock, list[dict]]:
    calls: list[dict] = []
    client = MagicMock()
    client.table.side_effect = lambda name: _Query(name, calls, oldest)
    return client, calls


def _run(client, **kwargs) -> dict[str, int]:
    with patch.object(retention, "get_supabase_client", return_value=client):
        return run_data_retention_sync(**kwargs)


@pytest.fixture(autouse=True)
def silence_logging():
    with (
        patch.object(retention, "db_log"),
        patch.object(retention, "system_alert") as alert,
    ):
        yield alert


def test_open_trades_are_never_deleted():
    """trades deletes must be scoped to closed/cancelled only."""
    client, calls = _client(datetime.now(UTC) - timedelta(days=40))

    _run(client)

    trade_deletes = [c for c in calls if c["table"] == "trades" and c["op"] == "delete"]
    assert trade_deletes, "expected trades cleanup to run"
    statuses = {
        value
        for call in trade_deletes
        for op, column, value in call["filters"]
        if op == "eq" and column == "status"
    }
    assert statuses == {"closed", "cancelled"}
    assert "open" not in statuses


def test_child_rows_of_open_trades_are_excluded():
    """Tables with a trade_id FK must exclude ids of open trades."""
    client, calls = _client(datetime.now(UTC) - timedelta(days=40))

    _run(client)

    child_deletes = [
        c for c in calls if c["table"] == "trade_partial_closes" and c["op"] == "delete"
    ]
    assert child_deletes, "expected child table cleanup to run"
    for call in child_deletes:
        negated = [f for f in call["filters"] if f[0] == "not.in"]
        assert negated, "open trade ids must be excluded"
        assert OPEN_TRADE_ID in negated[0][2]


def test_cutoff_uses_configured_retention_window():
    """Every delete must use a cutoff of RETENTION_DAYS ago."""
    client, calls = _client(datetime.now(UTC) - timedelta(days=40))
    expected_cutoff = datetime.now(UTC) - timedelta(days=retention.RETENTION_DAYS)

    _run(client)

    trade_deletes = [c for c in calls if c["table"] == "trades" and c["op"] == "delete"]
    cutoffs = [
        datetime.fromisoformat(value)
        for call in trade_deletes
        for op, column, value in call["filters"]
        if op == "lt" and column == "closed_at"
    ]
    assert cutoffs
    for cutoff in cutoffs:
        assert abs((cutoff - expected_cutoff).total_seconds()) < 60


def test_empty_table_is_skipped():
    """A table with no rows older than the cutoff performs no delete."""
    client, calls = _client(None)

    results = _run(client)

    news_deletes = [
        c for c in calls if c["table"] == "news_items" and c["op"] == "delete"
    ]
    assert news_deletes == []
    assert results["news_items"] == 0


def test_table_failure_does_not_block_others(silence_logging):
    """One failing table is reported as -1 while the rest still run."""
    calls: list[dict] = []
    oldest = datetime.now(UTC) - timedelta(days=40)

    def table_side_effect(name):
        if name == "app_logs":
            broken = MagicMock()
            broken.select.side_effect = RuntimeError("boom")
            broken.delete.side_effect = RuntimeError("boom")
            return broken
        return _Query(name, calls, oldest)

    client = MagicMock()
    client.table.side_effect = table_side_effect

    with patch.object(retention, "get_supabase_client", return_value=client):
        results = run_data_retention_sync()

    assert results["app_logs"] == -1
    assert results["news_items"] >= 0
    assert results["trades"] >= 0
    silence_logging.assert_called_once()


def test_dry_run_performs_no_deletes():
    """Dry-run mode counts rows without issuing any delete."""
    client, calls = _client(datetime.now(UTC) - timedelta(days=40))

    with patch.object(retention, "get_supabase_client", return_value=client):
        results = run_data_retention_sync(dry_run=True)

    assert all(call["op"] != "delete" for call in calls)
    assert "trades" in results


def test_abort_when_open_trades_cannot_be_resolved(silence_logging):
    """Retention must abort rather than risk deleting an open position."""
    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.range.return_value.execute.side_effect = RuntimeError(
        "network down"
    )

    with patch.object(retention, "get_supabase_client", return_value=client):
        results = run_data_retention_sync()

    assert results == {}
    silence_logging.assert_called_once()


def test_delete_window_switches_to_ids_when_exclusion_list_is_huge():
    """> _MAX_EXCLUSION_IDS open trades must not build a not_.in_ filter.

    A single PostgREST negated-IN filter would blow the URL limit, so the
    window delete falls back to id-based deletion (CODE_REVIEW_FINDINGS 7.7).
    """
    policy = next(p for p in TABLE_POLICIES if p.table == "trade_partial_closes")
    huge_open = {
        f"{i:08d}-0000-0000-0000-000000000000"
        for i in range(retention._MAX_EXCLUSION_IDS + 1)
    }
    calls: list[dict] = []
    client = MagicMock()
    client.table.side_effect = lambda name: _Query(
        name, calls, datetime.now(UTC) - timedelta(days=40)
    )

    with patch.object(retention, "_delete_window_by_ids", return_value=7) as by_ids:
        deleted = retention._delete_window(
            client, policy, None, datetime.now(UTC), huge_open
        )

    assert deleted == 7
    by_ids.assert_called_once()
    assert calls == [], "no not_.in_ filter may be built for a huge exclusion list"


def test_id_based_deletion_filters_open_trade_children():
    """_delete_window_by_ids deletes only rows not owned by open trades."""
    policy = next(p for p in TABLE_POLICIES if p.table == "trade_partial_closes")
    open_ids = {"11111111-1111-1111-1111-111111111111"}
    closed_child = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    open_child = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    orphan_child = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    rows = [
        {"id": closed_child, "trade_id": "22222222-2222-2222-2222-222222222222"},
        {"id": open_child, "trade_id": "11111111-1111-1111-1111-111111111111"},
        {"id": orphan_child, "trade_id": None},
    ]
    client = MagicMock()
    client.table.return_value.select.return_value.lt.return_value.execute.return_value = MagicMock(
        data=rows
    )

    deleted_ids: list[str] = []
    in_mock = client.table.return_value.delete.return_value.in_
    in_mock.return_value = MagicMock()
    in_mock.return_value.execute.return_value = MagicMock(data=[{"id": "row"}])

    def capture_in(column, value):
        deleted_ids.extend(re.findall(r'"([^"]+)"', value))
        return in_mock.return_value

    in_mock.side_effect = capture_in

    deleted = retention._delete_window_by_ids(
        client, policy, None, datetime.now(UTC), open_ids
    )

    assert deleted == 1  # one delete call (both eligible ids land in one chunk)
    assert closed_child in deleted_ids
    assert orphan_child in deleted_ids
    assert open_child not in deleted_ids, "child of an open trade must never be deleted"


# ---------------------------------------------------------------------------
# SESSION 11 — SM12: retention blind spots
# ---------------------------------------------------------------------------


def test_cancelled_trades_are_aged_by_opened_at_not_closed_at():
    """SM12: cancelled trades keep closed_at NULL — must use an opened_at window.

    A ``lt('closed_at', cutoff)`` filter can never match a NULL closed_at, so
    cancelled trades previously accumulated forever.
    """
    client, calls = _client(datetime.now(UTC) - timedelta(days=40))

    _run(client)

    cancelled_deletes = [
        c
        for c in calls
        if c["table"] == "trades"
        and c["op"] == "delete"
        and ("eq", "status", "cancelled") in c["filters"]
    ]
    assert cancelled_deletes, "expected a dedicated cancelled-trades cleanup"
    columns = {column for call in cancelled_deletes for _, column, _ in call["filters"]}
    assert "opened_at" in columns, "cancelled trades must be aged by opened_at"
    assert "closed_at" not in columns, (
        "closed_at can never match NULL — such a filter is dead code"
    )

    cutoffs = [
        datetime.fromisoformat(value)
        for call in cancelled_deletes
        for op, column, value in call["filters"]
        if op == "lt" and column == "opened_at"
    ]
    expected = datetime.now(UTC) - timedelta(
        days=retention.CANCELLED_TRADES_RETENTION_DAYS
    )
    assert cutoffs
    for cutoff in cutoffs:
        assert abs((cutoff - expected).total_seconds()) < 60


def test_closed_trades_cleanup_does_not_touch_cancelled():
    """The closed-trades delete must be scoped to status='closed' only."""
    client, calls = _client(datetime.now(UTC) - timedelta(days=40))

    _run(client)

    closed_deletes = [
        c
        for c in calls
        if c["table"] == "trades"
        and c["op"] == "delete"
        and ("eq", "status", "closed") in c["filters"]
    ]
    assert closed_deletes, "expected a closed-trades cleanup"


def test_security_audit_log_uses_dedicated_retention_floor():
    """SM12: security_audit_log must NOT follow the shared 7-day window.

    It is RLS policy-change compliance evidence — its minimum retention is
    SECURITY_AUDIT_RETENTION_DAYS (default 90 days).
    """
    assert all(p.table != "security_audit_log" for p in TABLE_POLICIES), (
        "security_audit_log must be excluded from the generic retention policies"
    )

    client, calls = _client(datetime.now(UTC) - timedelta(days=40))

    _run(client)

    audit_deletes = [
        c for c in calls if c["table"] == "security_audit_log" and c["op"] == "delete"
    ]
    assert len(audit_deletes) == 1, "exactly one dedicated audit cleanup is expected"
    (call,) = audit_deletes
    cutoffs = [
        datetime.fromisoformat(value)
        for op, column, value in call["filters"]
        if op == "lt" and column == "created_at"
    ]
    assert cutoffs
    expected = datetime.now(UTC) - timedelta(
        days=retention.SECURITY_AUDIT_RETENTION_DAYS
    )
    for cutoff in cutoffs:
        assert abs((cutoff - expected).total_seconds()) < 60, (
            "security_audit_log must use its own 90-day floor, not RETENTION_DAYS"
        )
