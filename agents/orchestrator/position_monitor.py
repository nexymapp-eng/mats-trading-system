"""Position monitoring logic for the Orchestrator agent.

Implements automated trade management for open positions:
- Partial profit taking (TP1 / TP2 / final TP)
- Trailing stop management
- Stop-loss enforcement
- Smart-exit evaluation on profitable trades
- Portfolio balance / PnL synchronization
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx

from agents.orchestrator.telegram_bot import TelegramNotifier
from shared.asset_types import resolve_asset_type
from shared.config import (
    AGENT_HOST,
    BROKER_AGENT_HOST,
    BROKER_PORT,
    EXECUTION_MODE,
    MATS_API_KEY,
    ORCHESTRATOR_PORT,
    RISK_PORT,
)
from shared.logger import log
from shared.logger import log as db_log
from shared.optimistic_lock import OptimisticLockError, optimistic_update_with_retry
from shared.price_fetcher import get_current_price, is_market_open
from shared.risk_constants import (
    PARTIAL_PROFIT_ENABLED,
    TP1_RATIO,
    TP2_RATIO,
    TRAILING_STOP_ATR_MULTIPLIER,
    TRAILING_STOP_TIGHT_ATR_MULTIPLIER,
)
from shared.supabase_client import get_supabase_client
from shared.utils import safe_decimal


def _api_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if MATS_API_KEY:
        headers["X-API-Key"] = MATS_API_KEY
    return headers


def _latest_report(
    client,
    table_name: str,
    symbol: str,
    lookback_minutes: int,
):
    cutoff = (datetime.now(tz=UTC) - timedelta(minutes=lookback_minutes)).isoformat()
    result = (
        client.table(table_name)
        .select("*")
        .eq("symbol", symbol)
        .gte("created_at", cutoff)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    return result.data[0] if result.data else None


def _target_hit(
    direction: str, current_price: Decimal, target_price: Decimal | None
) -> bool:
    """Return True when price has reached a stop/target for the trade direction."""
    if target_price is None or target_price <= 0:
        return False
    if direction == "buy":
        return current_price >= target_price
    return current_price <= target_price


def _stop_hit(direction: str, current_price: Decimal, stop_price: Decimal) -> bool:
    if stop_price <= 0:
        return False
    if direction == "buy":
        return current_price <= stop_price
    return current_price >= stop_price


def _calculate_pnl(
    direction: str,
    entry_price: Decimal,
    exit_price: Decimal,
    quantity: Decimal,
) -> Decimal:
    if direction == "buy":
        return (exit_price - entry_price) * quantity
    return (entry_price - exit_price) * quantity


def _calculate_pnl_pct(
    entry_price: Decimal,
    pnl: Decimal,
    quantity: Decimal,
) -> Decimal:
    capital = entry_price * quantity
    if capital <= 0:
        return Decimal("0")
    return (pnl / capital) * Decimal("100")


def _clamp_quantity(quantity: Decimal) -> Decimal:
    return quantity if quantity > 0 else Decimal("0")


async def _request_smart_exit(
    trade_id: str,
    symbol: str,
    direction: str,
    entry_price: Decimal,
    current_price: Decimal,
    stop_loss: Decimal,
    take_profit: Decimal | None,
    pnl_pct: Decimal,
    technical_report: dict,
    sentiment_report: dict,
) -> dict | None:
    url = f"http://{AGENT_HOST}:{RISK_PORT}/smart-exit/check"
    payload = {
        "trade_id": trade_id,
        "symbol": symbol,
        "direction": direction,
        "entry_price": float(entry_price),
        "current_price": float(current_price),
        "stop_loss": float(stop_loss),
        "take_profit": float(take_profit) if take_profit is not None else None,
        "pnl_pct": float(pnl_pct),
        "technical_report": technical_report,
        "sentiment_report": sentiment_report,
        "dispatch_close": False,
    }
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.post(url, json=payload, headers=_api_headers())
        response.raise_for_status()
        return response.json()


async def _close_trade_via_api(trade_id: str, signal_id: str | None = None) -> bool:
    url = f"http://{AGENT_HOST}:{ORCHESTRATOR_PORT}/trades/{trade_id}/close"
    payload = {
        "close_reason": "smart_exit",
        "is_manual": False,
        "operator_rationale": "Closed by Smart Exit signal",
        "smart_exit_signal_id": signal_id,
    }
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.post(url, json=payload, headers=_api_headers())
        response.raise_for_status()
        return True


async def _register_trade_cooldown(symbol: str, trade_id: str, closed_at: str) -> None:
    url = f"http://{AGENT_HOST}:{RISK_PORT}/cooldown/register"
    payload = {
        "symbol": symbol,
        "trade_id": trade_id,
        "closed_at": closed_at,
    }
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            await client.post(url, json=payload, headers=_api_headers())
    except Exception as exc:
        db_log(
            "warning",
            "orchestrator.monitor",
            f"Cooldown registration failed for {symbol}: {exc}",
        )


def _get_trade_quantity(
    trade: dict[str, Any], field_name: str, fallback: Decimal
) -> Decimal:
    value = safe_decimal(trade.get(field_name), default=fallback)
    return value if value > 0 else fallback


async def _get_trade_atr(client, trade: dict[str, Any]) -> Decimal | None:
    """Fetch the ATR associated with the trade for trailing-stop calculations."""
    technical_report_id = trade.get("technical_report_id")
    if technical_report_id:
        try:
            response = (
                client.table("technical_reports")
                .select("atr")
                .eq("id", technical_report_id)
                .limit(1)
                .execute()
            )
            if response.data:
                atr = safe_decimal(response.data[0].get("atr"))
                if atr > 0:
                    return atr
        except Exception:
            pass

    try:
        latest = _latest_report(
            client, "technical_reports", str(trade.get("symbol", "")), 240
        )
        if latest:
            atr = safe_decimal(latest.get("atr"))
            if atr > 0:
                return atr
    except Exception:
        pass

    return None


async def _handle_partial_exit(
    client,
    trade: dict[str, Any],
    exit_level: str,
    current_price: Decimal,
    exit_fraction: Decimal,
    atr: Decimal,
    tight_trailing: bool = False,
) -> dict[str, Any]:
    """Execute a partial exit at TP1 or TP2 via the atomic close RPC.

    - Exits ``exit_fraction`` of remaining quantity.
    - At TP1: moves SL to break-even (direction-aware).
    - Activates ATR-based trailing stop.
    - Returns the mutated trade dict so the caller loop stays consistent.

    Accounting (trade remaining quantity / realized PnL, the
    trade_partial_closes audit row, and portfolio balance) is handled
    atomically by close_trade_atomic. The optimistic update below only
    writes non-financial metadata (partial_exits log, SL / trailing stop)
    and never touches the money columns or the tp flags, which the RPC sets
    in the same transaction.
    """
    import json as _json

    trade_id = str(trade["id"])
    symbol = str(trade.get("symbol", ""))
    direction = str(trade.get("direction", "buy")).lower()
    remaining = safe_decimal(trade.get("remaining_quantity") or trade.get("quantity"))
    entry_price = safe_decimal(trade.get("entry_price"))

    exit_qty = _clamp_quantity(remaining * exit_fraction)
    if exit_qty <= 0:
        return trade

    new_remaining = _clamp_quantity(remaining - exit_qty)
    pnl_partial = _calculate_pnl(direction, entry_price, current_price, exit_qty)
    new_realized = safe_decimal(trade.get("realized_pnl")) + pnl_partial

    # ── Atomic accounting via close_trade_atomic RPC ────────────────────────
    # Decimal values are passed as strings so no float precision loss crosses
    # the RPC boundary (FIXS plan PART 6).
    rpc_params = {
        "p_trade_id": trade_id,
        "p_close_type": exit_level,
        "p_quantity": str(exit_qty),
        "p_close_price": str(current_price),
        "p_realized_pnl": str(pnl_partial),
        "p_close_reason": exit_level,
        "p_is_final": False,
    }
    try:
        rpc_resp = client.rpc("close_trade_atomic", rpc_params).execute()
        rpc_data = rpc_resp.data[0] if rpc_resp.data else {}
    except Exception as exc:
        db_log(
            "warning",
            "orchestrator.monitor",
            f"close_trade_atomic failed for {trade_id} at {exit_level}: {exc}",
        )
        return trade

    if not rpc_data.get("success"):
        db_log(
            "warning",
            "orchestrator.monitor",
            f"close_trade_atomic rejected {exit_level} for {trade_id}: "
            f"{rpc_data.get('error_msg', 'unknown')}",
        )
        return trade

    if rpc_data.get("is_duplicate"):
        db_log(
            "warning",
            "orchestrator.monitor",
            f"Duplicate {exit_level} close ignored for {trade_id} "
            "(already recorded atomically)",
        )
        return trade

    # Build partial_exits JSON log
    current_exits: list[dict] = trade.get("partial_exits") or []
    if isinstance(current_exits, str):
        try:
            current_exits = _json.loads(current_exits)
        except Exception:
            current_exits = []

    new_exit_entry = {
        "level": exit_level,
        "price": float(current_price),
        "quantity": float(exit_qty),
        "pnl": round(float(pnl_partial), 2),
        "timestamp": datetime.now(UTC).isoformat(),
    }
    current_exits.append(new_exit_entry)

    # ATR-based trailing SL
    multiplier = (
        float(TRAILING_STOP_TIGHT_ATR_MULTIPLIER)
        if tight_trailing
        else float(TRAILING_STOP_ATR_MULTIPLIER)
    )
    if direction == "buy":
        new_trailing_sl = float(current_price) - float(atr) * multiplier
    else:
        new_trailing_sl = float(current_price) + float(atr) * multiplier

    # SL management: TP1 → break-even; TP2 → keep tighter trailing.
    # Direction-aware break-even: for longs the trailing stop sits below
    # entry (use max so we never loosen it); for shorts it sits above entry
    # (use min so the SL can actually reach break-even — FIX 3.9).
    if exit_level == "tp1":
        if direction == "buy":
            new_sl = max(float(entry_price), new_trailing_sl)
        else:
            new_sl = min(float(entry_price), new_trailing_sl)
    else:
        new_sl = new_trailing_sl

    # Metadata-only optimistic update — the RPC already wrote the money
    # columns (remaining_quantity, realized_pnl) and the tp flags atomically.
    update_data: dict[str, Any] = {
        "partial_exits": current_exits,
        "stop_loss": new_sl,
        "trailing_sl_active": True,
        "trailing_sl_value": new_trailing_sl,
        "trailing_sl_highest_price": float(current_price),
        "trailing_stop_active": True,
        "trailing_stop_price": new_trailing_sl,
    }

    try:
        from shared.optimistic_lock import optimistic_update_with_retry

        await optimistic_update_with_retry(
            table="trades",
            record_id=trade_id,
            updates=update_data,
        )
    except Exception as exc:
        db_log(
            "warning",
            "orchestrator.monitor",
            f"Partial exit metadata update failed for {trade_id} at {exit_level}: {exc}",
        )

    # Telegram notification
    icon = "🎯" if exit_level == "tp1" else "🎯🎯"
    try:
        notifier = TelegramNotifier()
        await notifier.send_message(
            f"{icon} {exit_level.upper()} Hit — {symbol}\n"
            f"Price: ${float(current_price):,.4f}\n"
            f"Exited: {float(exit_qty):.6f} units | P&L: ${float(pnl_partial):+.2f}\n"
            f"Remaining: {float(new_remaining):.6f} units\n"
            f"New SL: ${new_sl:,.4f} ({'Break-Even' if exit_level == 'tp1' else 'Trailing'})"
        )
    except Exception:
        pass

    # Mutate local trade dict for the rest of the loop iteration
    trade["remaining_quantity"] = float(new_remaining)
    trade["realized_pnl"] = float(new_realized)
    trade["partial_exits"] = current_exits
    trade[f"{exit_level}_hit"] = True
    trade["stop_loss"] = new_sl
    trade["trailing_sl_active"] = True
    trade["trailing_sl_value"] = new_trailing_sl
    trade["trailing_sl_highest_price"] = float(current_price)
    trade["trailing_stop_active"] = True
    trade["trailing_stop_price"] = new_trailing_sl

    log(
        "INFO",
        "orchestrator",
        f"{exit_level.upper()} partial exit: {symbol} "
        f"qty={float(exit_qty):.6f} price={float(current_price):.4f} "
        f"pnl={float(pnl_partial):+.2f}",
        symbol=symbol,
    )
    return trade


async def _update_trailing_stop_atr(
    client,
    trade: dict[str, Any],
    current_price: Decimal,
    atr: Decimal,
) -> dict[str, Any]:
    """Ratchet the ATR-based trailing stop upward as price climbs.

    Uses a tighter multiplier once TP2 has been hit.
    Only moves the stop in the favourable direction — never backwards.
    """
    if not trade.get("trailing_sl_active") and not trade.get("trailing_stop_active"):
        return trade

    trade_id = str(trade["id"])
    direction = str(trade.get("direction", "buy")).lower()
    highest = safe_decimal(trade.get("trailing_sl_highest_price") or current_price)
    current_trailing_sl = safe_decimal(
        trade.get("trailing_sl_value")
        or trade.get("trailing_stop_price")
        or trade.get("stop_loss")
    )

    multiplier = (
        TRAILING_STOP_TIGHT_ATR_MULTIPLIER
        if trade.get("tp2_hit")
        else TRAILING_STOP_ATR_MULTIPLIER
    )

    improved = False
    if direction == "buy" and current_price > highest:
        new_trailing = current_price - (atr * multiplier)
        if new_trailing > current_trailing_sl:
            improved = True
    elif direction == "sell" and current_price < highest:
        new_trailing = current_price + (atr * multiplier)
        if current_trailing_sl <= 0 or new_trailing < current_trailing_sl:
            improved = True

    if improved:
        try:
            from shared.optimistic_lock import optimistic_update_with_retry

            await optimistic_update_with_retry(
                table="trades",
                record_id=trade_id,
                updates={
                    "trailing_sl_value": float(new_trailing),
                    "trailing_sl_highest_price": float(current_price),
                    "trailing_stop_price": float(new_trailing),
                    "stop_loss": float(new_trailing),
                    "trailing_stop_updated_at": datetime.now(UTC).isoformat(),
                },
            )
            trade["trailing_sl_value"] = float(new_trailing)
            trade["trailing_sl_highest_price"] = float(current_price)
            trade["trailing_stop_price"] = float(new_trailing)
            trade["stop_loss"] = float(new_trailing)
        except Exception as exc:
            db_log(
                "warning",
                "orchestrator.monitor",
                f"Trailing stop update failed for {trade_id}: {exc}",
            )

    return trade


async def _close_remaining_position(
    client,
    trade: dict[str, Any],
    close_price: Decimal,
    close_reason: str,
    remaining_quantity: Decimal,
    realized_pnl: Decimal,
) -> bool:
    """Finalize a trade closure atomically via the close_trade_atomic RPC.

    The RPC locks the trade + portfolio rows, records the trade_partial_closes
    audit row, returns the closed slice's capital to the balance, books the
    realized PnL, and bumps trades.version in a single transaction. Previously
    this path split the work across three separate operations (audit insert +
    trades update + portfolio update), so an interruption mid-way could leave
    the ledger inconsistent — and the optimistic-lock version bump in
    close_trade_atomic (7.1) never protected these closes.

    Returns:
        True when the RPC committed the close; False when it failed or was
        rejected (the caller then skips notifications and cooldown).
    """
    trade_id = str(trade.get("id"))
    symbol = str(trade.get("symbol", ""))
    direction = str(trade.get("direction", "buy")).lower()
    entry_price = safe_decimal(trade.get("entry_price"))

    remaining_pnl = _calculate_pnl(
        direction, entry_price, close_price, remaining_quantity
    )
    total_pnl = realized_pnl + remaining_pnl
    total_quantity = _get_trade_quantity(
        trade, "original_quantity", safe_decimal(trade.get("quantity"))
    )
    total_pnl_pct = _calculate_pnl_pct(entry_price, total_pnl, total_quantity)
    closed_at = datetime.now(UTC).isoformat()

    rpc_params = {
        "p_trade_id": trade_id,
        "p_close_type": close_reason,
        "p_quantity": str(remaining_quantity),
        "p_close_price": str(close_price),
        "p_realized_pnl": str(remaining_pnl),
        "p_close_reason": close_reason,
        "p_is_final": True,
        "p_total_pnl": str(total_pnl),
        "p_total_pnl_pct": str(total_pnl_pct),
    }
    try:
        rpc_resp = client.rpc("close_trade_atomic", rpc_params).execute()
        rpc_data = rpc_resp.data[0] if rpc_resp.data else {}
    except Exception as exc:
        db_log(
            "error",
            "orchestrator.monitor",
            f"close_trade_atomic failed for {trade_id} at {close_reason}: {exc}",
        )
        return False

    if not rpc_data.get("success"):
        db_log(
            "warning",
            "orchestrator.monitor",
            f"close_trade_atomic rejected final close {trade_id} "
            f"({close_reason}): {rpc_data.get('error_msg', 'unknown')}",
        )
        return False

    log(
        "INFO",
        "orchestrator",
        f"Trade closed ({close_reason}): {symbol} at {close_price}",
        symbol=symbol,
        pnl=str(total_pnl),
    )
    notifier = TelegramNotifier()
    await notifier.send_trade_closed(
        symbol=symbol,
        exit_price=close_price,
        pnl=total_pnl,
        pnl_pct=total_pnl_pct,
        trigger=close_reason,
    )
    await _register_trade_cooldown(symbol, trade_id, closed_at)
    return True


async def _update_total_equity(client, current_open_trades=None) -> None:
    """Compute and update total portfolio equity."""
    try:
        portfolio_resp = (
            client.table("portfolio").select("id, current_balance").limit(1).execute()
        )
        if not portfolio_resp.data:
            return

        portfolio = portfolio_resp.data[0]
        portfolio_id = portfolio["id"]
        current_balance = safe_decimal(portfolio.get("current_balance"))

        if current_open_trades is None:
            open_resp = (
                client.table("trades").select("*").eq("status", "open").execute()
            )
            current_open_trades = open_resp.data or []

        open_pnl = Decimal("0")

        # Fetch all prices concurrently (N+1 → parallel). Falls back to the
        # entry price when the market is closed or the fetch fails.
        async def _fetch_price(trade: dict[str, Any]) -> Decimal:
            symbol = trade.get("symbol")
            asset_type = resolve_asset_type(symbol, trade.get("asset_type"))
            entry_price = safe_decimal(trade.get("entry_price"))
            if asset_type.lower() == "stock" and not is_market_open("stock"):
                return entry_price
            try:
                price_result = await asyncio.to_thread(
                    get_current_price, symbol, asset_type
                )
                # S3/F13-1: a stale price is not a live market price — fall
                # back to the entry price (same policy as market-closed)
                # instead of mislabeling PnL as current-market-derived.
                if getattr(price_result, "is_stale", False):
                    return entry_price
                return safe_decimal(price_result.price, default=entry_price)
            except Exception:
                return entry_price

        prices = await asyncio.gather(
            *[_fetch_price(trade) for trade in current_open_trades],
            return_exceptions=True,
        )

        for trade, current_price in zip(current_open_trades, prices, strict=False):
            direction = str(trade.get("direction", "buy")).lower()
            entry_price = safe_decimal(trade.get("entry_price"))
            quantity = _get_trade_quantity(
                trade, "remaining_quantity", safe_decimal(trade.get("quantity"))
            )

            if quantity <= 0:
                continue

            if not isinstance(current_price, Decimal):
                current_price = entry_price

            open_pnl += _calculate_pnl(direction, entry_price, current_price, quantity)

        total_equity = current_balance + open_pnl

        await optimistic_update_with_retry(
            table="portfolio",
            record_id=portfolio_id,
            updates={
                "total_equity": float(total_equity),
                "updated_at": datetime.now(UTC).isoformat(),
            },
        )

    except OptimisticLockError as exc:
        db_log(
            "warning",
            "orchestrator.monitor",
            f"Conflict updating total equity: {exc}",
        )
    except Exception as exc:
        db_log("error", "orchestrator.monitor", f"Failed to update total equity: {exc}")


async def monitor_positions() -> None:
    """Evaluate open trades for partial exits, stops, and full closure."""
    client = get_supabase_client()

    try:
        result = client.table("trades").select("*").eq("status", "open").execute()
        open_trades = result.data or []

        if not open_trades:
            db_log("debug", "orchestrator.monitor", "No open trades to monitor.")
            await _update_total_equity(client, [])
            return

        closed_count = 0
        partial_events = 0

        # Pre-fetch all prices concurrently (N+1 → parallel). Each entry is
        # (price, is_stale, None) on success, (None, False, None) when the
        # market is closed, or (None, False, exc) when the price fetch failed.
        async def _fetch_price(
            trade: dict[str, Any],
        ) -> tuple[Decimal | None, bool, Exception | None]:
            symbol = str(trade.get("symbol", ""))
            asset_type = resolve_asset_type(symbol, trade.get("asset_type"))
            if asset_type.lower() == "stock" and not is_market_open("stock"):
                return None, False, None
            try:
                price_result = await asyncio.to_thread(
                    get_current_price, symbol, asset_type
                )
                price_is_stale = bool(getattr(price_result, "is_stale", False))
                return safe_decimal(price_result.price), price_is_stale, None
            except Exception as exc:
                return None, False, exc

        price_results = await asyncio.gather(
            *[_fetch_price(trade) for trade in open_trades],
            return_exceptions=True,
        )

        for trade, price_result in zip(open_trades, price_results, strict=False):
            symbol = str(trade.get("symbol", ""))
            trade_id = str(trade.get("id"))

            if isinstance(price_result, Exception):
                current_price, price_is_stale, price_error = None, False, price_result
            else:
                current_price, price_is_stale, price_error = price_result

            if current_price is None and price_error is None:
                log(
                    "INFO",
                    "orchestrator",
                    f"Market closed, skipping {symbol}",
                    symbol=symbol,
                )
                db_log(
                    "info", "orchestrator.monitor", f"Market closed, skipping {symbol}"
                )
                continue

            if current_price is None:
                log(
                    "WARNING",
                    "orchestrator",
                    f"Failed to fetch current price for {symbol}: {price_error}",
                    symbol=symbol,
                )
                db_log(
                    "warning",
                    "orchestrator.monitor",
                    f"Failed to fetch price for {symbol}: {price_error}",
                )
                continue

            # S3/F13-1 (Fail-Closed): a stale price (previous_close /
            # historical / delayed fallback) must never drive SL, TP,
            # trailing-stop, partial-exit, full-close or smart-exit decisions
            # as if it were the live market price. Defer all trade-management
            # actions for this trade until a fresh quote is available.
            if price_is_stale:
                log(
                    "WARNING",
                    "orchestrator",
                    (
                        f"Stale price for {symbol} — deferring SL/TP/trailing/"
                        "partial-exit decisions this cycle (fail-closed)"
                    ),
                    symbol=symbol,
                )
                db_log(
                    "warning",
                    "orchestrator.monitor",
                    f"Stale price for {symbol} — trade-management actions deferred",
                )
                continue

            direction = str(trade.get("direction", "buy")).lower()
            entry_price = safe_decimal(trade.get("entry_price"))
            remaining_quantity = _get_trade_quantity(
                trade,
                "remaining_quantity",
                safe_decimal(trade.get("quantity")),
            )
            realized_pnl = safe_decimal(trade.get("realized_pnl"))
            stop_loss = safe_decimal(trade.get("stop_loss"))
            take_profit = safe_decimal(trade.get("take_profit"))
            # Legacy RR-based TP levels (backward-compat)
            tp1_price = safe_decimal(trade.get("tp1_price"))
            tp2_price = safe_decimal(trade.get("tp2_price"))
            # ATR-based TP levels (Task 5B/5C)
            tp1_atr = safe_decimal(trade.get("tp1"))
            tp2_atr = safe_decimal(trade.get("tp2"))
            tp3_atr = safe_decimal(trade.get("tp3"))
            tp1_hit = bool(trade.get("tp1_hit", False))
            tp2_hit = bool(trade.get("tp2_hit", False))
            trailing_stop_active = bool(trade.get("trailing_stop_active", False))
            trailing_stop_price = safe_decimal(trade.get("trailing_stop_price"))

            if remaining_quantity <= 0:
                continue

            unrealized_pnl = _calculate_pnl(
                direction, entry_price, current_price, remaining_quantity
            )
            pnl_pct = _calculate_pnl_pct(
                entry_price, unrealized_pnl, remaining_quantity
            )

            # Step B: trailing stop management
            atr_for_trailing = await _get_trade_atr(client, trade)

            if trailing_stop_active:
                # New ATR-based ratchet (covers both trailing_sl_active and trailing_stop_active)
                if atr_for_trailing:
                    trade = await _update_trailing_stop_atr(
                        client, trade, current_price, atr_for_trailing
                    )
                    # Refresh local vars after possible mutation
                    trailing_stop_price = safe_decimal(
                        trade.get("trailing_stop_price")
                        or trade.get("trailing_sl_value")
                    )
                    stop_loss = safe_decimal(trade.get("stop_loss"))

                if trailing_stop_price > 0 and _stop_hit(
                    direction, current_price, trailing_stop_price
                ):
                    closed = await _close_remaining_position(
                        client=client,
                        trade=trade,
                        close_price=current_price,
                        close_reason="trailing",
                        remaining_quantity=remaining_quantity,
                        realized_pnl=realized_pnl,
                    )
                    if closed:
                        closed_count += 1
                    continue

            # Step C: original / breakeven stop-loss
            if _stop_hit(direction, current_price, stop_loss):
                closed = await _close_remaining_position(
                    client=client,
                    trade=trade,
                    close_price=current_price,
                    close_reason="stop_loss",
                    remaining_quantity=remaining_quantity,
                    realized_pnl=realized_pnl,
                )
                if closed:
                    closed_count += 1
                continue

            # ──────────────────────────────────────────────────────────────────
            # TP1: ATR-based (New) or Price-based (Legacy)
            # ──────────────────────────────────────────────────────────────────
            atr_val: Decimal = (
                atr_for_trailing or (current_price * Decimal("0.02"))  # 2% fallback
            )

            if (
                PARTIAL_PROFIT_ENABLED
                and not tp1_hit
                and remaining_quantity > 0
                and (
                    (tp1_atr > 0 and _target_hit(direction, current_price, tp1_atr))
                    or (
                        tp1_price > 0
                        and _target_hit(direction, current_price, tp1_price)
                    )
                )
            ):
                trade = await _handle_partial_exit(
                    client=client,
                    trade=trade,
                    exit_level="tp1",
                    current_price=current_price,
                    exit_fraction=TP1_RATIO,
                    atr=atr_val,
                    tight_trailing=False,
                )
                partial_events += 1
                continue

            # ──────────────────────────────────────────────────────────────────
            # TP2: ATR-based (New) or Price-based (Legacy)
            # ──────────────────────────────────────────────────────────────────
            if (
                PARTIAL_PROFIT_ENABLED
                and tp1_hit
                and not tp2_hit
                and remaining_quantity > 0
                and (
                    (tp2_atr > 0 and _target_hit(direction, current_price, tp2_atr))
                    or (
                        tp2_price > 0
                        and _target_hit(direction, current_price, tp2_price)
                    )
                )
            ):
                trade = await _handle_partial_exit(
                    client=client,
                    trade=trade,
                    exit_level="tp2",
                    current_price=current_price,
                    exit_fraction=TP2_RATIO,
                    atr=atr_val,
                    tight_trailing=True,
                )
                partial_events += 1
                continue

            # ──────────────────────────────────────────────────────────────────
            # Full TP: TP3 (New ATR) or Full Take Profit (Legacy)
            # ──────────────────────────────────────────────────────────────────
            has_atr_tp = tp1_atr > 0 or tp2_atr > 0 or tp3_atr > 0
            final_tp = Decimal("0")
            if tp3_atr > 0 and tp1_hit and tp2_hit:
                final_tp = tp3_atr
            elif (
                not has_atr_tp
                and take_profit > 0
                and (
                    not PARTIAL_PROFIT_ENABLED
                    or tp1_price <= 0
                    or tp2_price <= 0
                    or tp2_hit
                )
            ):
                final_tp = take_profit

            if (
                final_tp > 0
                and remaining_quantity > 0
                and _target_hit(direction, current_price, final_tp)
            ):
                closed = await _close_remaining_position(
                    client=client,
                    trade=trade,
                    close_price=current_price,
                    close_reason="full_tp"
                    if final_tp == take_profit
                    else "tp3_full_exit",
                    remaining_quantity=remaining_quantity,
                    realized_pnl=realized_pnl,
                )
                if closed:
                    closed_count += 1
                continue

            # Smart-exit logic remains a best-effort optional exit for open profit
            if pnl_pct >= Decimal("0.5"):
                # Shared DB lock with the risk agent's scheduled sweep: skip if
                # either path already evaluated this trade within the window,
                # avoiding duplicate signals and close attempts.
                already_evaluated = False
                try:
                    recent_cutoff = (
                        datetime.now(UTC) - timedelta(seconds=90)
                    ).isoformat()
                    recent_sig = (
                        client.table("smart_exit_signals")
                        .select("id")
                        .eq("trade_id", trade_id)
                        .gte("created_at", recent_cutoff)
                        .limit(1)
                        .execute()
                    )
                    already_evaluated = bool(recent_sig.data)
                except Exception as exc:
                    db_log(
                        "warning",
                        "orchestrator.monitor",
                        f"Smart-exit dedup check failed for {symbol}: {exc}",
                    )

                if not already_evaluated:
                    technical_report = _latest_report(
                        client, "technical_reports", symbol, 30
                    )
                    sentiment_report = _latest_report(
                        client, "sentiment_reports", symbol, 60
                    )
                    if technical_report and sentiment_report:
                        try:
                            smart_exit_result = await _request_smart_exit(
                                trade_id=trade_id,
                                symbol=symbol,
                                direction=direction,
                                entry_price=entry_price,
                                current_price=current_price,
                                stop_loss=stop_loss,
                                take_profit=take_profit if take_profit > 0 else None,
                                pnl_pct=pnl_pct,
                                technical_report=technical_report,
                                sentiment_report=sentiment_report,
                            )
                            if (
                                smart_exit_result
                                and smart_exit_result.get("recommendation")
                                == "exit_now"
                            ):
                                await _close_trade_via_api(
                                    trade_id,
                                    signal_id=smart_exit_result.get("signal_id"),
                                )
                                closed_count += 1
                        except Exception as exc:
                            db_log(
                                "warning",
                                "orchestrator.monitor",
                                f"Smart exit check failed for {symbol}: {exc}",
                            )

        await _update_total_equity(client)

        # 6.11 — Live reconciliation: ping broker_execution after every monitor
        # cycle so DB positions stay in sync with IBKR.  Fail-open: an error
        # here must never interrupt normal position monitoring.
        if EXECUTION_MODE == "live":
            reconcile_url = f"http://{BROKER_AGENT_HOST}:{BROKER_PORT}/reconcile"
            try:
                async with httpx.AsyncClient(timeout=15.0) as _rc:
                    _rc_resp = await _rc.post(reconcile_url, headers=_api_headers())
                    _rc_body = _rc_resp.json()
                    db_log(
                        "info",
                        "orchestrator.monitor",
                        f"Live reconciliation triggered: status={_rc_resp.status_code} "
                        f"mismatches={_rc_body.get('mismatches', 'N/A')}",
                    )
            except Exception as _rc_exc:
                db_log(
                    "warning",
                    "orchestrator.monitor",
                    f"Live reconciliation call failed (non-fatal): {_rc_exc}",
                )

        log(
            "INFO",
            "orchestrator",
            f"Monitor cycle complete: {len(open_trades)} trades checked, "
            f"{closed_count} closed, {partial_events} partial actions",
        )

    except Exception as exc:
        db_log(
            "error", "orchestrator.monitor", f"Error in monitor_positions cycle: {exc}"
        )
        log("ERROR", "orchestrator", f"Monitor cycle failed: {exc}", error=str(exc))
