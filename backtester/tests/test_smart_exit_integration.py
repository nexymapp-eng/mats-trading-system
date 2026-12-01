"""P1-5-R2 engine integration — the restored profit-taking exit.

The stop-only engine could NEVER close a winning trade (every exit sat at
or below its stop). This scenario crafts the legacy smart-exit's full
confluence and pins the first TRUE winner: a crash buries OBV below the
volume SMA (volume_divergence armed), a steep recovery drives RSI(14)
overbought, a bearish engulfing at the top adds the pattern points, and
the 65-score ``exit_now`` closes the lot via a marketable-limit SELL one
bar later — far above the stop the old engine would have waited for.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from core.compliance.gate import REVIEW_APPROVED, GateReviewRecord
from core.config.params import load_params

from backtester.engine import BarData, run_backtest

REPO_PARAMS = Path(__file__).resolve().parents[2] / "params.yaml"
ADV = 20_000_000.0
N_BARS = 78


def _timeline() -> list[datetime]:
    base = datetime(2026, 9, 14, 13, 30, tzinfo=UTC)
    return [base + timedelta(minutes=5 * i) for i in range(N_BARS)]


def _scenario() -> BarData:
    stamps = _timeline()
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    volumes: list[float] = []
    prev_close: float | None = None
    for i in range(N_BARS):
        if i <= 19:  # the crash — heavy down-volume buries OBV
            close = 100.0 - i * 0.5
            volume = 5000.0
        elif i <= 29:  # base — tiny volume
            close = 90.0 + (i - 19) * 0.5
            volume = 100.0
        elif i == 30:  # the entry signal bar
            close = 95.0
            volume = 100.0
        elif i <= 64:  # the long recovery — Wilder RSI climbs past 75
            close = 95.0 + (i - 30) * 0.3
            volume = 100.0
        elif i == 65:  # bearish engulfing at the top — the decision bar
            close = 104.4
            volume = 100.0
        else:
            close = 104.3
            volume = 100.0
        open_ = prev_close if prev_close is not None else close
        if i == 64:
            open_, high, low = 104.9, 105.3, 104.8  # green body 104.9→105.2
        elif i == 65:
            open_, high, low = 105.4, 105.5, 104.3  # engulfs 64's body
        else:
            high = max(open_, close) + 0.1
            low = min(open_, close) - 0.1
        opens.append(open_)
        highs.append(high)
        lows.append(low)
        closes.append(close)
        volumes.append(volume)
        prev_close = close
    scores = [50.0] * N_BARS
    scores[30] = 75.0  # the single entry signal
    return BarData(
        symbol="TEST",
        close_ts=tuple(stamps),
        opens=tuple(opens),
        highs=tuple(highs),
        lows=tuple(lows),
        closes=tuple(closes),
        scores=tuple(scores),
        volumes=tuple(volumes),
    )


def _review() -> GateReviewRecord:
    return GateReviewRecord(
        status=REVIEW_APPROVED,
        next_review_due=datetime(2026, 9, 18, tzinfo=UTC).date() + timedelta(days=30),
        source_url="smart-exit-integration://approved",
    )


def test_smart_exit_closes_a_true_winner_above_its_stop() -> None:
    params = load_params(REPO_PARAMS)
    result = run_backtest(_scenario(), params, _review(), adv_shares=ADV)

    # Exactly one round trip: the smart-exit close, not a stop.
    assert len(result.trades) == 1
    assert len(result.open_positions) == 0
    trade = result.trades[0]
    assert trade.entry_fill.fill_price is not None
    assert trade.exit_fill.fill_price is not None
    assert trade.entry_fill.bar_index == 31
    # The marketable-limit SELL filled one bar after the decision bar 65.
    assert trade.exit_fill.bar_index == 66
    # THE restored half: the exit sits far above the entry's stop —
    # under the stop-only engine this trade could only have lost.
    assert trade.exit_fill.fill_price > trade.entry_fill.fill_price
    assert trade.pnl > 0
    # Sell-side fees are itemised on the exit record (§6.3 row 1).
    assert trade.exit_fill.fees > 0


def test_smart_exit_disabled_lets_the_eod_flatten_own_the_exit() -> None:
    params = load_params(REPO_PARAMS)
    result = run_backtest(
        _scenario(), params, _review(), adv_shares=ADV, smart_exit=False
    )

    # The sweep is off: the winner is carried to the 15:45 flatten instead
    # of the marketable-limit close at bar 66.
    assert len(result.trades) == 1
    assert len(result.open_positions) == 0
    trade = result.trades[0]
    assert trade.exit_fill.reason == "eod_flatten"
    assert trade.exit_fill.bar_index == 74
    assert trade.pnl > 0
