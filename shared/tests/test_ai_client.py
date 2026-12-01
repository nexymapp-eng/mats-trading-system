"""Tests for shared/ai_client.py — T030.

Validates key selection (lowest usage), rotation at daily limit,
midnight UTC reset, AllKeysExhaustedError, and GeminiTimeoutError.
"""

# pyright: reportPrivateUsage=false
from __future__ import annotations

from datetime import UTC, date, datetime
from unittest.mock import MagicMock, patch

import pytest

from shared.ai_client import (
    AllKeysExhaustedError,
    GeminiClient,
    GeminiRateLimitError,
    GeminiTimeoutError,
)


@pytest.fixture()
def client() -> GeminiClient:
    """Create a fresh GeminiClient for each test."""
    return GeminiClient()


# ---------------------------------------------------------------------------
# Tests: key selection
# ---------------------------------------------------------------------------
def test_select_key_returns_lowest_usage(client: GeminiClient) -> None:
    """_select_key returns the key with the lowest current usage."""
    # All keys start at 0 — first key should be selected
    key = client._select_key()
    assert key is not None
    assert key in client._key_usage


def test_select_key_rotates_to_lower_usage(client: GeminiClient) -> None:
    """When one key has higher usage, select the one with lower."""
    keys = list(client._key_usage.keys())
    # Burn through key 0 to near limit
    client._key_usage[keys[0]] = 1399
    client._key_usage[keys[1]] = 100
    client._key_usage[keys[2]] = 50

    key = client._select_key()
    assert key == keys[2]  # Lowest usage


# ---------------------------------------------------------------------------
# Tests: AllKeysExhaustedError
# ---------------------------------------------------------------------------
def test_all_keys_exhausted_raises_error(client: GeminiClient) -> None:
    """AllKeysExhaustedError raised when all keys exceed daily limit."""
    for key in client._key_usage:
        client._key_usage[key] = 1400

    with pytest.raises(AllKeysExhaustedError, match="daily limit"):
        client._select_key()


# ---------------------------------------------------------------------------
# Tests: daily counter reset
# ---------------------------------------------------------------------------
def test_maybe_reset_counters_resets_at_midnight(client: GeminiClient) -> None:
    """_maybe_reset_counters resets usage when a new day starts."""
    # Set all keys to high usage
    for key in client._key_usage:
        client._key_usage[key] = 999

    # Simulate a new day
    client._last_reset_date = date(2025, 1, 1)
    client._maybe_reset_counters()

    # All counters should be reset to 0
    for usage in client._key_usage.values():
        assert usage == 0


def test_maybe_reset_counters_no_reset_same_day(client: GeminiClient) -> None:
    """_maybe_reset_counters does NOT reset on same day."""
    for key in client._key_usage:
        client._key_usage[key] = 500

    # Same day — no reset
    client._last_reset_date = datetime.now(tz=UTC).date()
    client._maybe_reset_counters()

    # Usage should remain
    for usage in client._key_usage.values():
        assert usage == 500


# ---------------------------------------------------------------------------
# Tests: generate_content
# ---------------------------------------------------------------------------
def test_generate_content_increments_usage(client: GeminiClient) -> None:
    """generate_content increments usage counter for the selected key."""
    mock_response = MagicMock()
    mock_response.text = "Test response"

    with patch("google.genai.Client") as mock_client_cls:
        mock_instance = mock_client_cls.return_value
        mock_instance.models.generate_content.return_value = mock_response

        initial_usages = dict(client._key_usage)
        client.generate_content("test prompt")

        # One key should have incremented by 1
        total_increment = sum(
            client._key_usage[k] - initial_usages[k] for k in client._key_usage
        )
        assert total_increment == 1


def test_generate_content_timeout_raises_error(client: GeminiClient) -> None:
    """GeminiTimeoutError raised when API call exceeds timeout."""

    def slow_call(*args: object, **kwargs: object) -> MagicMock:
        import time

        time.sleep(0.05)
        return MagicMock(text="should not see this")

    with (
        patch("shared.ai_client.GEMMA_TIMEOUT_SECONDS", 0.01),
        patch("google.genai.Client") as mock_client_cls,
    ):
        mock_instance = mock_client_cls.return_value
        mock_instance.models.generate_content.side_effect = slow_call

        with pytest.raises(GeminiTimeoutError):
            client.generate_content("test prompt")


def test_generate_content_timeout_does_not_increment_usage(
    client: GeminiClient,
) -> None:
    """Timed-out requests should not consume a key usage slot."""

    def slow_call(*args: object, **kwargs: object) -> MagicMock:
        import time

        time.sleep(0.05)
        return MagicMock(text="should not see this")

    initial_usages = dict(client._key_usage)

    with (
        patch("shared.ai_client.GEMMA_TIMEOUT_SECONDS", 0.01),
        patch("google.genai.Client") as mock_client_cls,
    ):
        mock_instance = mock_client_cls.return_value
        mock_instance.models.generate_content.side_effect = slow_call

        with pytest.raises(GeminiTimeoutError):
            client.generate_content("test prompt")

    assert client._key_usage == initial_usages


def test_generate_content_raises_rate_limit_when_all_keys_429(
    client: GeminiClient,
) -> None:
    """HTTP 429 on every key should surface as a rate-limit error."""
    with patch("google.genai.Client") as mock_client_cls:
        mock_instance = mock_client_cls.return_value
        mock_instance.models.generate_content.side_effect = Exception(
            "429 RESOURCE_EXHAUSTED"
        )

        with pytest.raises(GeminiRateLimitError):
            client.generate_content("test prompt")
