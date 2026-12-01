"""Tests for shared.funding_rate_fetcher."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from shared.funding_rate_fetcher import get_funding_rate
from shared.risk_constants import FUNDING_RATE_EXTREME_THRESHOLD


def _mock_response(payload: dict[str, object]) -> MagicMock:
    """Return a urlopen-style response object."""
    response = MagicMock()
    response.read.return_value = json.dumps(payload).encode("utf-8")
    response.__enter__.return_value = response
    response.__exit__.return_value = None
    return response


def test_get_funding_rate_returns_fresh_cached_value() -> None:
    """Fresh cache entries should bypass the network call."""
    fetched_at = datetime.now(UTC).isoformat()
    cached_row = {
        "symbol": "BTCUSDT",
        "funding_rate": "0.0001",
        "annualized_rate": "10.95",
        "next_funding_time": "2026-05-14T21:00:00+00:00",
        "fetched_at": fetched_at,
    }

    client = MagicMock()
    table = MagicMock()
    table.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[cached_row]
    )
    client.table.return_value = table

    with (
        patch("shared.funding_rate_fetcher.get_supabase_client", return_value=client),
        patch("shared.funding_rate_fetcher.safe_urlopen") as mock_urlopen,
    ):
        result = get_funding_rate("btcusdt")

    assert result["cached"] is True
    assert result["funding_rate"] == 0.0001
    assert result["assessment"] == "normal"
    mock_urlopen.assert_not_called()


def test_get_funding_rate_fetches_and_caches_when_cache_is_stale() -> None:
    """Stale cache entries should trigger a fresh Binance request and upsert."""
    stale_row = {
        "symbol": "ETHUSDT",
        "funding_rate": "0.0001",
        "annualized_rate": "10.95",
        "next_funding_time": None,
        "fetched_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
    }
    payload = {
        "lastFundingRate": "0.0015",
        "nextFundingTime": 1770000000000,
    }

    client = MagicMock()
    table = MagicMock()
    table.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[stale_row]
    )
    table.upsert.return_value.execute.return_value = MagicMock(
        data=[{"symbol": "ETHUSDT"}]
    )
    client.table.return_value = table

    with (
        patch("shared.funding_rate_fetcher.get_supabase_client", return_value=client),
        patch(
            "shared.funding_rate_fetcher.safe_urlopen",
            return_value=_mock_response(payload),
        ),
    ):
        result = get_funding_rate("ethusdt")

    assert result["cached"] is False
    assert result["funding_rate"] == 0.0015
    assert result["assessment"] == "high"
    table.upsert.assert_called_once()


def test_get_funding_rate_classifies_extreme_values() -> None:
    """Extreme funding rates should be classified correctly."""
    client = MagicMock()
    table = MagicMock()
    table.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[]
    )
    client.table.return_value = table
    payload = {
        "lastFundingRate": str(float(FUNDING_RATE_EXTREME_THRESHOLD) + 0.001),
        "nextFundingTime": 1770000000000,
    }

    with (
        patch("shared.funding_rate_fetcher.get_supabase_client", return_value=client),
        patch(
            "shared.funding_rate_fetcher.safe_urlopen",
            return_value=_mock_response(payload),
        ),
    ):
        result = get_funding_rate("solusdt")

    assert result["assessment"] == "extreme"
    assert result["cached"] is False


def test_get_funding_rate_returns_error_payload_on_network_failure() -> None:
    """Network failures should return a safe error payload."""
    client = MagicMock()
    table = MagicMock()
    table.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[]
    )
    client.table.return_value = table

    with (
        patch("shared.funding_rate_fetcher.get_supabase_client", return_value=client),
        patch(
            "shared.funding_rate_fetcher.safe_urlopen",
            side_effect=OSError("network down"),
        ),
    ):
        result = get_funding_rate("adausdt")

    assert result["cached"] is False
    assert result["funding_rate"] == 0.0
    assert "network down" in result["error"]
