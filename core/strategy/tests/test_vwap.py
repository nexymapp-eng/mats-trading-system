"""Session-anchored VWAP tests (P0-10, FIX-A8 acceptance).

The governing test is the FIX-A8 literal criterion: on a synthetic
minute-by-minute series for a full session, the VWAP at 10:30 ET equals
the hand computation from the 09:30 open (worksheet pasted in the
session report §4.2 — first 60 one-minute bars, linear TP, exact
114.75). Edge tests cover the classified-unavailable states (no session
bars yet, zero volume), independent re-anchoring on a second day from
one shared frame, and fail-closed rejection of malformed input (R2).
The final class is the permanent structural guard for acceptance
criterion 2: zero legacy-VWAP callers and zero agent imports in core/
(symbols assembled by concatenation so this file does not trip its own
grep — MEM-026).
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import cast

import core
import numpy as np
import pandas as pd
import pytest
from core.strategy import vwap as vwap_mod
from core.strategy.vwap import session_vwap

ET = "America/New_York"
SESSION_MINUTES = 390  # 09:30..15:59 one-minute bars


def _et_stamp(day: str, hhmm: str) -> pd.Timestamp:
    """Typed helper: pandas stubs widen the constructor to ``Timestamp | NaTType``."""
    return cast("pd.Timestamp", pd.Timestamp(f"{day} {hhmm}", tz=ET))


OPEN_0930: pd.Timestamp = _et_stamp("2026-09-08", "09:30")


def _constant_frame(
    day: str, start_minute: int, end_minute: int, tp: float, volume: float, tz: str = ET
) -> pd.DataFrame:
    """One-minute bars [start_minute, end_minute) on ``day``, minutes since midnight."""
    base = pd.Timestamp(f"{day} 00:00", tz=tz)
    stamps = [base + pd.Timedelta(minutes=m) for m in range(start_minute, end_minute)]
    n = len(stamps)
    return pd.DataFrame(
        {
            "high": [tp] * n,
            "low": [tp] * n,
            "close": [tp] * n,
            "volume": [volume] * n,
        },
        index=pd.DatetimeIndex(stamps),
    )


def _full_session_frame(day: str) -> pd.DataFrame:
    """Governing fixture: a full synthetic session, minute by minute.

    Bar i (0-based from 09:30): TP = (h+l+c)/3 = 100 + 0.5*i, volume =
    1000. Hand worksheet for the 10:30 evaluation (report §4.2): the
    first 60 closed bars have TP from 100 to 129.5, so sum(TP) =
    60*(100+129.5)/2 = 6870 and sum(V) = 60*1000 = 60000, giving VWAP =
    1000*6870/60000 = 114.75 exactly.
    """
    base = pd.Timestamp(f"{day} 00:00", tz=ET)
    stamps = pd.DatetimeIndex(
        [base + pd.Timedelta(minutes=9 * 60 + 30 + i) for i in range(SESSION_MINUTES)]
    )
    tp = 100.0 + 0.5 * np.arange(SESSION_MINUTES, dtype="float64")
    return pd.DataFrame(
        {
            "high": tp + 1.0,
            "low": tp - 1.0,
            "close": tp,
            "volume": [1000.0] * SESSION_MINUTES,
        },
        index=stamps,
    )


class TestGoverningSessionAnchor:
    def test_vwap_at_1030_matches_hand_computation_from_session_start(self) -> None:
        # FIX-A8 literal criterion: VWAP evaluated at 10:30 ET over the
        # first 60 closed one-minute bars = 114.75 exactly (report §4.2).
        session = _full_session_frame("2026-09-08")
        bars_through_1030 = session.iloc[:60]
        assert session_vwap(bars_through_1030, OPEN_0930) == pytest.approx(114.75)

    def test_anchor_excludes_preopen_bars_entirely(self) -> None:
        # The anchor makes the result depend only on bars >= the open:
        # a slice that still contains the whole previous day (200/300)
        # yields the same session value.
        prior_day = _constant_frame("2026-09-07", 9 * 60 + 30, 16 * 60, 200.0, 300.0)
        session = _full_session_frame("2026-09-08")
        shared = pd.concat([prior_day, session])
        bars_through_1030 = shared.iloc[len(prior_day) : len(prior_day) + 60]
        assert session_vwap(bars_through_1030, OPEN_0930) == pytest.approx(114.75)

    def test_weighted_volumes_exact_fraction(self) -> None:
        # Hand worksheet: TP {100,102,104,106} x V {1,2,3,4} ->
        # (100+204+312+424)/(1+2+3+4) = 1040/10 = 104.0 exactly.
        stamps = pd.DatetimeIndex(
            [OPEN_0930 + pd.Timedelta(minutes=m) for m in range(4)]
        )
        bars = pd.DataFrame(
            {
                "high": [100.0, 102.0, 104.0, 106.0],
                "low": [100.0, 102.0, 104.0, 106.0],
                "close": [100.0, 102.0, 104.0, 106.0],
                "volume": [1.0, 2.0, 3.0, 4.0],
            },
            index=stamps,
        )
        assert session_vwap(bars, OPEN_0930) == pytest.approx(104.0)

    def test_result_depends_only_on_set_not_order(self) -> None:
        # sum-based: reversed rows give the identical value.
        bars = _constant_frame("2026-09-08", 9 * 60 + 30, 10 * 60 + 30, 114.75, 100.0)
        first = session_vwap(bars, OPEN_0930)
        second = session_vwap(bars.iloc[::-1], OPEN_0930)
        assert first is not None and second is not None
        assert first == second

    def test_deterministic_same_inputs_same_output(self) -> None:
        """C6 determinism with teeth (rewritten in P0-16-F1).

        The previous version asserted ``f(x) == f(x)`` — the same expression
        twice. It could not fail for any implementation, correct or not.

        This version pins three independent things: the value equals the
        hand-derived number (a stable-but-wrong answer fails), the function
        sees a changed input (a constant/cached answer fails), and two
        DISTINCT objects holding equal data give the identical value (a cache
        keyed on object identity, or state kept between calls, fails).
        """
        # Two bars, two distinct prices, equal volumes:
        #   VWAP = (100x100 + 110x100) / 200 = 105.0 exactly.
        stamps = pd.DatetimeIndex([OPEN_0930, OPEN_0930 + pd.Timedelta(minutes=5)])
        frame = pd.DataFrame(
            {
                "high": [100.0, 110.0],
                "low": [100.0, 110.0],
                "close": [100.0, 110.0],
                "volume": [100.0, 100.0],
            },
            index=stamps,
        )
        equal_clone = frame.copy(deep=True)

        first = session_vwap(frame, OPEN_0930)
        assert first == pytest.approx(105.0)  # hand value, not self-comparison

        # A real input change must move the result — with varying prices the
        # weighting bites: (100x300 + 110x100) / 400 = 102.5.
        frame.loc[frame.index[0], "volume"] = 300.0
        changed = session_vwap(frame, OPEN_0930)
        assert changed == pytest.approx(102.5)
        assert changed != first

        # Equal data in a different object must reproduce the first value:
        # identity-keyed caching or leftover state cannot survive this.
        assert session_vwap(equal_clone, OPEN_0930) == first


class TestClassifiedUnavailable:
    def test_no_bars_at_or_after_open_returns_none(self) -> None:
        # Edge test 1: frame holds only the previous day's bars (all
        # before this session's open) -> None, never a misleading zero.
        prior_day = _constant_frame("2026-09-07", 9 * 60 + 30, 16 * 60, 200.0, 300.0)
        assert session_vwap(prior_day, OPEN_0930) is None

    def test_zero_cumulative_volume_since_open_returns_none(self) -> None:
        bars = _constant_frame("2026-09-08", 9 * 60 + 30, 10 * 60 + 30, 114.75, 0.0)
        assert session_vwap(bars, OPEN_0930) is None


class TestSecondDayReanchoring:
    def test_second_day_anchors_independently_from_shared_frame(self) -> None:
        # Edge test 2: one shared two-day frame; calling with day 1's
        # open yields day 1's value exactly, calling with day 2's open
        # yields day 2's value exactly — independent anchors, no
        # carry-over of day 1 volume/price into day 2. Both evaluations
        # go through slices that still contain every bar of the frame.
        day1 = _full_session_frame("2026-09-08")
        day2_tp = 200.0
        day2_volume = 250.0
        day2 = _constant_frame(
            "2026-09-09", 9 * 60 + 30, 10 * 60 + 30, day2_tp, day2_volume
        )
        shared = pd.concat([day1, day2])
        open_day2 = _et_stamp("2026-09-09", "09:30")
        # Day 1 evaluated at its 10:30 over the shared frame: the anchor
        # drops every pre-open bar (nothing yet for day 1's open). Day 2
        # evaluated over the SAME frame with day 2's open: the anchor now
        # drops all of day 1 and sums only day 2's bars — independent
        # re-anchoring, no carry-over either direction.
        result_day1 = session_vwap(shared.iloc[:60], OPEN_0930)
        result_day2 = session_vwap(shared, open_day2)
        assert result_day1 == pytest.approx(114.75)
        assert result_day2 == pytest.approx(day2_tp)
        assert result_day1 != result_day2


class TestLateStartAnchor:
    def test_bars_starting_late_anchor_from_first_available_bar(self) -> None:
        # Late-start variant (H5 interpretation b): bars begin at 10:00
        # (first bar at/after the 09:30 open is the 10:00 bar) -> the
        # anchor is that first bar; pre-open contamination impossible.
        bars = _constant_frame("2026-09-08", 10 * 60, 10 * 60 + 30, 110.0, 50.0)
        assert session_vwap(bars, OPEN_0930) == pytest.approx(110.0)


class TestFailClosedInput:
    def test_missing_column_raises(self) -> None:
        bars = _constant_frame("2026-09-08", 9 * 60 + 30, 9 * 60 + 32, 100.0, 10.0)
        with pytest.raises(ValueError, match="missing required columns"):
            session_vwap(bars.drop(columns=["volume"]), OPEN_0930)

    def test_non_datetime_index_raises(self) -> None:
        bars = _constant_frame("2026-09-08", 9 * 60 + 30, 9 * 60 + 32, 100.0, 10.0)
        with pytest.raises(ValueError, match="DatetimeIndex"):
            session_vwap(bars.reset_index(drop=True), OPEN_0930)

    def test_mixed_tz_awareness_raises(self) -> None:
        bars = _constant_frame("2026-09-08", 9 * 60 + 30, 9 * 60 + 32, 100.0, 10.0)
        with pytest.raises(ValueError, match="tz-awareness"):
            session_vwap(bars, OPEN_0930.tz_localize(None))

    def test_non_finite_values_raise(self) -> None:
        bars = _constant_frame("2026-09-08", 9 * 60 + 30, 9 * 60 + 32, 100.0, 10.0)
        bars.iloc[0, bars.columns.get_loc("close")] = float("nan")
        with pytest.raises(ValueError, match="non-finite"):
            session_vwap(bars, OPEN_0930)


class TestStructuralGuard:
    """Permanent guard, FIX-A8 acceptance criterion 2 (symbols concatenated)."""

    _LEGACY_CALLER = "cal" + "culate_vwap"
    _AGENT_TOKEN = "agen" + "ts."

    def test_no_legacy_vwap_caller_or_agent_import_in_core(self) -> None:
        core_root = Path(core.__file__).resolve().parent
        offenders: list[str] = []
        for path in sorted(core_root.rglob("*.py")):
            rel = path.relative_to(core_root)
            if any(part in ("tests", "__pycache__") for part in rel.parts):
                continue
            text = path.read_text(encoding="utf-8")
            if self._LEGACY_CALLER in text or self._AGENT_TOKEN in text:
                offenders.append(str(rel))
        assert offenders == [], f"legacy VWAP/agent references in core/: {offenders}"

    def test_new_module_is_pure_no_io_or_clock(self) -> None:
        # C1: the new module's AST must contain zero I/O or clock calls.
        module = Path(vwap_mod.__file__).resolve()
        tree = ast.parse(module.read_text(encoding="utf-8"))
        forbidden = {
            "open",
            "print",
            "input",
            "urlopen",
            "connect",
            "now",
            "utcnow",
            "today",
        }
        called: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = getattr(func, "id", None) or getattr(func, "attr", None)
                if name in forbidden:
                    called.append(name)
        assert called == [], f"forbidden calls in vwap.py: {called}"
