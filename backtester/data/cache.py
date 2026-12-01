"""Local Parquet cache — data is bought once, used everywhere (§7.7).

Layout: ``data/cache/bars/{timeframe}/{symbol}/{year}.parquet`` — one file
per (timeframe, symbol, calendar year) holding an OHLCV(+trade_count, vwap)
frame with a tz-aware UTC ``timestamp`` column, ascending, deduplicated.

Design rules (P1-1):

- The cache is the only writer to ``data/cache``; it never talks to the
  network. ``loader.py`` fetches, then hands frames here.
- Every write is atomic (temporary file + ``os.replace``) so a killed run
  cannot leave a half-written partition behind.
- Coverage is derived from the stored data itself (min/max ``timestamp``
  within the requested window) — no separate manifest that could lie. The
  min/max per partition is memoised per ``BarsCache`` instance and updated
  on every merge, so the second loader run answers all coverage questions
  from disk metadata and RAM, never from the network.
- The integrity report measures gaps over REAL session days via
  ``core/data/calendar.py`` (XNYS) — never calendar-day arithmetic.

IEX caveat documented up front (§7.7): the free feed aggregates IEX-only
trades, so thin minutes may legitimately have no bar. The integrity report
counts and explains that; it does not fabricate bars.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import cast

import pandas as pd
from core.data.calendar import is_session_day, session_close, session_open

__all__ = [
    "BAR_COLUMNS",
    "BarsCache",
    "IntegritySummary",
    "SessionWindows",
    "integrity_report",
    "session_windows",
    "write_integrity_artifacts",
]

#: Columns a cached bar frame carries — schema frozen at the first write.
BAR_COLUMNS: tuple[str, ...] = (
    "timestamp",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "trade_count",
    "vwap",
)


class BarsCache:
    """Partitioned Parquet store under ``data/cache/bars``."""

    def __init__(self, root: str | Path | None = None) -> None:
        """Root defaults to the runtime ``data/cache/bars`` of the repo."""
        self.root = Path(root) if root is not None else self._default_root()
        self._coverage_memo: dict[tuple[str, str, int], pd.DataFrame | None] = {}

    @staticmethod
    def _default_root() -> Path:
        """Repository root + ``data/cache/bars`` (gitignored since P0-8)."""
        return Path(__file__).resolve().parents[2] / "data" / "cache" / "bars"

    def partition_path(self, timeframe: str, symbol: str, year: int) -> Path:
        """Path of the year-partition file for a (timeframe, symbol, year)."""
        return self.root / timeframe / symbol.upper() / f"{year}.parquet"

    def read_year(self, timeframe: str, symbol: str, year: int) -> pd.DataFrame | None:
        """The stored frame for a partition, or ``None`` when absent.

        Frames are memoised per instance; merges update the memo, so
        coverage questions during one run never re-read the disk.
        """
        key = (timeframe, symbol.upper(), year)
        if key not in self._coverage_memo:
            path = self.partition_path(timeframe, symbol, year)
            if not path.exists():
                self._coverage_memo[key] = None
            else:
                frame = pd.read_parquet(path)
                frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
                selected = cast("pd.DataFrame", frame[list(BAR_COLUMNS)])
                frame = cast(
                    "pd.DataFrame",
                    selected.sort_values(by="timestamp"),
                )
                self._coverage_memo[key] = frame.reset_index(drop=True)
        return self._coverage_memo[key]

    def coverage(
        self,
        timeframe: str,
        symbol: str,
        start: pd.Timestamp,
        end: pd.Timestamp,
    ) -> tuple[pd.Timestamp, pd.Timestamp] | None:
        """(min, max) stored timestamps inside ``[start, end]``, or ``None``."""
        years = sorted({*range(start.year, end.year + 1)})
        low: pd.Timestamp | None = None
        high: pd.Timestamp | None = None
        for year in years:
            frame = self.read_year(timeframe, symbol, year)
            if frame is None or frame.empty:
                continue
            inside = cast(
                "pd.DataFrame",
                frame[(frame["timestamp"] >= start) & (frame["timestamp"] <= end)],
            )
            if inside.empty:
                continue
            first = cast("pd.Timestamp", inside["timestamp"].min())
            last = cast("pd.Timestamp", inside["timestamp"].max())
            if low is None or first < low:
                low = first
            if high is None or last > high:
                high = last
        if low is None or high is None:
            return None
        return low, high

    def merge_year(
        self, timeframe: str, symbol: str, year: int, frame: pd.DataFrame
    ) -> int:
        """Merge fetched bars into a partition atomically; returns rows added."""
        existing = self.read_year(timeframe, symbol, year)
        if existing is not None:
            frame = pd.concat([existing, frame], ignore_index=True)
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
        frame = cast("pd.DataFrame", frame[list(BAR_COLUMNS)])
        frame = cast(
            "pd.DataFrame",
            frame.sort_values("timestamp").drop_duplicates(
                subset="timestamp", keep="last"
            ),
        )
        before = len(existing) if existing is not None else 0
        self._atomic_write(self.partition_path(timeframe, symbol, year), frame)
        added = len(frame) - before
        self._coverage_memo[(timeframe, symbol.upper(), year)] = frame.reset_index(
            drop=True
        )
        return added

    def _atomic_write(self, path: Path, frame: pd.DataFrame) -> None:
        """Write via ``.tmp`` + ``os.replace`` — never a partial partition."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".parquet.tmp")
        frame.to_parquet(tmp, index=False)
        os.replace(tmp, path)


@dataclass(frozen=True)
class SessionWindows:
    """Per-day (open, close) exchange-local stamps for the window."""

    opens: dict[date, pd.Timestamp] = field(default_factory=dict)
    closes: dict[date, pd.Timestamp] = field(default_factory=dict)

    @property
    def days(self) -> list[date]:
        """Session days ascending."""
        return sorted(self.opens)

    def in_range(self, start: pd.Timestamp, end: pd.Timestamp) -> list[date]:
        """Session days whose date sits in ``[start, end]`` (local dates)."""
        first = start.tz_convert("America/New_York").date()
        last = end.tz_convert("America/New_York").date()
        return [day for day in self.days if first <= day <= last]


def session_windows(start: pd.Timestamp, end: pd.Timestamp) -> SessionWindows:
    """Real session windows for every XNYS session day in ``[start, end]``.

    All authority is ``core/data/calendar.py``: a non-session day has no
    open/close and simply does not appear here — no weekday math.
    """
    windows = SessionWindows()
    day = start.tz_convert("America/New_York").date()
    final = end.tz_convert("America/New_York").date()
    while day <= final:
        if is_session_day(day):
            opened = session_open(day)
            closed = session_close(day)
            if opened is not None and closed is not None:
                windows.opens[day] = opened
                windows.closes[day] = closed
        day += timedelta(days=1)
    return windows


@dataclass(frozen=True)
class IntegritySummary:
    """One symbol/timeframe's integrity numbers — measurements, not verdicts."""

    symbol: str
    timeframe: str
    rows: int
    expected_bars: int
    missing_bars: int
    sessions_expected: int
    sessions_present: int
    sessions_missing: int
    out_of_window_rows: int
    zero_volume_rows: int
    invalid_ohlc_rows: int
    duplicate_timestamps: int

    @property
    def gap_ratio(self) -> float:
        """Missing bars over expected bars — the documented gap ratio."""
        if self.expected_bars == 0:
            return 0.0
        return self.missing_bars / self.expected_bars


def integrity_report(
    symbol: str,
    timeframe: str,
    timeframe_delta: pd.Timedelta,
    frames: dict[int, pd.DataFrame],
    windows: SessionWindows,
    window_start: pd.Timestamp,
    window_end: pd.Timestamp,
) -> IntegritySummary:
    """Measure data health over REAL session days (P1-1 step 4).

    Expected bars per session = ``ceil((close - open) / timeframe)`` — the
    count of Alpaca bars whose interval [stamp, stamp+delta) intersects the
    session (hourly bars are wall-clock aligned, so a 09:00 bar covering
    09:30-10:00 RTH counts; half days shrink honestly). Anomalies: rows
    stamped outside every session-overlap range, zero volume (informational
    under IEX), OHLC violations, duplicate stamps.
    """
    if frames:
        whole = pd.concat(
            [frame[list(BAR_COLUMNS)] for frame in frames.values()],
            ignore_index=True,
        )
        whole["timestamp"] = pd.to_datetime(whole["timestamp"], utc=True)
        whole = cast("pd.DataFrame", whole[list(BAR_COLUMNS)])
        whole = cast(
            "pd.DataFrame",
            whole.sort_values(by="timestamp").reset_index(drop=True),
        )
        local_ts = whole["timestamp"].dt.tz_convert("America/New_York")
        per_day_count = whole.assign(day=local_ts.dt.date).groupby("day").size()
    else:
        whole = pd.DataFrame(columns=list(BAR_COLUMNS))
        local_ts = pd.Series(dtype="datetime64[ns, America/New_York]")
        per_day_count = pd.Series(dtype="int64")
    local_dates = local_ts.dt.date if len(whole) else local_ts

    session_days = windows.in_range(window_start, window_end)
    expected = 0
    missing = 0
    sessions_missing = 0
    sessions_present = 0
    out_of_window = 0
    for day in session_days:
        opened = windows.opens[day]
        closed = windows.closes[day]
        count = math.ceil((closed - opened) / timeframe_delta)
        expected += count
        have_value = per_day_count.get(day, 0)
        have = int(have_value) if have_value is not None else 0
        if have == 0:
            sessions_missing += 1
        else:
            sessions_present += 1
        if count - have > 0:
            missing += count - have
        # out-of-window check: stamps of this day that fall outside the
        # bar-interval span that overlaps the session
        if have:
            stamps = local_ts[local_dates == day]
            first_ok = opened - timeframe_delta
            out_of_window += int(((stamps <= first_ok) | (stamps >= closed)).sum())

    zero_volume = int((whole["volume"] <= 0).sum()) if len(whole) else 0
    invalid_ohlc = 0
    if len(whole):
        bad = (
            (whole["high"] < whole["low"])
            | (whole[["open", "low", "close"]] <= 0).any(axis=1)
            | (whole["high"] < whole[["open", "close"]].max(axis=1))
            | (whole["low"] > whole[["open", "close"]].min(axis=1))
        )
        invalid_ohlc = int(bad.sum())
    duplicates = int(whole["timestamp"].duplicated().sum()) if len(whole) else 0

    return IntegritySummary(
        symbol=symbol,
        timeframe=timeframe,
        rows=len(whole),
        expected_bars=expected,
        missing_bars=missing,
        sessions_expected=len(session_days),
        sessions_present=sessions_present,
        sessions_missing=sessions_missing,
        out_of_window_rows=out_of_window,
        zero_volume_rows=zero_volume,
        invalid_ohlc_rows=invalid_ohlc,
        duplicate_timestamps=duplicates,
    )


def write_integrity_artifacts(
    summaries: list[IntegritySummary],
    json_path: Path,
    md_path: Path,
    meta: dict[str, object],
) -> None:
    """Persist the integrity report as JSON + Markdown artifacts."""
    rows: list[dict[str, object]] = []
    for summary in summaries:
        row = vars(summary).copy()
        row["gap_ratio"] = round(summary.gap_ratio, 6)
        rows.append(row)
    payload = {"meta": meta, "summaries": rows}
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    lines = [
        "# تقرير سلامة البيانات (P1-1)",
        "",
        f"- النافذة: {meta['window_start']} → {meta['window_end']} (شاملة الشهور)",
        "- مرجع الفجوات: `core/data/calendar.py` (XNYS) — أيام جلسة حقيقية",
        f"- المصدر: {meta['feed']}",
        "- تعريف الشمعة المتوقعة: شمعة Alpaca فاصلها [ختم، ختم+فريم) يتقاطع مع نافذة الجلسة",
        "  (شموع الساعة مختومة بحدود الساعة المرفقة - الشمعة 09:00 تغطي 09:30-10:00 جلسياً).",
        "",
        "| symbol | tf | rows | expected | missing | gap% | sessions | out_of_window | invalid | zero_vol | dup |",
        "|--------|----|------|----------|---------|------|----------|---------------|---------|----------|-----|",
    ]
    for summary in summaries:
        lines.append(
            f"| {summary.symbol} | {summary.timeframe} | {summary.rows} "
            f"| {summary.expected_bars} | {summary.missing_bars} "
            f"| {100 * summary.gap_ratio:.2f}% "
            f"| {summary.sessions_present}/{summary.sessions_expected} "
            f"| {summary.out_of_window_rows} | {summary.invalid_ohlc_rows} "
            f"| {summary.zero_volume_rows} | {summary.duplicate_timestamps} |"
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
