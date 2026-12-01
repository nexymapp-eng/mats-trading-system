"""Realistic fill simulation (§6.3) — the historical layer of the live
execution path (P1-2, FIX-B2).

- Marketable limit order cancelled if its limit is not touched within N
  bars (same behaviour as the live Marketable Limit DAY order — EX-1).
- Stop filled at worse than the stop price with the slippage cap + a
  gap model (§6.3 row 4; stop-market ALWAYS per §4.4).
- Signal confirmation uses the same ``needs_confirmation`` logic (from
  P0-3 with its two fixes) — imported live, never re-implemented.
- Timing: execution on the bar AFTER the decision bar — no exceptions
  (§6.3, enforced by the live ``execution_index``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.strategy.rules_engine import Side, execution_index, is_candle_confirmed

from backtester.costs import entry_slippage_bps, sell_fees, worse_price

if TYPE_CHECKING:
    from core.config.params import SellFees, Slippage

__all__ = [
    "FillRecord",
    "FillStatus",
    "FillType",
    "NBars",
    "fill_eod_close",
    "fill_marketable_limit",
    "fill_stop",
    "is_candle_confirmed",
]

# §6.3 row 5 — signal confirmation IS the live P0-3 gate with its two
# audit fixes (golden rule §6.2): re-exported live, never re-implemented.
# The engine resolves a ``candle_close`` wait with this exact predicate.

# The live Marketable Limit is a DAY order (§7.2 EX-1): if the limit is
# not touched during the session the order dies at the close. The
# backtest mirror cancels after N bars *within* the same session, so N
# is bounded by a full session of intraday bars and never spills into
# another day (no overnight resting limit — the live path never holds
# one either).
NBars = int

_FILL = "filled"
_UNTOUCHED = "cancelled_untouched"


class FillType:
    """Kind of simulated fill (the trade record's taxonomy tag)."""

    ENTRY_MARKETABLE_LIMIT = "entry_marketable_limit"
    STOP_MARKET = "stop_market"
    EOD_FLATTEN = "eod_flatten"


class FillStatus:
    """Outcome of a simulated order (mirrors EX-1/EX-2 semantics)."""

    FILLED = "filled"
    CANCELLED_UNTOUCHED = "cancelled_untouched"


@dataclass(frozen=True)
class FillRecord:
    """One simulated order outcome — the backtest's order_fills row.

    FIX-B2 fingerprint: ``estimated_slippage_bps`` and ``fees`` are
    MANDATORY on every record (barring a fill that carries none, e.g. a
    cancelled order, is not allowed to drop the fields — they are
    always present, zero when genuinely zero).
    """

    symbol: str
    side: Side
    fill_type: str  # FillType value
    status: str  # FillStatus value
    bar_index: int  # bar the fill (or cancellation) resolved on
    fill_price: float | None
    requested_price: float  # limit price (entry) / stop trigger (stop)
    estimated_slippage_bps: float
    fees: float
    reason: str  # classified outcome vocabulary


def fill_marketable_limit(
    *,
    symbol: str,
    side: Side,
    signal_close_index: int,
    bars_close: list[float],
    bars_high: list[float],
    bars_low: list[float],
    slippage_model: Slippage,
    max_entry_slippage_bps: int,
    order_shares: float,
    adv_shares: float,
    ttl_bars: NBars,
    fees: SellFees | None = None,
) -> FillRecord:
    """Marketable-limit entry on the bar AFTER the signal bar (EX-1).

    §6.3 timing rule, no exceptions: the decision bar's index is
    ``signal_close_index``; the order works from the NEXT bar onward.
    The limit price is the signal close made worse by the slippage cap
    (``max_entry_slippage_bps``), estimated with the §6.3 model — the
    marketable limit pays at most the cap, and the estimate is what the
    trade record carries as ``estimated_slippage_bps``.

    Fill semantics mirror the live path: the order fills on the first
    bar whose range touches the limit (BUY: ``low <= limit``; SELL:
    ``high >= limit``) at the limit price — a limit order never pays
    through its own limit (the §6.3 slippage estimate is an estimate,
    the limit is the commitment). If the limit is not touched within
    ``ttl_bars`` working bars (capped at the end of the bar series —
    the session close), the order is cancelled untouched, exactly like
    an unfilled live DAY order at the close (EX-1 criterion).

    Args:
        bars_*: parallel full-series arrays (the engine slices bars
            before calling; this function reads only the window after
            the signal bar — look-ahead-proof by construction).
        fees: optional sell-side fees; a BUY entry carries none (§6.3
            row 1 is SELL-side only), so pass them only for SELL
            entries to have them itemised on the record.

    Raises:
        ValueError: if the arrays are inconsistent, the order size is
            not positive, or the ADV floor check fails (R2).
    """
    if not (len(bars_close) == len(bars_high) == len(bars_low)):
        raise ValueError("bars_close/bars_high/bars_low must be parallel arrays")
    if order_shares <= 0:
        raise ValueError(f"order_shares must be > 0, got {order_shares}")

    # §6.3 slippage estimate for the record + the limit commitment.
    slip = entry_slippage_bps(order_shares, adv_shares, slippage_model)
    est_bps = min(slip.total_bps, float(max_entry_slippage_bps))
    base_price = bars_close[signal_close_index]
    limit_price = worse_price(base_price, float(max_entry_slippage_bps), side)

    first = execution_index(signal_close_index, len(bars_close))
    if first is None:
        # Signal on the last bar: no next bar exists, nothing executes —
        # the order is never even submitted (the engine will re-decide
        # on new data). Classified outcome, not a silent success.
        return FillRecord(
            symbol=symbol,
            side=side,
            fill_type=FillType.ENTRY_MARKETABLE_LIMIT,
            status=FillStatus.CANCELLED_UNTOUCHED,
            bar_index=signal_close_index,
            fill_price=None,
            requested_price=limit_price,
            estimated_slippage_bps=est_bps,
            fees=0.0,
            reason="no_next_bar",
        )

    for worked, idx in enumerate(range(first, len(bars_close)), start=1):
        if worked > ttl_bars:
            break
        touched = (
            bars_low[idx] <= limit_price
            if side is Side.BUY
            else bars_high[idx] >= limit_price
        )
        if touched:
            fees_total = 0.0
            if fees is not None:
                notional = limit_price * order_shares
                fees_total = sell_fees(notional, order_shares, fees).total_usd
            return FillRecord(
                symbol=symbol,
                side=side,
                fill_type=FillType.ENTRY_MARKETABLE_LIMIT,
                status=FillStatus.FILLED,
                bar_index=idx,
                fill_price=limit_price,
                requested_price=limit_price,
                estimated_slippage_bps=est_bps,
                fees=fees_total,
                reason="limit_touched",
            )

    return FillRecord(
        symbol=symbol,
        side=side,
        fill_type=FillType.ENTRY_MARKETABLE_LIMIT,
        status=FillStatus.CANCELLED_UNTOUCHED,
        bar_index=first + ttl_bars - 1,
        fill_price=None,
        requested_price=limit_price,
        estimated_slippage_bps=est_bps,
        fees=0.0,
        reason="ttl_expired_untouched",
    )


def fill_stop(
    *,
    symbol: str,
    side: Side,
    trigger_bar_index: int,
    bars_open: list[float],
    bars_high: list[float],
    bars_low: list[float],
    stop_price: float,
    slippage_model: Slippage,
    order_shares: float,
    adv_shares: float,
    fees: SellFees,
    gap_cap_bps: float,
) -> FillRecord:
    """Stop-market exit filled worse than the stop price (§6.3 row 4).

    The stop is stop-market ALWAYS (§4.4): guaranteed execution, the
    slippage is modelled, never skipped. Two regimes:

    - Gap: the bar OPENS beyond the stop (a fast move through it —
      §4.4 "الحركة السريعة داخل الجلسة" or the next-day open gap). The
      fill is the open, which is already worse than the stop; the gap
      is additionally capped at ``gap_cap_bps`` beyond the stop for the
      worst-case bookkeeping (the §4.4 worst-case buffer framework),
      and the cap amount is what the record carries as estimated
      slippage so the trade record never claims a better fill than the
      cap allows. The cap is a MANDATORY argument (R5): the engine
      passes the governing value from params — no default lives here.
    - No gap: the fill is the stop price made worse by the §6.3
      slippage estimate capped at ``gap_cap_bps`` (the in-session
      slippage cap).

    The position's exit side is the mirror of its entry side: a LONG
    (bought) exits on a SELL. ``side`` here is the EXIT side.

    Raises:
        ValueError: on inconsistent arrays or non-positive size, or if
            the ADV floor check fails (R2).
    """
    if not (len(bars_open) == len(bars_high) == len(bars_low)):
        raise ValueError("bars_open/bars_high/bars_low must be parallel arrays")
    if order_shares <= 0:
        raise ValueError(f"order_shares must be > 0, got {order_shares}")

    if not 0 <= trigger_bar_index < len(bars_open):
        raise ValueError(
            f"trigger_bar_index {trigger_bar_index} out of range for "
            f"{len(bars_open)} bars"
        )

    bar_open = bars_open[trigger_bar_index]
    gapped = bar_open <= stop_price if side is Side.SELL else bar_open >= stop_price

    if gapped:
        fill_price = bar_open
        gap_bps = abs(fill_price - stop_price) / stop_price * 10_000.0
        est_bps = min(gap_bps, gap_cap_bps)
        reason = "gap_through_stop"
    else:
        slip = entry_slippage_bps(order_shares, adv_shares, slippage_model)
        est_bps = min(slip.total_bps, gap_cap_bps)
        fill_price = worse_price(stop_price, est_bps, side)
        reason = "stop_slippage_model"

    notional = fill_price * order_shares
    fees_total = 0.0 if side is Side.BUY else fees_sell(notional, order_shares, fees)

    return FillRecord(
        symbol=symbol,
        side=side,
        fill_type=FillType.STOP_MARKET,
        status=FillStatus.FILLED,
        bar_index=trigger_bar_index,
        fill_price=fill_price,
        requested_price=stop_price,
        estimated_slippage_bps=est_bps,
        fees=fees_total,
        reason=reason,
    )


def fill_eod_close(
    *,
    symbol: str,
    side: Side,
    bar_index: int,
    bar_close: float,
    slippage_model: Slippage,
    max_entry_slippage_bps: int,
    order_shares: float,
    adv_shares: float,
    fees: SellFees,
) -> FillRecord:
    """End-of-day flatten fill at the session-close bar (§4.4 EOD flat).

    The live mandate forbids overnight positions (``allow_overnight``
    false — EOD Flat is mandatory): every open lot is closed at the
    ``eod_flatten_time_et`` bar (or the session's last bar on half
    days). The fill price mirrors the §6.3 conservative booking of the
    smart-exit closes: the bar close made worse by the
    ``max_entry_slippage_bps`` cap (a market order into the close), with
    the estimated slippage capped the same way. Sell-side fees are
    itemised exactly like every other exit.

    Raises:
        ValueError: on non-positive size.
    """
    if order_shares <= 0:
        raise ValueError(f"order_shares must be > 0, got {order_shares}")

    slip = entry_slippage_bps(order_shares, adv_shares, slippage_model)
    est_bps = min(slip.total_bps, float(max_entry_slippage_bps))
    fill_price = worse_price(bar_close, float(max_entry_slippage_bps), side)
    notional = fill_price * order_shares
    fees_total = 0.0 if side is Side.BUY else fees_sell(notional, order_shares, fees)

    return FillRecord(
        symbol=symbol,
        side=side,
        fill_type=FillType.EOD_FLATTEN,
        status=FillStatus.FILLED,
        bar_index=bar_index,
        fill_price=fill_price,
        requested_price=bar_close,
        estimated_slippage_bps=est_bps,
        fees=fees_total,
        reason="eod_flatten",
    )


def fees_sell(notional: float, shares: float, fees: SellFees) -> float:
    """Sell-side fees total for an exit (the §6.3 fees are sell-only)."""
    from backtester.costs import sell_fees

    return sell_fees(notional, shares, fees).total_usd
