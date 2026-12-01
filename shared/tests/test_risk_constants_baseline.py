"""Baseline guard for shared.risk_constants (legacy-module reality pin).

Guard created in session PRE-4 (2026-09-11) per audit §6/§19 "Phase 2 — Source of
truth". Since P0-4 the unified source for the new core/ path is params.yaml
(max_concurrent=4, fraction 0.02, shrink-only notional cap 0.40) — the values
pinned here describe the FROZEN legacy module (agents/ still imports it) and are
NOT a source for core/.

P0-7 (FIX-A2): no legacy threshold-raise/override mechanism (workflow.py
:393-426 / :1206-1242 / :1281-1291 / :1341-1355, btc_proxy.py:193-201) was
ported to core/; the new path reads thresholds exclusively via
core.config.params.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from shared import risk_constants

BASELINE_PATH = Path(__file__).resolve().parents[1] / "risk_constants_baseline.json"


def _normalize(value: object) -> object:
    if isinstance(value, Decimal):
        return format(value, "f")
    return value


def test_guarded_risk_constants_match_documented_baseline() -> None:
    """Every key in the baseline JSON must match the live module value exactly."""
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))

    drift = {
        name: {
            "expected": expected,
            "actual": _normalize(getattr(risk_constants, name)),
        }
        for name, expected in baseline.items()
        if _normalize(getattr(risk_constants, name)) != expected
    }

    assert drift == {}, "Risk constants drifted without updating the approved baseline"


def test_concurrency_and_capital_ceiling_documented_values() -> None:
    """PRE-4: pin the audited legacy reality — 20 concurrent cap, 4% capital cap.

    Known documented conflicts (MASTER-REFERENCE said 5; Go-Live v1 said 0.03) are
    closed by this guard. Superseded in the new core/ path since P0-4:
    params.yaml carries position.max_concurrent=4 and the §4.3 risk budget
    (fraction 0.02, shrink-only notional cap 0.40). This assertion pins the
    frozen legacy module only.
    """
    assert risk_constants.MAX_CONCURRENT_POSITIONS == 20
    assert Decimal("0.04") == risk_constants.MAX_TRADE_CAPITAL_PCT


def test_correlation_graduated_thresholds_documented_values() -> None:
    """PRE-4: pin the graduated correlation ladder (audit §6 'Correlation')."""
    assert risk_constants.MAX_CORRELATION_HARD_REJECT == 0.85
    assert risk_constants.MAX_CORRELATION_SOFT_REDUCE == 0.70
    assert risk_constants.CORRELATION_SOFT_SIZE_MULTIPLIER == 0.40
    # Ordering invariant: hard reject must exceed soft reduce; soft band trades reduced.
    assert (
        risk_constants.MAX_CORRELATION_HARD_REJECT
        > risk_constants.MAX_CORRELATION_SOFT_REDUCE
    )
    assert 0 < risk_constants.CORRELATION_SOFT_SIZE_MULTIPLIER < 1


def test_regime_multipliers_documented_values() -> None:
    """PRE-4: pin regime multipliers/adjustments (audit §6 'Regime definitions')."""
    assert risk_constants.WEAK_TREND_POSITION_MULTIPLIER == 0.75
    assert risk_constants.REGIME_TRENDING_SCORE_BONUS == 5.0
    assert risk_constants.REGIME_RANGING_SCORE_PENALTY == -5.0
    assert risk_constants.REGIME_HIGH_VOLATILITY_PENALTY == -20.0
    assert risk_constants.WEAK_TREND_SCORE_PENALTY == -4.0
