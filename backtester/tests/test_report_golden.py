"""P1-4 golden report — frozen reference (any format drift breaks loudly).

The expected Markdown below was produced once by the builder on the
fixed GOLDEN-001 input and pasted verbatim (worksheet-first, MEM-057).
It pins the report shape for FIX-C1 consumers (P1-10 ``gate_report``):
sharpe/sortino read ``n/a`` here by construction (a single equity
return carries no variance unit), profit_factor reads ``inf`` (one
win, zero losses) — both classified absences, never silent zeros.
"""

from __future__ import annotations

from backtester.report import (
    ExperimentInput,
    TradeSummary,
    build_experiment_report,
)

_EXPECTED = """# Experiment GOLDEN-001

## Meta

- params_version: 0.8.0
- params_fingerprint: goldenprint
- trades: 1
- equity_points: 2

## Metrics (§6.2, after costs)

| metric | value |
|---|---|
| sharpe | n/a |
| sortino | n/a |
| profit_factor | inf |
| max_drawdown | 0.000000 |
| cagr | 0.095445 |
| hit_rate | 1.000000 |
| expectancy | 10.000000 |

## Equity curve

| step | equity |
|---|---|
| 0 | 1000.000000 |
| 1 | 1200.000000 |

## Slippage distribution (estimated_slippage_bps per trade)

n=1 mean=3.000000 min=3.000000 max=3.000000

## Latency distribution (ms)

n=1 mean=100.000000 min=100.000000 max=100.000000

## Trades

| # | symbol | qty | entry | exit | pnl | slippage_bps | fees |
|---|---|---|---|---|---|---|---|
| 0 | AAPL | 1.000000 | 100.000000 | 110.000000 | 10.000000 | 3.000000 | 0.020000 |
"""


class TestGoldenReport:
    def test_golden_report_is_frozen(self) -> None:
        exp = ExperimentInput(
            experiment_id="GOLDEN-001",
            params_fingerprint="goldenprint",
            params_version="0.8.0",
            years=2.0,
            periods_per_year=252.0,
            equity=(1000.0, 1200.0),
            trades=(
                TradeSummary(
                    symbol="AAPL",
                    qty=1.0,
                    entry_price=100.0,
                    exit_price=110.0,
                    pnl=10.0,
                    slippage_bps=3.0,
                    fees=0.02,
                ),
            ),
            latencies_ms=(100.0,),
        )
        assert build_experiment_report(exp) == _EXPECTED
