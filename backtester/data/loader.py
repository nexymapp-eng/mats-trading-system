"""Alpaca Historical Data loader — the only network layer (§7.7, §11.3).

Fetch scope is the owner-directed P1-1 window: 2022-01 → 2026-08 inclusive
months, symbols of the §7.5 starting list minus JPM/BAC (structurally
excluded since P0-12), timeframes 5m/15m/1h/1d, from the FREE feed
(``feed=iex`` — SIP is a Phase-F decision, never a silent fallback).

Separation of layers (P1-1 risk note أ): this module does network +
orchestration only; storage lives in ``cache.py``. A run that finds a
chunk fully covered performs ZERO requests for it — that is the
idempotency criterion (second run: ``requests_made == 0``, wall time well
under half of the first run).

Bar-stamp facts pinned by the 2026-09-15 probe (AAPL, IEX):
- 5m/15m bars are session-aligned: stamps 09:30 ... close-delta.
- 1h bars are wall-clock aligned: stamps 09:00 … 15:00 (the 09:00 bar's
  interval [09:00,10:00) includes ~30 minutes of pre-market trades — an
  Alpaca aggregation property, documented, not filtered away here).
- 1d bars are stamped midnight exchange-local, one per session day.

A kept bar is one whose interval [stamp, stamp+delta) intersects the
session window; RTH-only, extended-hours bars are dropped at fetch time.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pandas as pd
from environs import Env

from backtester.data.cache import (
    BAR_COLUMNS,
    BarsCache,
    IntegritySummary,
    integrity_report,
    session_windows,
    write_integrity_artifacts,
)

if TYPE_CHECKING:
    from datetime import date

__all__ = [
    "DEFAULT_SYMBOLS",
    "TIMEFRAMES",
    "WINDOW_END",
    "WINDOW_START",
    "DataLoader",
    "LoaderRunReport",
    "main",
]

#: §7.5 starting list — JPM/BAC structurally excluded since P0-12.
DEFAULT_SYMBOLS: tuple[str, ...] = (
    "AAPL",
    "MSFT",
    "NVDA",
    "AMD",
    "XOM",
    "CVX",
    "KO",
    "PEP",
)

#: name → bar interval; keys are the §6.2 timeframe names.
TIMEFRAMES: dict[str, pd.Timedelta] = {
    "5m": cast("pd.Timedelta", pd.Timedelta(minutes=5)),
    "15m": cast("pd.Timedelta", pd.Timedelta(minutes=15)),
    "1h": cast("pd.Timedelta", pd.Timedelta(hours=1)),
    "1d": cast("pd.Timedelta", pd.Timedelta(days=1)),
}

#: Owner-directed inclusive window: 2022-01 → 2026-08 (whole months).
WINDOW_START: pd.Timestamp = cast(
    "pd.Timestamp", pd.Timestamp("2022-01-01", tz="America/New_York")
)
WINDOW_END: pd.Timestamp = cast(
    "pd.Timestamp", pd.Timestamp("2026-08-31 23:59:59", tz="America/New_York")
)

#: free tier caps requests at 200/min — pace every network call.
_SECONDS_BETWEEN_REQUESTS = 0.31
_MAX_ATTEMPTS = 5
_BACKOFF_BASE_SECONDS = 2.0

#: 5m/15m chunk by month (small pagination bursts); 1h/1d by year.
_MONTHLY_CHUNK_TIMEFRAMES: frozenset[str] = frozenset({"5m", "15m"})


@dataclass
class LoaderRunReport:
    """What a run did — ``requests_made`` is the idempotency headline."""

    requests_made: int = 0
    requests_would_make: int = 0
    chunks_fully_cached: int = 0
    rows_added: int = 0
    actions: list[dict[str, object]] = field(default_factory=list)
    wall_seconds: float = 0.0

    def as_dict(self) -> dict[str, object]:
        """Plain dict for JSON persistence."""
        return {
            "requests_made": self.requests_made,
            "requests_would_make": self.requests_would_make,
            "chunks_fully_cached": self.chunks_fully_cached,
            "rows_added": self.rows_added,
            "wall_seconds": round(self.wall_seconds, 3),
            "actions": self.actions,
        }


class DataLoader:
    """Fetch → RTH filter → merge into the Parquet cache, chunked."""

    def __init__(
        self,
        symbols: tuple[str, ...] = DEFAULT_SYMBOLS,
        timeframes: tuple[str, ...] = ("5m", "15m", "1h", "1d"),
        cache: BarsCache | None = None,
    ) -> None:
        """Keys come from the environment here — fail-closed (Constitution IV)."""
        env = Env()
        env.read_env(str(Path(__file__).resolve().parents[2] / ".env"), override=False)
        self._api_key = env.str("APCA_API_KEY_ID")
        self._api_secret = env.str("APCA_API_SECRET_KEY")
        self.symbols = tuple(symbol.upper() for symbol in symbols)
        for timeframe in timeframes:
            if timeframe not in TIMEFRAMES:
                raise ValueError(f"unsupported timeframe: {timeframe}")
        self.timeframes = tuple(timeframes)
        self.cache = cache if cache is not None else BarsCache()
        self._session_windows = session_windows(WINDOW_START, WINDOW_END)
        self._client = None

    # ------------------------------------------------------------------
    # Network layer
    # ------------------------------------------------------------------

    def _fetch_bars(
        self,
        symbols: list[str],
        timeframe_name: str,
        start: pd.Timestamp,
        end: pd.Timestamp,
    ) -> pd.DataFrame:
        """Raw (pre-RTH-filter) frame for one (symbols, timeframe, range).

        alpaca-py paginates internally until the range is exhausted. Raises
        on network/permission errors; the caller owns pacing and retry.
        """
        from alpaca.data.enums import DataFeed
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

        amounts: dict[str, int] = {"5m": 5, "15m": 15, "1h": 1, "1d": 1}
        units = cast(
            "dict[str, TimeFrameUnit]",
            {
                "5m": TimeFrameUnit.Minute,
                "15m": TimeFrameUnit.Minute,
                "1h": TimeFrameUnit.Hour,
                "1d": TimeFrameUnit.Day,
            },
        )
        request = StockBarsRequest(
            symbol_or_symbols=symbols,
            timeframe=TimeFrame(amounts[timeframe_name], units[timeframe_name]),
            start=start,
            end=end,
            feed=DataFeed.IEX,
        )
        if self._client is None:
            self._client = StockHistoricalDataClient(self._api_key, self._api_secret)
        bars = self._client.get_stock_bars(request).df  # pyright: ignore[reportAttributeAccessIssue]
        bars_frame = cast("pd.DataFrame", bars)
        if bars_frame.empty:
            return pd.DataFrame(columns=list(BAR_COLUMNS))
        frame = bars_frame.reset_index()
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
        return cast("pd.DataFrame", frame)

    # ------------------------------------------------------------------
    # Filtering
    # ------------------------------------------------------------------

    def _filter_rth(self, frame: pd.DataFrame, timeframe_name: str) -> pd.DataFrame:
        """Keep bars whose interval overlaps a session window.

        Daily bars are stamped midnight exchange-local — kept when that
        date is a session day. Intraday bars: session_open - delta < stamp
        < session_close (hourly wall-clock stamps included honestly).
        """
        if frame.empty:
            return frame
        local_ts = frame["timestamp"].dt.tz_convert("America/New_York")
        local_dates = local_ts.dt.date
        if timeframe_name == "1d":
            opens = local_dates.map(self._session_windows.opens)
            keep = cast("pd.Series", opens.notna())
            return cast("pd.DataFrame", frame[keep]).reset_index(drop=True)
        delta = TIMEFRAMES[timeframe_name]
        opens = local_dates.map(self._session_windows.opens)
        closes = local_dates.map(self._session_windows.closes)
        keep = cast("pd.Series", (local_ts > opens - delta) & (local_ts < closes))
        return cast("pd.DataFrame", frame[keep]).reset_index(drop=True)

    # ------------------------------------------------------------------
    # Chunking and orchestration
    # ------------------------------------------------------------------

    def _chunk_bounds(
        self, timeframe_name: str, year: int
    ) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
        """(start, end) fetch ranges for a year: monthly for 5m/15m, else one."""
        chunk_start = cast(
            "pd.Timestamp",
            max(WINDOW_START, pd.Timestamp(f"{year}-01-01", tz="America/New_York")),
        )
        chunk_end = cast(
            "pd.Timestamp",
            min(
                WINDOW_END,
                pd.Timestamp(f"{year}-12-31 23:59:59", tz="America/New_York"),
            ),
        )
        if timeframe_name not in _MONTHLY_CHUNK_TIMEFRAMES:
            return [(chunk_start, chunk_end)]
        bounds: list[tuple[pd.Timestamp, pd.Timestamp]] = []
        cursor = chunk_start
        while cursor <= chunk_end:
            month_end = cast(
                "pd.Timestamp",
                min(
                    chunk_end,
                    (cursor + pd.offsets.MonthEnd(0)).normalize()
                    + pd.Timedelta(hours=23, minutes=59, seconds=59),
                ),
            )
            bounds.append((cursor, month_end))
            cursor = cast("pd.Timestamp", month_end + pd.Timedelta(seconds=1))
        return bounds

    def _chunk_complete(
        self,
        timeframe_name: str,
        symbol: str,
        chunk_start: pd.Timestamp,
        chunk_end: pd.Timestamp,
        days: list[date],
    ) -> bool:
        """Is the cached partition complete for this chunk?

        Two gates (P1-1 run-2 lesson): (1) first/last stamp bounds — the
        first expected stamp is the first session's open (intraday) or the
        last stored daily stamp is the last session's midnight exchange-
        local (the 1d stamp is 00:00, not 09:30); (2) every session day in
        the chunk has at least one bar — catches middle gaps the bounds
        check cannot see (e.g. 2025-03-10).
        """
        frame = self.cache.read_year(timeframe_name, symbol, chunk_start.year)
        if frame is None or frame.empty:
            return False
        inside = cast(
            "pd.DataFrame",
            frame[
                (frame["timestamp"] >= chunk_start) & (frame["timestamp"] <= chunk_end)
            ],
        )
        if inside.empty:
            return False
        stamps = cast("pd.Series", inside["timestamp"])
        delta = TIMEFRAMES[timeframe_name]
        if timeframe_name == "1d":
            first_expected = cast(
                "pd.Timestamp", pd.Timestamp(days[0], tz="America/New_York")
            )
            last_expected = first_expected  # one midnight stamp per session day
        else:
            first_expected = self._session_windows.opens[days[0]]
            last_expected = self._session_windows.closes[days[-1]] - delta
        if not (stamps.min() <= first_expected and stamps.max() >= last_expected):
            return False
        present_dates = set(stamps.dt.tz_convert("America/New_York").dt.date)
        return all(day in present_dates for day in days)

    def _load_chunk(
        self,
        timeframe_name: str,
        chunk_start: pd.Timestamp,
        chunk_end: pd.Timestamp,
        symbols: list[str],
        report: LoaderRunReport,
        dry_run: bool = False,
    ) -> None:
        """Ensure one (timeframe, chunk, symbols) range is fully cached.

        A chunk is complete when its stored stamps span the expected
        bounds AND every session day in the chunk carries at least one
        bar (middle-gap guard). Any incompleteness refetches the WHOLE
        chunk range — merge dedup makes the overlap harmless and the
        refetch fills the gap (spec: re-runs fetch only the gaps).
        """
        days = self._session_windows.in_range(chunk_start, chunk_end)
        if not days:
            report.chunks_fully_cached += 1
            return
        missing: list[str] = []
        for symbol in symbols:
            if self._chunk_complete(
                timeframe_name, symbol, chunk_start, chunk_end, days
            ):
                report.actions.append(
                    {
                        "tf": timeframe_name,
                        "chunk": chunk_start.isoformat(),
                        "symbol": symbol,
                        "action": "cached",
                    }
                )
                continue
            missing.append(symbol)
        if not missing:
            report.chunks_fully_cached += 1
            return
        if dry_run:
            report.requests_would_make += 1
            report.actions.append(
                {
                    "tf": timeframe_name,
                    "chunk": chunk_start.isoformat(),
                    "symbols": missing,
                    "action": "would_fetch",
                }
            )
            return

        raw = pd.DataFrame(columns=list(BAR_COLUMNS))
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                time.sleep(_SECONDS_BETWEEN_REQUESTS)
                raw = self._fetch_bars(missing, timeframe_name, chunk_start, chunk_end)
                break
            except Exception as exc:
                if attempt == _MAX_ATTEMPTS:
                    raise RuntimeError(
                        f"fetch failed after {_MAX_ATTEMPTS} attempts "
                        f"({timeframe_name} {chunk_start.date()} {symbols}): {exc}"
                    ) from exc
                time.sleep(_BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)))
        report.requests_made += 1

        rows_added_total = 0
        year = chunk_start.year
        for symbol in missing:
            if raw.empty:
                continue
            if "symbol" in raw.columns:
                per_symbol = cast(
                    "pd.DataFrame",
                    raw[raw["symbol"] == symbol].reset_index(drop=True),
                )
            else:
                per_symbol = raw
            filtered = self._filter_rth(per_symbol, timeframe_name)
            if filtered.empty:
                report.actions.append(
                    {
                        "tf": timeframe_name,
                        "chunk": chunk_start.isoformat(),
                        "symbol": symbol,
                        "action": "no_bars",
                    }
                )
                continue
            columns = [column for column in BAR_COLUMNS if column in filtered.columns]
            missing_columns = set(BAR_COLUMNS) - set(columns)
            if missing_columns:
                for column in missing_columns:
                    filtered[column] = float("nan")
            added = self.cache.merge_year(
                timeframe_name,
                symbol,
                year,
                cast("pd.DataFrame", filtered[list(BAR_COLUMNS)]),
            )
            rows_added_total += added
            report.actions.append(
                {
                    "tf": timeframe_name,
                    "chunk": chunk_start.isoformat(),
                    "symbol": symbol,
                    "action": "fetched",
                    "rows_added": added,
                }
            )
        report.rows_added += rows_added_total

    def run(self, dry_run: bool = False) -> LoaderRunReport:
        """Fetch every missing chunk (or list them when ``dry_run``)."""
        started = time.perf_counter()
        report = LoaderRunReport()
        for timeframe_name in self.timeframes:
            for year in range(WINDOW_START.year, WINDOW_END.year + 1):
                for chunk_start, chunk_end in self._chunk_bounds(timeframe_name, year):
                    self._load_chunk(
                        timeframe_name,
                        chunk_start,
                        chunk_end,
                        list(self.symbols),
                        report,
                        dry_run=dry_run,
                    )
        report.wall_seconds = time.perf_counter() - started
        return report

    # ------------------------------------------------------------------
    # Integrity
    # ------------------------------------------------------------------

    def build_integrity_summaries(self) -> list[IntegritySummary]:
        """Integrity summary for every (symbol, timeframe) pair."""
        summaries: list[IntegritySummary] = []
        for timeframe_name in self.timeframes:
            delta = TIMEFRAMES[timeframe_name]
            for symbol in self.symbols:
                frames: dict[int, pd.DataFrame] = {}
                for year in range(WINDOW_START.year, WINDOW_END.year + 1):
                    stored = self.cache.read_year(timeframe_name, symbol, year)
                    if stored is not None and not stored.empty:
                        frames[year] = stored
                summaries.append(
                    integrity_report(
                        symbol=symbol,
                        timeframe=timeframe_name,
                        timeframe_delta=delta,
                        frames=frames,
                        windows=self._session_windows,
                        window_start=WINDOW_START,
                        window_end=WINDOW_END,
                    )
                )
        return summaries


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m backtester.data.loader [--dry-run|--integrity]``."""
    parser = argparse.ArgumentParser(
        description="Alpaca historical bars loader (session P1-1)"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="report the fetch plan, no network"
    )
    parser.add_argument(
        "--integrity", action="store_true", help="integrity report only, no fetch"
    )
    parser.add_argument(
        "--artifacts-dir", default=None, help="also write report copies here"
    )
    parser.add_argument("--json-out", default=None, help="run-report JSON path")
    args = parser.parse_args(argv)

    loader = DataLoader()
    if args.integrity:
        run_report = LoaderRunReport()
    else:
        run_report = loader.run(dry_run=args.dry_run)
        payload = json.dumps(run_report.as_dict(), indent=2)
        if args.json_out:
            Path(args.json_out).write_text(payload, encoding="utf-8")
        print(payload)

    if not args.dry_run:
        summaries = loader.build_integrity_summaries()
        meta: dict[str, object] = {
            "window_start": WINDOW_START.isoformat(),
            "window_end": WINDOW_END.isoformat(),
            "feed": "Alpaca IEX (free tier)",
            "run_seconds": round(run_report.wall_seconds, 3),
            "requests_made": run_report.requests_made,
            "chunks_fully_cached": run_report.chunks_fully_cached,
        }
        runtime_dir = loader.cache.root.parent
        write_integrity_artifacts(
            summaries,
            runtime_dir / "integrity_report.json",
            runtime_dir / "integrity_report.md",
            meta,
        )
        if args.artifacts_dir:
            out = Path(args.artifacts_dir)
            write_integrity_artifacts(
                summaries,
                out / "data-integrity.json",
                out / "data-integrity.md",
                meta,
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
