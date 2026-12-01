"""Tests for shared/supabase_client.py — T028.

Validates singleton pattern, ConnectionError on invalid credentials,
and that two imports return the same client instance.
"""

# pyright: reportPrivateUsage=false
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


def test_singleton_returns_same_instance() -> None:
    """Two calls to get_supabase_client() return the same object."""
    # Reset module-level singleton
    import shared.supabase_client

    shared.supabase_client._client = None

    mock_client = MagicMock()
    with patch("shared.supabase_client.create_client", return_value=mock_client):
        from shared.supabase_client import get_supabase_client

        client1 = get_supabase_client()
        client2 = get_supabase_client()
        assert client1 is client2

    # Cleanup
    shared.supabase_client._client = None


def test_connection_error_on_invalid_credentials() -> None:
    """ConnectionError raised when create_client fails."""
    import shared.supabase_client

    shared.supabase_client._client = None

    with patch(
        "shared.supabase_client.create_client",
        side_effect=Exception("Invalid API key"),
    ):
        from shared.supabase_client import get_supabase_client

        with pytest.raises(ConnectionError, match="Failed to connect to Supabase"):
            get_supabase_client()

    # Cleanup — ensure _client is None after failed attempt
    shared.supabase_client._client = None


def test_client_initialized_once() -> None:
    """create_client is called only once even with multiple get calls."""
    import shared.supabase_client

    shared.supabase_client._client = None

    mock_client = MagicMock()
    with patch(
        "shared.supabase_client.create_client", return_value=mock_client
    ) as mock_create:
        from shared.supabase_client import get_supabase_client

        get_supabase_client()
        get_supabase_client()
        get_supabase_client()

        # create_client should only be called once
        assert mock_create.call_count == 1

    # Cleanup
    shared.supabase_client._client = None
