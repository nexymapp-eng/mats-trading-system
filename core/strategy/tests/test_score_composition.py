"""P1-5 composer tests — bit-exact against the worksheet (MEM-057).

Every expected literal comes from
``docs/agent-artifacts/P1-5/score_worksheet.py``, whose arithmetic walks
the legacy source lines directly (never this module). The config is built
from the live ``params.yaml`` score block (R5 — no local constants).
"""

from __future__ import annotations

import pytest
from core.config.params import get_params
from core.strategy.score import ScoreConfig, ScoreInputs, compose_score


@pytest.fixture()
def cfg() -> ScoreConfig:
    params = get_params()
    score = params.strategy.score
    return ScoreConfig(
        technical_weight=score.weights.technical,
        sentiment_weight=score.weights.sentiment,
        pattern_weight=score.weights.pattern,
        bullish_ratio=score.consensus.bullish_ratio,
        base_confidence=score.consensus.base_confidence,
        confidence_span=score.consensus.confidence_span,
        neutral_confidence=score.consensus.neutral_confidence,
        min_technical_confidence=score.minimums.technical_confidence,
        min_ai_confidence=score.minimums.ai_confidence,
        min_adx=score.minimums.adx,
        min_sentiment_confidence=score.minimums.sentiment_confidence,
        primary_tf_bearish=score.penalties.primary_tf_bearish,
        low_sent_conf=score.penalties.low_sent_conf,
        downtrend_mtf_bullish=score.penalties.downtrend_mtf_bullish,
        downtrend_mtf_bearish=score.penalties.downtrend_mtf_bearish,
        price_below_ema21=score.penalties.price_below_ema21,
        ema9_below_ema21=score.penalties.ema9_below_ema21,
        low_volume=score.penalties.low_volume,
        high_volume_bonus=score.penalties.high_volume_bonus,
        sr_proximity=score.penalties.sr_proximity,
        sentiment_confirms_bonus=score.penalties.sentiment_confirms_bonus,
        sentiment_contradicts=score.penalties.sentiment_contradicts,
        max_penalty=score.penalties.max_penalty,
    )


def _base(**overrides: object) -> ScoreInputs:
    fields: dict[str, object] = {
        "current_price": 100.5,
        "rsi": 60.0,
        "macd_hist": 0.5,
        "ema9": 101.0,
        "ema21": 100.0,
        "pattern_score": 0.4,
        "mtf_consensus": "neutral",
        "adx": 25.0,
        "volume_signal": "normal",
        # The declared replay-neutral substitution (report §8): absent
        # sentiment == the legacy layer at its NEUTRAL state. Applied by the
        # TAPE BUILDER, never by the composer (the composer stays verbatim:
        # a genuinely-absent report feeds 0, exactly like the legacy).
        "sentiment_confidence": 50.0,
        "sentiment": "neutral",
    }
    fields.update(overrides)
    return ScoreInputs(**fields)  # type: ignore[arg-type]


class TestWorksheetCases:
    def test_case_a_full_bullish_neutral_sentiment(self, cfg: ScoreConfig) -> None:
        out = compose_score(_base(), cfg)
        assert out.combined_score == 65.0
        assert out.direction == "bullish"
        assert out.hard_rejections == ()
        assert out.penalties == ()

    def test_case_b_downtrend_both_mtf_neutral(self, cfg: ScoreConfig) -> None:
        out = compose_score(
            _base(current_price=100.0, ema9=99.0, ema21=101.0, pattern_score=0.0),
            cfg,
        )
        assert out.combined_score == 46.0
        assert out.penalties == (("downtrend_both", 10),)

    def test_case_c_penalty_cap_and_regime(self, cfg: ScoreConfig) -> None:
        out = compose_score(
            _base(
                current_price=99.0,
                ema9=98.0,
                ema21=101.0,
                pattern_score=-0.4,
                volume_signal="low",
                regime_adjustment=-4.0,
            ),
            cfg,
        )
        assert out.combined_score == 37.0
        assert len(out.penalties) == 2

    def test_case_d_adx_hard_rejection(self, cfg: ScoreConfig) -> None:
        out = compose_score(
            _base(
                current_price=100.0,
                rsi=None,
                macd_hist=None,
                ema9=None,
                ema21=None,
                pattern_score=0.0,
                adx=8.0,
            ),
            cfg,
        )
        assert out.combined_score == 46.0
        assert out.direction == "neutral"
        assert len(out.hard_rejections) == 1
        assert "market too choppy" in out.hard_rejections[0]

    def test_case_e_present_bullish_sentiment_bonus(self, cfg: ScoreConfig) -> None:
        out = compose_score(_base(sentiment_confidence=80.0, sentiment="bullish"), cfg)
        assert out.combined_score == 77.5
        assert out.penalties == (("sentiment_confirms", -5),)

    def test_case_f_minimum_boundary_not_below(self, cfg: ScoreConfig) -> None:
        out = compose_score(
            _base(
                current_price=100.0,
                rsi=None,
                macd_hist=None,
                ema9=None,
                ema21=None,
                pattern_score=0.0,
                adx=None,
            ),
            cfg,
        )
        assert out.combined_score == 46.0
        assert out.hard_rejections == ()


class TestVerbatimGuarantees:
    def test_determinism_c6(self, cfg: ScoreConfig) -> None:
        inputs = _base(sentiment_confidence=55.0, sentiment="bearish")
        first = compose_score(inputs, cfg)
        for _ in range(3):
            assert compose_score(inputs, cfg) == first

    def test_absent_sentiment_never_fires_sentiment_branches(
        self, cfg: ScoreConfig
    ) -> None:
        out = compose_score(_base(), cfg)
        names = {name for name, _ in out.penalties}
        assert not names & {
            "low_sent_conf",
            "sentiment_confirms",
            "sentiment_contradicts",
        }

    def test_sentiment_contradicts_penalty_when_present(self, cfg: ScoreConfig) -> None:
        out = compose_score(_base(sentiment_confidence=80.0, sentiment="bearish"), cfg)
        assert ("sentiment_contradicts", 8) in out.penalties

    def test_low_sent_conf_only_when_present_and_low(self, cfg: ScoreConfig) -> None:
        out = compose_score(_base(sentiment_confidence=20.0, sentiment="neutral"), cfg)
        assert ("low_sent_conf", 5) in out.penalties
