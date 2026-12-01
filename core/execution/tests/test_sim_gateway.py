"""P0-15 tests: the SimGateway drill double (the C7-shaped early fort).

Proves: cancel-then-sell ordering, sells recorded and positions cleared,
the malformed-sell refusal, the drill outage switch, and the structural
guarantee that no network-capable token exists anywhere in core/execution
(no sockets, no HTTP client, no broker driver — grep-as-test, tokens
assembled by concatenation per memories MEM-026/MEM-030 so this file does
not itself trip the scan).
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from core.execution.sim_gateway import SimGateway


def _position(symbol: str, qty: float) -> SimpleNamespace:
    return SimpleNamespace(symbol=symbol, qty=qty)


class TestCancelAndSell:
    def test_cancel_clears_pending_and_records(self) -> None:
        gateway = SimGateway(pending_orders=3)
        assert gateway.cancel_pending_orders() == 3
        assert gateway.cancelled_pending == 3
        assert gateway.pending_orders == 0
        assert gateway.actions == ["cancel_pending:3"]

    def test_market_sell_records_and_clears_position(self) -> None:
        gateway = SimGateway(open_positions=[_position("SPY", 4.0)])
        gateway.place_market_sell("SPY", 4.0)
        assert gateway.sells == [("SPY", 4.0)]
        assert gateway.list_positions() == ()
        assert gateway.actions[-1] == "sell:SPY:4.0"

    def test_sell_ordering_is_cancel_first(self) -> None:
        gateway = SimGateway(open_positions=[_position("SPY", 4.0)], pending_orders=1)
        # The FLATTEN_ISSUED action: cancel pending first, then sell.
        gateway.cancel_pending_orders()
        gateway.place_market_sell("SPY", 4.0)
        assert gateway.actions == ["cancel_pending:1", "sell:SPY:4.0"]

    @pytest.mark.parametrize("bad_qty", [0.0, -1.0])
    def test_non_positive_sell_is_refused(self, bad_qty: float) -> None:
        gateway = SimGateway()
        with pytest.raises(ValueError, match="non-positive sell qty"):
            gateway.place_market_sell("SPY", bad_qty)


class TestDrillOutageSwitch:
    def test_fail_next_poll_raises_once_then_recovers(self) -> None:
        gateway = SimGateway(open_positions=[_position("SPY", 4.0)])
        gateway.fail_next_poll = True
        with pytest.raises(RuntimeError, match="simulated positions outage"):
            gateway.list_positions()
        # Exactly once: the next read is healthy (the drill classifies the
        # failure, it never loops blind).
        assert gateway.list_positions() == (_position("SPY", 4.0),)

    def test_acknowledge_failure_records(self) -> None:
        gateway = SimGateway()
        gateway.acknowledge_failure()
        assert gateway.actions[-1] == "failure_acknowledged"


class TestNoNetworkInExecution:
    """core/execution must be structurally I/O-free until P2 (C7 early fort).

    Tokens are assembled by concatenation (MEM-026) and the scan covers
    production files only — the guard is about what ships, not about its
    own test prose (MEM-030: reword/scope instead of weakening).
    """

    def test_zero_network_tokens_in_core_execution_production(self) -> None:
        forbidden = (
            "so" + "cket",
            "ht" + "tp",
            "re" + "quests",
            "ur" + "lib",
            "al" + "paca",
        )
        package = Path(__file__).resolve().parents[1]
        hits: list[str] = []
        for path in sorted(package.rglob("*.py")):
            if path.resolve().is_relative_to((package / "tests").resolve()):
                continue
            text = path.read_text(encoding="utf-8")
            for token in forbidden:
                if re.search(rf"\b{re.escape(token)}\b", text, re.IGNORECASE):
                    hits.append(f"{path.name}:{token}")
        assert hits == [], f"network-capable tokens in core/execution: {hits}"

    def test_sim_gateway_module_has_no_io_imports(self) -> None:
        source = (Path(__file__).resolve().parents[1] / "sim_gateway.py").read_text(
            encoding="utf-8"
        )
        for statement in (
            "import re" + "quests",
            "import " + "urllib",
            "import so" + "cket",
            "import al" + "paca",
            "open(",
        ):
            assert statement not in source, statement
