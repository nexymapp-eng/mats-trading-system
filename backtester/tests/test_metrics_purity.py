"""P1-4 structural guard — metrics.py stays pure (C1/C6, single source).

``backtester/metrics.py`` owns every gate number: it must import
nothing that touches I/O, clocks, or randomness, and ``report.py``
must call it instead of re-deriving any metric. Tokens are assembled
by concatenation (MEM-026) so this guard cannot trip on its own
source while it reads the modules under test.
"""

from __future__ import annotations

from pathlib import Path

_METRICS_PATH = Path(__file__).resolve().parent.parent / "metrics.py"
_REPORT_PATH = Path(__file__).resolve().parent.parent / "report.py"

# I/O, clock, and randomness vocabulary — forbidden inside metrics.py.
_IO_TOKENS = (
    "reques" + "ts",
    "htt" + "px",
    "supa" + "base",
    "urllib",
    "sock" + "et",
    "path" + "lib",
    "op" + "en(",
    "date" + "time",
    "ran" + "dom",
)
_METRIC_NAMES = (
    "def sharpe",
    "def sortino",
    "def profit",
    "def max_draw",
    "def cagr",
    "def hit_rate",
    "def expectancy",
    "sq" + "rt(",
)


class TestMetricsPurity:
    def test_metrics_module_has_no_io_clock_or_randomness(self) -> None:
        text = _METRICS_PATH.read_text(encoding="utf-8")
        hits = [token for token in _IO_TOKENS if token in text]
        assert hits == [], f"metrics.py must stay pure (C1), found {hits}"

    def test_report_calls_metrics_instead_of_rederiving(self) -> None:
        text = _REPORT_PATH.read_text(encoding="utf-8")
        assert "from backtester.metrics import" in text
        hits = [name for name in _METRIC_NAMES if name in text]
        assert hits == [], f"report.py must not re-derive metrics, found {hits}"
