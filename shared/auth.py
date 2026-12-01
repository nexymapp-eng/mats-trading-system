"""API Key Authentication for MATS Orchestrator (FR-031).

Provides a FastAPI dependency that validates the X-API-Key header
against the Supabase api_keys table. Logs every access attempt
to the api_access_log table.

Constitution Principle III: Log Everything — all auth attempts are logged.
Constitution Principle IV: Fail Safe — invalid keys return 401 immediately.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Request, Security
from fastapi.security import APIKeyHeader

from shared.config import (
    AUTH_KEY_PEPPER,
    AUTH_RATE_LIMIT_MAX_ATTEMPTS,
    AUTH_RATE_LIMIT_WINDOW_SECONDS,
    MATS_API_KEY,
)
from shared.db_typing import rows_of
from shared.logger import log as db_log
from shared.logger import submit_db_write
from shared.supabase_client import get_supabase_client

# ---------------------------------------------------------------------------
# In-memory rate limiting for failed auth attempts (brute-force guard)
# ---------------------------------------------------------------------------
# Tracks timestamps of failed attempts per client IP within a sliding window.
# Once a client exceeds AUTH_RATE_LIMIT_MAX_ATTEMPTS inside the window, it is
# served 429 until old attempts age out. Process-local only — sufficient to
# slow scripted probing without a shared store.
_failed_attempts: dict[str, deque[float]] = defaultdict(deque)


def _check_rate_limit(client_ip: str) -> None:
    """Raise 429 if the client has exceeded the failure window."""
    now = time.monotonic()
    attempts = _failed_attempts[client_ip]
    while attempts and now - attempts[0] > AUTH_RATE_LIMIT_WINDOW_SECONDS:
        attempts.popleft()
    if len(attempts) >= AUTH_RATE_LIMIT_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=429,
            detail="Too many failed authentication attempts — try again later",
        )


def _record_failure(client_ip: str) -> None:
    """Record a failed authentication attempt for rate limiting."""
    _failed_attempts[client_ip].append(time.monotonic())


# ---------------------------------------------------------------------------
# API Key header extraction
# ---------------------------------------------------------------------------

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def _hash_key(key: str) -> str:
    """Hash an API key for secure storage and comparison.

    Uses HMAC-SHA256 keyed with ``AUTH_KEY_PEPPER`` when a pepper is
    configured (recommended in production). When no pepper is set — the
    default — falls back to plain SHA-256 so keys already stored in the
    ``api_keys`` table continue to validate.
    """
    if AUTH_KEY_PEPPER:
        return hmac.new(
            AUTH_KEY_PEPPER.encode("utf-8"),
            key.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


async def verify_api_key(
    request: Request,
    api_key: str | None = Security(_api_key_header),
) -> str:
    """FastAPI dependency that validates the X-API-Key header.

    Validation order:
    1. If no key provided → 401
    2. If key matches MATS_API_KEY env var (bootstrap key) → allow
    3. If key hash found in Supabase api_keys table → allow
    4. Otherwise → 401

    Every access attempt is logged to api_access_log (fire-and-forget).

    Returns:
        The api_key_id (or "bootstrap" for env var key) for downstream use.

    Raises:
        HTTPException: 401 if key is missing or invalid.
    """
    endpoint = f"{request.method} {request.url.path}"
    client_ip = request.client.host if request.client else "unknown"

    # Step 0: Rate-limit failed attempts from this client
    _check_rate_limit(client_ip)

    # Step 1: No key provided
    if not api_key:
        _record_failure(client_ip)
        db_log("warning", "auth", f"Missing API key for {endpoint}")
        raise HTTPException(
            status_code=401,
            detail="X-API-Key header is required",
        )

    key_hash = _hash_key(api_key)

    # Step 2: Check bootstrap key (MATS_API_KEY env var)
    if MATS_API_KEY and hmac.compare_digest(api_key, MATS_API_KEY):
        _log_access(
            api_key_id=None,
            endpoint=endpoint,
            method=request.method,
            status_code=200,
            client_ip=client_ip,
        )
        return "bootstrap"

    # Step 3: Check Supabase api_keys table
    try:
        client = get_supabase_client()
        result = (
            client.table("api_keys")
            .select("id, is_active, expires_at")
            .eq("key_hash", key_hash)
            .eq("is_active", True)
            .execute()
        )

        if result.data and len(result.data) > 0:
            key_record = rows_of(result.data)[0]

            # Check expiration
            expires_at = key_record.get("expires_at")
            if expires_at:
                expires_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                if expires_dt < datetime.now(UTC):
                    db_log(
                        "warning",
                        "auth",
                        f"Expired API key used for {endpoint}",
                    )
                    raise HTTPException(
                        status_code=401,
                        detail="API key has expired",
                    )

            api_key_id = key_record["id"]
            _log_access(
                api_key_id=api_key_id,
                endpoint=endpoint,
                method=request.method,
                status_code=200,
                client_ip=client_ip,
            )
            return api_key_id

        # Step 4: Key not found
        _record_failure(client_ip)
        db_log("warning", "auth", f"Invalid API key for {endpoint}")
        _log_access(
            api_key_id=None,
            endpoint=endpoint,
            method=request.method,
            status_code=401,
            client_ip=client_ip,
        )
        raise HTTPException(
            status_code=401,
            detail="Invalid API key",
        )

    except HTTPException:
        raise
    except Exception as e:
        db_log("error", "auth", f"Auth check failed: {e}")
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable",
        ) from e


def _log_access(
    api_key_id: str | None,
    endpoint: str,
    method: str,
    status_code: int,
    client_ip: str,
) -> None:
    """Log an API access attempt to the api_access_log table.

    Fire-and-forget: the insert runs on the shared background executor so a
    slow Supabase write never blocks the (async) auth dependency. Errors are
    logged but never propagate.
    """

    def _write_to_db() -> None:
        try:
            client = get_supabase_client()
            log_entry: dict[str, Any] = {
                "endpoint": endpoint,
                "method": method,
                "status_code": status_code,
                "ip_address": client_ip,
            }
            if api_key_id:
                log_entry["api_key_id"] = api_key_id

            client.table("api_access_log").insert(log_entry).execute()
        except Exception as e:
            # Never block the request — just record the failure
            db_log("warning", "auth", f"Failed to log API access: {e}")

    submit_db_write(_write_to_db)
