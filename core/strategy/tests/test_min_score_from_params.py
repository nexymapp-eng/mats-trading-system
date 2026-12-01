"""min_score adoption from params (P0-4 session step 4).

The new decision path takes its score threshold from
``params.yaml`` (``strategy.min_score`` = 65) — never from the legacy
constant that pinned 48 (``shared/risk_constants.py:52``, which stays with
the legacy path until decommission). Resetting the value is only allowed
through a documented experiment in P1 (plan §14.2); if this test fails
after a params change, that change must exist in experiments_log first.

The gate boundary semantics are the engine's own (rules_engine.py:373):
``combined_score < effective_threshold`` → REJECT, so 65 passes and 64.9
is rejected when the threshold comes from the loaded params.
"""

from __future__ import annotations

from datetime import UTC, datetime

from core.config.params import DEFAULT_PARAMS_PATH, load_params
from core.strategy import rules_engine as re_engine

NOW = datetime(2026, 9, 11, 15, 0, tzinfo=UTC)  # fixed — no clock reads
PARAMS_CONFIRMATION_NAMES = ["engulfing", "hammer", "shooting_star"]


def _decide_with_params_threshold(score: float) -> re_engine.EngineDecision:
    params = load_params(DEFAULT_PARAMS_PATH)
    gate = re_engine.ConfirmationGateInputs(
        symbol="AAPL",
        side=re_engine.Side.BUY,
        combined_score=score,
        effective_threshold=params.strategy.min_score,
        patterns=[],
        mtf_aligned=True,
        current_price=100.0,
        support_levels=[],
        resistance_levels=[],
        confirmation_names=PARAMS_CONFIRMATION_NAMES,
        sr_proximity_pct=0.3,
        strong_score_margin=10.0,
        expiry_minutes=120,
    )
    return re_engine.decide(
        re_engine.DecisionInputs(gate=gate, pending_rows=[], now=NOW)
    )


class TestMinScoreFromParams:
    def test_repo_params_pin_min_score_65(self) -> None:
        # Governing value (plan §14.2): changeable only via a documented
        # P1 experiment (R10) — the params meta audit trail must show it.
        params = load_params(DEFAULT_PARAMS_PATH)
        assert params.strategy.min_score == 65.0

    def test_score_at_params_threshold_is_not_rejected(self) -> None:
        decision = _decide_with_params_threshold(65.0)
        assert decision.signal is not re_engine.StrategySignal.REJECT

    def test_score_below_params_threshold_is_rejected(self) -> None:
        decision = _decide_with_params_threshold(64.9)
        assert decision.signal is re_engine.StrategySignal.REJECT
        assert "below threshold" in decision.reason
