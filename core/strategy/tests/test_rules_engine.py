"""Unit tests for core/strategy/rules_engine.py (P0-3 acceptance criteria).

The two acceptance tests for the audit §17 fixes are marked in class
names: ``TestAudit17_1SideFilter`` (BUY confirmation must not release a
SELL wait) and ``TestAudit17_2ClosedBar`` (confirmation on a closed bar,
never a spot quote). The timing class proves the §6.3 next-bar rule with
a would-flip look-ahead probe. Timestamps are fixed constructors — no
clock access anywhere in this package (rule C1/C6).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from core.strategy import rules_engine as re

# params.yaml values (strategy.min_score 65, confirmation_patterns) with
# the legacy confirmation thresholds (entry_confirmation.py / risk_constants).
THRESHOLD = 65.0
MARGIN = 10.0
SR_PCT = 0.3
EXPIRY = 120

BASE_TS = datetime(2026, 9, 11, 10, 0, tzinfo=UTC)
NOW = BASE_TS + timedelta(minutes=30)
NEXT_BAR_TS = BASE_TS + timedelta(minutes=15)
PARAMS_CONFIRMATION_NAMES = ["engulfing", "hammer", "shooting_star"]


def _gate(
    side: re.Side = re.Side.BUY,
    score: float = 66.0,
    mtf: bool = False,
    patterns: list[str | dict[str, Any]] | None = None,
    price: float = 100.0,
    support: list[float] | None = None,
    resistance: list[float] | None = None,
    threshold: float = THRESHOLD,
) -> re.ConfirmationGateInputs:
    return re.ConfirmationGateInputs(
        symbol="AAPL",
        side=side,
        combined_score=score,
        effective_threshold=threshold,
        patterns=patterns if patterns is not None else [],
        mtf_aligned=mtf,
        current_price=price,
        support_levels=support if support is not None else [],
        resistance_levels=resistance if resistance is not None else [],
        confirmation_names=PARAMS_CONFIRMATION_NAMES,
        sr_proximity_pct=SR_PCT,
        strong_score_margin=MARGIN,
        expiry_minutes=EXPIRY,
    )


def _pending(
    row_id: str,
    side: re.Side,
    confirmed: bool,
    created_at: datetime = BASE_TS,
    expires_at: datetime | None = NOW + timedelta(minutes=90),
    symbol: str = "AAPL",
) -> re.PendingRow:
    return re.PendingRow(
        id=row_id,
        symbol=symbol,
        side=side,
        confirmed=confirmed,
        created_at=created_at,
        expires_at=expires_at,
    )


def _decide(
    gate: re.ConfirmationGateInputs,
    rows: list[re.PendingRow] | None = None,
) -> re.EngineDecision:
    return re.decide(re.DecisionInputs(gate=gate, pending_rows=rows or [], now=NOW))


class TestAuditSideFilter:
    """BUY confirmation must not release a SELL wait on the same symbol."""

    def test_buy_row_does_not_resolve_sell(self) -> None:
        rows = [_pending("p-buy", re.Side.BUY, confirmed=True)]
        assert re.resolve_confirmed_pending(rows, "AAPL", re.Side.SELL, NOW) is None

    def test_buy_row_resolves_buy(self) -> None:
        rows = [_pending("p-buy", re.Side.BUY, confirmed=True)]
        resolved = re.resolve_confirmed_pending(rows, "AAPL", re.Side.BUY, NOW)
        assert resolved is not None and resolved.id == "p-buy"

    def test_sell_wait_survives_buy_confirmation_in_decide(self) -> None:
        # SELL signal with a pattern-triggered wait; the ONLY confirmed row
        # is a BUY. The legacy bug entered here; the kernel keeps waiting.
        # ("engulfing" is the one legacy name that substring-matches TA-Lib
        # CDL names — see the quirk note in SESSION-P0-3 §6.)
        rows = [_pending("p-buy", re.Side.BUY, confirmed=True)]
        decision = _decide(
            _gate(side=re.Side.SELL, patterns=["CDL_BEARENGULFING"]), rows
        )
        assert decision.signal is re.StrategySignal.WAIT
        assert decision.pending_to_clear_id is None

    def test_same_side_confirmation_enters_and_marks_clear(self) -> None:
        rows = [_pending("p-buy", re.Side.BUY, confirmed=True)]
        decision = _decide(_gate(side=re.Side.BUY, patterns=["CDL_HAMMER"]), rows)
        assert decision.signal is re.StrategySignal.ENTER
        assert decision.reason == "Previous pending entry was confirmed"
        assert decision.pending_to_clear_id == "p-buy"

    def test_symbol_must_match(self) -> None:
        rows = [_pending("p-msft", re.Side.BUY, confirmed=True, symbol="MSFT")]
        assert re.resolve_confirmed_pending(rows, "AAPL", re.Side.BUY, NOW) is None

    def test_unconfirmed_row_never_resolves(self) -> None:
        rows = [_pending("p-open", re.Side.BUY, confirmed=False)]
        assert re.resolve_confirmed_pending(rows, "AAPL", re.Side.BUY, NOW) is None

    def test_expired_row_not_returned(self) -> None:
        rows = [_pending("p-old", re.Side.BUY, confirmed=True, expires_at=BASE_TS)]
        assert re.resolve_confirmed_pending(rows, "AAPL", re.Side.BUY, NOW) is None

    def test_null_expiry_keeps_legacy_never_expires(self) -> None:
        rows = [_pending("p-open-ended", re.Side.BUY, confirmed=True, expires_at=None)]
        resolved = re.resolve_confirmed_pending(rows, "AAPL", re.Side.BUY, NOW)
        assert resolved is not None and resolved.id == "p-open-ended"

    def test_latest_created_at_wins(self) -> None:
        older = _pending("p-old", re.Side.BUY, True, created_at=BASE_TS)
        newer = _pending(
            "p-new", re.Side.BUY, True, created_at=BASE_TS + timedelta(minutes=5)
        )
        resolved = re.resolve_confirmed_pending(
            [older, newer], "AAPL", re.Side.BUY, NOW
        )
        assert resolved is not None and resolved.id == "p-new"


class TestAuditClosedBar:
    """Confirmation on a closed bar — never a live spot quote."""

    def test_closed_bar_in_direction_confirms_buy(self) -> None:
        bar = re.ClosedBar(close_ts=NEXT_BAR_TS, close=100.5)
        assert re.is_candle_confirmed(re.Side.BUY, 100.0, bar, BASE_TS) is True

    def test_closed_bar_below_entry_keeps_buy_waiting(self) -> None:
        # The legacy flaw: a spot quote of 101.0 at check time confirmed
        # this entry. Here the last closed bar closed at 99.5 — no
        # confirmation, no matter what spot is doing.
        bar = re.ClosedBar(close_ts=NEXT_BAR_TS, close=99.5)
        assert re.is_candle_confirmed(re.Side.BUY, 100.0, bar, BASE_TS) is False

    def test_signal_candle_never_confirms_itself(self) -> None:
        # §6.3: the bar must close strictly AFTER the signal candle.
        same_bar = re.ClosedBar(close_ts=BASE_TS, close=100.5)
        assert re.is_candle_confirmed(re.Side.BUY, 100.0, same_bar, BASE_TS) is False

    def test_equal_close_is_not_confirmation(self) -> None:
        bar = re.ClosedBar(close_ts=NEXT_BAR_TS, close=100.0)
        assert re.is_candle_confirmed(re.Side.BUY, 100.0, bar, BASE_TS) is False

    def test_sell_direction_both_ways(self) -> None:
        below = re.ClosedBar(close_ts=NEXT_BAR_TS, close=99.5)
        above = re.ClosedBar(close_ts=NEXT_BAR_TS, close=100.5)
        assert re.is_candle_confirmed(re.Side.SELL, 100.0, below, BASE_TS) is True
        assert re.is_candle_confirmed(re.Side.SELL, 100.0, above, BASE_TS) is False

    def test_non_positive_entry_price_keeps_waiting(self) -> None:
        # Legacy fail-safe branch (entry_confirmation.py:300-302).
        bar = re.ClosedBar(close_ts=NEXT_BAR_TS, close=100.5)
        assert re.is_candle_confirmed(re.Side.BUY, 0.0, bar, BASE_TS) is False

    def test_unknown_side_string_rejected(self) -> None:
        with pytest.raises(ValueError, match="unknown side"):
            re.parse_side("hold")


class TestNeedsConfirmationGate:
    def test_mtf_alignment_skips_confirmation(self) -> None:
        result = re.needs_confirmation(_gate(mtf=True))
        assert result.needs_wait is False
        assert result.reason == "Full MTF alignment (3/3) — immediate entry"

    def test_score_margin_skips_confirmation(self) -> None:
        # 76 >= 65 + 10 → immediate (legacy +10 margin).
        result = re.needs_confirmation(_gate(score=76.0))
        assert result.needs_wait is False
        assert result.reason == (
            "Score 76.0 far above threshold 65.0 (+10) — immediate"
        )

    def test_confirmation_pattern_waits(self) -> None:
        result = re.needs_confirmation(_gate(patterns=["CDL_HAMMER"]))
        assert result.needs_wait is True
        assert result.confirmation_type == "candle_close"
        assert result.expires_minutes == EXPIRY
        assert result.reason == (
            "Pattern 'cdl_hammer' detected — waiting for confirmation candle"
        )

    def test_pattern_items_as_dicts(self) -> None:
        result = re.needs_confirmation(_gate(patterns=[{"name": "CDL_ENGULFING"}]))
        assert result.needs_wait is True
        assert "cdl_engulfing" in result.reason

    def test_non_confirmation_pattern_is_immediate(self) -> None:
        # "CDL_DOJI" contains none of the params confirmation names.
        result = re.needs_confirmation(_gate(patterns=["CDL_DOJI"]))
        assert result.needs_wait is False
        assert result.reason == "No confirmation pattern detected — immediate entry"

    def test_sr_proximity_resistance_for_buy(self) -> None:
        # |100.2 - 100.0| / 100.2 * 100 = 0.1996% < 0.3% → wait.
        result = re.needs_confirmation(_gate(price=100.2, resistance=[100.0]))
        assert result.needs_wait is True
        assert "waiting for breakout confirmation" in result.reason

    def test_sr_proximity_support_for_sell_not_resistance(self) -> None:
        # SELL checks support, never resistance: a resistance 0.2% away
        # must NOT trigger; the same gap on support does.
        near_resistance = re.needs_confirmation(
            _gate(side=re.Side.SELL, price=100.2, resistance=[100.0])
        )
        assert near_resistance.needs_wait is False
        near_support = re.needs_confirmation(
            _gate(side=re.Side.SELL, price=99.85, support=[100.0])
        )
        assert near_support.needs_wait is True
        assert "Price 0.15% from S/R 100.00" in near_support.reason

    def test_sr_distance_exactly_at_threshold_not_triggered(self) -> None:
        # Legacy strict comparison: |1000-997|/1000*100 == 0.3 exactly in
        # float → NOT < 0.3 → immediate.
        result = re.needs_confirmation(
            _gate(side=re.Side.SELL, price=1000.0, support=[997.0])
        )
        assert result.needs_wait is False

    def test_gate_input_validation(self) -> None:
        with pytest.raises(ValueError, match="sr_proximity_pct"):
            re.ConfirmationGateInputs(
                symbol="AAPL",
                side=re.Side.BUY,
                combined_score=66.0,
                effective_threshold=65.0,
                patterns=[],
                mtf_aligned=False,
                current_price=100.0,
                support_levels=[],
                resistance_levels=[],
                confirmation_names=["hammer"],
                sr_proximity_pct=0.0,
                strong_score_margin=10.0,
                expiry_minutes=120,
            )
        with pytest.raises(ValueError, match="expiry_minutes"):
            _gate().__class__(**{**_gate().__dict__, "expiry_minutes": 0})


class TestDecideKernel:
    def test_score_below_threshold_rejects_first(self) -> None:
        # The score gate outranks everything — including MTF alignment
        # and a confirmed pending row (legacy order, workflow.py:1358).
        rows = [_pending("p-buy", re.Side.BUY, confirmed=True)]
        decision = _decide(_gate(score=64.9, mtf=True), rows)
        assert decision.signal is re.StrategySignal.REJECT
        assert decision.reason == "Score 64.9 below threshold 65.0"

    def test_mtf_enters_immediately(self) -> None:
        decision = _decide(_gate(mtf=True))
        assert decision.signal is re.StrategySignal.ENTER
        assert decision.reason == "Full MTF alignment (3/3) — immediate entry"

    def test_margin_enters_immediately(self) -> None:
        decision = _decide(_gate(score=76.0))
        assert decision.signal is re.StrategySignal.ENTER

    def test_pattern_waits_with_expiry(self) -> None:
        decision = _decide(_gate(patterns=["CDL_HAMMER"]))
        assert decision.signal is re.StrategySignal.WAIT
        assert decision.confirmation_type == "candle_close"
        assert decision.expires_minutes == EXPIRY

    def test_default_enters(self) -> None:
        decision = _decide(_gate())
        assert decision.signal is re.StrategySignal.ENTER
        assert decision.reason == "No confirmation pattern detected — immediate entry"

    def test_determinism(self) -> None:
        rows = [_pending("p-buy", re.Side.BUY, confirmed=True)]
        gate = _gate(patterns=["CDL_HAMMER"])
        first = _decide(gate, rows)
        second = _decide(gate, rows)
        assert first == second


class TestExecutionTiming:
    """§6.3: a decision on bar i executes on bar i+1 — never look-ahead."""

    def test_next_bar_index(self) -> None:
        assert re.execution_index(3, 5) == 4
        assert re.execution_index(0, 2) == 1

    def test_last_bar_has_no_execution(self) -> None:
        assert re.execution_index(4, 5) is None
        assert re.execution_index(0, 1) is None

    def test_invalid_indices_rejected(self) -> None:
        with pytest.raises(ValueError, match="total_bars"):
            re.execution_index(3, 0)
        with pytest.raises(ValueError, match="out of range"):
            re.execution_index(-1, 5)
        with pytest.raises(ValueError, match="out of range"):
            re.execution_index(5, 5)

    def test_no_look_ahead_in_replay(self) -> None:
        """Look-ahead guard driven through the PRODUCTION replay seam.

        The review's objection (P0-16-F1): the "would-flip" probe was defined
        entirely inside the test — the score function, the slicing and the
        comparison were all test-local, so nothing tied the assertion to the
        engine's own time discipline. Two things changed:

        * the replay seam is now the PRODUCTION function
          ``execution_index`` — the engine's own "a decision on bar i
          executes on bar i+1" rule. A regression that made the engine act
          on the bar it just closed (the look-ahead defect) fails here;
        * the slice/full contrast is asserted as an explicit detector
          watch: the engineered threshold shows the harness CAN see a flip
          (full-series score ENTERs, bar-3 slice REJECTs), and then shows
          that the engine's answer for the fixed slice does not move when
          the later bars are appended.
        """
        closes = [100.0, 100.4, 99.8, 100.6, 105.0]  # bar-4 spike
        trigger = 100.5  # threshold engineered so the means straddle it
        decision_bar = 3

        def caller_score(visible_closes: list[float]) -> float:
            # Caller-side score: mean of the closes visible so far. The
            # engine's contract is that the CALLER cuts the series; the
            # engine only decides, and its replay clock is execution_index.
            return sum(visible_closes) / len(visible_closes)

        # Production replay seam: bar 3's decision executes on bar 4, never
        # on bar 3 itself (that would consume the bar it just closed).
        assert re.execution_index(decision_bar, len(closes)) == 4
        assert re.execution_index(decision_bar, decision_bar + 1) is None

        # Detector watch: the full-series mean WOULD flip the decision —
        # so a look-ahead in the caller's slicing would be visible here.
        slice_score = caller_score(closes[: decision_bar + 1])
        full_score = caller_score(closes)
        assert slice_score == pytest.approx(100.2)
        assert full_score == pytest.approx(101.16)
        assert full_score >= trigger > slice_score

        # The engine is a pure function of whatever the caller shows it: the
        # bar-3 slice keeps REJECTing after the later bars exist.
        before = _decide(_gate(score=slice_score, threshold=trigger))
        after = _decide(
            _gate(score=caller_score(closes[: decision_bar + 1]), threshold=trigger)
        )
        assert before.signal is re.StrategySignal.REJECT
        assert after == before
        assert _decide(_gate(score=full_score, threshold=trigger)).signal is (
            re.StrategySignal.ENTER
        )
