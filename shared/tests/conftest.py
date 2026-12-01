# pyright: reportInvalidTypeForm=false
# pyright: reportReturnType=false
# pyright: reportUnusedFunction=false
"""Shared test fixtures for MATS unit tests.

Provides mock environment variables, mock Supabase client,
and mock genai client for all test modules.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Valid environment variables for testing
# ---------------------------------------------------------------------------
TEST_ENV_VARS = {
    "GOOGLE_AI_API_KEY_1": "test-key-1",
    "GOOGLE_AI_API_KEY_2": "test-key-2",
    "GOOGLE_AI_API_KEY_3": "test-key-3",
    "TELEGRAM_BOT_TOKEN": "test-telegram-token",
}

SUPABASE_TEST_ENV_VARS = {
    "SUPABASE_URL": "https://test-project.supabase.co",
    "SUPABASE_SERVICE_KEY": "test-service-key-00000000000000000000000000000000",
    "SUPABASE_ANON_KEY": "test-anon-key-00000000000000000000000000000000",
}


@pytest.fixture(autouse=True)
def _isolate_env(
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    """Set required env vars for every test and restore after."""
    for key, value in TEST_ENV_VARS.items():
        monkeypatch.setenv(key, value)

    if request.node.get_closest_marker("integration") is None:
        for key, value in SUPABASE_TEST_ENV_VARS.items():
            monkeypatch.setenv(key, value)


@pytest.fixture()
def mock_supabase_client() -> MagicMock:
    """Patch shared.supabase_client.get_supabase_client to return a mock."""
    mock_client = MagicMock()
    with patch("shared.supabase_client.get_supabase_client", return_value=mock_client):
        yield mock_client


@pytest.fixture()
def mock_supabase_table() -> MagicMock:
    """Return a mock for a Supabase table builder chain.

    Usage: mock_client.table("xxx").select(...).eq(...).execute()
    """
    mock_table = MagicMock()
    mock_table.select.return_value = mock_table
    mock_table.insert.return_value = mock_table
    mock_table.update.return_value = mock_table
    mock_table.eq.return_value = mock_table
    mock_table.gt.return_value = mock_table
    mock_table.upsert.return_value = mock_table
    return mock_table


@pytest.fixture()
def mock_genai() -> MagicMock:
    """Patch google.genai.Client to return a mock."""
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.text = "Generated response text"
    mock_client.models.generate_content.return_value = mock_response

    with patch("google.genai.Client", return_value=mock_client):
        yield mock_client
