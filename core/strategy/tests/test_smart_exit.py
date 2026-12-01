"""P1-5-R2 smart-exit tests — worksheet-first bit-exact (MEM-057).

Every expected literal is walked from the legacy source lines
(``agents/risk_management/smart_exit.py``:103-188 and the constants in
``shared/risk_constants.py``:114-322) — never from the ported module.
"""

from __future__ import annotations

import pytest
from core.strategy.smart_exit import (
    LEGACY_SPEC,
    SmartExitInputs,
    evaluate_smart_exit_decision,
)


def _base(**overrides: object) -> SmartExitInputs:
    fields: dict[str, object] = {
        "direction": "buy",
        "entry_price": 100.0,
        "current_price": 100.6,  # pnl +0.6% — above the 0.5% gate
        "pattern_score": 0.0,
        "rsi": 60.0,
        "ema9": 101.0,
        "ema21": 100.0,
        "sentiment": "neutral",
        "volume_trend": "increasing",
        "resistance_levels": (),
        "support_levels": (),
    }
    fields.update(overrides)
    return SmartExitInputs(**fields)  # type: ignore[arg-type]


class TestWorksheetCases:
    def test_case_a_profitable_but_no_signal_holds(self) -> None:
        out = evaluate_smart_exit_decision(_base(), LEGACY_SPEC)
        assert out.recommendation == "hold"
        assert out.signal_score == 0
        assert out.signals == ()
        assert out.pnl_pct == pytest.approx(0.6)

    def test_case_b_four_signals_reach_exit_now(self) -> None:
        out = evaluate_smart_exit_decision(
            _base(
                current_price=101.0,  # pnl +1.0%, also > entry for volume
                pattern_score=-0.5,  # ≤ -0.3 → +30
                rsi=80.0,  # ≥ 75 → +20
                ema9=99.0,
                ema21=100.0,  # crossover → +25
                volume_trend="decreasing",  # current > entry → +15
            ),
            LEGACY_SPEC,
        )
        assert out.signal_score == 90
        assert out.recommendation == "exit_now"
        assert [s.signal for s in out.signals] == [
            "bearish_pattern",
            "rsi_overbought",
            "ema_crossover",
            "volume_divergence",
        ]
        assert [s.points for s in out.signals] == [30, 20, 25, 15]

    def test_case_c_bearish_pattern_alone_is_reduce(self) -> None:
        out = evaluate_smart_exit_decision(
            _base(pattern_score=-0.4),  # +30 — in the warn band
            LEGACY_SPEC,
        )
        assert out.signal_score == 30
        assert out.recommendation == "reduce"

    def test_case_d_profit_gate_blocks_scoring_entirely(self) -> None:
        # pnl +0.2% < 0.5% — even a maximal bearish tape must not score.
        out = evaluate_smart_exit_decision(
            _base(
                current_price=100.2,
                pattern_score=-0.9,
                rsi=90.0,
                ema9=99.0,
                ema21=100.0,
                volume_trend="decreasing",
            ),
            LEGACY_SPEC,
        )
        assert out.recommendation == "hold"
        assert out.signal_score == 0
        assert out.signals == ()

    def test_case_e_present_negative_sentiment_scores(self) -> None:
        out = evaluate_smart_exit_decision(
            _base(sentiment="bearish", ema9=99.0, ema21=100.0),  # +25 +25
            LEGACY_SPEC,
        )
        assert out.signal_score == 50
        assert out.recommendation == "reduce"

    def test_case_f_sell_direction_branches_fare_verbatim(self) -> None:
        out = evaluate_smart_exit_decision(
            _base(
                direction="sell",
                current_price=99.0,  # pnl +1.0% for a short
                pattern_score=0.5,  # bullish pattern vs a short → +30
                rsi=20.0,  # ≤ 25 → +20
                # base ema9=101 > ema21=100 → the SELL crossover branch → +25
            ),
            LEGACY_SPEC,
        )
        assert out.pnl_pct == pytest.approx(1.0)
        assert out.signal_score == 75
        assert out.recommendation == "exit_now"
        assert [s.signal for s in out.signals] == [
            "bullish_pattern",
            "rsi_oversold",
            "ema_crossover",
        ]

    def test_case_f2_sell_direction_without_ema_crossover(self) -> None:
        out = evaluate_smart_exit_decision(
            _base(
                direction="sell",
                current_price=99.0,
                pattern_score=0.5,
                rsi=20.0,
                ema9=99.0,
                ema21=100.0,  # ema9 < ema21 → no SELL crossover
            ),
            LEGACY_SPEC,
        )
        assert out.signal_score == 50
        assert out.recommendation == "reduce"

    def test_case_g_resistance_hit_and_the_sr_band(self) -> None:
        only_sr = evaluate_smart_exit_decision(
            _base(resistance_levels=(100.5, 102.0)),  # current 100.6 ≥ 100.5 → +20
            LEGACY_SPEC,
        )
        assert only_sr.signal_score == 20
        assert only_sr.recommendation == "hold"
        with_ema = evaluate_smart_exit_decision(
            _base(resistance_levels=(100.5, 102.0), ema9=99.0, ema21=100.0),
            LEGACY_SPEC,
        )
        assert with_ema.signal_score == 45
        assert with_ema.recommendation == "reduce"

    def test_neutral_sentiment_never_fires_the_branch(self) -> None:
        out = evaluate_smart_exit_decision(_base(sentiment="neutral"), LEGACY_SPEC)
        assert not any(s.signal == "negative_sentiment" for s in out.signals)

    def test_absent_sr_levels_never_fire_the_branch(self) -> None:
        out = evaluate_smart_exit_decision(_base(), LEGACY_SPEC)
        assert not any(s.signal == "resistance_hit" for s in out.signals)

    def test_determinism_c6(self) -> None:
        inputs = _base(pattern_score=-0.5, rsi=80.0, volume_trend="decreasing")
        first = evaluate_smart_exit_decision(inputs, LEGACY_SPEC)
        for _ in range(3):
            assert evaluate_smart_exit_decision(inputs, LEGACY_SPEC) == first
