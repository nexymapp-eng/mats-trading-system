"""The seven-stage decision pipeline — direct calls in ONE process (C3).

Master-Plan §3.2-1: ``signal → validate → shariah_gate → risk → size →
execute → journal`` runs inside the single kernel process by direct
function calls; there is ZERO internal REST (session step 2, criterion
«صفر REST داخلي»). This module is the composition root of that chain:

* ``signal``        — :func:`core.strategy.rules_engine.decide` (pure);
* ``validate``      — fail-closed input sanity for the downstream stages;
* ``shariah_gate``  — :func:`core.compliance.gate.gate` (R8, fail-closed);
* ``risk``          — :func:`core.pipeline.risk_gate.evaluate_cooldown`;
* ``size``          — :func:`core.risk.sizing.compute_position_size`;
* ``execute``       — PLACEHOLDER (no broker call before P2 — session
  prohibition); the stage records the intended order and nothing else;
* ``journal``       — assembles the immutable :class:`PipelineOutcome`
  audit record (the DB write is the data adapter's duty, P0-15+).

Wiring rules honoured here:

* C3 — every stage is a direct call; no HTTP client exists in ``core/``;
* C6 — clocks are injected (``now``), reads are injected via
  :class:`PipelineAdapters`; the module itself has no I/O;
* R5 — every threshold comes from params-built configs
  (:class:`PipelineConfig`), never literals;
* R7 — nothing here imports ``core.advisor`` or any AI client; the
  import-graph test pins that boundary.

Short-circuit semantics: the chain stops at the FIRST non-passing stage
and every later stage's record stays ``None`` — a rejected signal never
reaches sizing, a blocked symbol never reaches execute. ``stopped_at``
names the stage where the chain ended; only a fully-passing chain ends
at :attr:`PipelineStage.JOURNAL`.

``validate`` runs its sanity checks BEFORE the signal evaluation: the
confirmation gate validates its own scalars (``__post_init__``) and a
malformed candidate must be classified as a REJECT, never crash the
kernel — the stage ORDER in the record follows §3.2-1, and a chain that
stops at ``validate`` simply carries no signal verdict.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from core.compliance.gate import GateReviewRecord, GateVerdict
from core.compliance.gate import gate as shariah_gate
from core.pipeline.risk_gate import CooldownGateVerdict, evaluate_cooldown
from core.risk.sizing import SizingConfig, SizingDecision, compute_position_size
from core.strategy.rules_engine import (
    ConfirmationGateInputs,
    DecisionInputs,
    EngineDecision,
    PendingRow,
    Side,
    StrategySignal,
)
from core.strategy.rules_engine import (
    decide as decide_signal,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime

    from core.config.params import StaticScreens
    from core.risk.cooldown import CooldownConfig, CooldownRecord

__all__ = [
    "EXECUTE_PLACEHOLDER_REASON",
    "REJECT_INVALID_INPUT",
    "REJECT_TRADING_HALTED",
    "PipelineAdapters",
    "PipelineConfig",
    "PipelineInputs",
    "PipelineOutcome",
    "PipelineStage",
    "run_pipeline",
]

_LOG = logging.getLogger("core.pipeline.stages")
_LOG_EVENT = "pipeline_decision"

# Classified constants owned by this composition layer.
REJECT_INVALID_INPUT = "invalid_input"
REJECT_TRADING_HALTED = "trading_halt_refused"
EXECUTE_PLACEHOLDER_REASON = "execute_placeholder_until_p2"


class PipelineStage(StrEnum):
    """The seven mandated stages (§3.2-1 verbatim, in execution order)."""

    SIGNAL = "signal"
    VALIDATE = "validate"
    SHARIAH_GATE = "shariah_gate"
    RISK = "risk"
    SIZE = "size"
    EXECUTE = "execute"
    JOURNAL = "journal"


@dataclass(frozen=True)
class PipelineInputs:
    """One candidate signal's pure inputs for the whole chain.

    The confirmation-gate fields mirror
    :class:`~core.strategy.rules_engine.ConfirmationGateInputs` and are
    forwarded verbatim; ``equity``/``atr14``/``spread`` feed sizing;
    ``sector``/``industry`` feed the static haram screen. ``now`` is the
    single injected clock (C6) — it must be timezone-aware.
    """

    symbol: str
    side: Side
    combined_score: float
    effective_threshold: float
    patterns: Sequence[str | dict[str, object]]
    mtf_aligned: bool
    current_price: float
    support_levels: Sequence[float]
    resistance_levels: Sequence[float]
    confirmation_names: Sequence[str]
    sr_proximity_pct: float
    strong_score_margin: float
    expiry_minutes: int
    pending_rows: Sequence[PendingRow]
    now: datetime
    equity: float
    atr14: float
    spread: float
    sector: str | None = None
    industry: str | None = None


@dataclass(frozen=True)
class PipelineConfig:
    """Params-derived stage configs (R5 — built once at composition time).

    ``timeout_s`` comes from ``params.pipeline.risk_check_timeout_ms``
    divided by 1000 and applies to every wrapped gate step (shariah
    screen, approval read, cooldown read) — one deadline policy.
    """

    sizing: SizingConfig
    cooldown: CooldownConfig
    timeout_s: float
    shariah_screens: StaticScreens


@dataclass(frozen=True)
class PipelineAdapters:
    """The injected out-of-process reads (C3/C6 — the ONLY edges).

    ``read_review`` returns the symbol's ``shariah_reviews`` row (or
    ``None``); ``read_cooldown_records`` returns the symbol's cooldown
    records. Both run under their stage's fail-closed wrapper — any
    failure they raise becomes a classified BLOCK, never an exception
    escaping the chain. ``is_trading_halted`` carries the boot gate's
    halt verdict (P0-15): True means the kernel refuses every new entry
    (the L6 state stands until a manual untie — R9).

    ``is_trading_halted`` is REQUIRED — no default (P0-16-F1). It used to
    default to ``False``: a composition that merely forgot the argument
    would then trade straight through a standing halt while every test
    stayed green — a permissive default of exactly the kind R2 forbids.
    The R9 guard in ``core/monitors/tests/test_system_state_store.py``
    flags such defaults as untie paths, and the honest fix is to state the
    verdict at every composition site rather than to weaken the guard.
    """

    read_review: Callable[[], GateReviewRecord | None]
    read_cooldown_records: Callable[[], Sequence[CooldownRecord]]
    is_trading_halted: bool


@dataclass(frozen=True)
class PipelineOutcome:
    """The journal record: the whole chain's immutable audit trail.

    ``stage_reasons`` preserves the classified reason of every stage that
    produced a verdict, in stage order. ``intended_qty``/``intended_notional``
    are populated by the sizing stage and recorded for the trace even
    though the execute stage is a placeholder. ``executed`` is always
    ``False`` in P0-14 — a structural guarantee, not a flag to flip.
    """

    symbol: str
    side: Side
    final_signal: StrategySignal
    stopped_at: PipelineStage
    stage_reasons: dict[str, str]
    engine_decision: EngineDecision | None = None
    gate_verdict: GateVerdict | None = None
    cooldown_verdict: CooldownGateVerdict | None = None
    sizing_decision: SizingDecision | None = None
    intended_qty: float = 0.0
    intended_notional: float = 0.0
    executed: bool = False


def _validate_inputs(inputs: PipelineInputs) -> str | None:
    """Fail-closed input sanity; a classified reject reason or ``None``.

    Mirrors the domain rules the downstream stages enforce on their own
    (the confirmation gate's ``__post_init__``, sizing's ``ValueError``
    on out-of-domain numbers, the cooldown kernel's aware-``now``
    requirement) — checking here rejects BEFORE any gate runs, so a
    malformed candidate can neither touch an adapter nor raise.
    """
    if not inputs.symbol.strip():
        return f"{REJECT_INVALID_INPUT}: symbol must be non-empty"
    if inputs.now.tzinfo is None or inputs.now.tzinfo.utcoffset(inputs.now) is None:
        return f"{REJECT_INVALID_INPUT}: now must be timezone-aware"
    for name, value in (
        ("current_price", inputs.current_price),
        ("equity", inputs.equity),
    ):
        if not math.isfinite(value) or value <= 0:
            return f"{REJECT_INVALID_INPUT}: {name} must be finite > 0"
    for name, value in (
        ("atr14", inputs.atr14),
        ("spread", inputs.spread),
    ):
        if not math.isfinite(value) or value < 0:
            return f"{REJECT_INVALID_INPUT}: {name} must be finite >= 0"
    for name, value in (
        ("combined_score", inputs.combined_score),
        ("effective_threshold", inputs.effective_threshold),
        ("sr_proximity_pct", inputs.sr_proximity_pct),
    ):
        if not math.isfinite(value) or value <= 0:
            return f"{REJECT_INVALID_INPUT}: {name} must be finite > 0"
    if not math.isfinite(inputs.strong_score_margin) or inputs.strong_score_margin < 0:
        return f"{REJECT_INVALID_INPUT}: strong_score_margin must be finite >= 0"
    if inputs.expiry_minutes < 1:
        return f"{REJECT_INVALID_INPUT}: expiry_minutes must be >= 1"
    if not inputs.confirmation_names:
        return f"{REJECT_INVALID_INPUT}: confirmation_names must be non-empty"
    return None


def run_pipeline(
    inputs: PipelineInputs,
    config: PipelineConfig,
    adapters: PipelineAdapters,
    *,
    logger: logging.Logger | None = None,
) -> PipelineOutcome:
    """Run one candidate through the seven stages — the C3 kernel in one call.

    Args:
        inputs: The candidate's pure inputs (one signal, one process).
        config: Params-derived stage configs (composition time, R5).
        adapters: The injected DB reads (the only out-of-process edges).
        logger: Optional test-injectable logger.

    Returns:
        :class:`PipelineOutcome` — the journal record. Never raises for a
        rejected candidate; every failure is classified into the record.
    """
    log = logger if logger is not None else _LOG
    reasons: dict[str, str] = {}

    # ── Stage 2 first: validate (fail-closed input sanity, see docstring) ─
    invalid_reason = _validate_inputs(inputs)
    if invalid_reason is not None:
        reasons[PipelineStage.VALIDATE] = invalid_reason
        return _journal(
            inputs,
            final_signal=StrategySignal.REJECT,
            stopped_at=PipelineStage.VALIDATE,
            reasons=reasons,
            engine_decision=None,
            log=log,
        )
    reasons[PipelineStage.VALIDATE] = "inputs_valid"

    # ── Stage 1.5: the trading-halt gate (P0-15, R9 — L6 entry refusal) ──
    # A standing trading_halt refuses EVERY new entry before any further
    # work: fail-closed, cheapest-earliest, and structurally incapable of
    # being forgotten by a later stage. The untie is a manual action
    # (manual_actions) — the pipeline has no path to flip this flag.
    if adapters.is_trading_halted:
        reasons[PipelineStage.RISK] = REJECT_TRADING_HALTED
        return _journal(
            inputs,
            final_signal=StrategySignal.REJECT,
            stopped_at=PipelineStage.RISK,
            reasons=reasons,
            engine_decision=None,
            log=log,
        )

    # ── Stage 1: signal (score gate → confirmed pending → confirmation) ──
    engine_decision = decide_signal(
        DecisionInputs(
            gate=ConfirmationGateInputs(
                symbol=inputs.symbol,
                side=inputs.side,
                combined_score=inputs.combined_score,
                effective_threshold=inputs.effective_threshold,
                patterns=inputs.patterns,
                mtf_aligned=inputs.mtf_aligned,
                current_price=inputs.current_price,
                support_levels=inputs.support_levels,
                resistance_levels=inputs.resistance_levels,
                confirmation_names=inputs.confirmation_names,
                sr_proximity_pct=inputs.sr_proximity_pct,
                strong_score_margin=inputs.strong_score_margin,
                expiry_minutes=inputs.expiry_minutes,
            ),
            pending_rows=inputs.pending_rows,
            now=inputs.now,
        )
    )
    reasons[PipelineStage.SIGNAL] = engine_decision.reason
    if engine_decision.signal is not StrategySignal.ENTER:
        return _journal(
            inputs,
            final_signal=engine_decision.signal,
            stopped_at=PipelineStage.SIGNAL,
            reasons=reasons,
            engine_decision=engine_decision,
            log=log,
        )

    # ── Stage 3: shariah_gate (R8 — static screen + human approval) ──────
    verdict = shariah_gate(
        inputs.symbol,
        read_review=adapters.read_review,
        today=inputs.now.date(),
        timeout_s=config.timeout_s,
        screens=config.shariah_screens,
        sector=inputs.sector,
        industry=inputs.industry,
    )
    reasons[PipelineStage.SHARIAH_GATE] = verdict.reason
    if not verdict.allowed:
        return _journal(
            inputs,
            final_signal=StrategySignal.REJECT,
            stopped_at=PipelineStage.SHARIAH_GATE,
            reasons=reasons,
            engine_decision=engine_decision,
            gate_verdict=verdict,
            log=log,
        )

    # ── Stage 4: risk (cooldown gate — fail-closed on ANY read failure) ──
    cooldown = evaluate_cooldown(
        adapters.read_cooldown_records,
        symbol=inputs.symbol,
        now=inputs.now,
        config=config.cooldown,
        timeout_s=config.timeout_s,
    )
    reasons[PipelineStage.RISK] = cooldown.reason
    if cooldown.blocked:
        return _journal(
            inputs,
            final_signal=StrategySignal.REJECT,
            stopped_at=PipelineStage.RISK,
            reasons=reasons,
            engine_decision=engine_decision,
            gate_verdict=verdict,
            cooldown_verdict=cooldown,
            log=log,
        )

    # ── Stage 5: size (§4.4 chain — the only quantity derivation) ────────
    sizing = compute_position_size(
        inputs.equity,
        inputs.current_price,
        inputs.atr14,
        inputs.spread,
        config.sizing,
    )
    reasons[PipelineStage.SIZE] = (
        "sizing_accepted" if sizing.accepted else sizing.reason
    )
    if not sizing.accepted:
        return _journal(
            inputs,
            final_signal=StrategySignal.REJECT,
            stopped_at=PipelineStage.SIZE,
            reasons=reasons,
            engine_decision=engine_decision,
            gate_verdict=verdict,
            cooldown_verdict=cooldown,
            sizing_decision=sizing,
            log=log,
        )

    # ── Stage 6: execute (PLACEHOLDER — no broker call before P2) ────────
    # Decision: record the intended order and stop. The session prohibition
    # is structural: there is no broker client anywhere in core/ yet, so a
    # trade cannot be sent even by accident (P2 wires BrokerGateway).
    reasons[PipelineStage.EXECUTE] = EXECUTE_PLACEHOLDER_REASON

    # ── Stage 7: journal (assemble the immutable audit record) ───────────
    return _journal(
        inputs,
        final_signal=StrategySignal.ENTER,
        stopped_at=PipelineStage.JOURNAL,
        reasons=reasons,
        engine_decision=engine_decision,
        gate_verdict=verdict,
        cooldown_verdict=cooldown,
        sizing_decision=sizing,
        intended_qty=sizing.qty_final,
        intended_notional=sizing.notional,
        log=log,
    )


def _journal(
    inputs: PipelineInputs,
    *,
    final_signal: StrategySignal,
    stopped_at: PipelineStage,
    reasons: dict[str, str],
    engine_decision: EngineDecision | None,
    log: logging.Logger,
    gate_verdict: GateVerdict | None = None,
    cooldown_verdict: CooldownGateVerdict | None = None,
    sizing_decision: SizingDecision | None = None,
    intended_qty: float = 0.0,
    intended_notional: float = 0.0,
) -> PipelineOutcome:
    """Build the outcome and emit the one structured journal log line."""
    reasons[PipelineStage.JOURNAL] = "outcome_recorded"
    outcome = PipelineOutcome(
        symbol=inputs.symbol,
        side=inputs.side,
        final_signal=final_signal,
        stopped_at=stopped_at,
        stage_reasons=dict(reasons),
        engine_decision=engine_decision,
        gate_verdict=gate_verdict,
        cooldown_verdict=cooldown_verdict,
        sizing_decision=sizing_decision,
        intended_qty=intended_qty,
        intended_notional=intended_notional,
        executed=False,
    )
    log.info(
        "pipeline decision (event=%s symbol=%s side=%s signal=%s "
        "stopped_at=%s executed=%s stages=%s)",
        _LOG_EVENT,
        outcome.symbol,
        outcome.side.value,
        outcome.final_signal.value,
        outcome.stopped_at.value,
        outcome.executed,
        # StrEnum keys render as their values (3.12 str() semantics).
        reasons,
    )
    return outcome
