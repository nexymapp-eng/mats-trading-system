"""P1-5-R4 EOD-flatten fidelity tests (live no-overnight mandate).

The live system mandates EOD flat (allow_overnight=False, flatten 15:45 ET).
The replay now mirrors it: every open lot is closed at the first bar whose
close instant is 15:45 ET or later, or at the session's last bar (half-day
safety). The fill books the bar close made worse by the entry slippage cap,
mirroring the conservative smart-exit close convention.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from core.compliance.gate import REVIEW_APPROVED, GateReviewRecord
from core.config.params import load_params
from core.strategy.rules_engine import Side

from backtester.engine import BarData, run_backtest
from backtester.fills import FillStatus, FillType, fill_eod_close

REPO_PARAMS = Path(__file__).resolve().parents[2] / "params.yaml"
ADV = 20_000_000.0


def _review() -> GateReviewRecord:
    return GateReviewRecord(
        status=REVIEW_APPROVED,
        next_review_due=datetime(2026, 9, 18, tzinfo=UTC).date() + timedelta(days=30),
        source_url="eod-flatten://approved",
    )


def _flat_day(bars: int = 78) -> BarData:
    base = datetime(2026, 9, 14, 13, 30, tzinfo=UTC)
    stamps = [base + timedelta(minutes=5 * i) for i in range(bars)]
    closes = [10.0 if i % 2 == 0 else 10.1 for i in range(bars)]
    scores = [75.0 if i == 14 else 50.0 for i in range(bars)]
    return BarData(
        symbol="TEST",
        close_ts=tuple(stamps),
        opens=tuple(closes),
        highs=tuple(closes),
        lows=tuple(closes),
        closes=tuple(closes),
        scores=tuple(scores),
    )


def test_fill_eod_close_books_the_capped_close() -> None:
    params = load_params(REPO_PARAMS)
    fill = fill_eod_close(
        symbol="TEST",
        side=Side.SELL,
        bar_index=74,
        bar_close=100.0,
        slippage_model=params.costs.slippage,
        max_entry_slippage_bps=params.execution.max_entry_slippage_bps,
        order_shares=10.0,
        adv_shares=ADV,
        fees=params.costs.sell_fees,
    )

    assert fill.status == FillStatus.FILLED
    assert fill.fill_type == FillType.EOD_FLATTEN
    assert fill.reason == "eod_flatten"
    assert fill.bar_index == 74
    assert fill.requested_price == 100.0
    assert fill.fill_price == pytest.approx(99.85)  # close - 15 bps cap
    assert 0.0 < fill.estimated_slippage_bps <= 15.0
    assert fill.fees > 0.0


def test_fill_eod_close_buy_side_charges_no_sell_fees() -> None:
    params = load_params(REPO_PARAMS)
    fill = fill_eod_close(
        symbol="TEST",
        side=Side.BUY,
        bar_index=0,
        bar_close=100.0,
        slippage_model=params.costs.slippage,
        max_entry_slippage_bps=params.execution.max_entry_slippage_bps,
        order_shares=10.0,
        adv_shares=ADV,
        fees=params.costs.sell_fees,
    )

    assert fill.fees == 0.0


def test_fill_eod_close_rejects_non_positive_shares() -> None:
    params = load_params(REPO_PARAMS)
    with pytest.raises(ValueError, match="order_shares must be > 0"):
        fill_eod_close(
            symbol="TEST",
            side=Side.SELL,
            bar_index=0,
            bar_close=100.0,
            slippage_model=params.costs.slippage,
            max_entry_slippage_bps=params.execution.max_entry_slippage_bps,
            order_shares=0.0,
            adv_shares=ADV,
            fees=params.costs.sell_fees,
        )


def test_default_replay_flattens_survivors_at_1545() -> None:
    params = load_params(REPO_PARAMS)
    result = run_backtest(_flat_day(), params, _review(), adv_shares=ADV)

    # A winner that never stops and never triggers the sweep is carried to
    # the 15:45 flatten bar and closed there - nothing survives overnight.
    assert len(result.trades) == 1
    assert len(result.open_positions) == 0
    trade = result.trades[0]
    assert trade.entry_fill.bar_index == 16
    assert trade.exit_fill.reason == "eod_flatten"
    # Bar 74 opens 15:40 ET: its close instant is the first 15:45 flag.
    assert trade.exit_fill.bar_index == 74
    assert trade.exit_fill.fill_price == pytest.approx(9.985)  # 10.0 - 15 bps


def test_flatten_disabled_keeps_the_legacy_open_position() -> None:
    params = load_params(REPO_PARAMS)
    result = run_backtest(
        _flat_day(), params, _review(), adv_shares=ADV, eod_flatten=False
    )

    assert len(result.trades) == 0
    assert len(result.open_positions) == 1
    assert result.open_positions[0].entry_fill.bar_index == 16


def test_last_bar_of_the_tape_still_flattens() -> None:
    params = load_params(REPO_PARAMS)
    result = run_backtest(_flat_day(bars=20), params, _review(), adv_shares=ADV)

    # Half-day safety: the tape's last bar flattens even before 15:45 ET.
    assert len(result.trades) == 1
    assert len(result.open_positions) == 0
    trade = result.trades[0]
    assert trade.exit_fill.reason == "eod_flatten"
    assert trade.exit_fill.bar_index == 19
    assert trade.exit_fill.fill_price == pytest.approx(10.1 * (1.0 - 15.0 / 10000.0))
