"""Shared test fixtures for Monitoring Agent tests."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator


# ---------------------------------------------------------------------------
# Mock Supabase client
# ---------------------------------------------------------------------------
class MockSupabaseTable:
    """Mock Supabase table for testing without real database."""

    def __init__(self, table_name: str = "", data: list[dict[str, Any]] | None = None):
        self.table_name = table_name
        self._data = data or []
        self._stored: list[dict[str, Any]] = []

    def select(self, *args: Any, **kwargs: Any) -> MockSupabaseTable:
        return self

    def insert(self, row: dict[str, Any] | list[dict[str, Any]]) -> MockSupabaseTable:
        if isinstance(row, list):
            for r in row:
                r["id"] = "mock-uuid"
                self._stored.append(r)
        else:
            row["id"] = "mock-uuid"
            self._stored.append(row)
        self._data.extend(self._stored)
        return self

    def upsert(self, row: dict[str, Any], **kwargs: Any) -> MockSupabaseTable:
        self._stored.append(row)
        return self

    def update(self, row: dict[str, Any]) -> MockSupabaseTable:
        self._stored.append(row)
        return self

    def eq(self, col: str, val: Any) -> MockSupabaseTable:
        return self

    def gte(self, col: str, val: Any) -> MockSupabaseTable:
        return self

    def order(self, col: str, **kwargs: Any) -> MockSupabaseTable:
        return self

    def limit(self, n: int) -> MockSupabaseTable:
        return self

    def execute(self) -> MagicMock:
        result = MagicMock()
        result.data = self._data if self._data else []
        return result


class MockSupabaseClient:
    """Mock Supabase client for testing."""

    def __init__(self):
        self._tables: dict[str, MockSupabaseTable] = {}

    def table(self, name: str) -> MockSupabaseTable:
        if name not in self._tables:
            self._tables[name] = MockSupabaseTable(name)
        return self._tables[name]


@pytest.fixture
def mock_supabase() -> MockSupabaseClient:
    """Provide a mock Supabase client."""
    return MockSupabaseClient()


@pytest.fixture
def mock_supabase_patch(
    mock_supabase: MockSupabaseClient,
) -> Iterator[MockSupabaseClient]:
    """Patch get_supabase_client to return mock."""
    with patch(
        "shared.supabase_client.get_supabase_client", return_value=mock_supabase
    ):
        yield mock_supabase


# ---------------------------------------------------------------------------
# Sample health check responses
# ---------------------------------------------------------------------------
@pytest.fixture
def sample_running_result() -> dict[str, Any]:
    """Sample health check result for a running agent."""
    return {
        "agent_name": "shariah_compliance",
        "agent_port": 8001,
        "status": "running",
        "response_time_ms": 45,
        "error_message": None,
        "timestamp": datetime.now(tz=UTC).isoformat(),
    }


@pytest.fixture
def sample_degraded_result() -> dict[str, Any]:
    """Sample health check result for a degraded agent."""
    return {
        "agent_name": "news_sentiment",
        "agent_port": 8003,
        "status": "degraded",
        "response_time_ms": 7200,
        "error_message": None,
        "timestamp": datetime.now(tz=UTC).isoformat(),
    }


@pytest.fixture
def sample_stopped_result() -> dict[str, Any]:
    """Sample health check result for a stopped agent."""
    return {
        "agent_name": "technical_analysis",
        "agent_port": 8002,
        "status": "stopped",
        "response_time_ms": None,
        "error_message": "Connection refused",
        "timestamp": datetime.now(tz=UTC).isoformat(),
    }


# ---------------------------------------------------------------------------
# Sample transition dicts
# ---------------------------------------------------------------------------
@pytest.fixture
def running_to_stopped_transition() -> dict[str, Any]:
    """Sample running→stopped transition."""
    return {
        "agent_name": "shariah_compliance",
        "agent_port": 8001,
        "previous_status": "running",
        "new_status": "stopped",
        "error_message": "Connection refused on port 8001",
    }


@pytest.fixture
def stopped_to_running_transition() -> dict[str, Any]:
    """Sample stopped→running transition (recovery)."""
    return {
        "agent_name": "technical_analysis",
        "agent_port": 8002,
        "previous_status": "stopped",
        "new_status": "running",
        "error_message": None,
    }


@pytest.fixture
def running_to_degraded_transition() -> dict[str, Any]:
    """Sample running→degraded transition."""
    return {
        "agent_name": "news_sentiment",
        "agent_port": 8003,
        "previous_status": "running",
        "new_status": "degraded",
        "error_message": None,
    }


# ---------------------------------------------------------------------------
# Sample trade data for metrics tests
# ---------------------------------------------------------------------------
@pytest.fixture
def sample_closed_trades() -> list[dict[str, Any]]:
    """Sample closed trades for metrics calculation."""
    base_time = datetime(2026, 4, 14, 0, 0, 0, tzinfo=UTC)
    return [
        {
            "id": "trade-1",
            "status": "closed",
            "pnl": Decimal("500"),
            "opened_at": base_time.isoformat(),
            "closed_at": (
                base_time + __import__("datetime").timedelta(hours=2)
            ).isoformat(),
        },
        {
            "id": "trade-2",
            "status": "closed",
            "pnl": Decimal("-200"),
            "opened_at": base_time.isoformat(),
            "closed_at": (
                base_time + __import__("datetime").timedelta(hours=3)
            ).isoformat(),
        },
        {
            "id": "trade-3",
            "status": "closed",
            "pnl": Decimal("300"),
            "opened_at": base_time.isoformat(),
            "closed_at": (
                base_time + __import__("datetime").timedelta(hours=1)
            ).isoformat(),
        },
    ]
