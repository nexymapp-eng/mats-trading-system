"""P1-3 reference test — the manual walk reproduced BIT-EXACTLY (MEM-057).

Every literal below comes from the worksheet generator
(``docs/agent-artifacts/P1-3/reference_worksheet.py``, whose full output is
recorded in ``docs/agent-artifacts/P1-3/reference-worksheet.md``): inputs
from params v0.9.0, the chain through the live modules only. Nothing here
is invented — the numbers are the worksheet's, and acceptance item 1 of
the session spec is that the engine's replay of the same scenario matches
the manual walk bit-exactly (``==``, not ``approx``: identical float ops
in identical order over identical inputs MUST be identical).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from core.compliance.gate import REVIEW_APPROVED, REVIEW_REJECTED, GateReviewRecord
from core.config.params import load_params, params_fingerprint

from backtester.engine import BarData, run_backtest

REPO_PARAMS = Path(__file__).resolve().parents[2] / "params.yaml"
ADV = 20_000_000.0  # scenario ADV (above the §7.5 calibration floor)

# The worksheet's recorded provenance: params v0.9.0 fingerprint. If
# params.yaml legitimately changes, regenerating the worksheet updates
# this literal WITH it — a changed fingerprint alone is a fail (R5).
WORKSHEET_FINGERPRINT = (
    "53d7d7bd54e5c99589951de92b18203af218852e8cdd8ecab61e0c8ce0f3b4f1"
)

N_BARS = 390  # 5 sessions x 78 five-minute bars
SIGNAL_BARS = (14, 91, 169, 247)
# Gap bars whose OPEN pierces the derived stop (gap model in fill_stop).
GAP_BARS = {24: (9.87, 9.88, 9.86), 102: (9.97, 9.98, 9.96), 180: (9.97, 9.98, 9.96)}


def _timeline() -> list[datetime]:
    # 09:30 ET (EDT September) = 13:30 UTC; close_ts[i] is bar i's OPEN
    # stamp (the engine's BarData convention) — strictly increasing.
    stamps: list[datetime] = []
    for day in range(5):
        base = datetime(2026, 9, 14 + day, 13, 30, tzinfo=UTC)
        stamps.extend(base + timedelta(minutes=5 * i) for i in range(78))
    return stamps


def _scenario() -> BarData:
    stamps = _timeline()
    closes = [10.0 if i % 2 == 0 else 10.1 for i in range(N_BARS)]
    opens, highs, lows = list(closes), list(closes), list(closes)
    for i, (o, h, low) in GAP_BARS.items():
        opens[i], highs[i], lows[i], closes[i] = o, h, low, o
    scores = [50.0] * N_BARS
    for s in SIGNAL_BARS:
        scores[s] = 75.0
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
        source_url="worksheet://approved",
    )


def test_params_fingerprint_is_the_worksheets_recorded_one() -> None:
    params = load_params(REPO_PARAMS)
    assert params.meta.version == "0.9.0"
    assert params_fingerprint(params) == WORKSHEET_FINGERPRINT


def test_reference_replay_matches_the_manual_walk_bit_exactly() -> None:
    # The manual walk predates the P1-5-R4 EOD-flat fidelity fix, so the
    # replay is pinned with eod_flatten=False to keep its literals exact
    # (the flatten behavior itself is covered by test_eod_flatten.py).
    params = load_params(REPO_PARAMS)
    result = run_backtest(
        _scenario(), params, _review(), adv_shares=ADV, eod_flatten=False
    )

    assert result.bars == N_BARS
    assert result.params_fingerprint == WORKSHEET_FINGERPRINT

    # Only the four STRONG bars produce ENTER decisions; every other bar
    # is a classified score-gate REJECT row (the log is append-only).
    enters = [d for d in result.decisions if d.signal == "ENTER"]
    rejects = [d for d in result.decisions if d.signal == "REJECT"]
    assert len(enters) == 4
    assert len(rejects) == N_BARS - 14 - 4
    assert not any(d.signal == "WAIT" for d in result.decisions)

    # The four ENTER rows: bar, timestamp, sizing literals from the walk.
    expected = [
        (14, datetime(2026, 9, 14, 14, 40, tzinfo=UTC), 40.0, 400.0),
        (91, datetime(2026, 9, 15, 14, 35, tzinfo=UTC), 39.357, 397.5057),
        (169, datetime(2026, 9, 16, 14, 35, tzinfo=UTC), 39.115, 395.0615),
        (247, datetime(2026, 9, 17, 14, 35, tzinfo=UTC), 38.874, 392.6274),
    ]
    for entry, (bar, ts, qty, notional) in zip(enters, expected, strict=True):
        assert entry.bar_index == bar
        assert entry.close_ts == ts
        assert entry.intended_qty == qty
        assert entry.intended_notional == notional
        assert entry.stopped_at == "journal"
        assert entry.heat_level == "cool"
        assert entry.params_fingerprint == WORKSHEET_FINGERPRINT

    # The three closed round-trips: fills and pnl from the worksheet walk.
    assert len(result.trades) == 3
    assert len(result.open_positions) == 1
    trades = [
        (
            40.0,
            16,
            10.015,
            3.000141421356237,
            24,
            9.87,
            0.41097544,
            -6.210975440000084,
        ),
        (
            39.357,
            92,
            10.11515,
            3.0001402800769887,
            102,
            9.97,
            0.404478422262,
            -6.117146972261992,
        ),
        (
            39.115,
            170,
            10.11515,
            3.0001398481319144,
            180,
            9.97,
            0.40199134809000003,
            -6.079533598089995,
        ),
    ]
    for trade, (qty, e_bar, e_price, e_bps, x_bar, x_price, fees, pnl) in zip(
        result.trades, trades, strict=True
    ):
        assert trade.qty == qty
        assert trade.entry_fill.bar_index == e_bar
        assert trade.entry_fill.fill_price == e_price
        assert trade.entry_fill.estimated_slippage_bps == e_bps
        assert trade.entry_fill.fees == 0.0  # a BUY entry carries no fees
        assert trade.exit_fill.bar_index == x_bar
        assert trade.exit_fill.fill_price == x_price
        assert trade.exit_fill.reason == "gap_through_stop"
        assert trade.exit_fill.fees == fees
        assert trade.pnl == pnl
    assert result.open_positions[0].qty == 38.874
    assert result.open_positions[0].entry_fill.bar_index == 248

    # final_equity = 588.3760028896479 cash + 38.874 x 10.1 marked.
    assert result.final_equity == 981.003402889648


def test_replay_is_deterministic() -> None:
    params = load_params(REPO_PARAMS)
    first = run_backtest(_scenario(), params, _review(), adv_shares=ADV)
    second = run_backtest(_scenario(), params, _review(), adv_shares=ADV)
    assert first == second


def test_rejected_review_blocks_every_entry_r8() -> None:
    params = load_params(REPO_PARAMS)
    blocked = GateReviewRecord(
        status=REVIEW_REJECTED,
        next_review_due=datetime(2026, 9, 18, tzinfo=UTC).date(),
        source_url="worksheet://rejected",
    )
    result = run_backtest(_scenario(), params, blocked, adv_shares=ADV)
    assert result.trades == ()
    assert result.open_positions == ()
    assert result.final_equity == 1000.0  # the book never moved
    assert result.decisions
    assert all(d.signal != "ENTER" for d in result.decisions)


def test_pending_wait_confirm_enter_flow() -> None:
    """A threshold-exact signal WAITs; the live predicate confirms it;
    the next scored wait-gate signal is released by the confirmed row
    (live §17-1) and executed through the live fills layer."""
    stamps = _timeline()
    closes = [10.0 if i % 2 == 0 else 10.1 for i in range(N_BARS)]
    scores = [50.0] * N_BARS
    scores[14] = 65.0  # threshold-exact + engulfing pattern -> WAIT
    scores[17] = 65.0  # confirmed row releases this wait-gate signal
    patterns: list[tuple[str, ...]] = [()] * N_BARS
    patterns[14] = ("engulfing",)
    patterns[17] = ("engulfing",)
    bars = BarData(
        symbol="TEST",
        close_ts=tuple(stamps),
        opens=tuple(closes),
        highs=tuple(closes),
        lows=tuple(closes),
        closes=tuple(closes),
        scores=tuple(scores),
        patterns_at=tuple(patterns),
        mtf_aligned=False,
    )
    params = load_params(REPO_PARAMS)
    # The pending-flow walk keeps its position open to the tape end; pin the
    # pre-P1-5-R4 behavior (no EOD flatten) so its literals stay exact.
    result = run_backtest(bars, params, _review(), adv_shares=ADV, eod_flatten=False)

    by_bar = {d.bar_index: d for d in result.decisions}
    assert by_bar[14].signal == "WAIT"
    assert "engulfing" in by_bar[14].stage_reasons["signal"]
    assert by_bar[17].signal == "ENTER"
    assert by_bar[17].stage_reasons["signal"] == "Previous pending entry was confirmed"
    # The engine cleared the consumed row: no second ENTER afterwards.
    assert len([d for d in result.decisions if d.signal == "ENTER"]) == 1
    assert len(result.trades) == 0  # the entry order fills on bar 18
    assert len(result.open_positions) == 1
    position = result.open_positions[0]
    assert position.entry_fill.bar_index == 18
    # Sized at the bar-17 price 10.1: 400/10.1 floored to the 3-dec grid.
    assert position.qty == 39.603
    assert position.entry_fill.fill_price == 10.11515  # 10.1 + 15 bps cap


def test_engine_concurrency_cap_blocks_the_fifth_entry() -> None:
    """The per-candidate pipeline cannot see the portfolio; the engine's
    execution guard calls the LIVE check_concurrent_positions kernel and
    refuses the fill beyond max_concurrent (4) with a classified stage,
    preserving the kernel's own ENTER verdict in the log."""
    stamps = _timeline()
    closes = [10.0 if i % 2 == 0 else 10.1 for i in range(N_BARS)]
    opens, highs, lows = list(closes), list(closes), list(closes)
    o, h, low = GAP_BARS[24]
    opens[24], highs[24], lows[24], closes[24] = o, h, low, o
    scores = [50.0] * N_BARS
    for s in (14, 17, 18, 19, 20, 21):  # five entries wanted, cap is 4
        scores[s] = 75.0
    bars = BarData(
        symbol="TEST",
        close_ts=tuple(stamps),
        opens=tuple(opens),
        highs=tuple(highs),
        lows=tuple(lows),
        closes=tuple(closes),
        scores=tuple(scores),
    )
    params = load_params(REPO_PARAMS)
    result = run_backtest(bars, params, _review(), adv_shares=ADV)

    # Every marketable-limit BUY is touched on the very next bar (the
    # tape's lows ride at 10.0/10.1), so entries land at bars 16-20 and
    # the cap binds on the bar-20 and bar-21 decisions (4/4 reached).
    by_bar = {d.bar_index: d for d in result.decisions}
    for s in (14, 17, 18, 19):
        assert by_bar[s].signal == "ENTER"
        assert by_bar[s].stopped_at == "journal"
    for s in (20, 21):
        assert by_bar[s].signal == "ENTER"  # the KERNEL's verdict, kept
        assert by_bar[s].stopped_at == "engine_concurrency_limit"
        assert "engine" in by_bar[s].stage_reasons
    # The bar-24 gap pierces every open long's stop: all four stop-market
    # orders fire on that bar (each position's own order, fills.py each).
    assert len(result.trades) == 4
    assert result.open_positions == ()


def test_too_short_series_raises() -> None:
    params = load_params(REPO_PARAMS)
    stamps = [datetime(2026, 9, 14, 13, 30 + i, tzinfo=UTC) for i in range(14)]
    closes = [10.0] * 14
    bars = BarData(
        symbol="TEST",
        close_ts=tuple(stamps),
        opens=tuple(closes),
        highs=tuple(closes),
        lows=tuple(closes),
        closes=tuple(closes),
        scores=tuple([65.0] * 14),
    )
    with pytest.raises(ValueError, match="ATR14"):
        run_backtest(bars, params, _review(), adv_shares=ADV)


def test_bar_data_fail_closed_validation() -> None:
    stamps = [datetime(2026, 9, 14, 13, 30 + i, tzinfo=UTC) for i in range(20)]
    closes = [10.0] * 20
    scores = [50.0] * 20
    ok = dict(
        symbol="TEST",
        close_ts=tuple(stamps),
        opens=tuple(closes),
        highs=tuple(closes),
        lows=tuple(closes),
        closes=tuple(closes),
        scores=tuple(scores),
    )
    with pytest.raises(ValueError, match="one length"):
        BarData(**{**ok, "scores": tuple(scores[:19])})  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="timezone-aware"):
        BarData(
            **{**ok, "close_ts": tuple(ts.replace(tzinfo=None) for ts in stamps)}  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="strictly increase"):
        BarData(**{**ok, "close_ts": tuple(reversed(stamps))})  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="OHLC incoherent"):
        BarData(**{**ok, "lows": tuple(11.0 for _ in closes)})  # type: ignore[arg-type]
