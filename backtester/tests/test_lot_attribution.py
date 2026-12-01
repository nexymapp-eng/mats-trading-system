"""P1-3-F1 lot-attribution test — the stop closes ITS OWN lot.

EXP-001's recorded data showed 575/575 "winners" whose exit price sat
above the recorded entry — impossible for any single lot under stop-only
exits. Root cause: ``_Ledger.close_position`` popped the OLDEST lot while
the stop fired on a SPECIFIC one. This test pins the fix: two concurrent
lots at different entry prices, the HIGHER-entry lot's stop triggers
first, and the closed trade must pair with that lot's own entry (a loss,
never a phantom gain) while the lower lot stays open.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from core.compliance.gate import REVIEW_APPROVED, GateReviewRecord
from core.config.params import load_params

from backtester.engine import BarData, run_backtest

REPO_PARAMS = __import__("pathlib").Path(__file__).resolve().parents[2] / "params.yaml"
ADV = 20_000_000.0
N_BARS = 78  # one full session


def _timeline() -> list[datetime]:
    base = datetime(2026, 9, 14, 13, 30, tzinfo=UTC)
    return [base + timedelta(minutes=5 * i) for i in range(N_BARS)]


def _scenario() -> BarData:
    """Lot A enters ~100.00 (bar 14), lot B ~101.50 (bar 40); bar 45's low
    pierces only lot B's stop."""
    stamps = _timeline()
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    for i in range(N_BARS):
        if i <= 14:
            close = 100.0
        elif i <= 40:
            close = 100.0 + (i - 14) * (1.5 / 26.0)
        elif i <= 44:
            close = 101.5
        elif i == 45:
            close = 101.2
        else:
            close = 101.2
        open_ = closes[-1] if closes else close
        if i == 41:
            open_ = 101.5  # lot B fills at its designed level
        if i == 45:
            open_ = 101.3
            high, low = 101.45, 101.0  # pierces lot B's stop, not lot A's
        else:
            high = max(open_, close) + 0.01
            low = min(open_, close) - 0.01
        opens.append(open_)
        highs.append(high)
        lows.append(low)
        closes.append(close)
    scores = [50.0] * N_BARS
    scores[14] = 75.0
    scores[40] = 75.0
    return BarData(
        symbol="TEST",
        close_ts=tuple(stamps),
        opens=tuple(opens),
        highs=tuple(highs),
        lows=tuple(lows),
        closes=tuple(closes),
        scores=tuple(scores),
    )


def _review() -> GateReviewRecord:
    return GateReviewRecord(
        status=REVIEW_APPROVED,
        next_review_due=datetime(2026, 9, 18, tzinfo=UTC).date() + timedelta(days=30),
        source_url="lot-attribution://approved",
    )


def test_stop_closes_its_own_lot_not_the_oldest() -> None:
    params = load_params(REPO_PARAMS)
    # The surviving lot must still be open at the tape end, so the P1-5-R4
    # EOD flatten is disabled here (covered separately by test_eod_flatten.py).
    result = run_backtest(
        _scenario(), params, _review(), adv_shares=ADV, eod_flatten=False
    )

    # Two lots opened; exactly one stop-fired (lot B); lot A stays open.
    assert len(result.trades) == 1
    assert len(result.open_positions) == 1
    trade = result.trades[0]
    remaining = result.open_positions[0]

    # The closed trade is the HIGH-entry lot (bar-41 fill): its stop fired.
    assert trade.entry_fill.bar_index == 41
    # A true stop-only exit cannot sit above its own entry — no phantom win.
    assert trade.pnl < 0
    # The surviving lot is the LOW-entry one (bar-15 fill).
    assert remaining.entry_fill.bar_index == 15
