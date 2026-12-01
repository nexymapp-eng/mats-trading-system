"""Persistent live-trading kill switch.

The reconciliation service disables live trading in memory
(``risk_constants.LIVE_TRADING_ENABLED = False``) when a broker mismatch is
detected. That alone is lost on restart — a process bounce would silently
re-arm live trading. This module mirrors the flag into the ``runtime_config``
table (via the service-role client) and reloads it at broker startup.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from shared.supabase_client import get_supabase_client

logger = logging.getLogger(__name__)

KILL_SWITCH_KEY = "live_trading_enabled"


def persist_live_trading_enabled(enabled: bool) -> None:
    """Persist the live-trading flag so it survives broker restarts."""
    try:
        client = get_supabase_client()
        client.table("runtime_config").upsert(
            {
                "key": KILL_SWITCH_KEY,
                "value": enabled,
                "updated_at": datetime.now(tz=UTC).isoformat(),
            },
            on_conflict="key",
        ).execute()
    except Exception as exc:
        logger.critical(
            f"CRITICAL: Failed to persist live-trading flag ({enabled}) to runtime_config: {exc}"
        )
        if not enabled:
            # Enforce in-memory safety even if DB write fails
            from shared import risk_constants

            risk_constants.LIVE_TRADING_ENABLED = False
        else:
            raise RuntimeError(
                f"Cannot enable live trading: failed to persist to runtime_config: {exc}"
            ) from exc


def load_live_trading_enabled() -> bool:
    """Load the persisted live-trading flag; defaults to False (fail closed)."""
    try:
        client = get_supabase_client()
        res = (
            client.table("runtime_config")
            .select("value")
            .eq("key", KILL_SWITCH_KEY)
            .limit(1)
            .execute()
        )
        if res.data:
            return bool(res.data[0].get("value"))
    except Exception as exc:
        logger.warning(f"Failed to load live-trading flag from runtime_config: {exc}")
    return False
