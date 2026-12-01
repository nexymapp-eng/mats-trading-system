"""Unit tests for shared.auth."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from starlette.requests import Request

if TYPE_CHECKING:
    from collections.abc import Iterator

from shared.auth import _failed_attempts, _hash_key, verify_api_key
from shared.config import AUTH_RATE_LIMIT_MAX_ATTEMPTS


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> Iterator[None]:
    """Clear in-memory auth-failure tracking between tests."""
    _failed_attempts.clear()
    yield
    _failed_attempts.clear()


def _flush_logs() -> None:
    """Drain the fire-and-forget DB write queue before asserting."""
    from shared.logger import _flush_log_queue

    _flush_log_queue()


def _make_request(
    method: str = "GET",
    path: str = "/api/test",
    api_key: str | None = None,
) -> Request:
    """Create a minimal Starlette request for auth tests."""
    headers: list[tuple[bytes, bytes]] = []
    if api_key is not None:
        headers.append((b"x-api-key", api_key.encode("utf-8")))

    scope = {
        "type": "http",
        "scheme": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "headers": headers,
        "server": ("localhost", 8000),
        "client": ("127.0.0.1", 12345),
    }
    return Request(scope)


def _build_db(key_rows: list[dict[str, object]]) -> tuple[MagicMock, MagicMock]:
    """Build a mock Supabase client with api_keys and api_access_log tables."""
    db = MagicMock()
    keys_table = MagicMock()
    log_table = MagicMock()

    keys_table.select.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(
        data=key_rows
    )
    log_table.insert.return_value.execute.return_value = MagicMock(
        data=[{"id": "log-1"}]
    )

    def table_side_effect(name: str) -> MagicMock:
        if name == "api_keys":
            return keys_table
        if name == "api_access_log":
            return log_table
        return MagicMock()

    db.table.side_effect = table_side_effect
    return db, log_table


def test_hash_key_matches_sha256() -> None:
    """Key hashing should be stable and use SHA-256."""
    key = "mats_test_key"
    assert _hash_key(key) == hashlib.sha256(key.encode("utf-8")).hexdigest()
    assert _hash_key(key) == _hash_key(key)
    assert _hash_key("other_key") != _hash_key(key)


@pytest.mark.asyncio
async def test_verify_api_key_accepts_bootstrap_key_and_logs_access() -> None:
    """Bootstrap env key should bypass DB lookup and log the access."""
    bootstrap_key = f"bootstrap-{uuid4().hex}"
    request = _make_request(api_key=bootstrap_key)
    db, log_table = _build_db([])

    with (
        patch("shared.auth.MATS_API_KEY", bootstrap_key),
        patch("shared.auth.get_supabase_client", return_value=db),
        patch("shared.logger.get_supabase_client", return_value=MagicMock()),
    ):
        result = await verify_api_key(request, api_key=bootstrap_key)
        # Drain the fire-and-forget write queue while the mocks are active
        _flush_logs()

    assert result == "bootstrap"
    log_table.insert.assert_called_once()


@pytest.mark.asyncio
async def test_verify_api_key_accepts_supabase_key() -> None:
    """Valid DB key should return the stored key id."""
    api_key = f"db-{uuid4().hex}"
    db, log_table = _build_db(
        [
            {
                "id": "key-abc-123",
                "is_active": True,
                "expires_at": None,
                "key_hash": _hash_key(api_key),
            }
        ]
    )

    with (
        patch("shared.auth.MATS_API_KEY", f"bootstrap-{uuid4().hex}"),
        patch("shared.auth.get_supabase_client", return_value=db),
        patch("shared.logger.get_supabase_client", return_value=MagicMock()),
    ):
        result = await verify_api_key(_make_request(api_key=api_key), api_key=api_key)
        # Drain the fire-and-forget write queue while the mocks are active
        _flush_logs()

    assert result == "key-abc-123"
    log_table.insert.assert_called_once()


@pytest.mark.asyncio
async def test_verify_api_key_rejects_expired_key() -> None:
    """Expired DB keys should be rejected with 401."""
    expired_key = f"expired-{uuid4().hex}"
    expired_at = (
        (datetime.now(UTC) - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    )
    db, _log_table = _build_db(
        [
            {
                "id": "expired-key",
                "is_active": True,
                "expires_at": expired_at,
                "key_hash": _hash_key(expired_key),
            }
        ]
    )

    with (
        patch("shared.auth.MATS_API_KEY", f"bootstrap-{uuid4().hex}"),
        patch("shared.auth.get_supabase_client", return_value=db),
        pytest.raises(HTTPException) as exc_info,
    ):
        await verify_api_key(_make_request(api_key=expired_key), api_key=expired_key)

    assert exc_info.value.status_code == 401
    assert "expired" in str(exc_info.value.detail).lower()


@pytest.mark.asyncio
async def test_verify_api_key_rejects_invalid_key_and_logs_failure() -> None:
    """Unknown keys should be rejected and still logged."""
    db, log_table = _build_db([])
    wrong_key = f"wrong-{uuid4().hex}"

    with (
        patch("shared.auth.MATS_API_KEY", f"bootstrap-{uuid4().hex}"),
        patch("shared.auth.get_supabase_client", return_value=db),
        patch("shared.logger.get_supabase_client", return_value=MagicMock()),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await verify_api_key(_make_request(api_key=wrong_key), api_key=wrong_key)
        # Drain the fire-and-forget write queue while the mocks are active
        _flush_logs()

    assert exc_info.value.status_code == 401
    log_table.insert.assert_called_once()


@pytest.mark.asyncio
async def test_verify_api_key_rate_limits_failed_attempts() -> None:
    """Too many failed attempts from one IP are served 429 (brute-force guard)."""
    db, _log_table = _build_db([])
    wrong_key = f"wrong-{uuid4().hex}"

    with (
        patch("shared.auth.MATS_API_KEY", f"bootstrap-{uuid4().hex}"),
        patch("shared.auth.get_supabase_client", return_value=db),
        patch("shared.logger.get_supabase_client", return_value=MagicMock()),
    ):
        for _ in range(AUTH_RATE_LIMIT_MAX_ATTEMPTS):
            with pytest.raises(HTTPException) as exc_info:
                await verify_api_key(
                    _make_request(api_key=wrong_key), api_key=wrong_key
                )
            assert exc_info.value.status_code == 401

        # Next attempt from the same IP is rate-limited
        with pytest.raises(HTTPException) as exc_info:
            await verify_api_key(_make_request(api_key=wrong_key), api_key=wrong_key)
        assert exc_info.value.status_code == 429

        # Drain the fire-and-forget write queue while the mocks are active
        _flush_logs()


@pytest.mark.asyncio
async def test_verify_api_key_requires_header() -> None:
    """Missing header should fail immediately with 401."""
    with (
        patch("shared.auth.MATS_API_KEY", f"bootstrap-{uuid4().hex}"),
        pytest.raises(HTTPException) as exc_info,
    ):
        await verify_api_key(_make_request(api_key=None), api_key=None)

    assert exc_info.value.status_code == 401
    assert "required" in str(exc_info.value.detail).lower()


@pytest.mark.asyncio
async def test_verify_api_key_returns_503_when_lookup_fails() -> None:
    """Unexpected Supabase failures should surface as 503."""
    db_key = f"db-{uuid4().hex}"
    with (
        patch("shared.auth.MATS_API_KEY", f"bootstrap-{uuid4().hex}"),
        patch(
            "shared.auth.get_supabase_client", side_effect=RuntimeError("db offline")
        ),
        pytest.raises(HTTPException) as exc_info,
    ):
        await verify_api_key(_make_request(api_key=db_key), api_key=db_key)

    assert exc_info.value.status_code == 503
