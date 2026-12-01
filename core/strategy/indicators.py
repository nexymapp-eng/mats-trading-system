"""Pure indicator calculations — zero I/O (P0-2, architecture rule C1).

Indicator math for the new strategy core, consumed identically by
trading-core and the backtester (golden rule C2). Sources:

- ``ema``: verbatim math from ``agents/orchestrator/btc_proxy.py:26-34``
  (SMA-seeded recursive EMA, ``k = 2 / (period + 1)``).
- ``adx``: +DM/-DM/TR definitions verbatim from
  ``agents/orchestrator/btc_proxy.py:48-90`` (strict-inequality DMs, True
  Range from the second bar, zero-sum DX mapped to 0.0, zero-TR positions
  skipped). Smoothing is classic Wilder RMA (mean-seeded) matching
  pandas-ta; the legacy helper seeded its final smoothing with a raw sum,
  inflating its output by ``period`` — documented in SESSION-P0-2 §1/§6
  and NOT reproduced (H5/R2).
- ``atr``/``rsi``: canonical Wilder definitions. The legacy path delegated
  these to pandas-ta (no hand-written body existed); pandas-ta defaults
  are reproduced and cross-checked in tests.
- ``macd``/``bollinger_bands``/``obv``: standard definitions matching the
  pandas-ta defaults the legacy path consumed.
- ``classify_volume_trend``: verbatim from
  ``agents/technical_analysis/indicators.py:350-359`` with the ±5% band
  promoted to a mandatory argument (R5: no thresholds in code).

Contract (C1/C6/R5): inputs are float sequences or Series, outputs are
Series/values; no DB/HTTP/file/time access; identical inputs always yield
identical outputs. Indicator periods are mandatory arguments — callers
pass them from ``params.yaml``; this module hardcodes no thresholds or
periods.
"""

from __future__ import annotations

from collections.abc import Sequence

import pandas as pd

__all__ = [
    "adx",
    "atr",
    "bollinger_bands",
    "classify_volume_trend",
    "ema",
    "macd",
    "obv",
    "rsi",
]

NumericInput = Sequence[float] | pd.Series

_NAN = float("nan")


def _to_float_series(values: NumericInput) -> pd.Series:
    """Return ``values`` as a float64 Series with a positional RangeIndex."""
    return pd.Series(values, dtype="float64").reset_index(drop=True)


def _validate_period(period: int) -> None:
    if period < 1:
        raise ValueError(f"period must be >= 1, got {period}")


def _require_same_length(*series: pd.Series) -> int:
    lengths = {len(s) for s in series}
    if len(lengths) != 1:
        raise ValueError(f"inputs must share one length, got {sorted(lengths)}")
    return next(iter(lengths))


def _ema_list(values: list[float], period: int) -> list[float]:
    """SMA-seeded recursive EMA over a plain list; NaN before the seed.

    Verbatim arithmetic of ``btc_proxy._ema`` (lines 26-34) with NaN
    padding so the result aligns 1:1 with the input positions.
    """
    result = [_NAN] * len(values)
    if len(values) < period:
        return result
    k = 2.0 / (period + 1)
    current = sum(values[:period]) / period
    result[period - 1] = current
    for i in range(period, len(values)):
        current = values[i] * k + current * (1.0 - k)
        result[i] = current
    return result


def _wilder_rma(data: list[float], period: int) -> list[float]:
    """Wilder's smoothing: mean seed, then ``(prev*(p-1) + v) / p``.

    ``btc_proxy.wilder_smooth`` (lines 64-70) seeds with the raw sum,
    scaling every output by ``period``; dividing that output by ``period``
    is exactly this function, so DI ratios (scale-free) are unchanged and
    the final ADX matches the classic definition and pandas-ta.
    """
    if len(data) < period:
        return list(data)
    result = [sum(data[:period]) / period]
    for v in data[period:]:
        result.append(result[-1] * (period - 1) / period + v / period)
    return result


def _true_range(high: pd.Series, low: pd.Series, close: pd.Series, i: int) -> float:
    """True Range at position ``i`` (needs ``i >= 1``)."""
    hi = float(high.iloc[i])
    lo = float(low.iloc[i])
    prev_close = float(close.iloc[i - 1])
    return max(hi - lo, abs(hi - prev_close), abs(lo - prev_close))


def ema(prices: NumericInput, period: int) -> pd.Series:
    """Exponential moving average (SMA-seeded), verbatim legacy math.

    Seed at index ``period - 1`` is the SMA of the first ``period``
    prices; afterwards ``value = price * k + prev * (1 - k)`` with
    ``k = 2 / (period + 1)``. Indices before the seed are NaN.

    Raises:
        ValueError: if ``period < 1``.
    """
    _validate_period(period)
    values = [float(v) for v in _to_float_series(prices)]
    return pd.Series(_ema_list(values, period), dtype="float64")


def rsi(closes: NumericInput, period: int) -> pd.Series:
    """Relative Strength Index with Wilder's smoothing (RMA).

    Deltas start at the second bar. The seed at index ``period`` is the
    simple mean of the first ``period`` gains/losses; afterwards
    ``avg = (prev * (period - 1) + current) / period``. RSI is
    ``100 * avg_gain / (avg_gain + avg_loss)`` with documented degenerate
    conventions: ``avg_loss == 0 and avg_gain > 0`` -> 100.0, both zero
    (flat market) -> 50.0. Indices before ``period`` are NaN.

    Raises:
        ValueError: if ``period < 1``.
    """
    _validate_period(period)
    s = _to_float_series(closes)
    n = len(s)
    result = [_NAN] * n
    if n < period + 1:
        return pd.Series(result, dtype="float64")

    deltas = [float(s.iloc[i]) - float(s.iloc[i - 1]) for i in range(1, n)]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    result[period] = _rsi_value(avg_gain, avg_loss)
    for j in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[j]) / period
        avg_loss = (avg_loss * (period - 1) + losses[j]) / period
        result[j + 1] = _rsi_value(avg_gain, avg_loss)
    return pd.Series(result, dtype="float64")


def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    """RSI from smoothed gains/losses with explicit degenerate conventions."""
    if avg_loss == 0.0:
        return 100.0 if avg_gain > 0.0 else 50.0
    return 100.0 * avg_gain / (avg_gain + avg_loss)


def atr(
    high: NumericInput, low: NumericInput, close: NumericInput, period: int
) -> pd.Series:
    """Average True Range with Wilder's smoothing (RMA).

    True Range starts at the second bar:
    ``TR = max(high - low, |high - prev_close|, |low - prev_close|)``.
    The seed at index ``period`` is the mean of the first ``period`` TRs;
    afterwards the Wilder recursion. Indices before ``period`` are NaN.
    Matches pandas-ta ``atr`` default (rma) semantics.

    Raises:
        ValueError: if ``period < 1`` or input lengths differ.
    """
    _validate_period(period)
    hi = _to_float_series(high)
    lo = _to_float_series(low)
    cl = _to_float_series(close)
    n = _require_same_length(hi, lo, cl)
    result = [_NAN] * n
    if n < period + 1:
        return pd.Series(result, dtype="float64")

    trs = [_true_range(hi, lo, cl, i) for i in range(1, n)]
    current = sum(trs[:period]) / period
    result[period] = current
    for j in range(period, len(trs)):
        current = (current * (period - 1) + trs[j]) / period
        result[j + 1] = current
    return pd.Series(result, dtype="float64")


def adx(
    high: NumericInput, low: NumericInput, close: NumericInput, period: int
) -> float:
    """Average Directional Index (Wilder) — final value of the smoothed line.

    +DM/-DM/TR definitions verbatim from ``btc_proxy`` (lines 48-61):
    strict-inequality directional moves, TR from the second bar. DIs are
    Wilder-RMA-smoothed DM over TR, ``DX = 100*|DI+ - DI-| / (DI+ + DI-)``
    with a zero sum mapped to 0.0 (legacy line 87-88 preserved); positions
    where the smoothed TR is exactly 0 are skipped (legacy lines 82-83
    preserved). ADX is the Wilder RMA of DX.

    Documented deviations from the legacy helper (SESSION-P0-2 §1/§6):
    insufficient data raises instead of returning a silent 0.0, the final
    smoothing is mean-seeded (classic Wilder ADX) instead of the legacy
    sum-seeded variant that inflated its output by ``period``, and a
    degenerate all-zero-TR input raises instead of returning raw DX.

    Raises:
        ValueError: if ``period < 1``, lengths differ, fewer than
            ``2 * period + 1`` bars are supplied, or no smoothed ADX value
            can be formed (degenerate zero-TR data).
    """
    _validate_period(period)
    hi = _to_float_series(high)
    lo = _to_float_series(low)
    cl = _to_float_series(close)
    n = _require_same_length(hi, lo, cl)
    if n < 2 * period + 1:
        raise ValueError(f"adx needs >= {2 * period + 1} bars, got {n}")

    plus_dm_list: list[float] = []
    minus_dm_list: list[float] = []
    tr_list: list[float] = []
    for i in range(1, n):
        h_diff = float(hi.iloc[i]) - float(hi.iloc[i - 1])
        l_diff = float(lo.iloc[i - 1]) - float(lo.iloc[i])
        plus_dm_list.append(h_diff if h_diff > l_diff and h_diff > 0 else 0.0)
        minus_dm_list.append(l_diff if l_diff > h_diff and l_diff > 0 else 0.0)
        tr_list.append(_true_range(hi, lo, cl, i))

    tr_smooth = _wilder_rma(tr_list, period)
    plus_smooth = _wilder_rma(plus_dm_list, period)
    minus_smooth = _wilder_rma(minus_dm_list, period)

    dx_list: list[float] = []
    for i in range(len(tr_smooth)):
        if tr_smooth[i] == 0:
            continue  # legacy quirk (btc_proxy.py:82-83) preserved verbatim
        plus_di = 100.0 * plus_smooth[i] / tr_smooth[i]
        minus_di = 100.0 * minus_smooth[i] / tr_smooth[i]
        di_sum = plus_di + minus_di
        dx_list.append(0.0 if di_sum == 0 else 100.0 * abs(plus_di - minus_di) / di_sum)

    if len(dx_list) < period:
        raise ValueError("not enough non-zero-TR bars to form a smoothed ADX")
    return float(_wilder_rma(dx_list, period)[-1])


def macd(
    closes: NumericInput,
    fast_period: int,
    slow_period: int,
    signal_period: int,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """MACD line, signal line, and histogram (standard EMA-based definition).

    ``macd = ema(closes, fast) - ema(closes, slow)`` (valid from index
    ``slow_period - 1``); ``signal = EMA(macd, signal_period)`` computed
    over the defined macd values with the same SMA-seeded recursion, so it
    starts at index ``slow_period + signal_period - 2``;
    ``histogram = macd - signal``.

    Raises:
        ValueError: if any period < 1 or ``fast_period >= slow_period``.
    """
    _validate_period(fast_period)
    _validate_period(slow_period)
    _validate_period(signal_period)
    if fast_period >= slow_period:
        raise ValueError(
            f"fast_period ({fast_period}) must be < slow_period ({slow_period})"
        )

    s = _to_float_series(closes)
    values = [float(v) for v in s]
    fast = _ema_list(values, fast_period)
    slow = _ema_list(values, slow_period)
    macd_line = pd.Series(
        [f - sl for f, sl in zip(fast, slow, strict=True)], dtype="float64"
    )

    defined = [float(v) for v in macd_line.dropna()]
    signal_values = _ema_list(defined, signal_period)
    signal_line = pd.Series([_NAN] * len(values), dtype="float64")
    for position, value in zip(macd_line.dropna().index, signal_values, strict=True):
        if not pd.isna(value):
            signal_line.iloc[int(position)] = value

    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def bollinger_bands(
    closes: NumericInput, window: int, num_std: float
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Bollinger bands: SMA(window) +/- num_std * sample standard deviation.

    Matches pandas-ta ``bbands`` defaults (SMA basis, ``ddof=1`` std). A
    constant window collapses all three bands onto the basis (std == 0).
    Indices before ``window - 1`` are NaN.

    Raises:
        ValueError: if ``window < 1`` or ``num_std <= 0``.
    """
    _validate_period(window)
    if num_std <= 0:
        raise ValueError(f"num_std must be > 0, got {num_std}")
    s = _to_float_series(closes)
    middle = pd.Series(s.rolling(window).mean(), dtype="float64")
    std = s.rolling(window).std(ddof=1)
    upper = pd.Series(middle + num_std * std, dtype="float64")
    lower = pd.Series(middle - num_std * std, dtype="float64")
    return upper, middle, lower


def obv(close: NumericInput, volume: NumericInput) -> pd.Series:
    """On-Balance Volume: cumulative volume signed by close direction.

    ``obv[0] = 0``; each bar adds ``volume[i]`` on an up close, subtracts
    it on a down close, and changes nothing on a flat close.

    Raises:
        ValueError: if input lengths differ.
    """
    c = _to_float_series(close)
    v = _to_float_series(volume)
    n = _require_same_length(c, v)
    result = [0.0] * n
    for i in range(1, n):
        diff = float(c.iloc[i]) - float(c.iloc[i - 1])
        if diff > 0:
            result[i] = result[i - 1] + float(v.iloc[i])
        elif diff < 0:
            result[i] = result[i - 1] - float(v.iloc[i])
        else:
            result[i] = result[i - 1]
    return pd.Series(result, dtype="float64")


def classify_volume_trend(obv_current: float, obv_ma: float, band_pct: float) -> str:
    """Classify volume trend from OBV vs its moving average (verbatim port).

    Source: ``agents/technical_analysis/indicators.py:350-359``. The legacy
    ±5% band is the mandatory ``band_pct`` argument (R5) — callers pass it
    from params; legacy behaviour corresponds to ``band_pct=5.0``.

    Returns ``"increasing"`` strictly above ``+band_pct``%, ``"decreasing"``
    strictly below ``-band_pct``%, otherwise ``"flat"``; a zero moving
    average is always ``"flat"``.
    """
    if obv_ma == 0:
        return "flat"
    pct_diff = (obv_current - obv_ma) / abs(obv_ma) * 100
    if pct_diff > band_pct:
        return "increasing"
    if pct_diff < -band_pct:
        return "decreasing"
    return "flat"
