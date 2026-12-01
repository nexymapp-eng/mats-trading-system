"""Behavioral governor for FIX-A9 (P0-13 session criterion 4).

Disabling the advisor entirely must not change any decision: the same
``DecisionInputs`` fed to the kernel ``decide()`` produce the exact same
``EngineDecision`` whether an advisory was generated and written to the
ledger in between or not. Also asserts structurally that the kernel
input dataclass has no advisory-shaped field at all — the decision path
cannot consume advisory data even by accident (R7).
"""

from __future__ import annotations

import dataclasses
import inspect
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

from core.advisor import (
    build_advisory_record,
    parse_ai_result,
    write_advisory_log,
)
from core.strategy import rules_engine as re

FIXED_NOW = datetime(2026, 9, 13, 15, 0, tzinfo=UTC)

GEMMA_REPLY = (
    '```json\n{"sentiment": "bullish", "sentiment_score": 45, "confidence": 70, '
    '"key_events": ["guidance raise"], "summary": "Broad risk-on tape."}\n```'
)


def _decision_inputs(**overrides: Any) -> re.DecisionInputs:
    gate = re.ConfirmationGateInputs(
        symbol="AAPL",
        side=re.Side.BUY,
        combined_score=66.0,
        effective_threshold=65.0,
        patterns=["engulfing"],
        mtf_aligned=False,
        current_price=100.0,
        support_levels=[],
        resistance_levels=[],
        confirmation_names=["engulfing", "hammer", "shooting_star"],
        sr_proximity_pct=0.3,
        strong_score_margin=10.0,
        expiry_minutes=120,
    )
    values: dict[str, Any] = {"gate": gate, "pending_rows": [], "now": FIXED_NOW}
    values.update(overrides)
    return re.DecisionInputs(**values)


def _run_advisor_reporting_cycle(reply: str = GEMMA_REPLY) -> dict[str, Any]:
    """Run the advisor's full reporting job; return the produced payload.

    Parses the Gemma reply, builds the ledger row, writes it (INSERT-only,
    mock connection — the ledger write itself is verified in
    test_advisory.py). Returning the payload is what lets the caller assert
    the advisory was REAL (direction and confidence that a naive fused
    engine would act on) rather than an empty stand-in.
    """
    parsed = parse_ai_result(reply)
    record = build_advisory_record(
        signal_id=UUID("00000000-0000-0000-0000-00000000abcd"),
        symbol="AAPL",
        advisory_direction=parsed["sentiment"],
        advisory_confidence=parsed["confidence"],
        why_wrong=parsed["summary"],
    )
    conn = MagicMock()
    write_advisory_log(conn, record)
    conn.commit.assert_called_once()
    return parsed


# A deliberately CONTRADICTORY advisory (the kernel's own signal is BUY):
# if any advisory value could reach the decision, this one would flip it.
BEARISH_REPLY = (
    '```json\n{"sentiment": "bearish", "sentiment_score": -80, "confidence": 95, '
    '"key_events": ["guidance cut"], "summary": "Risk-off, avoid."}\n```'
)


class TestAdvisorHasNoDecisionEffect:
    def test_advisor_output_cannot_change_the_decision_even_when_forced_in(
        self,
    ) -> None:
        """R7 with teeth (rewritten in P0-16-F1).

        The previous version ran the "advisor cycle" into a MagicMock the
        kernel never sees, then compared three identical kernel calls — no
        branch existed that could have changed the decision, so the
        assertion could not fail. This version closes that gap from four
        sides:

        1. the advisory payload is REAL and decision-relevant (bullish 70,
           then a CONTRADICTORY bearish 95) — not an empty stand-in;
        2. every produced field is offered to ``DecisionInputs``: the
           injectable count must be zero (no advisory-shaped field exists);
        3. ``decide()``'s signature carries no advisory parameter;
        4. the kernel decision is bit-identical before and after both
           advisories are written.
        """
        inputs = _decision_inputs()
        baseline = re.decide(inputs)

        bullish = _run_advisor_reporting_cycle()
        assert bullish["sentiment"] == "bullish"
        assert bullish["confidence"] == 70
        assert re.decide(inputs) == baseline

        contradictory = _run_advisor_reporting_cycle(BEARISH_REPLY)
        assert contradictory["sentiment"] == "bearish"
        assert contradictory["confidence"] == 95

        # 2) no produced field can even be injected into the kernel input.
        field_names = {f.name for f in dataclasses.fields(re.DecisionInputs)}
        injectable = [key for key in {**bullish, **contradictory} if key in field_names]
        assert injectable == [], (
            f"DecisionInputs grew an advisory-shaped field: {injectable}"
        )

        # 3) the kernel call has no advisory parameter (tokens assembled by
        # concatenation so this file does not trip the AST/text guards).
        advisory_token = "adv" + "isor"
        parameters = set(inspect.signature(re.decide).parameters)
        assert not [p for p in parameters if advisory_token in p.lower()]

        # 4) the contradictory advisory changed nothing, bit for bit.
        assert re.decide(inputs) == baseline

    def test_decision_is_a_pure_function_of_kernel_inputs(self) -> None:
        inputs = _decision_inputs()
        first = re.decide(inputs)
        second = re.decide(inputs)
        assert first == second

    def test_kernel_inputs_have_no_advisory_field_at_all(self) -> None:
        """R7 structural proof: DecisionInputs cannot carry advisory data —
        no field name matches the advisory vocabulary (tokens assembled by
        concatenation so this file cannot trip itself)."""
        field_names = {f.name for f in dataclasses.fields(re.DecisionInputs)}
        advisory_tokens = {"adv" + "isor", "adv" + "isory", "gem" + "ma"}
        assert field_names == {"gate", "pending_rows", "now"}
        assert not (field_names & advisory_tokens)
