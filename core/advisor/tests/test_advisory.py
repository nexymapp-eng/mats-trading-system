"""Unit tests for the advisory ledger (P0-13, FIX-A9).

Covers: record assembly (happy / invalid), daily-budget enforcement
(the 300-request ceiling from params.yaml), and the INSERT-only writer
(DBAPI duck-typed double — MagicMock-facade, MEM-013). Names avoid
I/O-token substrings (MEM-030).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from core.advisor.advisory import (
    ADVISORY_TABLE,
    AdvisoryBudgetExhausted,
    AdvisoryRecord,
    build_advisory_record,
    check_daily_budget,
    write_advisory_log,
)
from core.config.params import load_params

# ---------------------------------------------------------------------------
# build_advisory_record
# ---------------------------------------------------------------------------


def test_build_record_happy_path() -> None:
    record = build_advisory_record(
        signal_id=None,
        symbol="AAPL",
        advisory_direction="bullish",
        advisory_confidence=62.5,
        why_wrong="earnings may already be priced in",
    )
    assert isinstance(record, AdvisoryRecord)
    assert record.symbol == "AAPL"
    assert record.advisory_direction == "bullish"
    assert record.advisory_confidence == Decimal("62.5")
    assert record.why_wrong == "earnings may already be priced in"
    assert record.signal_id is None


def test_build_record_rejects_empty_symbol() -> None:
    with pytest.raises(ValueError, match="symbol"):
        build_advisory_record(
            signal_id=None,
            symbol="",
            advisory_direction="neutral",
            advisory_confidence=50,
            why_wrong="",
        )


def test_build_record_rejects_unknown_direction() -> None:
    with pytest.raises(ValueError, match="advisory_direction"):
        build_advisory_record(
            signal_id=None,
            symbol="AAPL",
            advisory_direction="sideways",
            advisory_confidence=50,
            why_wrong="",
        )


@pytest.mark.parametrize("confidence", [-0.01, 100.01])
def test_build_record_rejects_confidence_outside_range(confidence: float) -> None:
    with pytest.raises(ValueError, match="advisory_confidence"):
        build_advisory_record(
            signal_id=None,
            symbol="AAPL",
            advisory_direction="neutral",
            advisory_confidence=confidence,
            why_wrong="",
        )


def test_build_record_accepts_confidence_at_both_bounds() -> None:
    lo = build_advisory_record(
        signal_id=None,
        symbol="AAPL",
        advisory_direction="very_bearish",
        advisory_confidence=0,
        why_wrong="",
    )
    hi = build_advisory_record(
        signal_id=None,
        symbol="AAPL",
        advisory_direction="very_bullish",
        advisory_confidence=100,
        why_wrong="",
    )
    assert lo.advisory_confidence == Decimal("0")
    assert hi.advisory_confidence == Decimal("100")


# ---------------------------------------------------------------------------
# check_daily_budget — ceiling from params.yaml (R5)
# ---------------------------------------------------------------------------


def test_params_daily_budget_is_three_hundred() -> None:
    """The 300-request ceiling is the value in params.yaml, not a literal
    in the kernel (R5). The kernel just compares used vs. the configured
    limit."""
    params = load_params()
    assert params.ai_advisor.daily_budget_requests == 300
    assert params.ai_advisor.writes_to_decision_path is False
    assert params.strategy.uses_ai_signal is False


def test_budget_allows_requests_strictly_below_the_limit() -> None:
    check_daily_budget(used=0, limit=300)
    check_daily_budget(used=299, limit=300)


def test_budget_exhausts_at_the_limit() -> None:
    with pytest.raises(AdvisoryBudgetExhausted, match="300/300"):
        check_daily_budget(used=300, limit=300)


def test_budget_exhausts_when_limit_is_zero() -> None:
    """A zero ceiling disables the advisor entirely."""
    with pytest.raises(AdvisoryBudgetExhausted, match="0/0"):
        check_daily_budget(used=0, limit=0)


def test_budget_rejects_negative_arguments() -> None:
    with pytest.raises(ValueError, match="used"):
        check_daily_budget(used=-1, limit=300)
    with pytest.raises(ValueError, match="limit"):
        check_daily_budget(used=0, limit=-1)


# ---------------------------------------------------------------------------
# write_advisory_log — INSERT-only, duck-typed DBAPI
# ---------------------------------------------------------------------------


def _make_conn() -> tuple[MagicMock, list[tuple[str, Any]]]:
    """MagicMock-facade DBAPI double (MEM-013: no hand-rolled query builder)."""
    executed: list[tuple[str, Any]] = []
    cursor = MagicMock()
    cursor.execute.side_effect = lambda sql, params=None: executed.append((sql, params))
    cursor.__enter__.return_value = cursor
    cursor.__exit__.return_value = None
    conn = MagicMock()
    conn.cursor.return_value = cursor
    return conn, executed


def test_writer_issues_a_single_insert_and_commits() -> None:
    conn, executed = _make_conn()
    record = build_advisory_record(
        signal_id=UUID("00000000-0000-0000-0000-000000000001"),
        symbol="MSFT",
        advisory_direction="bearish",
        advisory_confidence=55,
        why_wrong="macro headwind",
    )
    write_advisory_log(conn, record)

    assert len(executed) == 1
    sql, params = executed[0]
    assert sql.startswith(f"INSERT INTO {ADVISORY_TABLE}")
    assert "UPDATE" not in sql
    assert "DELETE" not in sql
    assert params == (
        UUID("00000000-0000-0000-0000-000000000001"),
        "MSFT",
        "bearish",
        Decimal("55"),
        "macro headwind",
    )
    conn.commit.assert_called_once()
    conn.rollback.assert_not_called()
