"""P1-3 golden-rule guard — the structural boundary of §6.2.

The backtester must CONSUME the live decision path, never re-implement
it. Two structural proofs, both failing loudly if the boundary erodes:

1. Import identity: ``backtester.engine``'s live-module bindings ARE the
   modules ``core/pipeline/stages.py`` and ``backtester/fills.py`` use —
   not copies, wrappers, or shadow modules.
2. AST audit: ``backtester/engine.py`` defines no function or class whose
   name collides with a live decision-path callable, and its source
   contains no forbidden re-implementations (indicator bodies, gate
   literals, sizing formulas, threshold numbers).
"""

from __future__ import annotations

import ast
from pathlib import Path

from core.pipeline.stages import run_pipeline
from core.risk.heat import measure_portfolio_heat
from core.risk.limits import check_concurrent_positions, evaluate_halts
from core.strategy.indicators import atr, classify_volume_trend, ema, obv, rsi
from core.strategy.patterns import detect_patterns_batch, score_patterns
from core.strategy.rules_engine import is_candle_confirmed
from core.strategy.smart_exit import evaluate_smart_exit_decision

from backtester import engine
from backtester.fills import fill_marketable_limit, fill_stop

ENGINE_PATH = Path(engine.__file__)

# The live decision-path callables the engine consumes DIRECTLY (by
# identity). Indirect consumers — the slippage/worse-price math inside
# fills, sizing inside the pipeline, execution_index inside the kernel —
# are pinned by their own modules' tests; the engine never touches them.
# P1-5-R2 extended the engine's direct surface with the smart-exit sweep's
# feature layers: the exit rules are strategy logic and MUST be the live
# modules, never engine-local recomputations.
LIVE_BINDINGS = {
    "run_pipeline": run_pipeline,
    "fill_marketable_limit": fill_marketable_limit,
    "fill_stop": fill_stop,
    "check_concurrent_positions": check_concurrent_positions,
    "evaluate_halts": evaluate_halts,
    "measure_portfolio_heat": measure_portfolio_heat,
    "atr": atr,
    "is_candle_confirmed": is_candle_confirmed,
    # P1-5-R2 — the restored exit half's live layers:
    "rsi": rsi,
    "ema": ema,
    "obv": obv,
    "classify_volume_trend": classify_volume_trend,
    "detect_patterns_batch": detect_patterns_batch,
    "score_patterns": score_patterns,
    "evaluate_smart_exit_decision": evaluate_smart_exit_decision,
}


def test_engine_binds_the_live_decision_path_by_identity() -> None:
    for name, live in LIVE_BINDINGS.items():
        bound = getattr(engine, name, None)
        assert bound is live, (
            f"engine.{name} is not the live {live.__module__}.{name} — a shadow "
            "implementation has appeared (golden rule C2 violated)"
        )


def test_engine_defines_no_shadow_decision_callables() -> None:
    tree = ast.parse(ENGINE_PATH.read_text(encoding="utf-8"))
    top_level = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    }
    collisions = top_level & set(LIVE_BINDINGS)
    assert not collisions, (
        f"engine re-defines live decision callables {sorted(collisions)} — "
        "re-implementation is forbidden (golden rule C2)"
    )


def test_engine_source_carries_no_reimplemented_math_or_thresholds() -> None:
    """The classic re-implementation fingerprints, rejected at the text level:
    indicator formulas, gate/review literals, sizing steps, and threshold
    numbers that belong to params or the live modules (R5)."""
    source = ENGINE_PATH.read_text(encoding="utf-8")
    forbidden = [
        "wilder",
        "true_range",
        # P1-5-R2: the engine CALLS the live ``rsi`` for the exit sweep —
        # the fingerprint now targets a LOCAL definition/body, not the
        # imported call (identity is pinned by LIVE_BINDINGS above).
        "def rsi",
        "avg_gain",
        "avg_loss",
        "dx_list",
        "plus_dm",  # indicators
        "haram",
        "shariah_unclassified",
        "approved",  # gate literals
        "risk_cash =",
        "stop_dist =",
        "qty_final =",  # §4.4 steps
        "max_entry_slippage_bps =",
        "sec_fee",
        "taf_per_share",  # cost model
        "cooldown_until =",
        "0.05",
        "0.10",
        "0.25",
        "0.60",  # risk thresholds
    ]
    hits = [needle for needle in forbidden if needle in source]
    assert not hits, f"re-implementation fingerprints in engine.py: {hits}"


def test_engine_calls_the_pipeline_on_every_bar() -> None:
    """The per-bar loop contains the run_pipeline call directly — no
    conditional skip that would re-decide WHEN the kernel decides."""
    tree = ast.parse(ENGINE_PATH.read_text(encoding="utf-8"))
    for_node = next(node for node in ast.walk(tree) if isinstance(node, ast.For))
    called = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "run_pipeline"
        for node in ast.walk(for_node)
    )
    assert called, "run_pipeline must be called inside the bar loop — unconditionally"
