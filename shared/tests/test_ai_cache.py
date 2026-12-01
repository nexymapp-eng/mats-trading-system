"""Tests for shared/ai_cache.py — T032.

Validates cache hit/miss, TTL enforcement, UPSERT behavior,
and graceful degradation when Supabase is unreachable.
"""

# pyright: reportUnknownVariableType=false
from __future__ import annotations

from unittest.mock import MagicMock, patch


# ---------------------------------------------------------------------------
# Tests: get_cached_response
# ---------------------------------------------------------------------------
def test_cache_hit_returns_data() -> None:
    """get_cached_response returns cached data when found and not expired."""
    mock_result = MagicMock()
    mock_result.data = [{"response_json": {"answer": "bullish"}}]

    mock_table = MagicMock()
    mock_table.select.return_value.eq.return_value.gt.return_value.execute.return_value = mock_result

    mock_client = MagicMock()
    mock_client.table.return_value = mock_table

    with patch("shared.ai_cache.get_supabase_client", return_value=mock_client):
        from shared.ai_cache import get_cached_response

        result = get_cached_response("tech:BTCUSDT:4h")
        assert result == {"answer": "bullish"}


def test_cache_miss_returns_none() -> None:
    """get_cached_response returns None when key not found."""
    mock_result = MagicMock()
    mock_result.data = []

    mock_table = MagicMock()
    mock_table.select.return_value.eq.return_value.gt.return_value.execute.return_value = mock_result

    mock_client = MagicMock()
    mock_client.table.return_value = mock_table

    with patch("shared.ai_cache.get_supabase_client", return_value=mock_client):
        from shared.ai_cache import get_cached_response

        result = get_cached_response("nonexistent:key:1h")
        assert result is None


def test_expired_entry_returns_none() -> None:
    """get_cached_response returns None when entry has expired (TTL)."""
    mock_result = MagicMock()
    mock_result.data = []

    mock_table = MagicMock()
    mock_table.select.return_value.eq.return_value.gt.return_value.execute.return_value = mock_result

    mock_client = MagicMock()
    mock_client.table.return_value = mock_table

    with patch("shared.ai_cache.get_supabase_client", return_value=mock_client):
        from shared.ai_cache import get_cached_response

        result = get_cached_response("tech:BTCUSDT:4h")
        assert result is None


def test_graceful_degradation_on_supabase_error() -> None:
    """get_cached_response returns None when Supabase is unreachable."""
    with patch(
        "shared.ai_cache.get_supabase_client",
        side_effect=Exception("Connection refused"),
    ):
        from shared.ai_cache import get_cached_response

        result = get_cached_response("tech:BTCUSDT:4h")
        assert result is None


# ---------------------------------------------------------------------------
# Tests: cache_response
# ---------------------------------------------------------------------------
def test_cache_response_stores_data() -> None:
    """cache_response stores data via Supabase upsert."""
    mock_client = MagicMock()

    with patch("shared.ai_cache.get_supabase_client", return_value=mock_client):
        from shared.ai_cache import cache_response

        cache_response("tech:BTCUSDT:4h", {"answer": "bullish"}, ttl_hours=1)

        # Verify table("ai_response_cache").upsert was called
        mock_client.table.assert_called_with("ai_response_cache")
        mock_client.table.return_value.upsert.assert_called_once()


def test_cache_response_upsert_on_duplicate() -> None:
    """cache_response uses UPSERT on duplicate keys — no error."""
    mock_client = MagicMock()

    with patch("shared.ai_cache.get_supabase_client", return_value=mock_client):
        from shared.ai_cache import cache_response

        # First call
        cache_response("tech:BTCUSDT:4h", {"answer": "bearish"}, ttl_hours=1)

        # Second call with same key — should use upsert
        cache_response("tech:BTCUSDT:4h", {"answer": "neutral"}, ttl_hours=1)

        # upsert should have been called twice
        assert mock_client.table.return_value.upsert.call_count == 2


def test_cache_response_graceful_degradation() -> None:
    """cache_response does not crash when Supabase is unreachable."""
    with patch(
        "shared.ai_cache.get_supabase_client",
        side_effect=Exception("Connection refused"),
    ):
        from shared.ai_cache import cache_response

        # Should not raise — graceful degradation
        cache_response("tech:BTCUSDT:4h", {"answer": "bullish"})
