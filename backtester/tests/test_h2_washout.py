"""Tests for the H2 washout-first-of-day policy and its entry timing.

Pins (EXP-005, the P1-5-R3 repair-cycle branch-A redesign):

- the declared rule semantics of :func:`backtester.policies.washout_signals`
  (time-of-day expectation from strictly-prior same-slot observations,
  first-session warm-up, pre-window hits never selected, once-per-session
  selection, fail-closed validation);
- the engine's declared entry timing: the order becomes executable on
  the bar AFTER the signal bar (never a same-bar fill) and fills at the
  marketable limit = signal-bar close worsened by the declared
  ``max_entry_slippage_bps`` cap.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from core.compliance.gate import REVIEW_APPROVED, GateReviewRecord
from core.config.params import load_params

from backtester.engine import BarData, run_backtest
from backtester.policies import (
    WASHOUT_NON_TRIGGER_SCORE,
    WASHOUT_SCORE_TRIGGER,
    WashoutSignals,
    washout_first_of_day_scores,
    washout_signals,
)

REPO_PARAMS = Path(__file__).resolve().parents[2] / "params.yaml"
ADV = 20_000_000.0


def _timeline(days: int, bars_per_day: int = 40) -> list[datetime]:
    return [
        datetime(2026, 9, 14 + day, 13, 30, tzinfo=UTC) + timedelta(minutes=5 * index)
        for day in range(days)
        for index in range(bars_per_day)
    ]


def _crafted_series() -> tuple[list[datetime], list[float], list[float]]:
    """Three steadily-declining sessions with a deliberate spike map.

    Spikes (volume), everything else trades at 100.0:

    - index 30 (session 0): 900 — the FIRST observation of its slot;
      RSI is already defined and deeply oversold and the bar is
      in-window, so only the missing expectation stops it (warm-up).
    - index 50 (session 1): 500 — one prior (100) → 500 > 1.5 * 100
      while the session is still far from 20 priors: fewer priors are
      used as-is, the bar is evaluated, not skipped.
    - index 82 (session 2, 09:40 ET): 500 — a raw hit BEFORE the
      declared 09:45 ET window opens: never selected.
    - index 90 (session 2): 550 — expectation mean(100, 500) = 300 →
      550 > 450 hits; the mean window grew with the second prior.
    """
    stamps = _timeline(3)
    closes = [120.0 - 0.5 * index for index in range(len(stamps))]
    volumes = [100.0] * len(stamps)
    volumes[30] = 900.0
    volumes[50] = 500.0
    volumes[82] = 500.0
    volumes[90] = 550.0
    return stamps, closes, volumes


def _hits(signals: WashoutSignals) -> set[int]:
    return set(np.flatnonzero(np.asarray(signals.rule_hits)).tolist())


def _selected(signals: WashoutSignals) -> set[int]:
    return set(np.flatnonzero(np.asarray(signals.selected)).tolist())


def test_rule_semantics_first_sessions_and_selection() -> None:
    stamps, closes, volumes = _crafted_series()
    signals = washout_signals(stamps, closes, volumes)

    # index 30 is its slot's first observation: no expectation exists,
    # so no signal, even with a 9x volume spike in-window.
    assert signals.rule_hits[30] is False
    # index 50 (second session, one prior) and index 90 (third session,
    # two priors) signal; index 82 (pre-window slot) is a raw hit but
    # never in-window.
    assert _hits(signals) == {50, 82, 90}
    assert signals.in_window[82] is False
    assert signals.in_window[50] is True
    assert signals.in_window[90] is True
    # once per session: the first in-window hit of each session is kept.
    assert _selected(signals) == {50, 90}


def test_scores_mapping_matches_selection() -> None:
    stamps, closes, volumes = _crafted_series()
    scores = washout_first_of_day_scores(stamps, closes, volumes)

    assert set(scores) <= {WASHOUT_SCORE_TRIGGER, WASHOUT_NON_TRIGGER_SCORE}
    assert scores[50] == WASHOUT_SCORE_TRIGGER
    assert scores[90] == WASHOUT_SCORE_TRIGGER
    assert scores[30] == WASHOUT_NON_TRIGGER_SCORE
    assert scores[82] == WASHOUT_NON_TRIGGER_SCORE
    assert scores[0] == WASHOUT_NON_TRIGGER_SCORE


def test_expectation_is_strictly_prior_no_look_ahead() -> None:
    stamps, closes, volumes = _crafted_series()
    before = washout_signals(stamps, closes, volumes)

    mutated = list(volumes)
    mutated[95] = mutated[95] * 50.0
    after = washout_signals(stamps, closes, mutated)

    # The mutation lands strictly AFTER every asserted bar: no hit or
    # selection before index 95 may react to it.
    assert after.rule_hits[:95] == before.rule_hits[:95]
    assert after.selected[:95] == before.selected[:95]
    # Positive control: bar 95 itself (a fresh 50x spike vs its 100
    # expectation) does react — the tape is read forward only from each
    # bar's own strictly-prior history.
    assert before.rule_hits[95] is False
    assert after.rule_hits[95] is True
    # ...and it is still skipped: session 2 already selected bar 90.
    assert after.selected[95] is False


def test_washout_signals_validation_is_fail_closed() -> None:
    stamps, closes, volumes = _crafted_series()
    with pytest.raises(ValueError, match="must be parallel"):
        washout_signals(stamps, closes[:-1], volumes)
    with pytest.raises(ValueError, match="at least one bar"):
        washout_signals([], [], [])
    naive = datetime(2026, 9, 14, 13, 30)
    with pytest.raises(ValueError, match="timezone-aware"):
        washout_signals([naive], [10.0], [100.0])
    with pytest.raises(ValueError, match="finite"):
        washout_signals(
            stamps[:5], closes[:5], [100.0, 100.0, 100.0, 100.0, float("inf")]
        )


def _review() -> GateReviewRecord:
    return GateReviewRecord(
        status=REVIEW_APPROVED,
        next_review_due=datetime(2026, 9, 18, tzinfo=UTC).date() + timedelta(days=30),
        source_url="test://EXP-005/entry-timing",
    )


def _flat_bars(signal_index: int, no_touch: tuple[int, ...] = ()) -> BarData:
    """One flat 5m session around the signal bar (close 10.0).

    All bars print open=high=low=close=10.0, so every bar's low touches
    the BUY limit 10.0 * (1 + cap) — except the bars listed in
    ``no_touch``, which print 10.2 (their low stays above the limit).
    """
    stamps = _timeline(1, 40)
    prices = [10.2 if index in no_touch else 10.0 for index in range(40)]
    scores = [WASHOUT_NON_TRIGGER_SCORE] * 40
    scores[signal_index] = WASHOUT_SCORE_TRIGGER
    return BarData(
        symbol="TEST",
        close_ts=tuple(stamps),
        opens=tuple(prices),
        highs=tuple(prices),
        lows=tuple(prices),
        closes=tuple(prices),
        scores=tuple(scores),
    )


def test_entry_never_fills_on_the_signal_bar() -> None:
    params = load_params(REPO_PARAMS)
    signal_index = 20
    bars = _flat_bars(signal_index)
    result = run_backtest(
        bars,
        params,
        _review(),
        adv_shares=ADV,
        eod_flatten=True,
        smart_exit=False,
    )

    assert len(result.trades) == 1
    # The signal bar's own low touches the limit, yet the fill books on
    # the bar AFTER the signal — the engine never fills same-bar.
    trade = result.trades[0]
    assert trade.entry_fill.bar_index == signal_index + 1
    assert trade.entry_fill.reason == "limit_touched"
    expected_limit = bars.closes[signal_index] * (
        1.0 + params.execution.max_entry_slippage_bps / 10_000.0
    )
    assert trade.entry_fill.fill_price == pytest.approx(expected_limit)


def test_entry_fills_at_the_first_touching_bar_after_the_signal() -> None:
    params = load_params(REPO_PARAMS)
    signal_index = 20
    bars = _flat_bars(signal_index, no_touch=(21, 22, 23, 24))
    result = run_backtest(
        bars,
        params,
        _review(),
        adv_shares=ADV,
        eod_flatten=True,
        smart_exit=False,
    )

    assert len(result.trades) == 1
    assert result.trades[0].entry_fill.bar_index == 25


def test_signal_on_the_last_bar_cannot_fill() -> None:
    params = load_params(REPO_PARAMS)
    bars = _flat_bars(39)
    result = run_backtest(
        bars,
        params,
        _review(),
        adv_shares=ADV,
        eod_flatten=True,
        smart_exit=False,
    )

    assert len(result.trades) == 0
    assert len(result.open_positions) == 0
