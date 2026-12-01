"""Tests for shared/asset_types.py — the single resolve_asset_type helper."""

from __future__ import annotations

from shared.asset_types import resolve_asset_type


def test_explicit_asset_type_is_trusted() -> None:
    """A valid explicit asset_type is returned as-is."""
    assert resolve_asset_type("2222", "gulf_stock") == "gulf_stock"
    assert resolve_asset_type("AAPL", "us_stock") == "us_stock"
    assert resolve_asset_type("BTCUSDT", "crypto") == "crypto"


def test_crypto_suffixes() -> None:
    """Symbols ending in a crypto quote suffix resolve to crypto."""
    assert resolve_asset_type("BTCUSDT") == "crypto"
    assert resolve_asset_type("ETHUSDC") == "crypto"
    assert resolve_asset_type("SOLBUSD") == "crypto"
    assert resolve_asset_type("DOGEUSD") == "crypto"


def test_numeric_symbols_are_gulf_stocks() -> None:
    """Numeric-only symbols (Saudi/Gulf stocks) resolve to gulf_stock."""
    assert resolve_asset_type("2222") == "gulf_stock"
    assert resolve_asset_type("7010") == "gulf_stock"
    assert resolve_asset_type("1120") == "gulf_stock"


def test_unknown_symbol_defaults_to_stock() -> None:
    """Symbols with no known suffix default to stock."""
    assert resolve_asset_type("AAPL") == "stock"
    assert resolve_asset_type("MSFT") == "stock"


def test_symbol_normalization() -> None:
    """Slashes and dashes are stripped before classification."""
    assert resolve_asset_type("BTC/USDT") == "crypto"
    assert resolve_asset_type("btcusdt") == "crypto"
