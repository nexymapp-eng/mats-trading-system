"""AAOIFI financial ratio screening using yfinance.

Implements thresholds for Debt-to-Equity (< 33%), Interest Income (< 5%),
and Cash + Receivables (< 33% of total assets).
"""

from __future__ import annotations

import concurrent.futures
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from shared.logger import log

AAOIFI_DEBT_TO_EQUITY_MAX = Decimal("0.33")
AAOIFI_INTEREST_INCOME_MAX_PCT = Decimal("0.05")
AAOIFI_CASH_RECEIVABLES_MAX_PCT = Decimal("0.33")
YFINANCE_TIMEOUT_SECONDS = 10

# Shared executor reused across all financial data fetches to avoid
# creating a new ThreadPoolExecutor per call.
_FINANCIAL_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=8,
    thread_name_prefix="mats-shariah-fin",
)


class FinancialData(BaseModel):
    """Raw financial data required for AAOIFI screening."""

    total_debt: Decimal
    total_equity: Decimal
    total_revenue: Decimal
    interest_expense: Decimal
    cash_and_receivables: Decimal
    total_assets: Decimal


class FilterResult(BaseModel):
    """Result of the financial ratio screening."""

    is_haram: bool
    reason: str | None
    debt_to_equity: Decimal | None
    interest_income_pct: Decimal | None
    cash_receivables_pct: Decimal | None


def _extract_financial_data(symbol: str) -> FinancialData | None:
    """Synchronous internal function to fetch from yfinance."""
    import yfinance as yf

    ticker = yf.Ticker(symbol)

    try:
        info: dict[str, Any] = ticker.info
        keys = [
            "totalDebt",
            "totalStockholderEquity",
            "totalRevenue",
            "interestExpense",
            "cashAndShortTermInvestments",
            "totalAssets",
        ]

        for key in keys:
            if info.get(key) is None:
                log(
                    "WARNING",
                    "shariah_compliance",
                    f"Missing financial key '{key}' for {symbol}",
                )
                return None

        return FinancialData(
            total_debt=Decimal(str(info["totalDebt"])),
            total_equity=Decimal(str(info["totalStockholderEquity"])),
            total_revenue=Decimal(str(info["totalRevenue"])),
            interest_expense=Decimal(str(info["interestExpense"])),
            cash_and_receivables=Decimal(str(info["cashAndShortTermInvestments"])),
            total_assets=Decimal(str(info["totalAssets"])),
        )
    except Exception as exc:
        log(
            "ERROR",
            "shariah_compliance",
            f"Failed to extract financial data for {symbol}: {exc}",
        )
        return None


def fetch_financial_data(symbol: str) -> FinancialData | None:
    """Fetch financial data for a stock with a timeout."""
    future = _FINANCIAL_EXECUTOR.submit(_extract_financial_data, symbol)
    try:
        return future.result(timeout=YFINANCE_TIMEOUT_SECONDS)
    except concurrent.futures.TimeoutError:
        log(
            "ERROR",
            "shariah_compliance",
            f"yfinance timeout fetching data for {symbol}",
        )
        return None
    except Exception as exc:
        log(
            "ERROR",
            "shariah_compliance",
            f"yfinance fetch error for {symbol}: {exc}",
        )
        return None


def check_financial_ratios(
    data: FinancialData | None, asset_type: str = "stock"
) -> FilterResult:
    """Screen financial data against AAOIFI thresholds."""
    if asset_type == "crypto":
        return FilterResult(
            is_haram=False,
            reason="Crypto asset - financial ratio screening not applicable",
            debt_to_equity=None,
            interest_income_pct=None,
            cash_receivables_pct=None,
        )

    if data is None:
        return FilterResult(
            is_haram=True,
            reason=(
                "Financial data unavailable - cannot verify compliance. "
                "Asset blocked until manually reviewed."
            ),
            debt_to_equity=None,
            interest_income_pct=None,
            cash_receivables_pct=None,
        )

    try:
        debt_to_equity = (
            data.total_debt / data.total_equity
            if data.total_equity > 0
            else Decimal("1.0")
        )
        interest_income_pct = (
            data.interest_expense / data.total_revenue
            if data.total_revenue > 0
            else Decimal("0.0")
        )
        cash_receivables_pct = (
            data.cash_and_receivables / data.total_assets
            if data.total_assets > 0
            else Decimal("1.0")
        )

        reasons: list[str] = []
        is_haram = False

        if debt_to_equity >= AAOIFI_DEBT_TO_EQUITY_MAX:
            is_haram = True
            reasons.append(f"Debt-to-Equity is {debt_to_equity:.2%} (Limit: < 33%)")

        if interest_income_pct >= AAOIFI_INTEREST_INCOME_MAX_PCT:
            is_haram = True
            reasons.append(
                f"Interest Income is {interest_income_pct:.2%} (Limit: < 5%)"
            )

        if cash_receivables_pct >= AAOIFI_CASH_RECEIVABLES_MAX_PCT:
            is_haram = True
            reasons.append(
                f"Cash+Receivables is {cash_receivables_pct:.2%} (Limit: < 33%)"
            )

        return FilterResult(
            is_haram=is_haram,
            reason="; ".join(reasons) if is_haram else None,
            debt_to_equity=debt_to_equity,
            interest_income_pct=interest_income_pct,
            cash_receivables_pct=cash_receivables_pct,
        )
    except Exception as exc:
        return FilterResult(
            is_haram=True,
            reason=f"Failed to calculate financial ratios: {exc}",
            debt_to_equity=None,
            interest_income_pct=None,
            cash_receivables_pct=None,
        )
