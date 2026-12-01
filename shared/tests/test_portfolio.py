from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from shared.portfolio import get_active_portfolio


def test_get_active_portfolio_filters_is_active() -> None:
    """get_active_portfolio queries portfolio table filtered by is_active=True (defect S2)."""
    client = MagicMock()
    execute_result = MagicMock()
    execute_result.data = [{"id": "active-id"}]
    client.table.return_value.select.return_value.eq.return_value.execute.return_value = execute_result

    result = get_active_portfolio(client, "id")

    client.table.assert_called_once_with("portfolio")
    client.table.return_value.select.assert_called_once_with("id")
    client.table.return_value.select.return_value.eq.assert_called_once_with(
        "is_active", True
    )
    assert result == {"id": "active-id"}


def test_get_active_portfolio_returns_none_when_missing() -> None:
    """Returns None when no active portfolio row exists (0 rows) (defect S2)."""
    client = MagicMock()
    execute_result = MagicMock()
    execute_result.data = []
    client.table.return_value.select.return_value.eq.return_value.execute.return_value = execute_result

    assert get_active_portfolio(client, "id") is None


def test_get_active_portfolio_raises_when_multiple_active() -> None:
    """Raises RuntimeError when multiple active portfolios exist — data integrity violation (defect S2)."""
    client = MagicMock()
    execute_result = MagicMock()
    execute_result.data = [{"id": "a1"}, {"id": "a2"}]
    client.table.return_value.select.return_value.eq.return_value.execute.return_value = execute_result

    with pytest.raises(RuntimeError, match="Data integrity violation"):
        get_active_portfolio(client, "id")


def test_get_active_portfolio_propagates_read_failure() -> None:
    """A failed portfolio read must NOT be swallowed — callers fail closed (defect S2).

    Swallowing it previously produced balance=0 -> heat=0 -> "cool" -> trade
    approval during a database outage (fail-open).
    """
    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.execute.side_effect = Exception(
        "connection refused"
    )

    with pytest.raises(Exception, match="connection refused"):
        get_active_portfolio(client, "id")
