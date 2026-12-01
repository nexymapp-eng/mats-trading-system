"""Experiment report generator (§6.2, session P1-4; groundwork for FIX-C1).

One command renders one Markdown report per experiment — the seven
metrics plus the equity curve, the slippage/latency distributions, and
the full trade table — with zero hand-editing. A second pure builder
folds per-experiment metric rows into a cross-experiment comparison
bundle (the shape ``gate_report.py`` in P1-10 consumes).

Layering (§4.5 test fairness): every gate number is computed by
``backtester.metrics`` — this module never re-derives a metric, it
only formats. The builders are pure (same input → same Markdown,
bit-identical); only ``main()`` touches the filesystem (CLI I/O
boundary, C1 respected: the math stays pure).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

from backtester.metrics import (
    cagr,
    expectancy,
    hit_rate,
    max_drawdown,
    profit_factor,
    sharpe_ratio,
    sortino_ratio,
)

__all__ = [
    "ComparisonRow",
    "ExperimentInput",
    "TradeSummary",
    "build_comparison_table",
    "build_experiment_report",
    "experiment_metrics",
    "main",
]


@dataclass(frozen=True)
class TradeSummary:
    """One closed round-trip as the report sees it (fills-layer facts)."""

    symbol: str
    qty: float
    entry_price: float
    exit_price: float
    pnl: float
    slippage_bps: float
    fees: float


@dataclass(frozen=True)
class ExperimentInput:
    """Everything one experiment report renders (already net of costs)."""

    experiment_id: str
    params_fingerprint: str
    params_version: str
    years: float
    periods_per_year: float
    equity: tuple[float, ...] = ()
    trades: tuple[TradeSummary, ...] = ()
    latencies_ms: tuple[float, ...] = ()
    notes: str = ""


@dataclass(frozen=True)
class ComparisonRow:
    """One experiment's metric row inside the comparison bundle."""

    experiment_id: str
    sharpe: float | None = None
    sortino: float | None = None
    profit_factor: float | None = None
    max_drawdown: float | None = None
    cagr: float | None = None
    hit_rate: float | None = None
    expectancy: float | None = None


def _equity_returns(equity: Sequence[float]) -> list[float]:
    """Per-step simple returns of an equity curve (empty when < 2 points)."""
    points = [float(v) for v in equity]
    if len(points) < 2:
        return []
    return [points[i] / points[i - 1] - 1.0 for i in range(1, len(points))]


def experiment_metrics(exp: ExperimentInput) -> ComparisonRow:
    """Compute the seven §6.2 metrics for one experiment (metrics-owned)."""
    pnls = [t.pnl for t in exp.trades]
    returns = _equity_returns(exp.equity)
    return ComparisonRow(
        experiment_id=exp.experiment_id,
        sharpe=sharpe_ratio(returns, exp.periods_per_year),
        sortino=sortino_ratio(returns, exp.periods_per_year),
        profit_factor=profit_factor(pnls),
        max_drawdown=max_drawdown(exp.equity),
        cagr=cagr(exp.equity, exp.years),
        hit_rate=hit_rate(pnls),
        expectancy=expectancy(pnls),
    )


def _fmt(value: float | None) -> str:
    """Render one metric cell (classified absence reads ``n/a``)."""
    if value is None:
        return "n/a"
    if isinstance(value, float) and math.isinf(value):
        return "inf"
    assert isinstance(value, float)
    return f"{value:.6f}"


def _describe(values: Sequence[float]) -> str:
    """One-line descriptive summary (count/mean/min/max) for a sample."""
    data = [float(v) for v in values]
    if not data:
        return "no observations"
    mean = sum(data) / len(data)
    return f"n={len(data)} mean={mean:.6f} min={min(data):.6f} max={max(data):.6f}"


def build_experiment_report(exp: ExperimentInput) -> str:
    """Render the full Markdown report for one experiment (pure)."""
    metrics = experiment_metrics(exp)
    pnls = [t.pnl for t in exp.trades]
    slippages = [t.slippage_bps for t in exp.trades]
    lines = [
        f"# Experiment {exp.experiment_id}",
        "",
        "## Meta",
        "",
        f"- params_version: {exp.params_version}",
        f"- params_fingerprint: {exp.params_fingerprint}",
        f"- trades: {len(exp.trades)}",
        f"- equity_points: {len(exp.equity)}",
        "",
        "## Metrics (§6.2, after costs)",
        "",
        "| metric | value |",
        "|---|---|",
        f"| sharpe | {_fmt(metrics.sharpe)} |",
        f"| sortino | {_fmt(metrics.sortino)} |",
        f"| profit_factor | {_fmt(metrics.profit_factor)} |",
        f"| max_drawdown | {_fmt(metrics.max_drawdown)} |",
        f"| cagr | {_fmt(metrics.cagr)} |",
        f"| hit_rate | {_fmt(metrics.hit_rate)} |",
        f"| expectancy | {_fmt(metrics.expectancy)} |",
        "",
        "## Equity curve",
        "",
    ]
    if exp.equity:
        lines += ["| step | equity |", "|---|---|"]
        lines += [f"| {i} | {v:.6f} |" for i, v in enumerate(exp.equity)]
    else:
        lines.append("no equity points")
    lines += [
        "",
        "## Slippage distribution (estimated_slippage_bps per trade)",
        "",
        _describe(slippages),
        "",
        "## Latency distribution (ms)",
        "",
        _describe(exp.latencies_ms),
        "",
        "## Trades",
        "",
    ]
    if exp.trades:
        lines += [
            "| # | symbol | qty | entry | exit | pnl | slippage_bps | fees |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for i, t in enumerate(exp.trades):
            lines.append(
                f"| {i} | {t.symbol} | {t.qty:.6f} | {t.entry_price:.6f} | "
                f"{t.exit_price:.6f} | {t.pnl:.6f} | "
                f"{t.slippage_bps:.6f} | {t.fees:.6f} |"
            )
    else:
        lines.append("no trades")
    if exp.notes:
        lines += ["", "## Notes", "", exp.notes]
    if pnls and not exp.equity:
        lines += ["", "_equity curve absent: sharpe/sortino/maxdd/cagr read n/a_"]
    lines.append("")
    return "\n".join(lines)


def build_comparison_table(rows: Sequence[ComparisonRow]) -> str:
    """Render the cross-experiment comparison bundle (pure)."""
    lines = [
        "# Experiments comparison",
        "",
        "| experiment | sharpe | sortino | profit_factor | max_drawdown "
        "| cagr | hit_rate | expectancy |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row.experiment_id} | {_fmt(row.sharpe)} | {_fmt(row.sortino)} | "
            f"{_fmt(row.profit_factor)} | {_fmt(row.max_drawdown)} | "
            f"{_fmt(row.cagr)} | {_fmt(row.hit_rate)} | {_fmt(row.expectancy)} |"
        )
    lines.append("")
    return "\n".join(lines)


def _input_from_json(payload: dict[str, object]) -> ExperimentInput:
    """Decode the CLI JSON payload into an :class:`ExperimentInput`.

    Raises:
        ValueError: on a missing key or a mistyped field (fail-closed:
            the generator never renders a report from a payload it did
            not understand — R2).
    """
    try:
        experiment_id = str(payload["experiment_id"])
        fingerprint = str(payload["params_fingerprint"])
        version = str(payload["params_version"])
        years = float(payload["years"])  # type: ignore[arg-type]
        periods = float(payload["periods_per_year"])  # type: ignore[arg-type]
        equity = tuple(float(v) for v in payload.get("equity", []))  # type: ignore[union-attr]
        latencies = tuple(float(v) for v in payload.get("latencies_ms", []))  # type: ignore[union-attr]
        raw_trades = payload.get("trades", [])
        assert isinstance(raw_trades, list)
    except (KeyError, TypeError, AssertionError) as exc:
        raise ValueError(f"malformed experiment payload: {exc}") from exc
    trades: list[TradeSummary] = []
    for i, raw in enumerate(raw_trades):
        try:
            assert isinstance(raw, dict)
            trades.append(
                TradeSummary(
                    symbol=str(raw["symbol"]),
                    qty=float(raw["qty"]),  # type: ignore[arg-type]
                    entry_price=float(raw["entry_price"]),  # type: ignore[arg-type]
                    exit_price=float(raw["exit_price"]),  # type: ignore[arg-type]
                    pnl=float(raw["pnl"]),  # type: ignore[arg-type]
                    slippage_bps=float(raw["slippage_bps"]),  # type: ignore[arg-type]
                    fees=float(raw["fees"]),  # type: ignore[arg-type]
                )
            )
        except (KeyError, TypeError, AssertionError) as exc:
            raise ValueError(f"malformed trade #{i}: {exc}") from exc
    return ExperimentInput(
        experiment_id=experiment_id,
        params_fingerprint=fingerprint,
        params_version=version,
        years=years,
        periods_per_year=periods,
        equity=equity,
        trades=tuple(trades),
        latencies_ms=latencies,
        notes=str(payload.get("notes", "")),
    )


def _safe_output_path(raw_out: str, raw_input: str) -> str:
    """Derive the output path from the payload's location (P1-5-F1).

    Forced by the commit security gate (path traversal on the argv-driven
    write). The ``--out`` argument NAMES the file only: its directory
    component is ignored and the report is written BESIDE ITS PAYLOAD —
    the resolved parent of ``--input`` (the same trusted directory the CLI
    already reads the payload from). The name itself is basename-neutralized,
    so no argv text can ever add a directory or escape the tree: artifact
    integrity by construction — a report always lives with its payload.
    """
    input_parent = Path(raw_input).resolve().parent
    name = Path(raw_out).name
    if not name or name in (".", ".."):
        raise ValueError(
            "--out must name a report file (a bare file name, e.g. report.md)"
        )
    return str(input_parent / name)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI boundary: JSON experiment payload in, Markdown report out."""
    parser = argparse.ArgumentParser(description="Render one experiment report.")
    parser.add_argument("--input", required=True, help="JSON experiment payload path")
    parser.add_argument("--out", required=True, help="Markdown report output path")
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        with open(args.input, encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, dict):
            raise ValueError("top-level JSON must be an object")
        report = build_experiment_report(_input_from_json(payload))
        out_path = _safe_output_path(args.out, args.input)
        with open(out_path, "w", encoding="utf-8") as handle:
            handle.write(report)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"report generation failed: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
