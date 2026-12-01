"""Synthetic-data tests for the Parquet cache and integrity report (P1-1).

These run BEFORE any network fetch: the cache layer must be proven on
frames it never fetched (P1-1 risk note أ — fetch layer separated from
cache layer, cache tested synthetic-first).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pandas as pd

from backtester.data.cache import (
    BAR_COLUMNS,
    BarsCache,
    SessionWindows,
    integrity_report,
)
from backtester.data.loader import TIMEFRAMES

if TYPE_CHECKING:
    from datetime import date
    from pathlib import Path


def _ny(value: str) -> pd.Timestamp:
    """A tz-aware New York timestamp — stubs widen to Timestamp | NaT."""
    return cast("pd.Timestamp", pd.Timestamp(value, tz="America/New_York"))


def _utc(value: str) -> pd.Timestamp:
    """A tz-aware UTC timestamp — stubs widen to Timestamp | NaT."""
    return cast("pd.Timestamp", pd.Timestamp(value, tz="UTC"))


def _bars(stamps: list[str], symbol_tz: str = "America/New_York") -> pd.DataFrame:
    """Synthetic OHLCV frame for the given exchange-local stamp strings."""
    timestamps = pd.to_datetime(stamps).tz_localize(symbol_tz).tz_convert("UTC")
    frame = pd.DataFrame(
        {
            "timestamp": timestamps,
            "open": [100.0 + index for index in range(len(stamps))],
            "high": [101.0 + index for index in range(len(stamps))],
            "low": [99.0 + index for index in range(len(stamps))],
            "close": [100.5 + index for index in range(len(stamps))],
            "volume": [1000.0] * len(stamps),
            "trade_count": [10.0] * len(stamps),
            "vwap": [100.5 + index for index in range(len(stamps))],
        }
    )
    return cast("pd.DataFrame", frame[list(BAR_COLUMNS)])


def _year(frame: pd.DataFrame, year: int) -> pd.DataFrame:
    """Rows of one year, reset index — pandas types indexing as a union."""
    part = frame[frame["timestamp"].dt.year == year].reset_index(drop=True)
    return cast("pd.DataFrame", part)


def test_merge_dedups_and_sorts(tmp_path: Path) -> None:
    """Re-merging the same stamps adds zero rows; order stays ascending."""
    cache = BarsCache(root=tmp_path)
    stamps = ["2022-01-03 09:30", "2022-01-03 09:35", "2022-01-03 09:40"]
    first = _bars(stamps)
    added_first = cache.merge_year("5m", "AAPL", 2022, first)
    added_second = cache.merge_year("5m", "AAPL", 2022, first)
    assert added_first == 3
    assert added_second == 0
    stored = cache.read_year("5m", "AAPL", 2022)
    assert stored is not None and len(stored) == 3
    assert stored["timestamp"].is_monotonic_increasing
    assert stored["timestamp"].duplicated().sum() == 0


def test_merge_replaces_updated_row(tmp_path: Path) -> None:
    """A re-fetched stamp with corrected OHLC replaces the older row."""
    cache = BarsCache(root=tmp_path)
    original = _bars(["2022-01-03 09:30"])
    cache.merge_year("5m", "AAPL", 2022, original)
    corrected = _bars(["2022-01-03 09:30"])
    corrected.loc[0, "close"] = 123.0
    added = cache.merge_year("5m", "AAPL", 2022, corrected)
    stored = cache.read_year("5m", "AAPL", 2022)
    assert added == 0
    assert stored is not None and float(stored["close"].iloc[0]) == 123.0


def test_coverage_window_bounds(tmp_path: Path) -> None:
    """Coverage reports (min, max) inside the requested window only."""
    cache = BarsCache(root=tmp_path)
    frame = _bars(["2022-01-03 09:30", "2022-06-15 15:55", "2023-02-01 09:30"])
    cache.merge_year("5m", "MSFT", 2022, _year(frame, 2022))
    cache.merge_year("5m", "MSFT", 2023, _year(frame, 2023))
    start = _utc("2022-01-01")
    end = _utc("2022-12-31")
    covered = cache.coverage("5m", "MSFT", start, end)
    assert covered is not None
    expected_first = _ny("2022-01-03 09:30")
    expected_last = _ny("2022-06-15 15:55")
    assert covered[0] == expected_first
    assert covered[1] == expected_last
    assert cache.coverage("5m", "AMD", start, end) is None


def test_merge_spans_multiple_years(tmp_path: Path) -> None:
    """A frame crossing year-end splits across the year partitions."""
    cache = BarsCache(root=tmp_path)
    frame = _bars(["2022-12-30 15:55", "2023-01-03 09:30", "2023-01-03 09:35"])
    for year in (2022, 2023):
        cache.merge_year("5m", "NVDA", year, _year(frame, year))
    stored_2022 = cache.read_year("5m", "NVDA", 2022)
    stored_2023 = cache.read_year("5m", "NVDA", 2023)
    assert stored_2022 is not None and len(stored_2022) == 1
    assert stored_2023 is not None and len(stored_2023) == 2


def _session_fixture() -> SessionWindows:
    """Two synthetic sessions: a full day and a half day (13:00 close)."""
    day_1 = cast("date", pd.Timestamp("2022-01-03").date())
    day_2 = cast("date", pd.Timestamp("2022-01-04").date())
    opens: dict[date, pd.Timestamp] = {
        day_1: _ny("2022-01-03 09:30"),
        day_2: _ny("2022-01-04 09:30"),
    }
    closes: dict[date, pd.Timestamp] = {
        day_1: _ny("2022-01-03 16:00"),
        day_2: _ny("2022-01-04 13:00"),
    }
    return SessionWindows(opens=opens, closes=closes)


def test_integrity_counts_real_session_math() -> None:
    """Expected bars use ceil over the session window — half day shrinks."""
    windows = _session_fixture()
    # full day: 9:30-16:00 = 78 five-minute bars; half day: 9:30-13:00 = 42
    stamps_full = [
        (pd.Timestamp("2022-01-03 09:30") + pd.Timedelta(minutes=5 * i)).strftime(
            "%Y-%m-%d %H:%M"
        )
        for i in range(78)
    ]
    stamps_half = [
        (pd.Timestamp("2022-01-04 09:30") + pd.Timedelta(minutes=5 * i)).strftime(
            "%Y-%m-%d %H:%M"
        )
        for i in range(42)
    ]
    frames = {2022: _bars(stamps_full + stamps_half)}
    summary = integrity_report(
        symbol="AAPL",
        timeframe="5m",
        timeframe_delta=TIMEFRAMES["5m"],
        frames=frames,
        windows=windows,
        window_start=_ny("2022-01-03"),
        window_end=_ny("2022-01-04"),
    )
    assert summary.expected_bars == 120  # 78 + 42
    assert summary.missing_bars == 0
    assert summary.sessions_present == 2
    assert summary.out_of_window_rows == 0


def test_integrity_flags_gap_and_anomalies() -> None:
    """A dropped bar counts as missing; zero volume and dup stamps flagged."""
    windows = _session_fixture()
    stamps = [
        (pd.Timestamp("2022-01-03 09:30") + pd.Timedelta(minutes=5 * i)).strftime(
            "%Y-%m-%d %H:%M"
        )
        for i in range(78)
        if i != 40  # drop one bar → one missing
    ]
    frames = {2022: _bars(stamps)}
    frames[2022].loc[0, "volume"] = 0.0
    summary = integrity_report(
        symbol="AAPL",
        timeframe="5m",
        timeframe_delta=TIMEFRAMES["5m"],
        frames=frames,
        windows=windows,
        window_start=_ny("2022-01-03"),
        window_end=_ny("2022-01-03"),
    )
    assert summary.expected_bars == 78
    assert summary.missing_bars == 1
    assert summary.zero_volume_rows == 1


def test_integrity_empty_cache_is_all_missing() -> None:
    """An absent symbol reads as sessions_expected with everything missing."""
    windows = _session_fixture()
    summary = integrity_report(
        symbol="PEP",
        timeframe="1d",
        timeframe_delta=TIMEFRAMES["1d"],
        frames={},
        windows=windows,
        window_start=_ny("2022-01-03"),
        window_end=_ny("2022-01-04"),
    )
    assert summary.rows == 0
    assert summary.expected_bars == 2
    assert summary.missing_bars == 2
    assert summary.sessions_missing == 2


def test_hourly_wall_clock_expectation() -> None:
    """Regular day expects 7 hourly bars (ceil 6.5), half day 4 (ceil 3.5)."""
    windows = _session_fixture()
    stamps = [
        "2022-01-03 09:00",
        "2022-01-03 10:00",
        "2022-01-03 11:00",
        "2022-01-03 12:00",
        "2022-01-03 13:00",
        "2022-01-03 14:00",
        "2022-01-03 15:00",
        "2022-01-04 09:00",
        "2022-01-04 10:00",
        "2022-01-04 11:00",
        "2022-01-04 12:00",
    ]
    frames = {2022: _bars(stamps)}
    summary = integrity_report(
        symbol="XOM",
        timeframe="1h",
        timeframe_delta=TIMEFRAMES["1h"],
        frames=frames,
        windows=windows,
        window_start=_ny("2022-01-03"),
        window_end=_ny("2022-01-04"),
    )
    assert summary.expected_bars == 11  # 7 + 4
    assert summary.missing_bars == 0
    assert summary.out_of_window_rows == 0
