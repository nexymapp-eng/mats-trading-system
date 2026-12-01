"""P1-5 tape-builder tests — as-of semantics, oracle equality, OOS clip.

The synthetic cache is written through the real ``BarsCache`` partitions;
every expected literal is computed by the test walking the LIVE modules
directly (worksheet-oracle style, MEM-057) — never by reimplementing the
builder. The look-ahead guard follows the standard perturbation probe:
mutating FUTURE higher-timeframe bars must leave every earlier score
bit-identical.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd
import pytest
from core.config.params import load_params
from core.strategy.indicators import ema, macd, rsi
from core.strategy.mtf import TfAlignmentInput, mtf_consensus
from core.strategy.patterns import (
    detect_patterns,
    detect_patterns_batch,
    score_patterns,
)
from core.strategy.score import ScoreInputs, compose_score

from backtester.data.cache import BarsCache
from backtester.data.score_strip import (
    PATTERN_LOOKBACK,
    RSI_PERIOD,
    _asof_indices,
    _score_config,
    build_score_strip,
)

REPO_PARAMS = Path(__file__).resolve().parents[2] / "params.yaml"
SYMBOL = "TEST"
SESSION_DAYS = (2, 3, 4)  # 2024-01-02..04 — three full sessions
PERTURBED_DAY = 4  # the LAST session — the future relative to days 2-3
SESSION_BARS_5M = 78
SESSION_START = 13 * 60 + 30  # 09:30 ET = 13:30 UTC (EST January)


def _utc(*args: object) -> pd.Timestamp:
    """UTC timestamp constructor narrowed past the pandas-stubs union."""
    return cast("pd.Timestamp", pd.Timestamp(*args, tz="UTC"))  # type: ignore[arg-type]


def _mins(minutes: int) -> pd.Timedelta:
    """Timedelta constructor narrowed past the pandas-stubs union."""
    return cast("pd.Timedelta", pd.Timedelta(minutes=minutes))


def _stamps(day: int, step_minutes: int, count: int) -> list[pd.Timestamp]:
    base = _utc(2024, 1, day, 0, 0) + _mins(SESSION_START)
    return [base + _mins(step_minutes * k) for k in range(count)]


def _session_frame(
    day: int, step_minutes: int, count: int, base_price: float, volume: float
) -> pd.DataFrame:
    n = np.arange(count)
    close = base_price + 0.01 * n
    open_ = close - 0.005
    high = close + 0.01
    low = open_ - 0.01
    return pd.DataFrame(
        {
            "timestamp": _stamps(day, step_minutes, count),
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(count, volume),
            "trade_count": np.full(count, 10),
            "vwap": close,
        }
    )


def _write_cache(root: Path) -> dict[str, pd.DataFrame]:
    """Three sessions per timeframe; every tape ramps gently upward."""
    cache = BarsCache(root=root)
    parts = {
        "5m": [
            _session_frame(d, 5, SESSION_BARS_5M, 100.0 + d, 1000.0)
            for d in SESSION_DAYS
        ],
        "15m": [_session_frame(d, 15, 26, 100.0 + d, 3000.0) for d in SESSION_DAYS],
        "1h": [_session_frame(d, 60, 7, 100.0 + d, 6000.0) for d in SESSION_DAYS],
        "1d": [_session_frame(d, 0, 1, 100.0 + d, 78000.0) for d in SESSION_DAYS],
    }
    merged = {
        name: pd.concat(frames, ignore_index=True) for name, frames in parts.items()
    }
    for name, frame in merged.items():
        cache.merge_year(name, SYMBOL, 2024, frame)
    return merged


@pytest.fixture()
def env(tmp_path: Path) -> tuple[BarsCache, dict[str, pd.DataFrame]]:
    return BarsCache(root=tmp_path), _write_cache(tmp_path)


def _params():
    return load_params(REPO_PARAMS)


def _window() -> tuple[pd.Timestamp, pd.Timestamp]:
    return (_utc(2024, 1, 1), _utc(2024, 1, 5))


class TestAsOfJoin:
    def test_boundary_bar_closing_exactly_at_the_instant_is_known(self) -> None:
        # A 15m bar stamped 13:45 closes at 14:00; the 5m bar stamped 13:55
        # decides at 14:00 — inclusive semantics make it the as-of bar,
        # while the 14:00 bar (closes 14:15) is still future.
        stamps = pd.Series(
            [
                _utc(2024, 1, 2, 13, 30),
                _utc(2024, 1, 2, 13, 45),
                _utc(2024, 1, 2, 14, 0),
            ]
        )
        instants = pd.Series(
            [
                _utc(2024, 1, 2, 13, 35),
                _utc(2024, 1, 2, 13, 40),
                _utc(2024, 1, 2, 13, 55),
                _utc(2024, 1, 2, 14, 0),
                _utc(2024, 1, 2, 14, 5),
                _utc(2024, 1, 2, 14, 10),
                _utc(2024, 1, 2, 14, 15),
            ]
        )
        indices = _asof_indices(stamps, _mins(15), instants)
        assert list(indices) == [-1, -1, 0, 1, 1, 1, 2]

    def test_instant_before_any_closed_bar_is_unavailable(self) -> None:
        stamps = pd.Series([_utc(2024, 1, 2, 19, 30)])
        instants = pd.Series(
            [
                _utc(2024, 1, 2, 19, 35),  # its own close 19:45
                _utc(2024, 1, 2, 19, 45),  # exactly its close
            ]
        )
        indices = _asof_indices(stamps, _mins(15), instants)
        assert list(indices) == [-1, 0]


class TestStripConstruction:
    def test_warmup_bar_zero_is_the_all_neutral_compose(self, env) -> None:
        cache, _ = env
        start, end = _window()
        strip = build_score_strip(
            SYMBOL, _params(), window_start=start, window_end=end, cache=cache
        )
        # Bar 0: every indicator in warmup → no votes, neutral sentiment,
        # MTF unavailable → the composer's own literals (test_case_f of
        # test_score_composition: 46.0 via the ema9_below_ema21 penalty).
        assert strip.bars.scores[0] == 46.0

    def test_oracle_bar_matches_the_live_composition_bit_exactly(self, env) -> None:
        cache, frames = env
        params = _params()
        start, end = _window()
        strip = build_score_strip(
            SYMBOL, params, window_start=start, window_end=end, cache=cache
        )
        f5 = frames["5m"]
        k = 150  # warm in every timeframe (day-2 evening)
        closes = f5["close"].astype(float)
        cfg = _score_config(params)
        decision_instant = f5["timestamp"].iloc[k] + _mins(5)

        def asof_index(tf: str) -> int:
            fh = frames[tf]
            ends = fh["timestamp"] + _mins(int(tf[:-1]))
            candidates = [i for i, e in enumerate(ends) if e <= decision_instant]
            assert candidates, "oracle bar must have a closed higher-TF bar"
            return candidates[-1]

        j15, j1h = asof_index("15m"), asof_index("1h")
        c15 = frames["15m"]["close"].astype(float)
        c1h = frames["1h"]["close"].astype(float)
        tf_inputs = {
            "5m": TfAlignmentInput(
                close=float(closes.iloc[k]),
                ema21=float(ema(closes, 21).iloc[k]),
                macd_hist=float(macd(closes, 12, 26, 9)[2].iloc[k]),
            ),
            "15m": TfAlignmentInput(
                close=float(c15.iloc[j15]),
                ema21=float(ema(c15, 21).iloc[j15]),
                macd_hist=float(macd(c15, 12, 26, 9)[2].iloc[j15]),
            ),
            "1h": TfAlignmentInput(
                close=float(c1h.iloc[j1h]),
                ema21=float(ema(c1h, 21).iloc[j1h]),
                macd_hist=float(macd(c1h, 12, 26, 9)[2].iloc[j1h]),
            ),
        }
        window = f5.iloc[max(0, k - 29) : k + 1]  # 30-row CDL context (oracle's own)
        pattern_score = score_patterns(
            detect_patterns(window, "5m", PATTERN_LOOKBACK)
        ).pattern_score
        inputs = ScoreInputs(
            current_price=float(closes.iloc[k]),
            rsi=float(rsi(closes, RSI_PERIOD).iloc[k]),
            macd_hist=float(macd(closes, 12, 26, 9)[2].iloc[k]),
            ema9=float(ema(closes, 9).iloc[k]),
            ema21=float(ema(closes, 21).iloc[k]),
            pattern_score=pattern_score,
            mtf_consensus=mtf_consensus(tf_inputs, ("5m", "15m", "1h")),
            adx=None,
            volume_signal="normal",  # constant volume → ratio exactly 1.0
            regime_adjustment=0.0,
            sentiment_confidence=cfg.neutral_confidence,
            sentiment="neutral",
            resistance_levels=(),
        )
        expected = compose_score(inputs, cfg).combined_score
        assert strip.bars.scores[k] == expected

    def test_future_perturbation_leaves_earlier_scores_bit_identical(
        self, tmp_path: Path
    ) -> None:
        root_a, root_b = tmp_path / "a", tmp_path / "b"
        frames_a = _write_cache(root_a)
        _write_cache(root_b)
        # Perturb the LAST session's 15m tape in store B: a violent crash.
        perturbed = frames_a["15m"].copy()
        mask = perturbed["timestamp"].dt.date == _utc(2024, 1, PERTURBED_DAY).date()
        perturbed.loc[mask, ["open", "high", "low", "close"]] = 50.0
        BarsCache(root=root_b).merge_year("15m", SYMBOL, 2024, perturbed)

        start, end = _window()
        strip_a = build_score_strip(
            SYMBOL,
            _params(),
            window_start=start,
            window_end=end,
            cache=BarsCache(root=root_a),
        )
        strip_b = build_score_strip(
            SYMBOL,
            _params(),
            window_start=start,
            window_end=end,
            cache=BarsCache(root=root_b),
        )
        first_perturbed = sum(
            1
            for ts in strip_a.bars.close_ts
            if ts.date() < _utc(2024, 1, PERTURBED_DAY).date()
        )
        assert first_perturbed == 2 * SESSION_BARS_5M
        # Everything BEFORE the perturbed period must be bit-identical.
        assert (
            strip_a.bars.scores[:first_perturbed]
            == (strip_b.bars.scores[:first_perturbed])
        )
        assert (
            strip_a.bars.patterns_at[:first_perturbed]
            == (strip_b.bars.patterns_at[:first_perturbed])
        )

    def test_determinism_c6(self, env) -> None:
        cache, _ = env
        start, end = _window()
        first = build_score_strip(
            SYMBOL, _params(), window_start=start, window_end=end, cache=cache
        )
        second = build_score_strip(
            SYMBOL, _params(), window_start=start, window_end=end, cache=cache
        )
        assert first.bars == second.bars
        assert first.adv_shares == second.adv_shares

    def test_batch_detection_equals_per_bar_detection(self, env) -> None:
        _, frames = env
        f5 = frames["5m"]
        batch = detect_patterns_batch(
            f5[["open", "high", "low", "close"]], "5m", PATTERN_LOOKBACK
        )
        sampled = [*range(0, len(f5), 25), len(f5) - 1]
        for k in sampled:
            window = f5.iloc[max(0, k - 29) : k + 1]
            per_bar = detect_patterns(window, "5m", PATTERN_LOOKBACK)
            assert {r.name for r in batch[k]} == {r.name for r in per_bar}
            assert score_patterns(batch[k]).pattern_score == (
                score_patterns(per_bar).pattern_score
            )

    def test_adv_is_the_window_mean_daily_volume(self, env) -> None:
        cache, _ = env
        start, end = _window()
        strip = build_score_strip(
            SYMBOL, _params(), window_start=start, window_end=end, cache=cache
        )
        assert strip.adv_shares == pytest.approx(78000.0)


class TestWindowEnforcement:
    def test_oos_boundary_is_hard(self, env) -> None:
        cache, _ = env
        boundary = _utc(2024, 1, 3, 20, 0)
        strip = build_score_strip(
            SYMBOL,
            _params(),
            window_start=_utc(2024, 1, 1),
            window_end=boundary,
            cache=cache,
        )
        assert strip.bars.close_ts[-1] < boundary

    def test_naive_window_bounds_are_rejected(self, env) -> None:
        cache, _ = env
        with pytest.raises(ValueError, match="timezone-aware"):
            build_score_strip(
                SYMBOL,
                _params(),
                # Deliberately naive — the builder must refuse it (R2).
                window_start=cast("pd.Timestamp", pd.Timestamp(2024, 1, 1)),
                window_end=_utc(2024, 1, 5),
                cache=cache,
            )

    def test_inverted_window_is_rejected(self, env) -> None:
        cache, _ = env
        with pytest.raises(ValueError, match="must precede"):
            build_score_strip(
                SYMBOL,
                _params(),
                window_start=_utc(2024, 1, 5),
                window_end=_utc(2024, 1, 1),
                cache=cache,
            )

    def test_missing_symbol_fails_closed(self, tmp_path: Path) -> None:
        empty = tmp_path / "empty"
        empty.mkdir()
        start, end = _window()
        with pytest.raises(ValueError, match="fail-closed"):
            build_score_strip(
                "NOPE",
                _params(),
                window_start=start,
                window_end=end,
                cache=BarsCache(root=empty),
            )


class TestStructuralPurity:
    def test_no_legacy_agents_import_and_no_wall_clock(self) -> None:
        module_file = Path(__file__).resolve().parents[1] / "data" / "score_strip.py"
        text = module_file.read_text(encoding="utf-8")
        tree = ast.parse(text)
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported += [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                imported.append(node.module or "")
        assert not any(name.startswith("agents") for name in imported)
        assert "datetime.now" not in text
        assert "random" not in {name.split(".")[0] for name in imported}
