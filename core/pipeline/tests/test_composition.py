"""P0-14 tests: the seven-stage pipeline is composed by DIRECT calls (C3).

Proves the session's composition criterion end-to-end over the REAL
modules (rules_engine → shariah gate → cooldown risk gate → sizing —
exactly what the kernel wires): accepted candidates traverse all seven
stages with the placeholder execute boundary, and every rejection
short-circuits at its stage with a classified reason and no execution.
No HTTP client exists in the chain and none is imported (asserted), so
``internal_rest_calls: 0`` is structural, not aspirational.

R5 discipline: the pipeline config is built from the REPOSITORY
params.yaml (the same file the kernel loads), never from hand-typed
numbers — the sizing/threshold acceptance here doubles as proof that the
params wiring reaches the composed chain.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from core.compliance.gate import (
    BLOCK_STATE_UNAVAILABLE,
    BLOCK_STATIC_BAN,
    GATE_ALLOWED,
    REVIEW_APPROVED,
    GateReviewRecord,
)
from core.config.params import DEFAULT_PARAMS_PATH, load_params
from core.pipeline.risk_gate import COOLDOWN_STATE_UNAVAILABLE
from core.pipeline.stages import (
    EXECUTE_PLACEHOLDER_REASON,
    REJECT_INVALID_INPUT,
    REJECT_TRADING_HALTED,
    PipelineAdapters,
    PipelineConfig,
    PipelineInputs,
    PipelineStage,
    run_pipeline,
)
from core.risk.cooldown import CooldownConfig, CooldownRecord
from core.risk.sizing import SizingConfig
from core.strategy.rules_engine import Side, StrategySignal

if TYPE_CHECKING:
    from core.config.params import Params

NOW = datetime(2026, 9, 12, 15, 0, tzinfo=UTC)
SYMBOL = "MSFT"


def _repo_params() -> Params:
    return load_params(DEFAULT_PARAMS_PATH)


def _sizing_config() -> SizingConfig:
    return SizingConfig.from_params(_repo_params())


def _pipeline_config(timeout_s: float = 2.0) -> PipelineConfig:
    params = _repo_params()
    return PipelineConfig(
        sizing=SizingConfig.from_params(params),
        cooldown=CooldownConfig.from_params(params),
        timeout_s=timeout_s,
        shariah_screens=params.compliance.shariah_gate.static_screens,
    )


APPROVED_REVIEW = GateReviewRecord(
    status=REVIEW_APPROVED,
    next_review_due=(NOW + timedelta(days=30)).date(),
    source_url="https://example.imam/msft",
)


def _read_review() -> GateReviewRecord | None:
    return APPROVED_REVIEW


def _read_no_cooldowns() -> list[CooldownRecord]:
    return []


def _read_active_cooldown() -> list[CooldownRecord]:
    return [
        CooldownRecord(
            symbol=SYMBOL,
            trade_id="T-1",
            cooldown_until=NOW + timedelta(hours=2),
        )
    ]


def _read_review_boom() -> GateReviewRecord | None:
    raise OSError("db connection dropped")


def _read_review_hang() -> GateReviewRecord | None:
    import time

    time.sleep(5)
    return None


def _adapters() -> PipelineAdapters:
    return PipelineAdapters(
        read_review=_read_review,
        read_cooldown_records=_read_no_cooldowns,
        is_trading_halted=False,  # no standing halt unless a test says so
    )


def _base_inputs() -> PipelineInputs:
    return PipelineInputs(
        symbol=SYMBOL,
        side=Side.BUY,
        combined_score=80.0,
        effective_threshold=65.0,
        patterns=[{"name": "engulfing"}],
        mtf_aligned=True,
        current_price=420.0,
        support_levels=[410.0],
        resistance_levels=[440.0],
        confirmation_names=["engulfing"],
        sr_proximity_pct=0.3,
        strong_score_margin=10.0,
        expiry_minutes=120,
        pending_rows=(),
        now=NOW,
        equity=1000.0,
        atr14=1.5,
        spread=0.03,
        sector="Technology",
        industry="Software",
    )


# ── Composition: the accepted path crosses all seven stages ──────────────


class TestAcceptedPath:
    def test_full_chain_reaches_journal_with_placeholder_execute(self) -> None:
        outcome = run_pipeline(_base_inputs(), _pipeline_config(), _adapters())
        assert outcome.final_signal is StrategySignal.ENTER
        assert outcome.stopped_at is PipelineStage.JOURNAL
        # Every stage produced a verdict (validate runs first by design;
        # §3.2-1 order is the record's semantic order, see stages.py).
        assert set(outcome.stage_reasons) == set(PipelineStage)
        assert list(outcome.stage_reasons)[-1] is PipelineStage.JOURNAL
        assert outcome.stage_reasons[PipelineStage.SIGNAL]
        assert outcome.stage_reasons[PipelineStage.VALIDATE] == "inputs_valid"
        assert outcome.stage_reasons[PipelineStage.SHARIAH_GATE] == GATE_ALLOWED
        assert (
            outcome.stage_reasons[PipelineStage.EXECUTE] == EXECUTE_PLACEHOLDER_REASON
        )
        assert outcome.stage_reasons[PipelineStage.JOURNAL] == "outcome_recorded"
        assert outcome.executed is False
        assert outcome.intended_qty > 0

    def test_outcome_is_frozen(self) -> None:
        outcome = run_pipeline(_base_inputs(), _pipeline_config(), _adapters())
        with pytest.raises(Exception, match=r"frozen|cannot assign"):
            outcome.executed = True  # type: ignore[misc]

    def test_intended_notional_matches_sizing(self) -> None:
        outcome = run_pipeline(_base_inputs(), _pipeline_config(), _adapters())
        assert outcome.sizing_decision is not None
        assert outcome.intended_qty == outcome.sizing_decision.qty_final
        assert outcome.intended_notional == outcome.sizing_decision.notional


# ── Short-circuit: every rejection stops at its own stage ────────────────


class TestShortCircuit:
    def test_low_score_stops_at_signal(self) -> None:
        inputs = _base_inputs()
        weak = PipelineInputs(**{**inputs.__dict__, "combined_score": 40.0})
        outcome = run_pipeline(weak, _pipeline_config(), _adapters())
        assert outcome.stopped_at is PipelineStage.SIGNAL
        assert outcome.final_signal is StrategySignal.REJECT
        assert PipelineStage.SHARIAH_GATE not in outcome.stage_reasons
        assert outcome.gate_verdict is None

    def test_haram_sector_stops_at_shariah_gate(self) -> None:
        inputs = PipelineInputs(**{**_base_inputs().__dict__, "sector": "Banking"})
        outcome = run_pipeline(inputs, _pipeline_config(), _adapters())
        assert outcome.stopped_at is PipelineStage.SHARIAH_GATE
        assert outcome.final_signal is StrategySignal.REJECT
        assert outcome.gate_verdict is not None
        assert outcome.gate_verdict.reason == BLOCK_STATIC_BAN
        assert outcome.cooldown_verdict is None

    def test_active_cooldown_stops_at_risk(self) -> None:
        adapters = PipelineAdapters(
            read_review=_read_review,
            read_cooldown_records=_read_active_cooldown,
            is_trading_halted=False,
        )
        outcome = run_pipeline(_base_inputs(), _pipeline_config(), adapters)
        assert outcome.stopped_at is PipelineStage.RISK
        assert outcome.cooldown_verdict is not None
        assert outcome.cooldown_verdict.blocked is True
        assert outcome.sizing_decision is None

    def test_wide_spread_stops_at_size(self) -> None:
        inputs = PipelineInputs(**{**_base_inputs().__dict__, "spread": 5.0})
        outcome = run_pipeline(inputs, _pipeline_config(), _adapters())
        assert outcome.stopped_at is PipelineStage.SIZE
        assert outcome.sizing_decision is not None
        assert outcome.sizing_decision.accepted is False
        assert outcome.intended_qty == 0.0

    def test_malformed_input_stops_at_validate(self) -> None:
        inputs = PipelineInputs(**{**_base_inputs().__dict__, "current_price": -1.0})
        outcome = run_pipeline(inputs, _pipeline_config(), _adapters())
        assert outcome.stopped_at is PipelineStage.VALIDATE
        assert outcome.final_signal is StrategySignal.REJECT
        assert outcome.stage_reasons[PipelineStage.VALIDATE].startswith(
            REJECT_INVALID_INPUT
        )
        assert outcome.engine_decision is None

    def test_naive_now_is_rejected_at_validate(self) -> None:
        inputs = PipelineInputs(
            **{**_base_inputs().__dict__, "now": NOW.replace(tzinfo=None)}
        )
        outcome = run_pipeline(inputs, _pipeline_config(), _adapters())
        assert outcome.stopped_at is PipelineStage.VALIDATE
        assert "timezone-aware" in outcome.stage_reasons[PipelineStage.VALIDATE]


# ── Fail-closed adapter failures become BLOCKs, never exceptions ─────────


class TestAdapterFailureIsBlock:
    def test_review_read_crash_blocks_at_shariah_gate(self) -> None:
        adapters = PipelineAdapters(
            read_review=_read_review_boom,
            read_cooldown_records=_read_no_cooldowns,
            is_trading_halted=False,
        )
        outcome = run_pipeline(_base_inputs(), _pipeline_config(), adapters)
        assert outcome.stopped_at is PipelineStage.SHARIAH_GATE
        assert outcome.gate_verdict is not None
        assert outcome.gate_verdict.reason == BLOCK_STATE_UNAVAILABLE
        assert outcome.gate_verdict.error_summary is not None

    def test_review_read_timeout_blocks_at_shariah_gate(self) -> None:
        adapters = PipelineAdapters(
            read_review=_read_review_hang,
            read_cooldown_records=_read_no_cooldowns,
            is_trading_halted=False,
        )
        outcome = run_pipeline(
            _base_inputs(), _pipeline_config(timeout_s=0.2), adapters
        )
        assert outcome.stopped_at is PipelineStage.SHARIAH_GATE
        assert outcome.gate_verdict is not None
        assert outcome.gate_verdict.reason == BLOCK_STATE_UNAVAILABLE

    def test_cooldown_read_crash_blocks_at_risk(self) -> None:
        def _boom() -> list[CooldownRecord]:
            raise OSError("trade_cooldowns unreachable")

        adapters = PipelineAdapters(
            read_review=_read_review,
            read_cooldown_records=_boom,
            is_trading_halted=False,
        )
        outcome = run_pipeline(_base_inputs(), _pipeline_config(), adapters)
        assert outcome.stopped_at is PipelineStage.RISK
        assert outcome.cooldown_verdict is not None
        assert outcome.cooldown_verdict.reason == COOLDOWN_STATE_UNAVAILABLE


# ── C3 evidence: zero internal REST, structurally ────────────────────────


class TestZeroInternalRest:
    def test_no_http_client_imported_anywhere_in_pipeline(self) -> None:
        import ast
        from pathlib import Path as _Path

        import core.pipeline as pipeline_pkg

        # Assembled by concatenation (MEM-026 hygiene) so this file never
        # trips its own scan.
        forbidden = ("req" + "uests", "http" + "x", "aio" + "http", "ur" + "llib")
        package_dir = _Path(pipeline_pkg.__file__).resolve().parent
        offenders: list[str] = []
        for source in sorted(package_dir.rglob("*.py")):
            if "tests" in source.parts:
                continue
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                for name in names:
                    lowered = name.lower()
                    if any(token in lowered for token in forbidden):
                        offenders.append(f"{source.name}: {name}")
        assert offenders == [], f"internal REST clients in decision path: {offenders}"

    def test_run_pipeline_signature_takes_no_url(self) -> None:
        import inspect

        signature = inspect.signature(run_pipeline)
        for parameter in signature.parameters.values():
            assert "url" not in parameter.name.lower()
            assert "endpoint" not in parameter.name.lower()


# ── R7 sanity (the full AST guard lives in test_ai_isolation.py) ─────────


class TestNoAdvisorInComposition:
    def test_stages_module_has_no_advisor_attribute(self) -> None:
        import core.pipeline.stages as stages

        assert not any("adv" + "isor" in name.lower() for name in dir(stages))


# ── R9/L6 (P0-16-F1): a standing halt refuses EVERY entry ────────────────
#
# The review's finding (HIGH, debt-ledger 151): ``is_trading_halted`` appears
# in stages.py and was set True by NO test — the refusal path at
# stages.py:278 had zero coverage, so R9's entry refusal was unproven. This
# class is the breaking test: it fails if the halt gate is removed, moved
# after any other stage, mis-classified, or made to leak an order intent.


class TestHaltRefusesEveryEntry:
    def test_halt_refuses_before_every_later_stage_and_records_the_event(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """halt=True ⇒ zero orders out + the decision event is logged.

        The tripwires make the short-circuit structural rather than
        asserted-after-the-fact: both injected DB reads RAISE if they are
        reached, so a halt gate that runs late would blow up here instead of
        quietly performing work while halted.
        """
        touched: list[str] = []

        def tripwire_read_review() -> GateReviewRecord | None:
            touched.append("read_review")
            raise AssertionError("shariah read reached while trading is halted")

        def tripwire_read_cooldowns() -> list[CooldownRecord]:
            touched.append("read_cooldown_records")
            raise AssertionError("cooldown read reached while trading is halted")

        adapters = PipelineAdapters(
            read_review=tripwire_read_review,
            read_cooldown_records=tripwire_read_cooldowns,
            is_trading_halted=True,
        )

        with caplog.at_level(logging.INFO, logger="core.pipeline.stages"):
            outcome = run_pipeline(_base_inputs(), _pipeline_config(), adapters)

        # 1) refused at the halt gate, with the classified reason.
        assert outcome.final_signal is StrategySignal.REJECT
        assert outcome.stopped_at is PipelineStage.RISK
        assert outcome.stage_reasons[PipelineStage.RISK] == REJECT_TRADING_HALTED

        # 2) zero orders out: nothing that could become an order exists.
        assert outcome.executed is False
        assert outcome.intended_qty == 0.0
        assert outcome.intended_notional == 0.0
        assert outcome.sizing_decision is None
        assert outcome.engine_decision is None  # the signal stage never ran
        assert outcome.gate_verdict is None  # the shariah stage never ran
        assert outcome.cooldown_verdict is None  # the risk stage never ran
        assert PipelineStage.EXECUTE not in outcome.stage_reasons
        assert PipelineStage.SIZE not in outcome.stage_reasons

        # 3) no stage after the gate was touched (tripwires stayed silent).
        assert touched == []

        # 4) the decision event is on the record (H2: the log is the evidence).
        assert REJECT_TRADING_HALTED in caplog.text
        assert "stopped_at=risk" in caplog.text
        assert "executed=False" in caplog.text
        assert "MSFT" in caplog.text

    def test_halt_false_reaches_the_shariah_stage(self) -> None:
        """Control: the same candidate is NOT refused when no halt stands.

        Without this, a pipeline that rejected everything would also pass the
        test above — the failure mode the review flagged in nine other tests.
        """
        outcome = run_pipeline(
            _base_inputs(),
            _pipeline_config(),
            PipelineAdapters(
                read_review=_read_review,
                read_cooldown_records=_read_no_cooldowns,
                is_trading_halted=False,
            ),
        )
        assert outcome.stopped_at is PipelineStage.JOURNAL
        assert outcome.final_signal is StrategySignal.ENTER
        assert PipelineStage.RISK in outcome.stage_reasons
        assert outcome.stage_reasons[PipelineStage.RISK] != REJECT_TRADING_HALTED
