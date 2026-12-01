"""Funding-rate fetcher with Supabase cache support."""

from __future__ import annotations

import json
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from shared.config import DATA_TIMEOUT_SECONDS
from shared.db_typing import rows_of
from shared.risk_constants import (
    FUNDING_RATE_CACHE_MINUTES,
    FUNDING_RATE_EXTREME_THRESHOLD,
    FUNDING_RATE_HIGH_THRESHOLD,
)
from shared.supabase_client import get_supabase_client
from shared.url_guard import safe_urlopen, validate_market_symbol
from shared.utils import safe_decimal


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _assessment_for_rate(rate: float) -> str:
    if rate < 0:
        return "negative"
    if rate > float(FUNDING_RATE_EXTREME_THRESHOLD):
        return "extreme"
    if rate >= float(FUNDING_RATE_HIGH_THRESHOLD):
        return "high"
    return "normal"


def _build_response(
    funding_rate: float,
    annualized_rate: float,
    cached: bool,
    error: str | None = None,
    next_funding_time: str | None = None,
) -> dict[str, Any]:
    response: dict[str, Any] = {
        "funding_rate": funding_rate,
        "annualized_rate": annualized_rate,
        "assessment": _assessment_for_rate(funding_rate),
        "cached": cached,
    }
    if next_funding_time is not None:
        response["next_funding_time"] = next_funding_time
    if error is not None:
        response["error"] = error
    return response


def get_funding_rate(symbol: str) -> dict[str, Any]:
    """Fetch a symbol's current funding rate with cache-first behavior."""
    normalized_symbol = symbol.upper()
    client = get_supabase_client()

    try:
        cache_result = (
            client.table("funding_rate_cache")
            .select("*")
            .eq("symbol", normalized_symbol)
            .limit(1)
            .execute()
        )
        if cache_result.data:
            row = rows_of(cache_result.data)[0]
            fetched_at = _parse_timestamp(row.get("fetched_at"))
            if fetched_at is not None:
                age = datetime.now(tz=UTC) - fetched_at
                if age <= timedelta(minutes=FUNDING_RATE_CACHE_MINUTES):
                    return _build_response(
                        funding_rate=float(safe_decimal(row.get("funding_rate"))),
                        annualized_rate=float(safe_decimal(row.get("annualized_rate"))),
                        cached=True,
                        next_funding_time=row.get("next_funding_time"),
                    )
    except Exception:
        # Cache failures should never block a fresh API request.
        pass

    url = f"https://fapi.binance.com/fapi/v1/premiumIndex?symbol={normalized_symbol}"

    try:
        validate_market_symbol(normalized_symbol)
        with safe_urlopen(
            url, frozenset({"fapi.binance.com"}), timeout=DATA_TIMEOUT_SECONDS
        ) as resp:
            payload = json.loads(resp.read().decode())

        funding_rate = float(safe_decimal(payload.get("lastFundingRate")))
        annualized_rate = funding_rate * 3 * 365 * 100

        next_funding_time: str | None = None
        raw_next_funding = payload.get("nextFundingTime")
        if raw_next_funding not in (None, "", 0, "0"):
            next_funding_dt = datetime.fromtimestamp(
                int(raw_next_funding) / 1000,
                tz=UTC,
            )
            next_funding_time = next_funding_dt.isoformat()

        with suppress(Exception):
            client.table("funding_rate_cache").upsert(
                {
                    "symbol": normalized_symbol,
                    "funding_rate": funding_rate,
                    "annualized_rate": annualized_rate,
                    "next_funding_time": next_funding_time,
                    "fetched_at": datetime.now(tz=UTC).isoformat(),
                },
                on_conflict="symbol",
            ).execute()

        return _build_response(
            funding_rate=funding_rate,
            annualized_rate=annualized_rate,
            cached=False,
            next_funding_time=next_funding_time,
        )
    except Exception as exc:
        return _build_response(
            funding_rate=0.0,
            annualized_rate=0.0,
            cached=False,
            error=str(exc),
        )
