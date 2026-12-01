"""Cooldown tracking for post-trade re-entry protection."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from shared.risk_constants import COOLDOWN_HOURS
from shared.supabase_client import get_supabase_client


def check_symbol_cooldown(symbol: str) -> dict[str, Any]:
    """Check whether a symbol is blocked by an open trade or cooldown."""
    symbol_upper = symbol.upper()
    client = get_supabase_client()

    open_trade = (
        client.table("trades")
        .select("id, opened_at")
        .eq("symbol", symbol_upper)
        .eq("status", "open")
        .order("opened_at", desc=True)
        .limit(1)
        .execute()
    )
    if open_trade.data:
        return {
            "is_blocked": True,
            "reason": "existing_open_trade",
            "unblocks_at": None,
        }

    # Deterministic pick when multiple records exist: the latest cooldown
    # expiry is the most restrictive and, if it has passed, every earlier
    # record has passed too (6.6).
    cooldown = (
        client.table("trade_cooldowns")
        .select("*")
        .eq("symbol", symbol_upper)
        .order("cooldown_until", desc=True)
        .limit(1)
        .execute()
    )

    from shared.logger import log as db_log

    db_log(
        "debug",
        "cooldown_tracker",
        f"Checking {symbol_upper}, found {len(cooldown.data)} records",
    )

    if not cooldown.data:
        return {
            "is_blocked": False,
            "reason": "not_blocked",
            "unblocks_at": None,
        }

    record = cooldown.data[0]
    cooldown_until_raw = record.get("cooldown_until")
    db_log("debug", "cooldown_tracker", f"Cooldown until: {cooldown_until_raw}")

    if not cooldown_until_raw:
        return {
            "is_blocked": False,
            "reason": "not_blocked",
            "unblocks_at": None,
        }

    cooldown_until = datetime.fromisoformat(
        str(cooldown_until_raw).replace("Z", "+00:00")
    )
    now = datetime.now(tz=UTC)
    db_log(
        "debug",
        "cooldown_tracker",
        f"Now: {now.isoformat()}, Until: {cooldown_until.isoformat()}",
    )

    if cooldown_until > now:
        return {
            "is_blocked": True,
            "reason": "cooldown_active",
            "unblocks_at": cooldown_until.isoformat(),
        }

    return {
        "is_blocked": False,
        "reason": "not_blocked",
        "unblocks_at": cooldown_until.isoformat(),
    }


def register_trade_cooldown(
    symbol: str,
    trade_id: str,
    closed_at: datetime,
    cooldown_reason: str = "post_trade_cooldown",
) -> dict[str, Any]:
    """Create or update the cooldown record for a symbol."""
    symbol_upper = symbol.upper()
    cooldown_until = closed_at + timedelta(hours=COOLDOWN_HOURS)
    payload = {
        "symbol": symbol_upper,
        "trade_id": trade_id,
        "closed_at": closed_at.isoformat(),
        "cooldown_until": cooldown_until.isoformat(),
        "cooldown_reason": cooldown_reason,
        "updated_at": datetime.now(tz=UTC).isoformat(),
    }

    client = get_supabase_client()
    client.table("trade_cooldowns").upsert(payload, on_conflict="symbol").execute()

    return {
        "symbol": symbol_upper,
        "trade_id": trade_id,
        "cooldown_until": cooldown_until.isoformat(),
        "cooldown_reason": cooldown_reason,
    }
