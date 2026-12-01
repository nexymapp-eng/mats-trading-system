"""Single source of truth for asset-type resolution in MATS.

Historically each agent (orchestrator main/scanner/position_monitor and the
risk-management smart_exit) carried its own copy of ``_resolve_asset_type``
with subtly different symbol-suffix lists — a drift trap. This module is the
one implementation; agents import it instead of re-implementing.

Rules (highest priority first):
1. An explicit, known ``asset_type`` is trusted as-is.
2. Symbols ending in a crypto quote suffix (USDT, USDC, BUSD, FDUSD, TUSD,
   DAI, USDS, USD) are crypto.
3. Numeric-only symbols (e.g. ``2222``, ``7010``) are Saudi/Gulf stocks.
4. Everything else defaults to ``stock``.
"""

from __future__ import annotations

_CRYPTO_SUFFIXES = (
    "USDT",
    "USDC",
    "BUSD",
    "FDUSD",
    "TUSD",
    "DAI",
    "USDS",
    "USD",
)


def resolve_asset_type(symbol: str, asset_type: str | None = None) -> str:
    """Infer the asset type for a symbol, falling back to ``stock``.

    Args:
        symbol: Trading symbol (e.g. ``BTCUSDT``, ``AAPL``, ``2222``).
        asset_type: Explicit asset type when known — returned as-is if valid.

    Returns:
        One of ``crypto``, ``gulf_stock``, ``us_stock``, or ``stock``.
    """
    if asset_type and asset_type in ("crypto", "stock", "us_stock", "gulf_stock"):
        return asset_type

    upper_symbol = symbol.upper().replace("/", "").replace("-", "")
    if any(upper_symbol.endswith(s) for s in _CRYPTO_SUFFIXES):
        return "crypto"

    # Numeric-only symbols (e.g. 2222, 7010, 1120) are Saudi/Gulf stocks
    if upper_symbol.isdigit():
        return "gulf_stock"

    return "stock"
