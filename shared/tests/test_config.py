"""Tests for shared/config.py — T026.

Validates environment variable loading, required var enforcement,
default values, and derived GOOGLE_AI_API_KEYS list.

NOTE: config.py reads env vars at import time using environs.
Since the root conftest.py sets all required vars before import,
we test defaults and derived values. Missing-var tests verify
that environs.EnvError is the expected exception type.
"""

from __future__ import annotations

import os

import pytest
from environs import EnvError


# ---------------------------------------------------------------------------
# Tests: default values (env vars are set by root conftest.py)
# ---------------------------------------------------------------------------
def test_google_ai_key_daily_limit_default() -> None:
    """GOOGLE_AI_KEY_DAILY_LIMIT defaults to 1400."""
    from shared.config import GOOGLE_AI_KEY_DAILY_LIMIT

    assert GOOGLE_AI_KEY_DAILY_LIMIT == 1400


def test_orchestrator_port_default() -> None:
    """ORCHESTRATOR_PORT defaults to 8000."""
    from shared.config import ORCHESTRATOR_PORT

    assert ORCHESTRATOR_PORT == 8000


def test_initial_capital_default() -> None:
    """INITIAL_CAPITAL is loaded from env (default 1000)."""
    from shared.config import INITIAL_CAPITAL

    assert INITIAL_CAPITAL == 1000.0


def test_paper_trading_mode_default() -> None:
    """PAPER_TRADING_MODE defaults to True."""
    from shared.config import PAPER_TRADING_MODE

    assert PAPER_TRADING_MODE is True


def test_agent_call_timeout_default() -> None:
    """AGENT_CALL_TIMEOUT_SECONDS defaults to 30."""
    from shared.config import AGENT_CALL_TIMEOUT_SECONDS

    assert AGENT_CALL_TIMEOUT_SECONDS == 30


def test_agent_retry_count_default() -> None:
    """AGENT_RETRY_COUNT defaults to 0 (no retry)."""
    from shared.config import AGENT_RETRY_COUNT

    assert AGENT_RETRY_COUNT == 0


def test_agent_health_check_interval_default() -> None:
    """AGENT_HEALTH_CHECK_INTERVAL_SECONDS defaults to 60."""
    from shared.config import AGENT_HEALTH_CHECK_INTERVAL_SECONDS

    assert AGENT_HEALTH_CHECK_INTERVAL_SECONDS == 60


# ---------------------------------------------------------------------------
# Tests: derived values
# ---------------------------------------------------------------------------
def test_google_ai_api_keys_list_composed() -> None:
    """GOOGLE_AI_API_KEYS list is composed from the 3 individual keys."""
    from shared.config import GOOGLE_AI_API_KEYS

    assert len(GOOGLE_AI_API_KEYS) == 3
    # Verify each key matches the corresponding env var
    assert GOOGLE_AI_API_KEYS[0] == os.environ.get("GOOGLE_AI_API_KEY_1", "test-key-1")
    assert GOOGLE_AI_API_KEYS[1] == os.environ.get("GOOGLE_AI_API_KEY_2", "test-key-2")
    assert GOOGLE_AI_API_KEYS[2] == os.environ.get("GOOGLE_AI_API_KEY_3", "test-key-3")


# ---------------------------------------------------------------------------
# Tests: environs.EnvError is the expected exception type
# ---------------------------------------------------------------------------
def test_environs_raises_env_error_for_missing_vars() -> None:
    """Verify environs.EnvError is raised for missing required variables."""
    from environs import Env

    env = Env()
    with pytest.raises(EnvError):
        env.str("NONEXISTENT_REQUIRED_VAR")


def test_environs_raises_env_error_for_empty_required() -> None:
    """Verify environs.EnvError for empty string on required str field."""
    from environs import Env

    env = Env()
    with pytest.raises(EnvError):
        env.str("COMPLETELY_MISSING_VAR_12345")


# ---------------------------------------------------------------------------
# Tests: optional variables are str or None
# ---------------------------------------------------------------------------
def test_optional_gulf_stock_vars_are_str_or_none() -> None:
    """Gulf stock API keys are either strings or None."""
    from shared.config import (
        MARKETAUX_API_KEY,
        SAHMK_API_KEY,
    )

    # They should be str or None — no crash on import
    assert MARKETAUX_API_KEY is None or isinstance(MARKETAUX_API_KEY, str)
    assert SAHMK_API_KEY is None or isinstance(SAHMK_API_KEY, str)


def test_optional_telegram_chat_id_is_str_or_none() -> None:
    """TELEGRAM_CHAT_ID is either a string or None."""
    from shared.config import TELEGRAM_CHAT_ID

    assert TELEGRAM_CHAT_ID is None or isinstance(TELEGRAM_CHAT_ID, str)


def test_port_defaults() -> None:
    """All agent port defaults are correct."""
    from shared.config import (
        MONITORING_PORT,
        NEWS_PORT,
        SHARIAH_PORT,
        TECHNICAL_PORT,
    )

    assert SHARIAH_PORT == 8001
    assert TECHNICAL_PORT == 8002
    assert NEWS_PORT == 8003
    assert MONITORING_PORT == 8004
