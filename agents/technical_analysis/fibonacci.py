"""Fibonacci retracement and extension level calculator.

Pure Python math -- no external library needed.
Retracement ratios: 0.236, 0.382, 0.5, 0.618, 0.786
Extension ratios: 1.272, 1.618
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from shared.logger import log

AGENT_NAME = "technical_analysis"

# Standard Fibonacci ratios
RETRACEMENT_RATIOS: list[Decimal] = [
    Decimal("0.236"),
    Decimal("0.382"),
    Decimal("0.500"),
    Decimal("0.618"),
    Decimal("0.786"),
]

EXTENSION_RATIOS: list[Decimal] = [
    Decimal("1.272"),
    Decimal("1.618"),
]


@dataclass
class FibonacciResult:
    """Internal structure produced by calculate_fibonacci().

    Matches FibonacciResult entity in data-model.md.
    """

    trend: str  # "uptrend" or "downtrend"
    retracement: dict[str, Decimal] = field(default_factory=dict)
    extension: dict[str, Decimal] = field(default_factory=dict)


def calculate_fibonacci(
    high: Decimal,
    low: Decimal,
    trend: str,
) -> FibonacciResult:
    """Calculate Fibonacci retracement and extension levels.

    For uptrend: retracement levels are below the high.
    For downtrend: retracement levels are above the low.

    Args:
        high: Highest price in the range.
        low: Lowest price in the range.
        trend: "uptrend" or "downtrend".

    Returns:
        FibonacciResult with retracement and extension levels.
    """
    # Validate inputs: high must be >= low for meaningful Fibonacci levels.
    if high < low:
        high, low = low, high
    diff = high - low

    retracement: dict[str, Decimal] = {}
    extension: dict[str, Decimal] = {}

    if trend == "uptrend":
        # Retracement: levels below the high
        for ratio in RETRACEMENT_RATIOS:
            level = high - (diff * ratio)
            retracement[str(ratio)] = level

        # Extension: levels above the high
        for ratio in EXTENSION_RATIOS:
            level = high + (diff * (ratio - Decimal("1")))
            extension[str(ratio)] = level

    else:
        # Downtrend: retracement levels are above the low
        for ratio in RETRACEMENT_RATIOS:
            level = low + (diff * ratio)
            retracement[str(ratio)] = level

        # Extension: levels below the low
        for ratio in EXTENSION_RATIOS:
            level = low - (diff * (ratio - Decimal("1")))
            extension[str(ratio)] = level

    result = FibonacciResult(
        trend=trend,
        retracement=retracement,
        extension=extension,
    )

    log(
        "INFO",
        AGENT_NAME,
        "Fibonacci levels calculated",
        trend=trend,
        high=str(high),
        low=str(low),
        retracement_count=len(retracement),
        extension_count=len(extension),
    )

    return result
