"""Supabase client singleton for MATS.

Provides a single Supabase client instance shared across all agents.
Uses service_role key for backend operations (RLS bypass).
Implements singleton pattern — one Client instance per process.
The singleton is thread-safe (N20): creation is guarded by a lock so that
concurrent first-callers from worker threads cannot build two clients.
"""

from __future__ import annotations

import threading

from supabase import Client, create_client

from shared.config import SUPABASE_SERVICE_KEY, SUPABASE_URL

_client: Client | None = None
_client_lock = threading.Lock()


def get_supabase_client() -> Client:
    """Return singleton Supabase client instance.

    Initializes on first call, returns same instance on subsequent calls.
    Thread-safe via double-checked locking (N20).
    Raises ConnectionError if credentials are invalid.

    Returns:
        Supabase Client instance.

    Raises:
        ConnectionError: If Supabase credentials are invalid or connection fails.
    """
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                try:
                    _client = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)
                except Exception as exc:
                    msg = f"Failed to connect to Supabase at {SUPABASE_URL}: {exc}"
                    raise ConnectionError(msg) from exc
    return _client
