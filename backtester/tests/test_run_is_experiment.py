"""P1-5 EXP-001 runner tests — the declared decision rule and pooling.

Only the pure declared pieces are unit-tested here; the full run is the
experiment itself (live, once — the FIX-C8 gate stands over it).
"""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from core.config.params import load_params, params_fingerprint

from backtester.data.cache import BarsCache
from backtester.experiments import ExperimentDeclaration
from backtester.run_is_experiment import (
    IS_WINDOW_END,
    IS_WINDOW_START,
    PF_ADOPT_THRESHOLD,
    _pooled_equity,
    _research_scope_review,
    _verdict,
    is_symbols,
    run_exp001,
)

REPO_PARAMS = Path(__file__).resolve().parents[2] / "params.yaml"


class TestVerdictRule:
    def test_the_threshold_is_the_hypothesis_literal(self) -> None:
        assert PF_ADOPT_THRESHOLD == 1.3

    def test_undefined_pf_rejects(self) -> None:
        assert _verdict(None) == "rejected"

    def test_below_threshold_rejects(self) -> None:
        assert _verdict(1.29) == "rejected"

    def test_at_threshold_adopts(self) -> None:
        assert _verdict(1.3) == "adopted"

    def test_above_threshold_adopts(self) -> None:
        assert _verdict(2.0) == "adopted"

    def test_infinite_pf_no_losses_adopts(self) -> None:
        assert _verdict(math.inf) == "adopted"


class TestPooling:
    def test_equity_curve_is_chronological_cumsum(self) -> None:
        assert _pooled_equity([10.0, -5.0, 2.5], 1000.0) == (
            1000.0,
            1010.0,
            1005.0,
            1007.5,
        )

    def test_no_trades_keeps_the_base_point_only(self) -> None:
        assert _pooled_equity([], 1000.0) == (1000.0,)


class TestWindowAndUniverse:
    def test_window_is_the_session_spec_is_span(self) -> None:
        # IS = 2022-01 → 2025-06 (the OOS boundary is the exclusive end).
        assert pd.Timestamp(2022, 1, 1, tz="UTC") == IS_WINDOW_START
        assert pd.Timestamp(2025, 7, 1, tz="UTC") == IS_WINDOW_END
        assert IS_WINDOW_END > IS_WINDOW_START

    def test_symbols_discovered_from_the_store_sorted(self, tmp_path: Path) -> None:
        root = tmp_path / "bars" / "5m"
        for name in ("MSFT", "AAPL", "NVDA"):
            (root / name).mkdir(parents=True)
        (root / "noise").mkdir()
        cache = BarsCache(root=tmp_path / "bars")
        assert is_symbols(cache) == ["AAPL", "MSFT", "NVDA"]

    def test_empty_store_fails_closed(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="fail-closed"):
            is_symbols(BarsCache(root=tmp_path))


class TestDeclaredConstants:
    def test_review_record_is_the_documented_research_scope_assumption(
        self,
    ) -> None:
        review = _research_scope_review()
        assert review.status == "approved"
        assert "research-scope-assumption" in review.source_url
        assert "E-C" in review.source_url
        assert review.next_review_due == IS_WINDOW_END.date()

    def test_runner_refuses_a_fingerprint_mismatch(self) -> None:
        declaration = ExperimentDeclaration(
            experiment_id="EXP-001",
            hypothesis="h",
            changed_param="none",
            old_value=None,
            new_value="baseline",
            reason="session spec step 3",
            params_fingerprint="0" * 64,
            experiment_date=date(2026, 9, 18),
        )
        with pytest.raises(ValueError, match="fingerprint"):
            run_exp001(declaration)

    def test_live_fingerprint_is_the_params_v0_9_0_worksheet_one(self) -> None:
        params = load_params(REPO_PARAMS)
        assert params.meta.version == "0.9.0"
        assert params_fingerprint(params) == (
            "53d7d7bd54e5c99589951de92b18203af218852e8cdd8ecab61e0c8ce0f3b4f1"
        )


class TestOrchestration:
    def test_canonical_declaration_quotes_the_spec_hypothesis(self) -> None:
        from backtester.run_is_experiment import _canonical_declaration

        declaration = _canonical_declaration()
        # Verbatim from the session spec step 3 (H3 — quoted, not paraphrased).
        assert declaration.hypothesis == (
            "الاستراتيجية كما هي تُظهر PF ≥ 1.3 داخل العينة"
        )
        assert declaration.experiment_id == "EXP-001"
        assert declaration.params_fingerprint == params_fingerprint(
            load_params(REPO_PARAMS)
        )

    def test_compute_output_writes_the_result_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import json as json_module

        from backtester import run_is_experiment as module
        from backtester.experiments import ExperimentResult

        result_file = tmp_path / "EXP-001-result.json"
        monkeypatch.setattr(module, "_result_file", lambda _id: result_file)
        stub = ExperimentResult(
            verdict="rejected",
            result_kind="is_result",
            report_path="docs/agent-artifacts/P1-5/EXP-001-report.md",
            result_payload={"pooled": {"trades": 0}},
        )
        monkeypatch.setattr(module, "run_exp001", lambda _d: stub)

        assert module._compute_output() == 0
        raw = json_module.loads(result_file.read_text(encoding="utf-8"))
        assert raw["verdict"] == "rejected"
        assert raw["result_kind"] == "is_result"
        assert raw["result_payload"] == {"pooled": {"trades": 0}}

    def test_record_refuses_before_any_connection_without_compute_output(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backtester import run_is_experiment as module

        monkeypatch.setattr(
            module, "_result_file", lambda _id: tmp_path / "missing-result.json"
        )
        # Exit code 4 — the classified refusal happens BEFORE any DSN
        # resolution or connection attempt (fail-closed ordering).
        assert module._record() == 4

    def test_exp002_declaration_is_the_measurement_restatement(self) -> None:
        from backtester.run_is_experiment import EXP002_ID, _canonical_declaration

        declaration = _canonical_declaration(EXP002_ID)
        assert declaration.experiment_id == "EXP-002"
        assert declaration.changed_param == "measurement.lot_attribution"
        assert declaration.old_value == "fifo_pop_oldest_lot"
        assert "بتّاً ك EXP-001" in declaration.hypothesis

    def test_unknown_experiment_id_is_refused(self) -> None:
        from backtester.run_is_experiment import _canonical_declaration

        with pytest.raises(ValueError, match="fail-closed"):
            _canonical_declaration("EXP-999")
