"""Realistic cost model — sell-side fees + entry slippage (§6.3, FIX-B2).

"حتى لا يكذب عليك الـ backtest" (§6.3): every cost below is applied for
real on the historical path, never approximated away.

Models (Master Plan §6.3 table, verbatim):

- Sell fees: SEC fee per million dollars of sell notional + TAF per
  share, capped per order (the §6.3 figures — values live in the
  params ``costs`` block) — SELL-side only; a BUY entry carries zero
  regulatory fees (FIX-B2).
- Entry slippage: half-spread + size impact,
  ``slippage_bps = base + k * (order_size / ADV) ** 0.5`` where ``base``
  is the params half-spread contribution (``base_spread_bps`` — the
  conservative reading: the quoted spread is twice this figure) and
  ``k`` the size-impact coefficient. ``sec_fee_per_million`` and
  ``taf_per_share`` are the §6.3 literal figures;
  ``taf_max_per_order``, ``base_spread_bps`` and ``k_size_impact`` are
  the P1-2 later-1 constants fixed by the documented owner decision of
  2026-09-16.

R5: every constant comes from ``params.yaml`` (block ``costs``) through
the mandatory ``SellFees``/``Slippage`` arguments — zero magic numbers
in this module. Purity (C1/C6): no DB, HTTP, files or clock — identical
inputs yield identical costs, so the P1-8 cost-stress reruns (spread x2,
slippage x3) simply pass scaled copies of the params models.

Fail-closed (R2): a name whose ADV is below the §7.5 calibration floor
(``adv_min_shares``, 10M shares) is refused instead of receiving an
uncalibrated slippage estimate; non-positive sizes/notionals are caller
bugs and raise a classified ``ValueError``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.strategy.rules_engine import Side

if TYPE_CHECKING:
    from core.config.params import SellFees, Slippage

__all__ = [
    "EntrySlippageBreakdown",
    "SellFeesBreakdown",
    "entry_slippage_bps",
    "sell_fees",
    "worse_price",
]

# Unit conversions, not model constants: 1 bp = 1e-4 of price, and the
# SEC fee is quoted per million dollars of notional.
_BPS = 10_000.0
_MILLION = 1_000_000.0


@dataclass(frozen=True)
class SellFeesBreakdown:
    """§6.3 sell-side regulatory fees, itemised for the trade record."""

    sec_fee_usd: float
    taf_usd: float
    total_usd: float


@dataclass(frozen=True)
class EntrySlippageBreakdown:
    """§6.3 entry slippage estimate, itemised for the trade record.

    ``total_bps`` is the value the engine stamps into
    ``FillRecord.estimated_slippage_bps`` (FIX-B2 fingerprint).
    """

    spread_bps: float
    impact_bps: float
    total_bps: float


def sell_fees(notional_usd: float, shares: float, fees: SellFees) -> SellFeesBreakdown:
    """Sell-side fees applied for real (§6.3 row 1).

    SEC fee = notional * (``sec_fee_per_million`` / million); TAF =
    shares * ``taf_per_share`` capped at ``taf_max_per_order`` per order.

    Raises:
        ValueError: on non-positive notional or share count (a zero or
            negative sell is a caller bug, not a zero-fee event — R2).
    """
    if notional_usd <= 0:
        raise ValueError(f"sell notional must be > 0, got {notional_usd}")
    if shares <= 0:
        raise ValueError(f"sell shares must be > 0, got {shares}")
    sec_fee = notional_usd * fees.sec_fee_per_million / _MILLION
    taf = min(shares * fees.taf_per_share, fees.taf_max_per_order)
    return SellFeesBreakdown(sec_fee_usd=sec_fee, taf_usd=taf, total_usd=sec_fee + taf)


def entry_slippage_bps(
    order_shares: float, adv_shares: float, slippage: Slippage
) -> EntrySlippageBreakdown:
    """Entry slippage estimate: half-spread + size impact (§6.3 row 2).

    ``slippage_bps = base + k * (order_size / ADV) ** 0.5`` — the §6.3
    formula verbatim; ``base`` is the half-spread contribution and the
    square-root term the size impact over average daily volume.

    Raises:
        ValueError: if ADV is below the §7.5 calibration floor
            (``slippage.adv_min_shares``) — fail-closed (R2): the model
            refuses to emit a number for an uncalibrated name — or on a
            non-positive order size.
    """
    if order_shares <= 0:
        raise ValueError(f"order size must be > 0 shares, got {order_shares}")
    if adv_shares < slippage.adv_min_shares:
        raise ValueError(
            f"ADV {adv_shares} below calibration floor "
            f"{slippage.adv_min_shares} shares — slippage model refuses "
            "an uncalibrated estimate (R2)"
        )
    impact_bps = slippage.k_size_impact * math.sqrt(order_shares / adv_shares)
    return EntrySlippageBreakdown(
        spread_bps=slippage.base_spread_bps,
        impact_bps=impact_bps,
        total_bps=slippage.base_spread_bps + impact_bps,
    )


def worse_price(price: float, adverse_bps: float, side: Side) -> float:
    """Price made worse by ``adverse_bps`` in the trade's own direction.

    A BUY pays more (ask drift), a SELL receives less (bid drift) — the
    universal adverse-move convention used for entry slippage and the
    stop-fill cap (§6.3 row 4 / §4.4 worst-case buffer).

    Raises:
        ValueError: on a non-positive price or negative bps (a negative
            adverse move would be a favourable one — never a model
            input).
    """
    if price <= 0:
        raise ValueError(f"price must be > 0, got {price}")
    if adverse_bps < 0:
        raise ValueError(f"adverse bps must be >= 0, got {adverse_bps}")
    if side is Side.BUY:
        return price * (1.0 + adverse_bps / _BPS)
    return price * (1.0 - adverse_bps / _BPS)
