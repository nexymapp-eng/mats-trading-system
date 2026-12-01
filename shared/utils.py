"""Shared utility functions for MATS."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation


def safe_decimal(value: object, default: Decimal = Decimal("0")) -> Decimal:
    """Safely convert any value to Decimal without raising exceptions.

    Handles None, empty strings, scientific notation, commas,
    percentage strings, and other edge cases that would cause
    ``Decimal(str(value))`` to raise ``ConversionSyntax``.

    Args:
        value: Any value to convert.
        default: Value to return if conversion fails.

    Returns:
        Decimal representation of value, or default if conversion fails.
    """
    if value is None:
        return default
    try:
        cleaned = str(value).replace(",", "").strip()
        if not cleaned or cleaned.lower() in ("none", "null", "n/a", "nan", ""):
            return default
        if cleaned.endswith("%"):
            cleaned = cleaned[:-1]
        result = Decimal(cleaned)
        if not result.is_finite():
            return default
        return result
    except (InvalidOperation, ValueError, TypeError):
        return default
