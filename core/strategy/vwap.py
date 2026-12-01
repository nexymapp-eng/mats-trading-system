"""Session-anchored VWAP for intraday bars (P0-10, FIX-A8).

The legacy technical-analysis path accumulated a volume-weighted mean
over whatever the fetch window happened to contain — a different
statistic for intraday use. This module anchors the accumulation to the
session open: only bars whose timestamp is at/after ``session_open_ts``
enter the sum(TP*V)/sum(V) ratio, so every pre-open bar (including the whole
previous day) is excluded by construction and each session restarts
from its own open.

Contract (C1/C6/R5): inputs via arguments only; no DB/HTTP/file/clock
access; the result depends only on the SET of bars at/after the open
(sum-based, order-independent) — the caller passes bars up to the
evaluation moment. Daily re-anchoring is a new call with the new
session's open timestamp (the trading calendar producing it is built in
P0-11). No thresholds or periods live here — nothing to read from
``params.yaml``.

Return semantics (fail-closed, R2): ``None`` when no bar exists at/after
the open (VWAP requested before any session bar formed) or when the
cumulative volume since the open is zero — both classified unavailability,
never a misleading zero. Malformed input (missing columns, non-datetime
index, mixed tz-awareness, non-finite values) raises ``ValueError``.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

__all__ = ["session_vwap"]

_REQUIRED_COLUMNS: tuple[str, ...] = ("high", "low", "close", "volume")


def session_vwap(bars: pd.DataFrame, session_open_ts: pd.Timestamp) -> float | None:
    """Session-anchored VWAP: sum(TP*V)/sum(V) from the first bar at/after the open.

    Args:
        bars: OHLCV frame with a ``DatetimeIndex`` (chronological session
            bars, up to the evaluation moment) and lowercase OHLCV
            columns. Index timestamps and ``session_open_ts`` must share
            one tz-awareness basis (both aware or both naive — no clock
            conversion is performed here, C6).
        session_open_ts: The session's open timestamp (e.g. 09:30 ET of
            the trading session). ``TP = (high + low + close) / 3``.

    Returns:
        The session-anchored VWAP, or ``None`` when classified
        unavailable (no bar at/after the open, or zero cumulative volume
        since the open).

    Raises:
        ValueError: on malformed input — missing required column,
            non-datetime index, mixed tz-awareness, or non-finite
            high/low/close/volume values.
    """
    missing = [c for c in _REQUIRED_COLUMNS if c not in bars.columns]
    if missing:
        raise ValueError(f"bars missing required columns: {missing}")
    if not isinstance(bars.index, pd.DatetimeIndex):
        raise ValueError("bars must have a DatetimeIndex")
    if (bars.index.tz is None) != (session_open_ts.tz is None):
        raise ValueError(
            "bars.index and session_open_ts must share tz-awareness "
            "(both aware or both naive)"
        )

    since_open = bars.iloc[np.asarray(bars.index >= session_open_ts, dtype=bool)]
    if since_open.empty:
        return None

    ohlcv = since_open.loc[:, _REQUIRED_COLUMNS].to_numpy(dtype="float64")
    if not np.isfinite(ohlcv).all():
        raise ValueError("bars contain non-finite high/low/close/volume values")

    volumes = ohlcv[:, 3]
    total_volume = float(volumes.sum())
    if total_volume == 0.0:
        return None

    typical_prices = ohlcv[:, 0:3].sum(axis=1) / 3.0
    return float((typical_prices * volumes).sum() / total_volume)
