"""P1-4 report tests — single-command Markdown + comparison (criterion 2).

The synthetic experiment below is fixed (seed-free, hand-listed): the
report must render all seven sections plus the params fingerprint,
render bit-identical output on rebuild, and generate end-to-end from
one CLI call with no hand-editing.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

from backtester.report import (
    ComparisonRow,
    ExperimentInput,
    TradeSummary,
    build_comparison_table,
    build_experiment_report,
    experiment_metrics,
    main,
)

_TRADES = (
    TradeSummary(
        symbol="AAPL",
        qty=2.0,
        entry_price=100.0,
        exit_price=110.0,
        pnl=20.0,
        slippage_bps=3.0,
        fees=0.05,
    ),
    TradeSummary(
        symbol="MSFT",
        qty=1.0,
        entry_price=200.0,
        exit_price=190.0,
        pnl=-10.0,
        slippage_bps=3.5,
        fees=0.05,
    ),
    TradeSummary(
        symbol="AAPL",
        qty=1.0,
        entry_price=105.0,
        exit_price=115.0,
        pnl=10.0,
        slippage_bps=3.1,
        fees=0.03,
    ),
)


def _synthetic() -> ExperimentInput:
    return ExperimentInput(
        experiment_id="SYNTH-001",
        params_fingerprint="abc123fingerprint",
        params_version="0.8.0",
        years=1.0,
        periods_per_year=252.0,
        equity=(1000.0, 1100.0, 1050.0, 1200.0, 1150.0),
        trades=_TRADES,
        latencies_ms=(120.0, 200.0, 150.0),
    )


class TestExperimentReport:
    def test_report_renders_all_sections_and_fingerprint(self) -> None:
        report = build_experiment_report(_synthetic())
        for section in (
            "# Experiment SYNTH-001",
            "## Meta",
            "## Metrics",
            "## Equity curve",
            "## Slippage distribution",
            "## Latency distribution",
            "## Trades",
            "abc123fingerprint",
            "0.8.0",
        ):
            assert section in report

    def test_report_metrics_match_module_values(self) -> None:
        exp = _synthetic()
        metrics = experiment_metrics(exp)
        report = build_experiment_report(exp)
        assert f"| profit_factor | {metrics.profit_factor:.6f} |" in report
        assert f"| expectancy | {metrics.expectancy:.6f} |" in report
        assert "| hit_rate | 0.666667 |" in report

    def test_report_rebuild_is_bit_identical(self) -> None:
        exp = _synthetic()
        assert build_experiment_report(exp) == build_experiment_report(exp)

    def test_report_without_trades_reads_clean(self) -> None:
        exp = ExperimentInput(
            experiment_id="EMPTY-001",
            params_fingerprint="deadbeef",
            params_version="0.8.0",
            years=1.0,
            periods_per_year=252.0,
        )
        report = build_experiment_report(exp)
        assert "no trades" in report
        assert "no equity points" in report
        assert "| profit_factor | n/a |" in report

    def test_cli_generates_report_with_one_call(self, tmp_path: Path) -> None:
        payload = {
            "experiment_id": "CLI-001",
            "params_fingerprint": "cliprint",
            "params_version": "0.8.0",
            "years": 1.0,
            "periods_per_year": 252.0,
            "equity": [1000.0, 1100.0, 1050.0],
            "latencies_ms": [100.0],
            "trades": [
                {
                    "symbol": "AAPL",
                    "qty": 1.0,
                    "entry_price": 100.0,
                    "exit_price": 110.0,
                    "pnl": 10.0,
                    "slippage_bps": 3.0,
                    "fees": 0.02,
                }
            ],
        }
        src = tmp_path / "exp.json"
        out = tmp_path / "report.md"
        src.write_text(json.dumps(payload), encoding="utf-8")
        assert main(["--input", str(src), "--out", str(out)]) == 0
        text = out.read_text(encoding="utf-8")
        assert "# Experiment CLI-001" in text
        assert "cliprint" in text

    def test_cli_rejects_malformed_payload(self, tmp_path: Path) -> None:
        src = tmp_path / "bad.json"
        out = tmp_path / "report.md"
        src.write_text(json.dumps({"experiment_id": "BAD"}), encoding="utf-8")
        try:
            main(["--input", str(src), "--out", str(out)])
        except SystemExit as exc:
            assert exc.code == 2
        else:
            raise AssertionError("malformed payload must fail-closed with exit 2")


class TestComparisonTable:
    def test_comparison_lists_every_experiment(self) -> None:
        rows = (
            experiment_metrics(_synthetic()),
            ComparisonRow(experiment_id="OTHER-002", profit_factor=1.2),
        )
        table = build_comparison_table(rows)
        assert "# Experiments comparison" in table
        assert "SYNTH-001" in table
        assert "OTHER-002" in table
