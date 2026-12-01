"""P1-5-R4 dip first-of-day policy tests (declared H1 entry policy).

The policy is a declared structural selector: first fresh dip onset of the
ET session (RSI(14) < 45 AND MACD histogram < 0 AND EMA9 < EMA21) whose
signal bar opens inside [09:45, 14:30) ET. Scores are structural: 100.0 on
the selected bar, 0.01 elsewhere. These tests pin the declared semantics
and the fail-closed input validation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest
from core.strategy.indicators import ema, macd, rsi

from backtester.policies import (
    DIP_EMA_FAST,
    DIP_EMA_SLOW,
    DIP_MACD_FAST,
    DIP_MACD_SIGNAL,
    DIP_MACD_SLOW,
    DIP_NON_TRIGGER_SCORE,
    DIP_RSI_MAX,
    DIP_RSI_PERIOD,
    DIP_SCORE_TRIGGER,
    DIP_WINDOW_END_MINUTES,
    DIP_WINDOW_START_MINUTES,
    dip_first_of_day_scores,
)


def _timeline(days: int, bars_per_day: int = 40) -> list[datetime]:
    stamps: list[datetime] = []
    for day in range(days):
        base = datetime(2026, 9, 14 + day, 13, 30, tzinfo=UTC)
        stamps.extend(base + timedelta(minutes=5 * i) for i in range(bars_per_day))
    return stamps


def _et_stamps(timestamps: list[datetime]) -> list[datetime]:
    zone = ZoneInfo("America/New_York")
    return [ts.astimezone(zone) for ts in timestamps]


def _expected_triggers(timestamps: list[datetime], closes: list[float]) -> set[int]:
    """Recompute the declared onset rule independently of the policy."""
    series = pd.Series(np.asarray(closes, dtype="float64"))
    rsi_values = np.asarray(rsi(series, DIP_RSI_PERIOD), dtype="float64")
    _, _, hist = macd(series, DIP_MACD_FAST, DIP_MACD_SLOW, DIP_MACD_SIGNAL)
    hist_values = np.asarray(hist, dtype="float64")
    fast = np.asarray(ema(series, DIP_EMA_FAST), dtype="float64")
    slow = np.asarray(ema(series, DIP_EMA_SLOW), dtype="float64")

    valid = (
        np.isfinite(rsi_values)
        & np.isfinite(hist_values)
        & np.isfinite(fast)
        & np.isfinite(slow)
    )
    dip = valid & (rsi_values < DIP_RSI_MAX) & (hist_values < 0.0) & (fast < slow)
    previous = np.concatenate(([False], dip[:-1]))
    onsets = dip & ~previous

    et_stamps = _et_stamps(timestamps)
    minutes = np.array([ts.hour * 60 + ts.minute for ts in et_stamps], dtype="int64")
    in_window = (minutes >= DIP_WINDOW_START_MINUTES) & (
        minutes < DIP_WINDOW_END_MINUTES
    )

    selected: set[int] = set()
    seen: set[object] = set()
    for position in np.flatnonzero(onsets & in_window):
        session = et_stamps[int(position)].date()
        if session in seen:
            continue
        seen.add(session)
        selected.add(int(position))
    return selected


def _two_day_closes() -> list[float]:
    day1 = [100.0 - 1.2 * i for i in range(31)]  # 100.0 -> 64.0
    day1 += [64.0 + 0.4 * (i - 30) for i in range(31, 40)]  # -> 67.6
    day2 = [67.6 + 1.5 * (i - 39) for i in range(40, 54)]  # -> 88.6
    day2 += [88.6 - 1.6 * (i - 53) for i in range(54, 78)]  # -> 50.2
    day2 += [50.2 - 0.5 * (i - 77) for i in range(78, 80)]
    return day1 + day2


def test_scores_match_the_declared_onset_recomputation() -> None:
    stamps = _timeline(2)
    closes = _two_day_closes()
    scores = dip_first_of_day_scores(stamps, closes)

    assert set(scores) <= {DIP_SCORE_TRIGGER, DIP_NON_TRIGGER_SCORE}
    selected = {i for i, score in enumerate(scores) if score == DIP_SCORE_TRIGGER}
    expected = _expected_triggers(stamps, closes)
    assert expected  # the crafted decline must produce at least one dip
    assert selected == expected

    # At most one trigger per ET session, and never outside the window.
    et_stamps = _et_stamps(stamps)
    sessions = [et_stamps[i].date() for i in sorted(selected)]
    assert len(sessions) == len(set(sessions))
    minutes = [ts.hour * 60 + ts.minute for ts in et_stamps]
    for i in selected:
        assert DIP_WINDOW_START_MINUTES <= minutes[i] < DIP_WINDOW_END_MINUTES


def test_overnight_dip_continuation_does_not_re_trigger() -> None:
    stamps = _timeline(2)
    day1 = [100.0 - 1.2 * i for i in range(40)]  # -> 53.2
    day2 = [53.2 - 0.3 * (k + 1) for k in range(40)]  # -> 41.2
    scores = dip_first_of_day_scores(stamps, day1 + day2)

    triggers = [i for i, score in enumerate(scores) if score == DIP_SCORE_TRIGGER]
    assert len(triggers) == 1
    assert triggers[0] < 40  # the single trigger sits on day one
    assert all(score == DIP_NON_TRIGGER_SCORE for score in scores[40:])


def test_onset_outside_the_window_is_suppressed() -> None:
    stamps = _timeline(1, bars_per_day=78)
    flat = [100.0 + 0.05 * (i % 2) for i in range(65)]
    decline = [100.0 - 2.0 * (i - 64) for i in range(65, 78)]  # -> 74.0
    scores = dip_first_of_day_scores(stamps, flat + decline)

    assert all(score == DIP_NON_TRIGGER_SCORE for score in scores)


def test_rejects_mismatched_sequences() -> None:
    stamps = _timeline(1, bars_per_day=2)
    with pytest.raises(ValueError, match="parallel sequences"):
        dip_first_of_day_scores(stamps, [100.0])


def test_rejects_empty_input() -> None:
    with pytest.raises(ValueError, match="at least one bar"):
        dip_first_of_day_scores([], [])


def test_rejects_naive_timestamps() -> None:
    stamps = [
        datetime(2026, 9, 14, 13, 30) + timedelta(minutes=5 * i) for i in range(30)
    ]
    closes = [100.0 - i for i in range(30)]
    with pytest.raises(ValueError, match="timezone-aware"):
        dip_first_of_day_scores(stamps, closes)
