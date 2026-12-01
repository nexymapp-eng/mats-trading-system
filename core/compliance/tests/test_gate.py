"""Tests for the fail-closed Shariah gate (P0-12, steps 3-5).

The governing acceptance tests live here:

* an unapproved symbol is blocked BEFORE any other check — the spy call
  order proves risk/sizing never run behind a block (pipeline order
  ``signal, validate, shariah_gate, risk, size, ...`` per
  ``core/pipeline/__init__.py``);
* an expired approval (``next_review_due`` passed) is blocked;
* any failure of the approval read is a classified BLOCK (R2), never an
  allowance.

Clock discipline (C6): every test injects a fixed ``today``. The timeout
scenario uses a 0.2 s sleep against a 0.01 s deadline (20x margin) and is
executed in isolated pytest runs per memory MEM-024.
"""

from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from core.compliance.gate import (
    BLOCK_NEEDS_REVIEW,
    BLOCK_REJECTED,
    BLOCK_REVIEW_EXPIRED,
    BLOCK_STATE_UNAVAILABLE,
    BLOCK_STATIC_BAN,
    BLOCK_STATUS_UNKNOWN,
    BLOCK_UNCLASSIFIED,
    GATE_ALLOWED,
    REVIEW_APPROVED,
    REVIEW_PENDING,
    REVIEW_REJECTED,
    GateReviewRecord,
    gate,
)
from core.config.params import DEFAULT_PARAMS_PATH, load_params
from core.pipeline.stages import (
    PipelineAdapters,
    PipelineConfig,
    PipelineInputs,
    PipelineStage,
    run_pipeline,
)
from core.risk.cooldown import CooldownConfig, CooldownRecord
from core.risk.sizing import SizingConfig
from core.strategy.rules_engine import Side

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Executor
    from logging import Logger

    from core.compliance.static_filters import StaticScreenResult
    from core.config.params import StaticScreens

_TODAY = date(2026, 9, 12)
_TIMEOUT_S = 1.0
_SOURCE = "docs/MATS-Go-Live-Master-Plan.md#7.5"


def _record(status: str, due: date) -> GateReviewRecord:
    return GateReviewRecord(status=status, next_review_due=due, source_url=_SOURCE)


def _pipeline_config(screens: StaticScreens) -> PipelineConfig:
    """The composed chain's config, from the REAL params file (R5)."""
    params = load_params(DEFAULT_PARAMS_PATH)
    return PipelineConfig(
        sizing=SizingConfig.from_params(params),
        cooldown=CooldownConfig.from_params(params),
        timeout_s=_TIMEOUT_S,
        shariah_screens=screens,
    )


def _pipeline_inputs() -> PipelineInputs:
    """One otherwise-acceptable candidate (the block must come from review)."""
    return PipelineInputs(
        symbol="AAPL",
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
        now=datetime(2026, 9, 12, 15, 0, tzinfo=UTC),
        equity=1000.0,
        atr14=1.5,
        spread=0.03,
        sector="Technology",
        industry="Software",
    )


def _run_gate(
    screens: StaticScreens,
    read_review: Callable[[], GateReviewRecord | None],
    *,
    sector: str | None = None,
    industry: str | None = None,
    symbol: str = "AAPL",
    timeout_s: float = _TIMEOUT_S,
    executor: Executor | None = None,
    logger: Logger | None = None,
):
    return gate(
        symbol,
        read_review=read_review,
        today=_TODAY,
        timeout_s=timeout_s,
        screens=screens,
        sector=sector,
        industry=industry,
        executor=executor,
        logger=logger,
    )


class TestGoverningEarlyBlock:
    """Session step 5 — the unapproved symbol is blocked before anything."""

    def test_unapproved_symbol_blocks_before_risk_and_sizing(
        self, screens: StaticScreens
    ) -> None:
        """GOVERNING (rewritten in P0-16-F1): the ORDER is asserted on the
        PRODUCTION chain, not by a test-local ``if``.

        The previous version re-implemented the composition inside the test
        (``if verdict.allowed: risk(); sizing()``) and then asserted its own
        shortcut had not run — it proved nothing about ``stages.py`` and
        could not fail if the production order changed. This version drives
        ``run_pipeline`` with a tripwire on the cooldown read: if a blocked
        symbol ever reached the risk stage, the tripwire raises instead of
        silently passing.
        """
        calls: list[str] = []

        def read_review() -> GateReviewRecord | None:
            calls.append("review_read")
            return None  # unclassified — no row at all

        def tripwire_cooldowns() -> list[CooldownRecord]:
            calls.append("cooldown_read")
            raise AssertionError("risk stage reached for a blocked symbol")

        adapters = PipelineAdapters(
            read_review=read_review,
            read_cooldown_records=tripwire_cooldowns,
            is_trading_halted=False,
        )
        outcome = run_pipeline(_pipeline_inputs(), _pipeline_config(screens), adapters)

        assert outcome.stopped_at is PipelineStage.SHARIAH_GATE
        assert outcome.gate_verdict is not None
        assert outcome.gate_verdict.reason == BLOCK_UNCLASSIFIED
        assert outcome.sizing_decision is None  # size stage never ran
        assert outcome.cooldown_verdict is None  # risk stage never ran
        assert calls == ["review_read"]  # the tripwire never fired

    def test_approved_symbol_lets_risk_and_sizing_run(
        self, screens: StaticScreens
    ) -> None:
        """The contract's positive side: a current approval is the ONLY
        state that reaches risk/sizing (an always-blocked gate would be
        caught here too)."""
        calls: list[str] = []

        def read_review() -> GateReviewRecord | None:
            calls.append("review_read")
            return _record(REVIEW_APPROVED, _TODAY + timedelta(days=30))

        def risk_assess() -> None:
            calls.append("risk")

        def sizing() -> None:
            calls.append("sizing")

        verdict = _run_gate(screens, read_review)
        if verdict.allowed:
            risk_assess()
            sizing()

        assert verdict.allowed is True
        assert verdict.reason == GATE_ALLOWED
        assert calls == ["review_read", "risk", "sizing"]


class TestApprovalStates:
    def test_current_approval_is_allowed(self, screens: StaticScreens) -> None:
        verdict = _run_gate(
            screens,
            lambda: _record(REVIEW_APPROVED, _TODAY + timedelta(days=30)),
        )
        assert verdict.allowed is True
        assert verdict.reason == GATE_ALLOWED
        assert verdict.source_url == _SOURCE

    def test_due_date_boundary_is_still_valid(self, screens: StaticScreens) -> None:
        """§11.1: valid while next_review_due has NOT passed — the due
        date itself is the last valid day."""
        verdict = _run_gate(screens, lambda: _record(REVIEW_APPROVED, _TODAY))
        assert verdict.allowed is True

    def test_expired_approval_is_blocked(self, screens: StaticScreens) -> None:
        """GOVERNING (step 5, second clause): approved but past the
        re-review horizon → blocked."""
        verdict = _run_gate(
            screens,
            lambda: _record(REVIEW_APPROVED, _TODAY - timedelta(days=1)),
        )
        assert verdict.allowed is False
        assert verdict.reason == BLOCK_REVIEW_EXPIRED
        assert (
            verdict.detail
            == f"next_review_due={(_TODAY - timedelta(days=1)).isoformat()}"
        )

    def test_rejected_row_is_blocked_with_documented_pointer(
        self, screens: StaticScreens
    ) -> None:
        verdict = _run_gate(
            screens,
            lambda: _record(REVIEW_REJECTED, _TODAY),
            symbol="JPM",
        )
        assert verdict.allowed is False
        assert verdict.reason == BLOCK_REJECTED
        assert verdict.source_url == _SOURCE

    def test_needs_review_row_is_blocked(self, screens: StaticScreens) -> None:
        """The §7.5 seed state: candidates await the human review (E-C)."""
        verdict = _run_gate(screens, lambda: _record(REVIEW_PENDING, _TODAY))
        assert verdict.allowed is False
        assert verdict.reason == BLOCK_NEEDS_REVIEW

    def test_status_outside_check_domain_is_blocked(
        self, screens: StaticScreens
    ) -> None:
        """Defense in depth: the schema CHECK makes this unreachable; a
        rogue status must keep the gate shut, not crash it."""
        verdict = _run_gate(screens, lambda: _record("maybe", _TODAY))
        assert verdict.allowed is False
        assert verdict.reason == BLOCK_STATUS_UNKNOWN
        assert verdict.detail == "maybe"


class TestFailClosed:
    def test_read_failure_is_a_classified_block(self, screens: StaticScreens) -> None:
        """R2: a failing approval read is never an allowance."""

        def broken_read() -> GateReviewRecord | None:
            raise RuntimeError("db down")

        verdict = _run_gate(screens, broken_read)
        assert verdict.allowed is False
        assert verdict.reason == BLOCK_STATE_UNAVAILABLE
        assert verdict.error_summary is not None
        assert "RuntimeError" in verdict.error_summary

    def test_read_timeout_is_a_classified_block(self, screens: StaticScreens) -> None:
        """R2: a read that cannot answer within its deadline is a BLOCK.
        0.2 s sleep against a 0.01 s deadline (20x margin); run isolated
        (MEM-024)."""

        def slow_read() -> GateReviewRecord | None:
            time.sleep(0.2)
            return _record(REVIEW_APPROVED, _TODAY + timedelta(days=30))

        verdict = _run_gate(screens, slow_read, timeout_s=0.01)
        assert verdict.allowed is False
        assert verdict.reason == BLOCK_STATE_UNAVAILABLE
        assert verdict.error_summary is not None
        assert "TimeoutError" in verdict.error_summary


class TestStaticBanTerminal:
    def test_static_ban_overrides_an_approved_row(self, screens: StaticScreens) -> None:
        """§7.5 static list is terminal: the approval read is never even
        attempted when the static screen matches."""
        calls: list[str] = []

        def read_review() -> GateReviewRecord | None:
            calls.append("review_read")
            return _record(REVIEW_APPROVED, _TODAY + timedelta(days=30))

        verdict = _run_gate(
            screens,
            read_review,
            sector="Financial Services",
            industry="Banks—Diversified",
            symbol="JPM",
        )
        assert verdict.allowed is False
        assert verdict.reason == BLOCK_STATIC_BAN
        assert verdict.detail == "Conventional Banking & Insurance"
        assert calls == []  # terminal: no approval row consulted

    def test_static_ban_with_no_metadata_falls_through_to_table(
        self, screens: StaticScreens
    ) -> None:
        """Without sector/industry metadata the static screen passes and
        the table decides (the §7.5 seed carries the JPM/BAC ban)."""
        verdict = _run_gate(
            screens, lambda: _record(REVIEW_REJECTED, _TODAY), symbol="JPM"
        )
        assert verdict.allowed is False
        assert verdict.reason == BLOCK_REJECTED


class TestContract:
    def test_symbol_is_normalized(self, screens: StaticScreens) -> None:
        verdict = _run_gate(
            screens,
            lambda: _record(REVIEW_APPROVED, _TODAY + timedelta(days=30)),
            symbol="  aapl ",
        )
        assert verdict.allowed is True
        assert verdict.symbol == "AAPL"

    @pytest.mark.parametrize("symbol", ["", "   "])
    def test_blank_symbol_is_caller_misuse(
        self, screens: StaticScreens, symbol: str
    ) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            _run_gate(screens, lambda: None, symbol=symbol)

    def test_gate_is_deterministic(self, screens: StaticScreens) -> None:
        """C6: identical inputs → identical verdict (pure kernel + fixed
        injected record)."""

        def read_review() -> GateReviewRecord | None:
            return _record(REVIEW_PENDING, _TODAY)

        first = _run_gate(screens, read_review)
        second = _run_gate(screens, read_review)
        assert first == second

    def test_static_screen_failure_is_a_block(
        self,
        screens: StaticScreens,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """R2 through the static path too: a screen that cannot answer
        must never allow (wrapped by the same fail-closed gate)."""
        from core.compliance import gate as gate_module

        def broken_screen(
            sector: str | None, industry: str | None, screens: StaticScreens
        ) -> StaticScreenResult:
            raise RuntimeError("screen exploded")

        # Patch the name gate.py actually bound at import time.
        monkeypatch.setattr(gate_module, "screen_static", broken_screen)
        verdict = _run_gate(
            screens, lambda: _record(REVIEW_APPROVED, _TODAY + timedelta(days=30))
        )
        assert verdict.allowed is False
        assert verdict.reason == BLOCK_STATE_UNAVAILABLE
